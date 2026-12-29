#!/usr/bin/env bash
set -u

# macOS Finder double-click entry for Job Workbench.
resolve_self_dir() {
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

SCRIPT_DIR="$(resolve_self_dir)"
LAUNCH_SCRIPT="$SCRIPT_DIR/scripts/launch_workbench.sh"

if [[ ! -f "$LAUNCH_SCRIPT" ]]; then
  printf '[错误] 未找到启动脚本：%s\n' "$LAUNCH_SCRIPT" >&2
  read -r -p "按回车键关闭窗口..." _ || true
  exit 1
fi

if (( $# > 0 )); then
  bash "$LAUNCH_SCRIPT" "$@"
else
  bash "$LAUNCH_SCRIPT"
fi
rc=$?

if [[ "$rc" -ne 0 ]]; then
  printf '\n[提示] 求职工作台启动失败或已异常退出（退出码 %d），请查看上方错误信息。\n' "$rc" >&2
  read -r -p "按回车键关闭窗口..." _ || true
  exit "$rc"
fi

exit 0
