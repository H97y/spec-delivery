#!/usr/bin/env python3
"""Read-only check for local OpenSpec spec-driven changes. Python 3.9+."""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from platform_compat import resolve_command

ROOT = Path.cwd()
AC_RE = re.compile(r"(?<![A-Za-z0-9_-])AC-[0-9]+(?![A-Za-z0-9_-])")


def extract_ac_refs(text):
    """提取任务描述中的 AC 编号，统一使用 ASCII 边界以兼容中文紧邻和中文标点。"""
    return list(dict.fromkeys(AC_RE.findall(text)))


def require(ok, message):
    if not ok:
        raise ValueError(message)


# 以 CLI 的 JSON 结果为准，并核对项目根目录，避免从子目录或其他 store 误读同名变更。
def openspec(*args):
    p = subprocess.run(
        resolve_command(["openspec", *args, "--json"]),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=90,
        env={**os.environ, "OPENSPEC_TELEMETRY": "0", "DO_NOT_TRACK": "1", "OPENSPEC_NO_UPDATE_CHECK": "1"},
    )
    require(p.returncode == 0, (p.stdout or p.stderr or "OpenSpec 失败").strip()[:2500])
    obj = json.loads(p.stdout)
    require(Path(obj["root"]["path"]).resolve() == ROOT, "请从实际本地 OpenSpec 项目根目录运行")
    return obj


# 检查路径在项目内且不经过软链接，防止变更文件把读取目标重定向到仓库之外。
def local(path):
    path.relative_to(ROOT)
    require(path.resolve() == path and not path.is_symlink(), f"路径越界或含符号链接 {path}")
    return path


# 从 CLI 的增量提取待验收场景，使用能力路径、需求名、场景名区分同名项。删除和改名另行映射。
def scenarios(change):
    data = openspec("show", change, "--type", "change")
    require(data["id"] == change and data["deltas"], "未找到可核验的增量")
    rows = set()
    sources = {}
    for d in data["deltas"]:
        op, cap = d["operation"], d["spec"]
        require(all(part not in {"", ".", ".."} for part in cap.split("/")), "能力路径非法")
        if cap not in sources:
            main = local(ROOT / "openspec" / "specs" / cap / "spec.md")
            sources[cap] = None
            if main.is_file():
                baseline = openspec("show", cap, "--type", "spec")
                require(baseline["id"] == cap, f"主规格路径不匹配 {cap}")
                sources[cap] = {r["name"] for r in baseline["requirements"]}
        names = sources[cap]
        if op == "RENAMED":
            entries = [(d["rename"]["from"], op)]
        elif op == "REMOVED":
            entries = [(d["requirement"]["name"], op)]
        else:
            require(op in {"MODIFIED", "ADDED"}, f"不支持的增量 {op}")
            req = d["requirement"]
            entries = [(req["name"], item["name"]) for item in req["scenarios"]]
        require(entries, f"缺少增量场景 {cap}")
        title = entries[0][0]
        if op == "ADDED":
            require(not names or title not in names, f"已有同名需求，检查 MODIFIED {cap} / {title}")
        else:
            require(names is not None, f"主规格缺失 {cap}")
            prior = next(
                (
                    r["rename"]["from"]
                    for r in data["deltas"]
                    if r["spec"] == cap and r["operation"] == "RENAMED" and r["rename"]["to"] == title
                ),
                None,
            )
            require(
                title in names or (op == "MODIFIED" and prior in names),
                f"主规格找不到原需求 {cap} / {title}",
            )
            if op == "RENAMED":
                require(d["rename"]["to"] not in names, f"重命名目标已存在 {cap}")
        for name, title in entries:
            row = (cap, name, title)
            require(row not in rows, f"场景标识重复 {row}")
            rows.add(row)
    return rows


# 将 AC 编号、任务标题、复选框与 CLI 行号和进度交叉校验。只有勾选状态允许在执行时变化。
# 归一化后的任务表用于计划摘要，原始字节留给 sd.py 精确回写。
def tasks(plan, raw, state, expected):
    lines = raw.decode("utf-8").splitlines(keepends=True)
    mapping, used, ids, marks, task_scenarios = {}, set(), set(), {}, {}
    require("## Global Constraints" in raw.decode().splitlines(), "任务表缺少全局约束")
    heading = None
    for number, line in enumerate(lines, 1):
        text = line.rstrip("\r\n")
        if text.startswith("- AC-"):
            parts = [p.strip() for p in text[2:].split("|")]
            key = parts[0]
            require(
                len(parts) == 4 and re.fullmatch(r"AC-[0-9]+", key) and key not in mapping,
                f"场景映射格式或编号错误，行 {number}",
            )
            mapping[key] = tuple(parts[1:])
        if re.match(r"^#{1,6}\s+Task\b", text):
            h = re.fullmatch(r"### Task (\d+\.\d+):\s+\S.*", text)
            require(heading is None and h, f"任务标题错误或上一项缺少任务框，行 {number}")
            require(not re.search(r"归档|同步主规格|\barchive\b", text, re.I), "归档不是实施任务")
            heading = h[1]
        box = re.fullmatch(r"- \[([ xX])\] ((\d+\.\d+) .+)", text)
        if not box:
            continue
        key = box[3]
        require(heading == key and key not in ids, f"标题与复选框不匹配或编号重复，行 {number}")
        heading = None
        require(not re.search(r"归档|同步主规格|\barchive\b", box[2], re.I), "归档不是实施任务")
        require(
            not ids or tuple(map(int, key.split("."))) > max(tuple(map(int, x.split("."))) for x in ids),
            "任务编号必须递增",
        )
        ids.add(key)
        refs = extract_ac_refs(box[2])
        require(refs, f"任务 {key} 缺少 AC 引用")
        task_scenarios[key] = refs
        used.update(refs)
        marks[number] = (box[2].strip(), box[1] != " ")
        # 只归一化进度，保留原始换行。
        lines[number - 1] = "- [ ]" + line[5:]
    require(heading is None and marks, "存在无复选框的任务标题，或任务表为空")
    require(used == set(mapping), f"未关联或未知 AC {sorted(used ^ set(mapping))}")
    covered = set(mapping.values())
    require(len(covered) == len(mapping), "同一场景存在多个 AC 编号")
    require(
        covered == expected,
        f"缺失映射 {sorted(expected - covered)}，无对应场景 {sorted(covered - expected)}",
    )
    cli = state["tasks"]
    require(
        len(cli) == len(marks) and len({t["line"] for t in cli}) == len(cli), "CLI 追踪行与任务框不一致"
    )
    for t in cli:
        require(
            Path(t["sourcePath"]) == plan and marks.get(t["line"]) == (t["description"], t["done"]),
            f"CLI 任务来源、行号或原文不匹配 {t['line']}",
        )
    count = sum(done for _, done in marks.values())
    progress = state["progress"]
    require(
        (progress["total"], progress["complete"], progress["remaining"])
        == (len(marks), count, len(marks) - count),
        "CLI 进度与任务表不一致",
    )
    return "".join(lines).encode("utf-8"), count, len(marks), sorted(mapping), task_scenarios


# 只接收本地 spec-driven 变更。严格校验后，把增量、配置、受影响主规格和额外依赖纳入摘要。
# 返回的 plan_sha256 只代表计划，sd.py 还要绑定工具和执行上下文才能得到批准摘要 A。
def check(a):
    name = a.change
    require(
        re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) and name != "archive",
        "请指定活动变更的 kebab-case ID",
    )
    spec = local(ROOT / "openspec")
    folder = local(spec / "changes" / name)
    require(folder.is_dir(), "本地活动变更不存在，检查根目录、ID 与 store")
    files = {}
    for item in sorted(folder.rglob("*")):
        local(item)
        if item.is_dir():
            continue
        require(item.is_file(), f"不支持的文件类型 {item}")
        files[item] = item.read_bytes()
    for filename in ("proposal.md", "design.md", "tasks.md"):
        require(files.get(folder / filename, b"").strip(), f"缺少标准产物 {filename}")
    for filename in ("config.yaml", "config.yml"):
        path = local(spec / filename)
        if path.is_file():
            files[path] = path.read_bytes()
    validated = openspec("validate", name, "--type", "change", "--strict")
    require(any(i["id"] == name and i["valid"] for i in validated["items"]), "严格校验未通过")
    state = openspec("instructions", "apply", "--change", name)
    require(
        state["schemaName"] == "spec-driven"
        and state["changeName"] == name
        and Path(state["changeDir"]) == folder
        and state["state"] in {"ready", "all_done"}
        and not state.get("missingPrerequisites")
        and not state.get("lifecycleError"),
        "需要本地 spec-driven 变更，先核对 apply 依赖及生命周期",
    )
    rows = scenarios(name)
    caps = {r[0] for r in rows}
    require(
        caps
        == {p.parent.relative_to(folder / "specs").as_posix() for p in (folder / "specs").rglob("spec.md")},
        "CLI 与增量能力路径不一致",
    )
    for cap in sorted(caps | set(a.also)):
        require(all(p not in {"", ".", ".."} for p in cap.split("/")), "能力路径非法")
        path = local(spec / "specs" / cap / "spec.md")
        require(path.is_file() or cap in caps - set(a.also), f"依赖主规格缺失 {cap}")
        files[path] = path.read_bytes() if path.is_file() else None
    plan = folder / "tasks.md"
    normalized, done, total, ac_ids, task_scenarios = tasks(plan, files[plan], state, rows)
    manifest = []
    for path in sorted(files):
        data = normalized if path == plan else files[path]
        digest = None if data is None else hashlib.sha256(data).hexdigest()
        manifest.append([path.relative_to(ROOT).as_posix(), digest])
    sha = hashlib.sha256(json.dumps(manifest, separators=(",", ":")).encode()).hexdigest()
    pending = next((t for t in state["tasks"] if not t["done"]), None)
    require((done == total) == (state["state"] == "all_done"), "CLI 进度异常")
    return dict(
        change=name,
        plan_sha256=sha,
        done=done,
        total=total,
        coverage=len(rows),
        scenarios=ac_ids,
        task_scenarios=task_scenarios,
        capabilities=sorted(caps | set(a.also)),
        next_task=pending,
        tasks=state["tasks"],
    ), files[plan]
