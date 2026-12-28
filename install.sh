#!/bin/bash
# 交互式选择目标 Agent 进行安装或单项目挂载（拒绝静默全局全装）：
#   ./install.sh                                      交互式选择客户端或单项目
#   ./install.sh --clients codex [--offline]          仅配置 Codex（可选 claude,codex,antigravity,all）
#   ./install.sh --clients claude,codex --dry-run     仅预览指定客户端变更
#   ./install.sh --project <路径>                     将 skill/ 软链挂载到单个项目
set -eu

here="$(cd "$(dirname "$0")" && pwd -P)"

usage() {
  cat >&2 <<'EOF'
未指定目标客户端，已拒绝静默全局安装。
请使用：
  ./install.sh --clients claude|codex|antigravity|all [--offline] [--dry-run]
  ./install.sh --project <目标项目路径>
或在交互式终端中直接运行 ./install.sh 进行选择。
EOF
}

parse_multi() {
  local raw="$1" out="" tok mapped
  IFS=',' read -r -a toks <<< "$raw"
  for tok in "${toks[@]}"; do
    tok="$(printf '%s' "$tok" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
    case "$tok" in
      1|claude) mapped="claude" ;;
      2|codex) mapped="codex" ;;
      3|antigravity|gemini) mapped="antigravity" ;;
      "") continue ;;
      *) echo "未知选项: $tok" >&2; return 1 ;;
    esac
    case ",$out," in
      *,"$mapped",*) ;;
      *) out="${out:+$out,}$mapped" ;;
    esac
  done
  [ -n "$out" ] || { echo "未选择任何客户端" >&2; return 1; }
  printf '%s\n' "$out"
}

if [ "${1:-}" = "--project" ]; then
  if [ "$#" -ne 2 ]; then
    echo "用法: ./install.sh --project <目标项目路径>" >&2
    exit 2
  fi
  exec python3 -B "$here/manage.py" --link-project "$2"
fi

has_clients=0
has_action=0
has_bypass=0
for arg in "$@"; do
  case "$arg" in
    --clients|--clients=*) has_clients=1 ;;
    --list|--check|--rollback|--update-grilling|--link-project|--link-project=*|--help|-h)
      has_bypass=1
      has_action=1
      ;;
    --sync|--dry-run)
      has_action=1
      ;;
  esac
done

# 非安装动作（查看/检查/回滚/帮助）或已显式指定 --clients 时直接转发。
if [ "$has_bypass" -eq 1 ] || [ "$has_clients" -eq 1 ]; then
  if [ "$has_action" -eq 0 ]; then
    exec python3 -B "$here/manage.py" --sync "$@"
  fi
  exec python3 -B "$here/manage.py" "$@"
fi

# 交互式选择，不默认修改全部客户端。
if [ ! -t 0 ]; then
  usage
  exit 2
fi

echo "请选择要安装/配置的 Agent（不会修改未选中的客户端）："
echo "  1) 仅 Claude Code"
echo "  2) 仅 Codex"
echo "  3) 仅 Antigravity"
echo "  4) 多选客户端（例如输入 1,2 或 claude,codex）"
echo "  5) 全部客户端（Claude Code + Codex + Antigravity）"
echo "  6) 仅挂载到单个项目（不修改任何全局客户端配置）"
echo "  0) 取消"
printf "输入编号 [0-6]: "
IFS= read -r choice

selected=""
case "$choice" in
  1) selected="claude" ;;
  2) selected="codex" ;;
  3) selected="antigravity" ;;
  4)
    printf "请输入编号或名称（逗号分隔，如 1,2 或 codex,antigravity）: "
    IFS= read -r raw_multi
    selected="$(parse_multi "$raw_multi")"
    ;;
  5) selected="all" ;;
  6)
    printf "请输入目标项目路径: "
    IFS= read -r proj
    [ -n "$proj" ] || { echo "项目路径不能为空" >&2; exit 2; }
    exec python3 -B "$here/manage.py" --link-project "$proj"
    ;;
  0|"")
    echo "已取消，未修改任何文件。"
    exit 0
    ;;
  *)
    echo "无效选择: $choice" >&2
    exit 2
    ;;
esac

if [ "$has_action" -eq 0 ]; then
  exec python3 -B "$here/manage.py" --sync --clients "$selected" "$@"
fi
exec python3 -B "$here/manage.py" --clients "$selected" "$@"
