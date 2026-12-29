#!/bin/sh
# 交互式选择目标 Agent 进行安装或单项目挂载（拒绝静默全局全装）：
#   ./install.sh                                      交互式选择客户端或单项目
#   ./install.sh --clients codex [--offline]          仅配置 Codex（可选 claude,codex,antigravity,all）
#   ./install.sh --clients claude,codex --dry-run     仅预览指定客户端变更
#   ./install.sh --project <路径> [--dry-run]         将 skill/ 软链挂载到单个项目
set -eu

here="$(cd "$(dirname "$0")" && pwd -P)"

show_help() {
  cat <<'EOF'
新交付默认自动质量检查。仅需独立审批时使用 SD new ID --approval-mode strict。
用法：
  ./install.sh                                      交互式选择客户端或单项目
  ./install.sh --clients <LIST> [--offline] [--dry-run]
                                                    按需配置 claude,codex,antigravity 或 all
  ./install.sh --project <目标项目路径> [--dry-run] 将 skill/ 软链挂载到单个项目
  ./install.sh --list | --check | --rollback | --update-grilling [--offline] [--dry-run]
  ./install.sh -h | --help                          显示帮助并退出（不修改任何文件）
EOF
}

usage_refuse() {
  cat >&2 <<'EOF'
未指定目标客户端，已拒绝静默全局安装。
请使用：
  ./install.sh --clients claude|codex|antigravity|all [--offline] [--dry-run]
  ./install.sh --project <目标项目路径> [--dry-run]
或在交互式终端中直接运行 ./install.sh 进行选择。
EOF
}

die_arg() {
  printf '%s\n' "$1" >&2
  exit 2
}

find_python() {
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        printf '%s\n' "$cand"
        return 0
      fi
    fi
  done
  printf '%s\n' "未找到可用的 Python 3.9+（已探测 python3 与 python）" >&2
  return 1
}

parse_multi() {
  raw="$1"
  out=""
  old_ifs="$IFS"
  IFS=','
  set -f
  for tok in $raw; do
    tok="$(printf '%s' "$tok" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
    case "$tok" in
      1|claude) mapped="claude" ;;
      2|codex) mapped="codex" ;;
      3|antigravity|gemini) mapped="antigravity" ;;
      "") continue ;;
      *) IFS="$old_ifs"; set +f; printf '未知选项: %s\n' "$tok" >&2; return 1 ;;
    esac
    case ",$out," in
      *,"$mapped",*) ;;
      *) out="${out:+$out,}$mapped" ;;
    esac
  done
  IFS="$old_ifs"
  set +f
  [ -n "$out" ] || { printf '%s\n' "未选择任何客户端" >&2; return 1; }
  printf '%s\n' "$out"
}

action=""
clients=""
project_path=""
has_dry_run=0
has_offline=0
has_clients=0
has_project=0

set_action() {
  new_act="$1"
  if [ -n "$action" ]; then
    die_arg "参数冲突或重复：已指定 --$action，不能再指定 --$new_act"
  fi
  action="$new_act"
}

# 严格单遍解析：任何位置出现 -h/--help 直接退出 0；未知、重复、缺值或冲突参数退出 2 且零写入。
while [ "$#" -gt 0 ]; do
  arg="$1"
  case "$arg" in
    -h|--help)
      show_help
      exit 0
      ;;
    --project|--link-project)
      if [ "$#" -lt 2 ]; then
        die_arg "用法: ./install.sh $arg <目标项目路径> [--dry-run]"
      fi
      val="$2"
      case "$val" in
        -h|--help) show_help; exit 0 ;;
        ""|-*) die_arg "$arg 缺少有效项目路径: $val" ;;
      esac
      [ "$has_project" -eq 0 ] || die_arg "不能重复指定 --project / --link-project"
      set_action "link-project"
      has_project=1
      project_path="$val"
      shift 2
      ;;
    --project=*|--link-project=*)
      val="${arg#*=}"
      [ -n "$val" ] || die_arg "$arg 项目路径不能为空"
      case "$val" in
        -*) die_arg "$arg 项目路径不能以 '-' 开头: $val" ;;
      esac
      [ "$has_project" -eq 0 ] || die_arg "不能重复指定 --project / --link-project"
      set_action "link-project"
      has_project=1
      project_path="$val"
      shift
      ;;
    --clients)
      if [ "$#" -lt 2 ]; then
        die_arg "用法: ./install.sh --clients <LIST>"
      fi
      val="$2"
      case "$val" in
        -h|--help) show_help; exit 0 ;;
        ""|-*) die_arg "--clients 缺少有效值: $val" ;;
      esac
      [ "$has_clients" -eq 0 ] || die_arg "不能重复指定 --clients"
      has_clients=1
      clients="$val"
      shift 2
      ;;
    --clients=*)
      val="${arg#*=}"
      [ -n "$val" ] || die_arg "--clients 值不能为空"
      case "$val" in
        -*) die_arg "--clients 值不能以 '-' 开头: $val" ;;
      esac
      [ "$has_clients" -eq 0 ] || die_arg "不能重复指定 --clients"
      has_clients=1
      clients="$val"
      shift
      ;;
    --sync)
      set_action "sync"
      shift
      ;;
    --list)
      set_action "list"
      shift
      ;;
    --check)
      set_action "check"
      shift
      ;;
    --rollback)
      set_action "rollback"
      shift
      ;;
    --update-grilling)
      set_action "update-grilling"
      shift
      ;;
    --dry-run)
      [ "$has_dry_run" -eq 0 ] || die_arg "不能重复指定 --dry-run"
      has_dry_run=1
      shift
      ;;
    --offline)
      [ "$has_offline" -eq 0 ] || die_arg "不能重复指定 --offline"
      has_offline=1
      shift
      ;;
    *)
      die_arg "未知参数: ${arg}（运行 ./install.sh --help 查看用法）"
      ;;
  esac
done

# 执行前统一检查参数组合冲突。
if [ "$has_dry_run" -eq 1 ]; then
  case "$action" in
    sync|list|check|rollback)
      die_arg "--dry-run 不能与 --$action 同时使用"
      ;;
  esac
fi

py_bin="$(find_python)" || exit 1

if [ "$has_project" -eq 1 ]; then
  [ "$has_clients" -eq 0 ] || die_arg "--project 不能与 --clients 同时使用"
  [ "$has_offline" -eq 0 ] || die_arg "--project 不支持与 --offline 组合"
  if [ "$has_dry_run" -eq 1 ]; then
    exec "$py_bin" -B "$here/manage.py" --link-project "$project_path" --dry-run
  fi
  exec "$py_bin" -B "$here/manage.py" --link-project "$project_path"
fi

if [ "$action" = "update-grilling" ]; then
  [ "$has_clients" -eq 0 ] || die_arg "--update-grilling 只更新私有 grilling 副本，不能与 --clients 同时使用"
  [ "$has_offline" -eq 0 ] || die_arg "--update-grilling 不能与 --offline 同时使用"
  if [ "$has_dry_run" -eq 1 ]; then
    exec "$py_bin" -B "$here/manage.py" --update-grilling --dry-run
  fi
  exec "$py_bin" -B "$here/manage.py" --update-grilling
fi

if [ "$action" = "list" ] || [ "$action" = "check" ] || [ "$action" = "rollback" ]; then
  set -- "--$action"
  [ "$has_clients" -eq 0 ] || set -- "$@" --clients "$clients"
  [ "$has_offline" -eq 0 ] || set -- "$@" --offline
  exec "$py_bin" -B "$here/manage.py" "$@"
fi

if [ "$has_clients" -eq 1 ]; then
  if [ "$has_dry_run" -eq 1 ]; then
    set -- --dry-run --clients "$clients"
  else
    set -- --sync --clients "$clients"
  fi
  [ "$has_offline" -eq 0 ] || set -- "$@" --offline
  exec "$py_bin" -B "$here/manage.py" "$@"
fi

# 交互式选择，不默认修改全部客户端。
if [ ! -t 0 ]; then
  usage_refuse
  exit 2
fi

printf '%s\n' "请选择要安装/配置的 Agent（不会修改未选中的客户端）："
printf '%s\n' "  1) 仅 Claude Code"
printf '%s\n' "  2) 仅 Codex"
printf '%s\n' "  3) 仅 Antigravity"
printf '%s\n' "  4) 多选客户端（例如输入 1,2 或 claude,codex）"
printf '%s\n' "  5) 全部客户端（Claude Code + Codex + Antigravity）"
printf '%s\n' "  6) 仅挂载到单个项目（不修改任何全局客户端配置）"
printf '%s\n' "  0) 取消"
printf '%s' "输入编号 [0-6]: "
IFS= read -r choice

selected=""
case "$choice" in
  1) selected="claude" ;;
  2) selected="codex" ;;
  3) selected="antigravity" ;;
  4)
    printf '%s' "请输入编号或名称（逗号分隔，如 1,2 或 codex,antigravity）: "
    IFS= read -r raw_multi
    selected="$(parse_multi "$raw_multi")"
    ;;
  5) selected="all" ;;
  6)
    printf '%s' "请输入目标项目路径: "
    IFS= read -r proj
    [ -n "$proj" ] || die_arg "项目路径不能为空"
    if [ "$has_dry_run" -eq 1 ]; then
      exec "$py_bin" -B "$here/manage.py" --link-project "$proj" --dry-run
    fi
    exec "$py_bin" -B "$here/manage.py" --link-project "$proj"
    ;;
  0|"")
    printf '%s\n' "已取消，未修改任何文件。"
    exit 0
    ;;
  *)
    die_arg "无效选择: $choice"
    ;;
esac

if [ "$has_dry_run" -eq 1 ]; then
  set -- --dry-run --clients "$selected"
else
  set -- --sync --clients "$selected"
fi
[ "$has_offline" -eq 0 ] || set -- "$@" --offline
exec "$py_bin" -B "$here/manage.py" "$@"
