#!/usr/bin/env python3
"""spec-delivery 管理器。默认只预览，显式 --sync 才部署。"""

import argparse
import datetime
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
MYSELF = Path(__file__).resolve()
SOURCE = MYSELF.parent / "skill"
sys.path.insert(0, str(SOURCE / "scripts"))
from native import (
    CLAUDE,
    CODEX,
    GEMINI,
    GRILL,
    HOME,
    MARKET,
    PUBLIC,
    SHARED,
    doctor,
    names,
    need,
    only_native,
    optional_plugin,
    run,
    sha,
)

SK = SHARED / "spec-delivery"
LINK = CLAUDE / "skills/spec-delivery"
MANAGER = HOME / ".local/share/spec-delivery/manage.py"
HISTORY = HOME / ".local/state/spec-delivery"
SETTINGS = CLAUDE / "settings.json"
CONFIG = CODEX / "config.toml"
CLIENTS = {
    "claude": CLAUDE / "CLAUDE.md",
    "codex": CODEX / "AGENTS.md",
    "antigravity": GEMINI / "AGENTS.md",
}
CLIENT_KEYS = tuple(CLIENTS.keys())
CLIENTS_PREF = HISTORY / "clients.json"
DOCS = tuple(CLIENTS.values())
GRILL_URL = "https://raw.githubusercontent.com/mattpocock/skills/main/skills/productivity/grilling/SKILL.md"

# 源包与共享入口使用同一份清单，不打包测试替身及运行数据。
RESOURCES = (
    "SKILL.md",
    "agents/openai.yaml",
    "references/baseline.md",
    "references/plan.md",
    "references/run.md",
    "scripts/native.py",
    "scripts/check.py",
    "scripts/sd.py",
    "scripts/state.py",
    "scripts/approval.py",
    "scripts/Approval.swift",
    "scripts/archive.py",
    "scripts/evidence.py",
    "scripts/audit.py",
)
FILES = {key: (SOURCE / key).read_bytes() for key in RESOURCES}
PACKAGE = MANAGER.parent / "skill"
V1 = {
    "agents/openai.yaml": "ce054e0dfc9915fc72915bf828c2f883abf671cbd97f5f66dd30ff9ec5123ea5",
    "references/baseline.md": "89d2881927addf02fc76fcb770fb3ba4a85b96946c226371ecc5438c13b56f56",
    "references/plan.md": "9c5761aad03c6e5323635899648cfd5903e18baeb6438fd73d1ae05dfa3fa480",
    "references/run.md": "4153ba26ce32ef84a7204d789e9268c88add6b9dc6de418ea8cba1633fd6fe7e",
    "scripts/check.py": "4b5256daa9ec7a648f4a1d241de9ffd082e1939b473c0c2618862fe76cd3834c",
    "SKILL.md": "4b38205e831da670192fe23fd29150175f8cf18f7fd7f501081ee545998cfa11",
}
OLD_ROUTES = {
    "8c0eb9898843e953de63de151e048b2af92a49cbdb3026194c8a33ece5c8ea04",
    "e901e1f5219551be06b1bd99b8a04521312b641f3249231b6c33fae5d59f131f",
}
BEGIN = "# >>> spec-delivery"
END = "# <<< spec-delivery"
RULE = """<!-- spec-delivery:start -->
OpenSpec 项目的业务契约变更、按交付流程及其接续只由 spec-delivery 编排。主规格为准，遵循项目领域技能。从 ~/.agents/skills/spec-delivery/SKILL.md 进入，用 SD next 接续。问答不启动流程。低风险且行为不变的局部修改直接验证。其他项目按其规则，明确要求上游流程时通过 spec-delivery 按需读取。
<!-- spec-delivery:end -->
"""


# 区分不存在、普通文件字节和链接目标，便于恢复原状。只有 Claude 共享入口允许使用软链接。
def readback(p):
    if p.is_symlink():
        need(p == LINK, f"拒绝改写符号链接 {p}")
        return "link:" + os.readlink(p)
    if p.exists():
        need(p.is_file(), f"目标不是普通文件 {p}")
        return p.read_bytes()
    return None


def stamp(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return sha(value)


def text(p):
    data = readback(p)
    return data.decode("utf-8") if data is not None else ""


# 只替换成对的托管标记区间。重复或残缺的标记可能来自手改，遇到时停止，避免误删相邻配置。
def splice(source, start, end, replacement):
    need(
        source.count(start) == source.count(end) and source.count(start) <= 1, "发现不完整或重复的管理标记"
    )
    if start not in source:
        return source + ("" if not source or source.endswith("\n") else "\n") + replacement
    i = source.index(start)
    j = source.index(end, i) + len(end)
    if source[j : j + 1] == "\n":
        j += 1
    return source[:i] + replacement + source[j:]


# 只自动迁移已核验过的旧路由段落。自定义版本需先人工对比，不能直接放宽摘要白名单。
def route(source):
    old = re.search(r"^## Superpowers 工作流路由[ \t]*\n.*?(?=^## |\Z)", source, re.M | re.S)
    if old:
        need(
            sha(old[0].encode()) in OLD_ROUTES and "<!-- spec-delivery:start -->" not in source,
            "现有 Superpowers 路由已自定义，保留现场。请先合并全局路由冲突",
        )
        return source[: old.start()] + RULE + "\n" + source[old.end() :]
    return splice(source, "<!-- spec-delivery:start -->", "<!-- spec-delivery:end -->", RULE)


# 解析 --clients 列表，拒绝空值或未知客户端；未传时复用已保存偏好，兼容默认全部。
def parse_clients(raw):
    if raw is None:
        return None
    parts = [item.strip().lower() for item in raw.split(",") if item.strip()]
    need(parts, "--clients 不能为空，可选 claude、codex、antigravity 或 all")
    if "all" in parts:
        need(len(parts) == 1, "--clients all 不能与其他客户端混用")
        return list(CLIENT_KEYS)
    unknown = [item for item in parts if item not in CLIENTS]
    need(not unknown, f"未知客户端 {unknown}，可选 claude、codex、antigravity 或 all")
    return [name for name in CLIENT_KEYS if name in parts]


def selected_clients(explicit):
    if explicit is not None:
        return explicit
    if CLIENTS_PREF.is_file():
        saved = parse_clients(",".join(json.loads(CLIENTS_PREF.read_text())))
        if saved:
            return saved
    return list(CLIENT_KEYS)


# 保留用户设置的插件开关，启动注入须在目标客户端核实。
# 仅生成所选客户端的配置；Codex 按名称追加禁用项，托管块放在最后。
def configure(powers, ordinary, provider, selected, explicit=False):
    for name, doc in CLIENTS.items():
        if name not in selected:
            continue
        if name == "antigravity" and not (explicit or GEMINI.exists()):
            continue
        yield doc, route(text(doc)).encode()
    if "claude" in selected:
        raw = text(SETTINGS)
        d = json.loads(raw or "{}")
        original = json.dumps(d, sort_keys=True)
        plugins = d.get("enabledPlugins", {})
        if any(plugins.get(key) for key in (MARKET, "superpowers@claude-plugins-official")):
            print("Claude Code 已开启 Superpowers，请在新会话核实启动注入。保留插件设置。")
        ov = d.setdefault("skillOverrides", {})
        for name in sorted(ordinary):
            if ov.get(name) != "off":
                ov[name] = "user-invocable-only"
        out = (
            raw
            if json.dumps(d, sort_keys=True) == original
            else json.dumps(d, ensure_ascii=False, indent=2) + "\n"
        )
        yield SETTINGS, out.encode()
    if "codex" in selected:
        body = BEGIN + "\n"
        for name in sorted(ordinary | {"superpowers:" + n for n in powers}):
            body += "[[skills.config]]\nname = " + json.dumps(name) + "\nenabled = false\n"
        body += END + "\n"
        cfg = text(CONFIG)
        # 托管块置于末尾，不改其他配置。
        stripped = splice(cfg, BEGIN, END, "") if BEGIN in cfg or END in cfg else cfg
        yield CONFIG, splice(stripped, BEGIN, END, body).encode()


# 只获取上游 Markdown，限制响应长度并检查来源与格式。这些检查不能证明上游内容可信。
def fetch_grill():
    with urllib.request.urlopen(GRILL_URL, timeout=10) as response:
        need(response.geturl() == GRILL_URL, "grilling 来源发生重定向")
        data = response.read(65537)
    need(
        120 < len(data) <= 65536
        and re.match(rb"^---\r?\nname: grilling\r?\n", data)
        and b"\n---" in data
        and b"description:" in data
        and b"\0" not in data,
        "grilling 上游格式变化",
    )
    return data


# 限制同步与恢复的写入范围。新增受管文件时同时检查旧版迁移和回滚路径。
def allowed(p):
    return (
        p in {*DOCS, CONFIG, SETTINGS, LINK, GRILL, MANAGER, CLIENTS_PREF}
        or p in {SK / k for k in set(FILES) | set(V1)}
        or p in {PACKAGE / k for k in FILES}
    )


# 按原权限写回文件。值为 None 表示恢复到原先不存在的状态，链接只允许落到共享入口。
def write(p, value, mode):
    need(allowed(p), f"不是本安装器管理的路径 {p}")
    if value is None:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if isinstance(value, str):
        need(p == LINK and value.startswith("link:"), "链接记录不一致")
        p.symlink_to(value[5:], target_is_directory=True)
        return
    fd, tmp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    finally:
        Path(tmp).unlink(missing_ok=True)


# 仅将 active.json 视作可回滚快照。pending 表示未完成，restored 表示已经撤销。
def journal():
    if not HISTORY.exists():
        return []
    need(
        not HISTORY.is_symlink()
        and HISTORY.stat().st_uid == os.getuid()
        and not HISTORY.stat().st_mode & 0o077,
        "备份目录必须为本人所有且仅本人可读写",
    )
    return sorted(HISTORY.glob("*/active.json"))


# 先保存原始字节、权限和前后摘要，再逐文件复核与写入。链接与自检通过后才将快照标成有效。
# 多文件更新并非单次原子操作。异常时只撤销仍符合预期的写入，避免覆盖并发修改。
def commit(edits, check_link=True):
    if not edits:
        print("已同步，无需写入")
        return
    HISTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    journal()
    snap = Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f-"), dir=HISTORY))
    meta = []
    for i, (p, before, after) in enumerate(edits):
        mode = stat.S_IMODE(p.stat().st_mode) if before is not None and not p.is_symlink() else 0o600
        meta.append(dict(path=str(p), old=stamp(before), new=stamp(after), mode=mode))
        if isinstance(before, bytes):
            (snap / str(i)).write_bytes(before)
    work = snap / "pending.json"
    work.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    changed = []
    try:
        for (p, before, after), record in zip(edits, meta):
            need(readback(p) == before, f"检测到并发写入，停止修改 {p}")
            write(p, after, record["mode"])
            changed.append((p, before, after, record["mode"]))
            need(readback(p) == after, f"写入复核失败 {p}")
        if check_link:
            need(LINK.samefile(SK), "Claude Code 链接未指向同一目录")
        run(sys.executable, "-B", str(SK / "scripts/sd.py"), "doctor", cwd=HOME)
        work.rename(snap / "active.json")
    except BaseException:
        for p, before, after, mode in reversed(changed):
            if readback(p) == after:
                write(p, before, mode)
        print("安装未完成，已尝试恢复本次写入。检查备份", snap, file=sys.stderr)
        raise
    print("同步完成，私有备份", snap)


# 先对最后一次有效快照的所有目标做预检，再逆序恢复。任一文件被手动修改都应停止。
# 即使只改了 Claude 模型设置，也不能用整个旧 settings.json 覆盖现状。
def guard_protocol(changes, rollback=False):
    paths = {p for p, *_ in changes}
    if not any(p.parent == SK / "scripts" for p in paths):
        return
    for record in (HISTORY / "approvals").glob("*/*/state.json"):
        s = json.loads(record.read_bytes())
        need(
            s["protocol"] == 3 and s["stage"] == "ARCHIVED", f"有在途事务或版本不兼容，保留原工具 {record}"
        )
        if rollback:
            need(
                not any(p == SK / "scripts/state.py" for p in paths),
                "回滚将更换状态协议，请先核实旧版能否读取审批记录",
            )


def rollback():
    manifests = journal()
    if not manifests:
        print("无可撤销的同步")
        return
    index = manifests[-1]
    changes = []
    for i, r in enumerate(json.loads(index.read_text())):
        p = Path(r["path"])
        need(allowed(p), "备份路径不属于当前安装")
        current = readback(p)
        if stamp(current) == r["old"]:
            continue
        before = r["old"]
        if before is not None and not before.startswith("link:"):
            before = (index.parent / str(i)).read_bytes()
            need(sha(before) == r["old"], "备份文件校验失败")
        need(stamp(current) == r["new"], f"文件已在同步后被改动，停止以免覆盖 {p}。备份目录 {index.parent}")
        changes.append((p, current, before, r["mode"]))
    guard_protocol(changes, rollback=True)
    for p, current, before, mode in reversed(changes):
        need(readback(p) == current, "回滚时有并发写入")
        write(p, before, mode)
        need(readback(p) == before, "回滚校验失败")
    index.rename(index.parent / "restored.json")
    for p in (SK / "scripts", SK / "references", SK / "agents", SK):
        if p.is_dir() and not p.is_symlink() and not any(p.iterdir()):
            p.rmdir()
    print("已恢复上次同步前的文件", index.parent)


# 将本工具的 skill/ 目录以软链接方式挂载到单个目标项目，便于免全局安装直接试用。
def link_project(target_dir):
    project = Path(target_dir).expanduser().resolve()
    need(project.is_dir(), f"目标项目目录不存在 {project}")
    need(SOURCE.is_dir(), f"找不到技能源目录 {SOURCE}")
    shared = project / ".agents/skills/spec-delivery"
    claude = project / ".claude/skills/spec-delivery"
    pairs = [
        (shared, str(SOURCE)),
        (claude, os.path.relpath(shared, claude.parent)),
    ]
    for dest, raw_target in pairs:
        if dest.is_symlink():
            need(
                dest.resolve() == SOURCE.resolve(),
                f"保留已有同名软链接（指向其他位置） {dest}",
            )
            print("已挂载", dest)
            continue
        need(not dest.exists(), f"保留已有同名文件或目录 {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(raw_target, target_is_directory=True)
        print("挂载", dest, "->", raw_target)
    print("提示：项目级挂载不修改全局路由或插件自动发现规则。全局安装请运行 python3 -B manage.py --sync")


# 管理端命令。先处理只读查询与回滚，再计算同步差异。预览和检查均在提交前退出。
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    actions = ap.add_mutually_exclusive_group()
    for key in ["list", "check", "dry-run", "sync", "rollback", "update-grilling"]:
        actions.add_argument("--" + key, action="store_true")
    actions.add_argument("--link-project", metavar="PATH", help="将 skill/ 软链挂载到目标项目")
    ap.add_argument(
        "--clients",
        metavar="LIST",
        help="只配置指定客户端（claude,codex,antigravity 或 all）；未传时沿用上次选择",
    )
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    if args.link_project:
        link_project(args.link_project)
        return
    explicit_clients = parse_clients(args.clients)
    selected = selected_clients(explicit_clients)
    need(not SK.is_symlink(), "来源目录为符号链接，未写入")
    for sub in ("scripts", "agents", "references"):
        need(not (SK / sub).is_symlink(), "来源子目录为符号链接，未写入")
    if args.rollback:
        rollback()
        return
    root, _, provider = optional_plugin()
    powers, ordinary = names(root)
    if args.list:
        print("客户端路由", CLIENTS)
        print("交付入口  spec-delivery")
        print("原生资源  " + " ".join(sorted(ordinary)))
        print("Superpowers  " + " ".join(sorted(powers)))
        other = (
            {
                p.parent.name
                for d in PUBLIC
                for p in d.glob("*/SKILL.md")
                if not p.parent.name.startswith(".")
            }
            - ordinary
            - {"spec-delivery"}
        )
        print("不管理的用户技能  " + " ".join(sorted(other)))
        print("其他插件和项目技能沿用客户端配置")
        return
    report = doctor()
    print("上游方法请通过原安装渠道维护。首次启用、更新后需在实际客户端检查启动注入、Plan 模式及身份认证。")
    print("兼容性", json.dumps(report, ensure_ascii=False))
    saved = {}
    for f in journal():
        for m in json.loads(f.read_text()):
            saved[Path(m["path"])] = m["new"]
    changes = []

    # 将预期内容与当前值比较，只收集差异。受保护文件须匹配历史快照或已知旧版，避免丢失本地修改。
    def propose(p, after, protected=False):
        before = readback(p)
        if before == after:
            return
        if protected and before is not None:
            legitimate = stamp(before) == saved.get(p) or (
                p.is_relative_to(SK) and stamp(before) == V1.get(p.relative_to(SK).as_posix())
            )
            need(legitimate, f"保留已有同名文件或手动修改 {p}")
        changes.append((p, before, after))

    if SK.exists():
        extra = [
            p
            for p in SK.rglob("*")
            if not p.is_dir()
            and "__pycache__" not in p.parts
            and p.name != ".DS_Store"
            and p.relative_to(SK).as_posix() not in FILES
        ]
        need(not extra, "已有额外文件，请先核对同名技能")
    for k, v in FILES.items():
        need(
            (PACKAGE / k).resolve() == PACKAGE / k and (SOURCE / k).resolve() == SOURCE / k,
            "安装源或目标含链接",
        )
        propose(SK / k, v, True)
        propose(PACKAGE / k, v, True)
    if "claude" in selected:
        if LINK.is_symlink():
            need(LINK.resolve() == SK.resolve(), "Claude Code 已有其他同名技能")
        else:
            need(not LINK.exists(), "Claude Code 已有同名目录，未覆盖")
            propose(LINK, "link:" + os.path.relpath(SK, LINK.parent))
    for p, after in configure(powers, ordinary, provider, selected, explicit=explicit_clients is not None):
        propose(p, after)
    if explicit_clients is not None:
        propose(CLIENTS_PREF, (json.dumps(selected, ensure_ascii=False) + "\n").encode())
    propose(MANAGER, MYSELF.read_bytes(), True)
    if not report["grilling"] or args.update_grilling:
        if args.update_grilling:
            need(not args.offline, "离线模式不能更新 grilling")
            need(only_native("grilling") in (None, GRILL.resolve()), "请使用原安装渠道更新现有 grilling")
        if args.check or args.dry_run or args.offline or not (args.sync or args.update_grilling):
            print("缺少可选的 grilling。在线同步会获取上游正文，离线使用内置澄清规则")
        else:
            try:
                data = fetch_grill()
            except (OSError, ValueError) as e:
                if args.update_grilling:
                    raise
                print("未获取 grilling，将使用简短澄清。请稍后重试 --sync。", str(e)[:120])
            else:
                propose(GRILL, data, True)
                print("已核对 grilling 格式，内容摘要", sha(data))
    print("目标客户端", ", ".join(selected))
    for p, before, after in changes:
        print("新增" if before is None else "更新", p)
    if args.check or args.dry_run or not (args.sync or args.update_grilling):
        if args.check and changes:
            sys.exit("有待同步的配置。运行 --sync 后再检查")
        print("管理范围内的配置与原生脚本检查通过" if args.check else "仅预览，未改文件")
        return
    guard_protocol(changes)
    commit(changes, check_link="claude" in selected)
    hints = {
        "claude": "Claude Code 用 /spec-delivery",
        "codex": "Codex 用 $spec-delivery",
        "antigravity": "Antigravity 按路由使用共享入口",
    }
    print("，".join(hints[name] for name in selected) + "。请在新会话中验证。")
    print("管理命令  python3 ~/.local/share/spec-delivery/manage.py --check")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError, RuntimeError) as e:
        sys.exit("spec-delivery 未完成 — " + str(e))
