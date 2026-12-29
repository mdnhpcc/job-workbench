#!/usr/bin/env bash
set -euo pipefail

# Job Workbench macOS / POSIX single-port launcher.
# Compatible with macOS default Bash 3.2+ and Finder double-click via 启动工作台.command.

PORT=8000
MAX_PORT_ATTEMPTS=20
NO_BROWSER="false"
TASK_ROOT_ARG=""
RUNTIME_ROOT_ARG=""
ADAPTER_MODE="production"
CHECK_ONLY="false"

MIN_PYTHON_MAJOR=3
MIN_PYTHON_MINOR=11
MAX_PYTHON_EXCLUSIVE_MINOR=15
MIRROR_PYPI_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"

fail() {
  local category="$1"
  local message="$2"
  printf '%s: %s\n' "$category" "$message" >&2
  exit 2
}

usage() {
  cat <<'EOF'
用法: bash scripts/launch_workbench.sh [选项]

选项:
  --port <N>                    首选监听端口（默认 8000，允许 1-65535）
  --max-port-attempts <N>       端口占用顺延探测次数（默认 20，允许 1-200）
  --no-browser                  启动后不自动打开浏览器
  --task-root <path>            指定工作区目录（必须位于 work/ 目录内）
  --runtime-root <path>         指定运行时目录（必须位于 task-root 目录内）
  --adapter-mode <mode>         运行模式：production | fixture | disabled（默认 production）
  --check-only                  仅做环境与边界自检并输出单行 JSON，不创建 .venv 或启动服务
  -h, --help                    显示此帮助信息
EOF
}

require_value() {
  local opt="$1"
  local remaining="$2"
  if (( remaining < 2 )); then
    fail "VALIDATION_ERROR" "参数 $opt 缺少取值"
  fi
}

while (( $# > 0 )); do
  case "$1" in
    --port)
      require_value "$1" "$#"
      PORT="$2"
      shift 2
      ;;
    --port=*)
      PORT="${1#*=}"
      shift
      ;;
    --max-port-attempts)
      require_value "$1" "$#"
      MAX_PORT_ATTEMPTS="$2"
      shift 2
      ;;
    --max-port-attempts=*)
      MAX_PORT_ATTEMPTS="${1#*=}"
      shift
      ;;
    --no-browser)
      NO_BROWSER="true"
      shift
      ;;
    --task-root)
      require_value "$1" "$#"
      TASK_ROOT_ARG="$2"
      shift 2
      ;;
    --task-root=*)
      TASK_ROOT_ARG="${1#*=}"
      shift
      ;;
    --runtime-root)
      require_value "$1" "$#"
      RUNTIME_ROOT_ARG="$2"
      shift 2
      ;;
    --runtime-root=*)
      RUNTIME_ROOT_ARG="${1#*=}"
      shift
      ;;
    --adapter-mode)
      require_value "$1" "$#"
      ADAPTER_MODE="$2"
      shift 2
      ;;
    --adapter-mode=*)
      ADAPTER_MODE="${1#*=}"
      shift
      ;;
    --check-only)
      CHECK_ONLY="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "VALIDATION_ERROR" "未知参数：${1}（可使用 --help 查看支持的参数）"
      ;;
  esac
done

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( 10#$PORT < 1 || 10#$PORT > 65535 )); then
  fail "VALIDATION_ERROR" "无效端口号：${PORT}（允许范围 1-65535）"
fi
PORT=$(( 10#$PORT ))

if ! [[ "$MAX_PORT_ATTEMPTS" =~ ^[0-9]+$ ]] || (( 10#$MAX_PORT_ATTEMPTS < 1 || 10#$MAX_PORT_ATTEMPTS > 200 )); then
  fail "VALIDATION_ERROR" "无效端口探测次数：${MAX_PORT_ATTEMPTS}（允许范围 1-200）"
fi
MAX_PORT_ATTEMPTS=$(( 10#$MAX_PORT_ATTEMPTS ))

case "$ADAPTER_MODE" in
  production|fixture|disabled)
    ;;
  *)
    fail "VALIDATION_ERROR" "无效运行模式：${ADAPTER_MODE}（仅允许 production、fixture 或 disabled）"
    ;;
esac

# Resolve real script directory even when launched via symlink or macOS Finder double-click.
resolve_script_dir() {
  local src="${BASH_SOURCE[0]}"
  local dir
  while [[ -L "$src" ]]; do
    dir="$(cd -P "$(dirname "$src")" >/dev/null 2>&1 && pwd -P)"
    src="$(readlink "$src")"
    if [[ "$src" != /* ]]; then
      src="$dir/$src"
    fi
  done
  cd -P "$(dirname "$src")" >/dev/null 2>&1 && pwd -P
}

SCRIPT_DIR="$(resolve_script_dir)"
PROJECT_ROOT="$(cd -P "$SCRIPT_DIR/.." >/dev/null 2>&1 && pwd -P)"
cd "$PROJECT_ROOT"

# Finder double-click launches with a minimal PATH; prepend standard Homebrew/user tool paths if present.
prepend_path_if_dir() {
  local dir="$1"
  if [[ -n "$dir" && -d "$dir" ]]; then
    case ":${PATH:-}:" in
      *":$dir:"*) ;;
      *) PATH="$dir${PATH:+:$PATH}" ;;
    esac
  fi
}

prepend_path_if_dir "${HOME:-}/.cargo/bin"
prepend_path_if_dir "${HOME:-}/.local/bin"
prepend_path_if_dir "/usr/local/bin"
prepend_path_if_dir "/opt/homebrew/bin"
export PATH

normalize_abs_path() {
  local raw="$1"
  local path
  if [[ "$raw" == /* ]]; then
    path="$raw"
  else
    path="$PROJECT_ROOT/$raw"
  fi
  local -a stack=()
  local -a parts=()
  local old_ifs="$IFS"
  IFS='/'
  read -r -a parts <<< "$path"
  IFS="$old_ifs"

  local seg
  if (( ${#parts[@]} > 0 )); then
    for seg in "${parts[@]}"; do
      if [[ -z "$seg" || "$seg" == "." ]]; then
        continue
      elif [[ "$seg" == ".." ]]; then
        if (( ${#stack[@]} > 0 )); then
          local last_idx=$(( ${#stack[@]} - 1 ))
          unset "stack[$last_idx]"
          if (( ${#stack[@]} > 0 )); then
            stack=("${stack[@]}")
          else
            stack=()
          fi
        fi
      else
        stack+=("$seg")
      fi
    done
  fi

  if (( ${#stack[@]} == 0 )); then
    printf '/'
  else
    local out=""
    for seg in "${stack[@]}"; do
      out="${out}/${seg}"
    done
    printf '%s' "$out"
  fi
}

has_dotdot_segment() {
  local p="$1"
  [[ "$p" == ".." || "$p" == */.. || "$p" == ../* || "$p" == */../* ]]
}

assert_safe_subpath() {
  local base_dir="$1"
  local raw_input="$2"
  local target_norm="$3"
  local label="$4"

  local base_norm
  base_norm="$(normalize_abs_path "$base_dir")"

  if [[ -n "$raw_input" ]] && has_dotdot_segment "$raw_input"; then
    fail "PATH_BOUNDARY" "$label 路径不得包含上级目录跳转（..）：$raw_input"
  fi

  if [[ "$target_norm" == "$base_norm" || "$target_norm" != "$base_norm"/* ]]; then
    fail "PATH_BOUNDARY" "$label 必须位于 $base_norm 目录内：$target_norm"
  fi

  if [[ -L "$base_norm" ]]; then
    fail "PATH_BOUNDARY" "路径包含符号链接：$base_norm"
  fi

  local rel="${target_norm#"$base_norm"/}"
  local current="$base_norm"
  local -a segs=()
  local old_ifs="$IFS"
  IFS='/'
  read -r -a segs <<< "$rel"
  IFS="$old_ifs"

  local seg
  if (( ${#segs[@]} > 0 )); then
    for seg in "${segs[@]}"; do
      if [[ -z "$seg" || "$seg" == "." ]]; then
        continue
      fi
      current="$current/$seg"
      if [[ -L "$current" ]]; then
        fail "PATH_BOUNDARY" "路径包含符号链接：$current"
      fi
      if [[ ! -e "$current" ]]; then
        break
      fi
    done
  fi

  if [[ -e "$target_norm" && ! -d "$target_norm" ]]; then
    fail "PATH_BOUNDARY" "$label 不是有效目录：$target_norm"
  fi
}

ensure_directory() {
  local base_dir="$1"
  local raw_input="$2"
  local dir_path="$3"
  local label="$4"
  assert_safe_subpath "$base_dir" "$raw_input" "$dir_path" "$label"
  if [[ "$CHECK_ONLY" != "true" && ! -d "$dir_path" ]]; then
    mkdir -p "$dir_path"
  fi
}

WORK_ROOT="$(normalize_abs_path "$PROJECT_ROOT/work")"
if [[ -L "$WORK_ROOT" ]]; then
  fail "PATH_BOUNDARY" "路径包含符号链接：$WORK_ROOT"
fi
if [[ -e "$WORK_ROOT" && ! -d "$WORK_ROOT" ]]; then
  fail "PATH_BOUNDARY" "work 不是有效目录：$WORK_ROOT"
fi

if [[ -z "$TASK_ROOT_ARG" ]]; then
  RESOLVED_TASK_ROOT="$(normalize_abs_path "$WORK_ROOT/local-workbench")"
else
  RESOLVED_TASK_ROOT="$(normalize_abs_path "$TASK_ROOT_ARG")"
fi

if [[ -z "$RUNTIME_ROOT_ARG" ]]; then
  RESOLVED_RUNTIME_ROOT="$(normalize_abs_path "$RESOLVED_TASK_ROOT/runtime")"
else
  RESOLVED_RUNTIME_ROOT="$(normalize_abs_path "$RUNTIME_ROOT_ARG")"
fi

if [[ "$CHECK_ONLY" != "true" && ! -d "$WORK_ROOT" ]]; then
  mkdir -p "$WORK_ROOT"
fi
ensure_directory "$WORK_ROOT" "$TASK_ROOT_ARG" "$RESOLVED_TASK_ROOT" "TaskRoot"
ensure_directory "$RESOLVED_TASK_ROOT" "$RUNTIME_ROOT_ARG" "$RESOLVED_RUNTIME_ROOT" "RuntimeRoot"

FRONTEND_DIST_INDEX="$PROJECT_ROOT/frontend/dist/index.html"
if [[ ! -f "$FRONTEND_DIST_INDEX" ]]; then
  fail "FRONTEND_DIST_MISSING" "未找到前端页面构建产物（frontend/dist/index.html）。请先构建前端页面或使用已包含 frontend/dist 的 Release 包。"
fi

# Set interpreter isolation env vars BEFORE probing dependencies so user site-packages cannot mask missing deps.
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1

PY_PROBE_FOUND="false"
PY_PROBE_SUPPORTED="false"
PY_PROBE_VERSION=""

probe_python_version() {
  local exe="$1"
  PY_PROBE_FOUND="false"
  PY_PROBE_SUPPORTED="false"
  PY_PROBE_VERSION=""

  local out=""
  if ! out="$("$exe" -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>/dev/null)"; then
    return 1
  fi
  local line
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    if [[ "$line" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)$ ]]; then
      local major="${BASH_REMATCH[1]}"
      local minor="${BASH_REMATCH[2]}"
      PY_PROBE_FOUND="true"
      PY_PROBE_VERSION="$line"
      if (( major == MIN_PYTHON_MAJOR && minor >= MIN_PYTHON_MINOR && minor < MAX_PYTHON_EXCLUSIVE_MINOR )); then
        PY_PROBE_SUPPORTED="true"
      fi
      return 0
    fi
  done <<< "$out"
  return 1
}

test_runtime_deps_ready() {
  local exe="$1"
  "$exe" -c "import fastapi, uvicorn, pydantic, playwright, pdfminer, pypdfium2, PIL" >/dev/null 2>&1
}

find_venv_python() {
  local venv_dir="$1"
  if [[ -x "$venv_dir/bin/python" ]]; then
    printf '%s' "$venv_dir/bin/python"
    return 0
  fi
  if [[ -x "$venv_dir/bin/python3" ]]; then
    printf '%s' "$venv_dir/bin/python3"
    return 0
  fi
  return 1
}

SYS_PY_FOUND="false"
SYS_PY_SUPPORTED="false"
SYS_PY_EXE=""
SYS_PY_VERSION=""

find_system_python() {
  SYS_PY_FOUND="false"
  SYS_PY_SUPPORTED="false"
  SYS_PY_EXE=""
  SYS_PY_VERSION=""

  local unsupported_ver=""
  local seen="|"
  local name exe
  for name in python3 python3.14 python3.13 python3.12 python3.11 python; do
    if ! exe="$(command -v "$name" 2>/dev/null)"; then
      continue
    fi
    if [[ -z "$exe" || ! -x "$exe" ]]; then
      continue
    fi
    case "$seen" in
      *"|$exe|"*) continue ;;
    esac
    seen="${seen}${exe}|"

    if probe_python_version "$exe"; then
      if [[ "$PY_PROBE_SUPPORTED" == "true" ]]; then
        SYS_PY_FOUND="true"
        SYS_PY_SUPPORTED="true"
        SYS_PY_EXE="$exe"
        SYS_PY_VERSION="$PY_PROBE_VERSION"
        return 0
      elif [[ -z "$unsupported_ver" ]]; then
        unsupported_ver="$PY_PROBE_VERSION"
      fi
    fi
  done

  if [[ -n "$unsupported_ver" ]]; then
    SYS_PY_FOUND="true"
    SYS_PY_SUPPORTED="false"
    SYS_PY_VERSION="$unsupported_ver"
  fi
  return 0
}

sync_env_with_uv() {
  local uv_exe="$1"
  local lock_file="$2"
  local cleanup_dir="${3:-}"
  local -a sync_args=("sync" "--no-dev")
  if [[ -f "$lock_file" ]]; then
    sync_args=("sync" "--frozen" "--no-dev")
  fi

  echo "首次启动或依赖更新：正在通过 uv 按锁文件同步项目独立环境 .venv，请耐心等待..."
  local rc=0
  "$uv_exe" "${sync_args[@]}" || rc=$?
  if (( rc != 0 )); then
    echo "官方 PyPI 源同步失败，正在自动切换清华镜像源重试..."
    rc=0
    "$uv_exe" "${sync_args[@]}" --default-index "$MIRROR_PYPI_INDEX" || rc=$?
    if (( rc != 0 )); then
      if [[ -n "$cleanup_dir" && -d "$cleanup_dir" ]]; then
        rm -rf "$cleanup_dir"
      fi
      fail "ENV_BOOTSTRAP_FAILED" "通过 uv 同步运行依赖失败（官方源与清华镜像源均失败，退出码 ${rc}）。请检查网络连接后重试，或在终端手动执行：uv ${sync_args[*]} --default-index $MIRROR_PYPI_INDEX"
    fi
  fi
}

install_deps_into_venv() {
  local venv_python="$1"
  local pyproject_file="$2"
  local cleanup_dir="${3:-}"

  if [[ ! -f "$pyproject_file" ]]; then
    if [[ -n "$cleanup_dir" && -d "$cleanup_dir" ]]; then
      rm -rf "$cleanup_dir"
    fi
    fail "ENV_NOT_READY" "未找到依赖声明文件：$pyproject_file"
  fi

  local -a deps=()
  local dep_line
  local dep_output=""
  if ! dep_output="$("$venv_python" -c 'import pathlib, sys, tomllib; data = tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")); deps = data.get("project", {}).get("dependencies", []); assert deps; print("\n".join(str(x).strip() for x in deps if str(x).strip()))' "$pyproject_file" 2>/dev/null)"; then
    if [[ -n "$cleanup_dir" && -d "$cleanup_dir" ]]; then
      rm -rf "$cleanup_dir"
    fi
    fail "ENV_NOT_READY" "无法从 pyproject.toml 解析运行依赖列表。"
  fi

  while IFS= read -r dep_line; do
    if [[ -n "$dep_line" ]]; then
      deps+=("$dep_line")
    fi
  done <<< "$dep_output"

  if (( ${#deps[@]} == 0 )); then
    if [[ -n "$cleanup_dir" && -d "$cleanup_dir" ]]; then
      rm -rf "$cleanup_dir"
    fi
    fail "ENV_NOT_READY" "pyproject.toml 中的运行依赖列表为空。"
  fi

  echo "正在向项目独立环境 .venv 安装运行依赖（官方 PyPI 源），预计需要 1-3 分钟，请耐心等待..."
  local rc=0
  "$venv_python" -m pip install --disable-pip-version-check "${deps[@]}" || rc=$?
  if (( rc != 0 )); then
    echo "官方 PyPI 源下载失败，正在自动切换清华镜像源重试..."
    rc=0
    "$venv_python" -m pip install --disable-pip-version-check -i "$MIRROR_PYPI_INDEX" "${deps[@]}" || rc=$?
    if (( rc != 0 )); then
      local manual_cmd=".venv/bin/python -m pip install -i $MIRROR_PYPI_INDEX ${deps[*]}"
      if [[ -n "$cleanup_dir" && -d "$cleanup_dir" ]]; then
        rm -rf "$cleanup_dir"
        manual_cmd="python3 -m venv .venv && $manual_cmd"
      fi
      fail "ENV_BOOTSTRAP_FAILED" "向 .venv 安装 Python 依赖失败（官方源与清华镜像源均失败，退出码 ${rc}）。请检查网络后重试，或手动执行：$manual_cmd"
    fi
  fi
}

json_escape() {
  local s="$1"
  local tab=$'\t' cr=$'\r' nl=$'\n'
  local out="" i ch
  local len=${#s}
  for (( i = 0; i < len; i++ )); do
    ch="${s:i:1}"
    case "$ch" in
      '\') out="${out}\\\\" ;;
      '"') out="${out}\\\"" ;;
      "$tab") out="${out}\\t" ;;
      "$cr") out="${out}\\r" ;;
      "$nl") out="${out}\\n" ;;
      *) out="${out}${ch}" ;;
    esac
  done
  printf '%s' "$out"
}

PYTHON_RUNNER_KIND=""
PYTHON_COMMAND=""
PYTHON_PREFIX_ARGS=()
PYTHON_VERSION_TEXT=""
NEEDS_BOOTSTRAP="false"

BUNDLED_VENV_DIR="$PROJECT_ROOT/work/environment/venv"
LOCAL_VENV_DIR="$PROJECT_ROOT/.venv"
PYPROJECT_PATH="$PROJECT_ROOT/pyproject.toml"
UV_LOCK_PATH="$PROJECT_ROOT/uv.lock"
UV_BIN="$(command -v uv 2>/dev/null || true)"

BUNDLED_VENV_PYTHON="$(find_venv_python "$BUNDLED_VENV_DIR" || true)"
LOCAL_VENV_PYTHON="$(find_venv_python "$LOCAL_VENV_DIR" || true)"

if [[ -n "$BUNDLED_VENV_PYTHON" ]]; then
  PYTHON_RUNNER_KIND="bundled-venv"
  PYTHON_COMMAND="$BUNDLED_VENV_PYTHON"
  if probe_python_version "$BUNDLED_VENV_PYTHON"; then
    PYTHON_VERSION_TEXT="$PY_PROBE_VERSION"
  fi
elif [[ -n "$LOCAL_VENV_PYTHON" ]]; then
  if probe_python_version "$LOCAL_VENV_PYTHON"; then
    if [[ "$PY_PROBE_SUPPORTED" != "true" ]]; then
      fail "PYTHON_VERSION_UNSUPPORTED" "检测到项目 .venv 使用的 Python 版本为 ${PY_PROBE_VERSION}，本项目需要 Python 3.11–3.14。请删除 .venv 目录后重新启动。"
    fi
    PYTHON_VERSION_TEXT="$PY_PROBE_VERSION"
  fi
  PYTHON_RUNNER_KIND="local-venv"
  PYTHON_COMMAND="$LOCAL_VENV_PYTHON"
  if ! test_runtime_deps_ready "$LOCAL_VENV_PYTHON"; then
    NEEDS_BOOTSTRAP="true"
  fi
elif [[ -n "$UV_BIN" && -f "$PYPROJECT_PATH" ]]; then
  PYTHON_RUNNER_KIND="uv"
  PYTHON_COMMAND="$UV_BIN"
  PYTHON_PREFIX_ARGS=("run" "--no-dev" "python")
  NEEDS_BOOTSTRAP="true"
else
  find_system_python
  if [[ "$SYS_PY_FOUND" == "true" && "$SYS_PY_SUPPORTED" == "true" ]]; then
    PYTHON_RUNNER_KIND="system-python"
    PYTHON_COMMAND="$SYS_PY_EXE"
    PYTHON_VERSION_TEXT="$SYS_PY_VERSION"
    if ! test_runtime_deps_ready "$SYS_PY_EXE"; then
      NEEDS_BOOTSTRAP="true"
    fi
  elif [[ "$SYS_PY_FOUND" == "true" && "$SYS_PY_SUPPORTED" != "true" ]]; then
    fail "PYTHON_VERSION_UNSUPPORTED" "检测到本机 Python 版本为 ${SYS_PY_VERSION}，本项目需要 Python 3.11–3.14（或通过 Homebrew 安装 uv 自动管理 Python：brew install uv）。请升级 Python 或安装 uv 后重试。"
  else
    fail "ENV_NOT_READY" "未检测到可用的 Python 3.11–3.14 或 uv 运行环境（已依次检查 work/environment/venv、.venv、uv 与系统 python3）。请通过 Homebrew 安装：brew install uv（推荐）或 brew install python@3.13 后重新双击 启动工作台.command。"
  fi
fi

export JOB_WORKBENCH_TASK_ROOT="$RESOLVED_TASK_ROOT"
export JOB_WORKBENCH_RUNTIME_ROOT="$RESOLVED_RUNTIME_ROOT"
export JOB_WORKBENCH_ADAPTER_MODE="$ADAPTER_MODE"
export PYTHONPATH="$PROJECT_ROOT"

BROWSERS_DIR="$PROJECT_ROOT/work/environment/browsers"
if [[ -d "$BROWSERS_DIR" ]]; then
  export PLAYWRIGHT_BROWSERS_PATH="$BROWSERS_DIR"
fi

REGULAR_FONT_FILE="$PROJECT_ROOT/work/environment/fonts/NotoSansCJKsc-Regular.otf"
if [[ -f "$REGULAR_FONT_FILE" ]]; then
  export JOB_WORKBENCH_REGULAR_FONT="$REGULAR_FONT_FILE"
fi

BOLD_FONT_FILE="$PROJECT_ROOT/work/environment/fonts/NotoSansCJKsc-Bold.otf"
if [[ -f "$BOLD_FONT_FILE" ]]; then
  export JOB_WORKBENCH_BOLD_FONT="$BOLD_FONT_FILE"
fi

if [[ "$CHECK_ONLY" == "true" ]]; then
  printf 'launch-check-ok {"status":"ok","python_kind":"%s","python":"%s","python_version":"%s","needs_bootstrap":%s,"task_root":"%s","runtime_root":"%s","frontend_dist":"%s","port":%d,"max_port_attempts":%d,"adapter_mode":"%s"}\n' \
    "$(json_escape "$PYTHON_RUNNER_KIND")" \
    "$(json_escape "$PYTHON_COMMAND")" \
    "$(json_escape "$PYTHON_VERSION_TEXT")" \
    "$NEEDS_BOOTSTRAP" \
    "$(json_escape "$RESOLVED_TASK_ROOT")" \
    "$(json_escape "$RESOLVED_RUNTIME_ROOT")" \
    "$(json_escape "$FRONTEND_DIST_INDEX")" \
    "$PORT" \
    "$MAX_PORT_ATTEMPTS" \
    "$(json_escape "$ADAPTER_MODE")"
  exit 0
fi

if [[ "$NEEDS_BOOTSTRAP" == "true" ]]; then
  if [[ "$PYTHON_RUNNER_KIND" == "uv" ]]; then
    sync_env_with_uv "$UV_BIN" "$UV_LOCK_PATH" "$LOCAL_VENV_DIR"
    LOCAL_VENV_PYTHON="$(find_venv_python "$LOCAL_VENV_DIR" || true)"
    if [[ -n "$LOCAL_VENV_PYTHON" ]]; then
      PYTHON_RUNNER_KIND="local-venv"
      PYTHON_COMMAND="$LOCAL_VENV_PYTHON"
      PYTHON_PREFIX_ARGS=()
    fi
  elif [[ "$PYTHON_RUNNER_KIND" == "local-venv" ]]; then
    if [[ -n "$UV_BIN" && -f "$PYPROJECT_PATH" ]]; then
      sync_env_with_uv "$UV_BIN" "$UV_LOCK_PATH" ""
    else
      install_deps_into_venv "$LOCAL_VENV_PYTHON" "$PYPROJECT_PATH" ""
    fi
    if ! test_runtime_deps_ready "$LOCAL_VENV_PYTHON"; then
      fail "ENV_BOOTSTRAP_FAILED" "独立环境 .venv 依赖同步完成但导入校验仍未通过，请删除 .venv 后重新启动。"
    fi
  elif [[ "$PYTHON_RUNNER_KIND" == "system-python" ]]; then
    echo "首次启动：正在使用本机 Python $PYTHON_VERSION_TEXT 在项目目录创建独立环境 .venv..."
    venv_rc=0
    "$PYTHON_COMMAND" -m venv "$LOCAL_VENV_DIR" || venv_rc=$?
    if (( venv_rc != 0 )); then
      rm -rf "$LOCAL_VENV_DIR"
      fail "ENV_BOOTSTRAP_FAILED" "创建项目独立环境 .venv 失败（退出码 ${venv_rc}）。请确认当前 Python 安装包含 venv 与 pip 模块，或改用 uv 启动。"
    fi
    LOCAL_VENV_PYTHON="$(find_venv_python "$LOCAL_VENV_DIR" || true)"
    if [[ -z "$LOCAL_VENV_PYTHON" ]]; then
      rm -rf "$LOCAL_VENV_DIR"
      fail "ENV_BOOTSTRAP_FAILED" "创建项目独立环境 .venv 后未找到 Python 可执行文件。"
    fi
    install_deps_into_venv "$LOCAL_VENV_PYTHON" "$PYPROJECT_PATH" "$LOCAL_VENV_DIR"
    if ! test_runtime_deps_ready "$LOCAL_VENV_PYTHON"; then
      rm -rf "$LOCAL_VENV_DIR"
      fail "ENV_BOOTSTRAP_FAILED" "独立环境 .venv 依赖安装完成后校验未通过，请检查上方输出。"
    fi
    PYTHON_RUNNER_KIND="local-venv"
    PYTHON_COMMAND="$LOCAL_VENV_PYTHON"
    PYTHON_PREFIX_ARGS=()
  fi
fi

SERVER_ARGS=()
if (( ${#PYTHON_PREFIX_ARGS[@]} > 0 )); then
  SERVER_ARGS+=("${PYTHON_PREFIX_ARGS[@]}")
fi
SERVER_ARGS+=("-m" "backend.server" "--host" "127.0.0.1" "--port" "$PORT" "--max-port-attempts" "$MAX_PORT_ATTEMPTS")
if [[ "$NO_BROWSER" != "true" ]]; then
  SERVER_ARGS+=("--open-browser")
fi

echo "正在启动求职工作台（首选地址 http://127.0.0.1:${PORT}，按 Ctrl+C 可安全停止）..."
exec "$PYTHON_COMMAND" "${SERVER_ARGS[@]}"
