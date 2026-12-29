#!/bin/bash
# 仅在独立目录创建真实待审样例。此脚本不会批准、打开窗口或改动当前安装。
set -eu
umask 077
source_dir="$(cd "$(dirname "$0")/.." && pwd -P)"
python_bin=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      python_bin="$("$cand" -c 'import sys;print(sys.executable)')"
      break
    fi
  fi
done
[ -n "$python_bin" ] || { printf '%s\n' "未找到可用的 Python 3.9+（已探测 python3 与 python）" >&2; exit 1; }
trial="$(mktemp -d)"
cd "$trial"
trial="$(pwd -P)"
printf '隔离目录 %s\n' "$trial"
unset CODEX_HOME CLAUDE_CONFIG_DIR CODEX_THREAD_ID CLAUDE_SESSION_ID CLAUDE_CODE_SESSION_ID CLAUDECODE ANTIGRAVITY_CONVERSATION_ID ANTIGRAVITY_AGENT GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_CONFIG_GLOBAL PYTHONPATH
export HOME="$trial/home" GIT_CONFIG_NOSYSTEM=1 PYTHONDONTWRITEBYTECODE=1
export PATH="$(dirname "$python_bin"):$PATH"
mkdir -p "$HOME/.gemini" repo/openspec
"$python_bin" -B "$source_dir/manage.py" --sync --offline > install.log
"$python_bin" -B "$HOME/.local/share/spec-delivery/manage.py" --check --offline >> install.log
cd repo
git init -q -b feat/isolated-acceptance
git config user.name '隔离验收'
git config user.email 'sample@example.invalid'
printf 'schema: spec-driven\n' > openspec/config.yaml
printf 'target/\n.superpowers/\n' > .gitignore
printf '首页' > page.txt
git add -- .gitignore openspec/config.yaml page.txt
git commit -qm '样例的初始状态'
export SD_SESSION=isolated-planning SD_CLIENT=terminal
"$python_bin" -I -B - "$source_dir" <<'PY'
import json
import runpy
import subprocess
import sys
from pathlib import Path

# 只复用样例文本。交付命令全部由安装后的控制器执行。
sample = runpy.run_path(str(Path(sys.argv[1]) / "tests/test_delivery.py"))
files = sample["ARTIFACTS"]
change = sample["NAME"]
controller = Path.home() / ".agents/skills/spec-delivery/scripts/sd.py"


def sd(action, *args):
    output = subprocess.check_output([sys.executable, "-I", "-B", controller, action, change, *args])
    return json.loads(output)


sd("new", "--approval-mode", "strict", "--target", "page.txt")
while files:
    info = sd("plan")
    path = next(p for p in files if p.split(".")[0].split("/")[0] == info["artifactId"])
    target = Path("openspec/changes") / change / path
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_text(files.pop(path))
request = sd("request", "A")
sd("release")
Path("../request").write_text(request["request"])
print("待审 A", request["request"])
PY
cd "$trial"
test ! -e "$HOME/.local/state/spec-delivery/authority"
printf '用下面的命令在隔离环境打开审批队列\n'
printf 'HOME=%q PATH=%q:"$PATH" swift %q\n' "$HOME" "$(dirname "$python_bin")" "$HOME/.agents/skills/spec-delivery/scripts/Approval.swift"
