"""True clean-directory end-to-end verification of the lightweight Release ZIP without work/environment/."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]


def _powershell51() -> str:
    candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(candidate) if candidate.is_file() else (shutil.which("powershell.exe") or "powershell.exe")


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a spawned process and its entire child tree on Windows and close stdio pipes."""
    try:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    finally:
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


def _clean_env_without_project_greenhouse(extra_path_prefix: list[str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for var_name in (
        "PYTHONPATH",
        "JOB_WORKBENCH_ADAPTER_MODE",
        "JOB_WORKBENCH_TASK_ROOT",
        "JOB_WORKBENCH_RUNTIME_ROOT",
        "PLAYWRIGHT_BROWSERS_PATH",
        "JOB_WORKBENCH_PDFTOTEXT",
        "JOB_WORKBENCH_PDFINFO",
        "JOB_WORKBENCH_PDFTOPPM",
        "JOB_WORKBENCH_REGULAR_FONT",
        "JOB_WORKBENCH_BOLD_FONT",
    ):
        env.pop(var_name, None)
    if extra_path_prefix:
        env["PATH"] = os.pathsep.join(extra_path_prefix + [env.get("PATH", "")])
    return env


def test_clean_release_zip_zero_environment_full_chain_e2e(tmp_path: Path) -> None:
    """Build lightweight Release ZIP, extract to isolated dir with ZERO work/environment/, and verify:
    1) Zero-arg default production launch via launch_workbench.ps1 (no PYTHONPATH, no mode override)
    2) PDF resume import fallback via pdfminer.six without pdftotext.exe
    3) 1-page & 2-page A4 PDF/PNG rendering + verify_artifact + 3-page rejection without work/environment/
    4) System Node.js 22+ fallback + real local Chrome/Edge CDP loopback collection & sending smoke test
    """
    ps51 = _powershell51()
    zip_path = tmp_path / "job-workbench-clean-e2e.zip"
    build_res = subprocess.run(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "scripts/build_release_zip.ps1"),
            "-OutputPath",
            str(zip_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert build_res.returncode == 0, f"build_release_zip failed: {build_res.stderr}\n{build_res.stdout}"

    extract_dir = tmp_path / "clean-release"
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    assert not (extract_dir / "work" / "environment").exists()
    assert not (extract_dir / ".venv").exists()
    assert not (extract_dir / ".python-version").exists()

    # 1. Default zero-arg production launch via scripts/launch_workbench.ps1 (no PYTHONPATH, no disabled mode)
    port = _free_loopback_port()
    py_dir = str(Path(sys.executable).parent)
    launch_env = _clean_env_without_project_greenhouse([py_dir])
    # Ensure uv is not chosen ahead of our test python so no network download happens in automated test
    filtered_parts = [p for p in launch_env["PATH"].split(os.pathsep) if p and not (Path(p) / "uv.exe").is_file()]
    launch_env["PATH"] = os.pathsep.join(filtered_parts)

    proc = subprocess.Popen(
        [
            ps51,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(extract_dir / "scripts/launch_workbench.ps1"),
            "-NoBrowser",
            "-Port",
            str(port),
            "-MaxPortAttempts",
            "1",
        ],
        cwd=str(extract_dir),
        env=launch_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.monotonic() + 25.0
        healthy = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.0) as resp:
                    if resp.status == 200 and json.loads(resp.read().decode("utf-8"))["status"] == "ok":
                        healthy = True
                        break
            except Exception:
                time.sleep(0.25)
        assert healthy, (
            f"Clean release server failed health check on port {port} (rc={proc.poll()})\n"
            f"stdout={proc.stdout.read() if proc.poll() is not None and proc.stdout else ''}\n"
            f"stderr={proc.stderr.read() if proc.poll() is not None and proc.stderr else ''}"
        )

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2.0) as root_resp:
            assert root_resp.status == 200
            assert "<html" in root_resp.read().decode("utf-8").lower()

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview/summary", timeout=2.0) as overview_resp:
            assert overview_resp.status == 200
            overview_data = json.loads(overview_resp.read().decode("utf-8"))
            assert overview_data["readiness"]["adapter_mode"] == "production"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings/chrome-cdp", timeout=2.0) as cdp_resp:
            assert cdp_resp.status == 200
            cdp_data = json.loads(cdp_resp.read().decode("utf-8"))
            assert "--remote-debugging-port=9223" in cdp_data["launch_command"]
    finally:
        _terminate_process_tree(proc)

    # Confirm the child backend.server process was also terminated cleanly (port no longer listening)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
        probe_sock.settimeout(0.5)
        assert probe_sock.connect_ex(("127.0.0.1", port)) != 0, f"Orphan server still listening on port {port}"

    # 2-4. Run isolated subprocess inside extract_dir with ZERO PYTHONPATH and ZERO work/environment/
    e2e_script = textwrap.dedent(
        """
        import base64, http.server, json, os, shutil, socket, subprocess, tempfile, threading, time, urllib.request
        from http.server import ThreadingHTTPServer
        from pathlib import Path
        from backend.collection.connectors.native_cdp import NativeChromeConnector, verified_node
        from backend.collection.schemas import SearchSnapshot
        from backend.materials.renderer import MaterialRenderError, ResumeRenderer, resolve_render_browser
        from backend.profiles.imports import ImportManager
        from backend.runtime_config import load_runtime_config
        from backend.sending.native_boss_cdp import NativeBossCdpClient

        root = Path.cwd().resolve()
        assert not (root / "work" / "environment").exists(), "work/environment must not exist"
        assert not os.environ.get("PYTHONPATH"), "PYTHONPATH must not be set"

        task_root = root / "work" / "e2e-task"
        runtime_root = task_root / "runtime"
        runtime_root.mkdir(parents=True, exist_ok=True)
        os.environ["JOB_WORKBENCH_TASK_ROOT"] = str(task_root)
        os.environ["JOB_WORKBENCH_RUNTIME_ROOT"] = str(runtime_root)
        config = load_runtime_config()

        # Verify none of the managed environment binaries exist in this extracted ZIP
        for p in (config.pdftotext_path, config.chromium_path, config.pdfinfo_path, config.pdftoppm_path, config.regular_font_path, config.bold_font_path):
            assert not p.exists(), f"managed binary should not exist in clean ZIP: {p}"

        # A. ResumeRenderer fallback: 1-page, 2-page, verify_artifact, and 3-page rejection
        renderer = ResumeRenderer(
            materials_root=config.materials_root,
            template_path=root / "templates/resume_v1.html",
            browser=config.chromium_path,
            pdfinfo=config.pdfinfo_path,
            pdftoppm=config.pdftoppm_path,
            regular_font=config.regular_font_path,
            bold_font=config.bold_font_path,
        )
        layout = {"font_size_px": 12.6, "line_height": 1.42, "page_margin_mm": 14}
        def make_content(lines):
            return {
                "basic_info": [{"id": "b1", "label": "姓名", "text": "测试候选人"}],
                "skills": [{"id": f"s{i}", "text": ("安全文本" * 8) + str(i)} for i in range(lines)],
                "work_experiences": [],
                "projects": [],
                "education": [],
                "certificates": [],
            }
        one = renderer.render("e2e-req-1", "res-1", make_content(3), layout)
        assert one["pdf"]["page_count"] == 1 and len(one["pages"]) == 1 and one["pages"][0]["bytes"] > 0
        renderer.verify_artifact(one, "e2e-req-1", "res-1")

        two = renderer.render("e2e-req-2", "res-2", make_content(75), layout)
        assert two["pdf"]["page_count"] == 2 and len(two["pages"]) == 2
        renderer.verify_artifact(two, "e2e-req-2", "res-2")

        try:
            renderer.render("e2e-req-3", "res-3", make_content(140), layout)
            raise AssertionError("expected PAGE_LIMIT_EXCEEDED")
        except MaterialRenderError as exc:
            assert str(exc).startswith("PAGE_LIMIT_EXCEEDED")

        # B. PDF resume import fallback via pdfminer.six without pdftotext.exe
        pdf_bytes = Path(one["pdf"]["path"]).read_bytes()
        importer = ImportManager(config.imports_root, config.pdftotext_path)
        intent = importer.create_intent("clean-resume.pdf", len(pdf_bytes))
        preview = importer.create_preview(
            str(intent["intent_token"]),
            "clean-resume.pdf",
            base64.b64encode(pdf_bytes).decode("ascii"),
        )
        assert "测试候选人" in preview["raw_text"]
        assert preview["source"]["kind"] == "pdf"
        assert preview["facts"]["skills"], "expected skills extracted from rendered PDF"

        # C. System Node.js 22+ fallback + real local Chrome/Edge CDP loopback collection & sending
        node_bin = verified_node(root)
        assert node_bin.is_file()
        assert (root / "work" / "environment") not in node_bin.resolve().parents

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path.startswith("/web/geek/job"):
                    body = '''<html><body>
                      <div data-test-filters><input data-search-keyword value="Python"><span data-selected-city="广州">广州</span><span data-search-filter="jobType" data-filter-code="1901" data-selected="true">全职</span></div>
                      <article data-job-card data-job-id="clean-e2e-001" data-job-type="full_time">
                        <a href="/job_detail/clean-e2e-001.html">岗位</a>
                        <span data-title>全栈工程师</span>
                        <span data-company>本地测试科技</span>
                        <span data-city>广州</span>
                        <span data-salary>12-18K</span>
                        <span data-experience>3-5年</span>
                        <span data-education>本科</span>
                      </article></body></html>'''
                elif self.path.startswith("/job_detail/clean-e2e-001.html"):
                    body = '''<html><body><div data-job-detail>
                      岗位职责：负责 Python 后端与 Vue3 前端全栈系统研发，维护 MySQL 数据库与核心业务接口交付。
                      任职要求：3年以上全栈开发经验，熟悉 FastAPI、Vue3、自动化测试与前后端联调；双休、五险一金齐全，薪资 12-18K。
                      </div></body></html>'''
                else:
                    body = '''<html><body>
                      <div class="chat-conversation"><div class="chat-record"></div></div>
                      <div id="chat-input" contenteditable="true"></div>
                      <button class="btn-send" onclick="
                        const inp=document.getElementById('chat-input');
                        const d=document.createElement('div');
                        d.className='message-item item-myself';
                        d.textContent=inp.textContent;
                        document.querySelector('.chat-record').appendChild(d);
                        inp.textContent='';
                      ">发送</button>
                      </body></html>'''
                encoded = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            cdp_port = int(s.getsockname()[1])
        browser_exe = resolve_render_browser(config.chromium_path)
        profile_dir = Path(tempfile.mkdtemp(dir=str(task_root), prefix="cdp_"))
        browser_proc = subprocess.Popen(
            [
                str(browser_exe),
                "--headless=new",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cdp_url = f"http://127.0.0.1:{cdp_port}"
        try:
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1.0) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("local headless browser CDP failed to start")

            # Loopback collection via system Node.js
            search = SearchSnapshot().model_dump(mode="json")
            with NativeChromeConnector(cdp_url, _test_origin=origin, delay_multiplier=1) as connector:
                cards = connector.list_batch(1, search)
                assert len(cards) == 1 and cards[0].stable_job_id == "clean-e2e-001"
                detail = connector.detail("clean-e2e-001")
                assert "Python" in detail.raw_text

            # Loopback sending runtime via system Node.js
            with NativeBossCdpClient(cdp_url, _test_origin=origin) as client:
                client.open_tab()
                final_url = client.navigate(f"{origin}/web/geek/chat?id=clean-e2e-001", timeout_ms=15000)
                assert final_url.startswith(origin)
                _, delivered = client.evaluate(
                    "() => { const inp = document.getElementById('chat-input'); inp.textContent = '你好，有全栈开发经验，方便聊聊岗位吗？'; document.querySelector('.btn-send').click(); return document.querySelectorAll('.message-item.item-myself').length; }",
                )
                assert delivered == 1
        finally:
            if browser_proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(browser_proc.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                        check=False,
                    )
                else:
                    browser_proc.terminate()
                try:
                    browser_proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    browser_proc.kill()
                    browser_proc.wait(timeout=5)
            server.shutdown()
            server.server_close()
            shutil.rmtree(profile_dir, ignore_errors=True)

        print("CLEAN_RELEASE_FULL_CHAIN_OK")
        """
    )

    sub_env = _clean_env_without_project_greenhouse()
    # Confirm we run with extract_dir as cwd and zero PYTHONPATH
    run_res = subprocess.run(
        [sys.executable, "-c", e2e_script],
        cwd=str(extract_dir),
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert run_res.returncode == 0, f"Clean release E2E failed:\nSTDOUT:\n{run_res.stdout}\nSTDERR:\n{run_res.stderr}"
    assert "CLEAN_RELEASE_FULL_CHAIN_OK" in run_res.stdout
