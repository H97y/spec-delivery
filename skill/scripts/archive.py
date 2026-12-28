"""在私有副本合并，归档只应用已批准的字节。"""

import datetime
import difflib
import re
import shutil
import uuid
from pathlib import Path

import approval
import check
from native import need, run, sha, signature
from state import (
    ARCHIVE,
    CHANGES,
    ROOT,
    SDD_SCRATCH,
    SPEC,
    atomic,
    changes,
    clean_path,
    file_hash,
    git,
    head,
    instance_dir,
    load,
    lock,
    manifest,
    root_lock,
    save,
    scope_key,
    tree,
    write,
)

PREVIEW_REL = SDD_SCRATCH + "previews"


def ensure_preview_parent():
    cur = ROOT
    for part in PREVIEW_REL.split("/"):
        cur = cur / part
        if cur.exists():
            need(cur.resolve() == cur and not cur.is_symlink() and cur.is_dir(), "预览父目录异常")
        else:
            cur.mkdir(mode=0o700)
    return cur


def protected_snapshot():
    return {prefix: tree(clean_path(prefix.rstrip("/"))) for prefix in (SPEC, ARCHIVE)}


def protected_index():
    return signature(git("ls-files", "--stage", "--", SPEC, ARCHIVE))


def assert_unchanged(s):
    current = protected_snapshot()
    for prefix in (SPEC, ARCHIVE):
        before, after = s["protected"][prefix], current[prefix]
        changed = sorted(prefix + p for p in set(before) | set(after) if before.get(p) != after.get(p))
        need(not changed, "主规格或归档变化，请先审计 " + str(changed[:8]))
    need(
        protected_index() == s["protectedIndex"],
        "暂存区 openspec/specs/ 或 openspec/changes/archive/ 发生变化，先审计",
    )
    need(clean_path(CHANGES + s["id"]).is_dir(), "活动变更缺失")


def prepare(s):
    # 在工作区内暂存目录创建可编辑预览副本，适配 workspace-write 沙箱；申请 B 时再冻结至私有状态目录。
    ensure_preview_parent()
    folder = clean_path(f"{PREVIEW_REL}/{s['id']}-{uuid.uuid4().hex}")
    folder.mkdir(mode=0o700)
    for rel in (SPEC.rstrip("/"), CHANGES + s["id"]):
        src = clean_path(rel)
        tree(src)
        if src.exists():
            shutil.copytree(src, folder / rel)
        else:
            (folder / rel).mkdir(parents=True)
    for name in ("openspec/config.yaml", "openspec/config.yml"):
        if clean_path(name).is_file():
            shutil.copyfile(ROOT / name, folder / name)
    instructions = check.openspec("instructions", "archive", "--change", s["id"])
    need(
        not instructions.get("lifecycleError") and not instructions.get("lifecycle"),
        "当前适配器不执行自定义生命周期动作，请核查",
    )
    s["preview"] = str(folder)
    s.pop("frozenPreview", None)
    s["archiveRules"] = instructions
    s["destination"] = ARCHIVE + datetime.date.today().isoformat() + "-" + s["id"]
    need(not clean_path(s["destination"]).exists(), "归档目标已存在")
    write(s, "隔离预览", location=str(folder))
    return dict(
        copy=str(folder),
        archive=instructions,
        specs=check.openspec("instructions", "specs", "--change", s["id"]),
        next="SD read openspec-sync-specs；仅在副本编辑目标主规格，完成后请求 B",
    )


def preview_root(s):
    folder = Path(s["preview"])
    workspace_parent = ROOT / PREVIEW_REL
    private_parent = instance_dir(s) / "previews"
    need(
        folder.parent in (workspace_parent, private_parent)
        and folder.resolve() == folder
        and not folder.is_symlink()
        and folder.is_dir(),
        "预览目录越界",
    )
    if folder.parent == workspace_parent:
        ensure_preview_parent()
    return folder


def frozen_root(s):
    folder = Path(s["frozenPreview"])
    need(
        folder.parent == instance_dir(s) / "previews"
        and folder.resolve() == folder
        and not folder.is_symlink()
        and folder.is_dir(),
        "冻结预览目录异常",
    )
    return folder


def freeze(s, plan_preview):
    """在请求 B 校验通过后将目标主规格冻结至 ~/.local/state 私有目录。"""
    src_root = preview_root(s)
    frozen = instance_dir(s) / "previews" / uuid.uuid4().hex
    frozen.mkdir(mode=0o700, parents=True)
    for name, (_, new) in plan_preview["ops"].items():
        if new is None:
            continue
        data = (src_root / name).read_bytes()
        need(sha(data) == new, "冻结预览时文件内容变化")
        atomic(frozen / name, data, create_only=True)
    s["frozenPreview"] = str(frozen)


def parse_spec(text):
    """跳过 fenced code block 内部标题，解析规格前言（# Title）、二级章节与需求块。"""
    fence = None
    preamble = []
    sections = []
    current_sec = None
    current_req = None
    for raw_line in text.splitlines():
        stripped = raw_line.lstrip(" ")
        indent = len(raw_line) - len(stripped)
        if fence is None:
            m_fence = indent <= 3 and re.match(r"^(`{3,}|~{3,})", stripped)
            if m_fence:
                fence = (m_fence.group(1)[0], len(m_fence.group(1)))
            else:
                m_h2 = re.match(r"^##\s+(.+?)\s*$", raw_line)
                if m_h2:
                    current_sec = [m_h2.group(1), [], []]
                    sections.append(current_sec)
                    current_req = None
                    continue
                m_req = re.match(r"^### Requirement:\s*(.+?)\s*$", raw_line)
                if m_req and current_sec is not None:
                    current_req = [m_req.group(1), []]
                    current_sec[2].append(current_req)
                    continue
        else:
            ch, count = fence
            if indent <= 3 and re.match(rf"^{re.escape(ch)}{{{count},}}\s*$", stripped):
                fence = None
        if current_req is not None:
            current_req[1].append(raw_line)
        elif current_sec is not None:
            current_sec[1].append(raw_line)
        else:
            preamble.append(raw_line)
    need(fence is None, "规格包含未闭合的代码围栏")
    reqs = {}
    built_sections = []
    for sec_name, intro_lines, sec_reqs in sections:
        items = []
        for req_name, req_lines in sec_reqs:
            body = "\n".join(req_lines).strip()
            need(req_name not in reqs, "重复需求名")
            reqs[req_name] = body
            items.append((req_name, body))
        built_sections.append((sec_name, "\n".join(intro_lines).strip(), items))
    return dict(preamble="\n".join(preamble).strip(), sections=built_sections, requirements=reqs)


def blocks(text):
    return parse_spec(text)["requirements"]


def delta_blocks(text):
    parsed = parse_spec(text)
    result = {}
    for sec_name, _, items in parsed["sections"]:
        if sec_name in ("ADDED Requirements", "MODIFIED Requirements"):
            for req_name, body in items:
                result[req_name] = body
    return result


def preview(s):
    folder = preview_root(s)
    change = CHANGES + s["id"]
    need(tree(folder / change) == tree(ROOT / change), "预览中的活动变更与原件不一致")
    need(
        check.openspec("instructions", "archive", "--change", s["id"]) == s["archiveRules"], "归档指令变化"
    )
    before = s["protected"][SPEC]
    after = tree(folder / SPEC)
    delta = check.openspec("show", s["id"], "--type", "change")["deltas"]
    paths = {d["spec"] + "/spec.md" for d in delta}
    changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
    need(changed == paths, "隔离副本须只包含本次所有能力的实际变更")
    ops = {}
    for rel in sorted(paths):
        source = clean_path(SPEC + rel)
        old = source.read_text() if source.exists() else ""
        dest = folder / SPEC / rel
        new = dest.read_text() if dest.exists() else ""
        parsed_old = parse_spec(old) if source.exists() else None
        expected = dict(parsed_old["requirements"]) if parsed_old else {}
        delta_reqs = delta_blocks((ROOT / change / "specs" / rel).read_text())
        for d in sorted(
            (row for row in delta if row["spec"] + "/spec.md" == rel),
            key=lambda x: x["operation"] != "RENAMED",
        ):
            op = d["operation"]
            if op == "RENAMED":
                expected[d["rename"]["to"]] = expected.pop(d["rename"]["from"])
            elif op == "REMOVED":
                expected.pop(d["requirement"]["name"])
            else:
                title = d["requirement"]["name"]
                expected[title] = delta_reqs[title]
        if expected:
            parsed_new = parse_spec(new)
            sec_names = [name for name, _, _ in parsed_new["sections"]]
            req_secs = [sec for sec in parsed_new["sections"] if sec[0] == "Requirements"]
            non_req_secs = [(name, intro) for name, intro, items in parsed_new["sections"] if name != "Requirements"]
            need(
                parsed_new["requirements"] == expected
                and len(req_secs) == 1
                and req_secs[0][1] == ""
                and dict(req_secs[0][2]) == expected
                and all(not items for name, _, items in parsed_new["sections"] if name != "Requirements")
                and not any(re.match(r"^(ADDED|MODIFIED|REMOVED|RENAMED)\b", n) for n in sec_names),
                f"目标需求与批准增量不一致 {rel}",
            )
            if parsed_old is not None:
                old_sec_names = [name for name, _, _ in parsed_old["sections"]]
                old_non_req = [
                    (name, intro) for name, intro, _ in parsed_old["sections"] if name != "Requirements"
                ]
                need(
                    parsed_new["preamble"] == parsed_old["preamble"]
                    and non_req_secs == old_non_req
                    and sec_names == old_sec_names,
                    f"既有主规格标题或 Purpose 被改动 {rel}",
                )
            else:
                need(
                    bool(re.match(r"^#\s+\S", parsed_new["preamble"]))
                    and sec_names == ["Purpose", "Requirements"]
                    and bool(non_req_secs and non_req_secs[0][1]),
                    f"新建主规格缺少标题或 Purpose {rel}",
                )
        else:
            meta = clean_path(change + "/.openspec.yaml").read_text()
            need(
                not dest.exists()
                and parsed_old is not None
                and parsed_old["requirements"]
                and re.search(r"(?m)^retire_capabilities:[ \t]*true[ \t]*$", meta)
                and {name for name, _, _ in parsed_old["sections"]} <= {"Purpose", "Requirements"},
                "未满足能力退役条件",
            )
        ops[SPEC + rel] = [before.get(rel), after.get(rel)]
    run("openspec", "validate", "--specs", "--strict", cwd=folder)
    return dict(
        ops=ops, destination=s["destination"], contents=tree(ROOT / change), rules=s["archiveRules"]
    )


def summary(s, preview):
    lines = []
    for rel in preview["ops"]:
        old, new = clean_path(rel), preview_root(s) / rel
        lines.extend(
            difflib.unified_diff(
                old.read_text().splitlines(True) if old.exists() else [],
                new.read_text().splitlines(True) if new.exists() else [],
                rel,
                rel,
            )
        )
    return "".join(lines)


def prune_empty_spec_dirs(path):
    spec_root = clean_path(SPEC.rstrip("/"))
    parent = path.parent
    while parent != spec_root and parent.is_relative_to(spec_root):
        if parent.is_dir() and not parent.is_symlink() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        else:
            break


def cleanup_workspace_preview(s):
    if "preview" not in s:
        return
    folder = Path(s["preview"])
    workspace_parent = ROOT / PREVIEW_REL
    if folder.parent == workspace_parent and folder.exists() and not folder.is_symlink():
        shutil.rmtree(folder, ignore_errors=True)
        if workspace_parent.is_dir() and not workspace_parent.is_symlink() and not any(workspace_parent.iterdir()):
            workspace_parent.rmdir()


def remaining(s, body):
    # 中断后只允许事务登记的文件从原状态变到目标状态，其他输入仍须匹配。
    op = body["preview"]
    change = CHANGES + s["id"]
    dest = clean_path(op["destination"])
    src = clean_path(change)
    need(src.is_dir() != dest.is_dir(), "活动变更与归档目录冲突")
    need(tree(src if src.exists() else dest) == op["contents"], "归档内容已变化")
    frozen = frozen_root(s) if s.get("frozenPreview") else None
    for name, (old, new) in op["ops"].items():
        need(file_hash(clean_path(name)) in (old, new), "检测到外部同步冲突 " + name)
        need(file_hash(preview_root(s) / name) == new, "预览文件被修改")
        if frozen is not None and new is not None:
            need(file_hash(frozen / name) == new, "冻结预览文件被修改")
    actual = protected_snapshot()
    for prefix in (SPEC, ARCHIVE):

        def filtered(data):
            return {
                k: v
                for k, v in data.items()
                if prefix + k not in op["ops"] and not (prefix + k).startswith(op["destination"] + "/")
            }

        need(filtered(actual[prefix]) == filtered(s["protected"][prefix]), "其他受保护路径发生变化")
    need(head() == body["candidate"]["head"], "事务期间 HEAD 变化")

    def relevant(name):
        return (
            name not in s["exclude"]
            and name not in op["ops"]
            and not scope_key(name).startswith(SDD_SCRATCH)
            and not name.startswith((change + "/", op["destination"] + "/"))
        )

    names = changes(s["base"]) | set(s["inputs"]) | set(s["targets"])
    need(
        manifest(p for p in names if relevant(p))
        == {p: v for p, v in body["candidate"]["files"].items() if relevant(p)},
        "归档期间实现内容变化",
    )
    need(signature(git("ls-files", "--stage")) == s["index"], "归档期间暂存内容变化")
    return src, dest


def apply(s, body):
    with lock(root_lock() / "archive-write"):
        req = s["requests"]["B"]["request"]
        receipt = instance_dir(s) / "completed.json"
        if receipt.exists():
            need(
                s["stage"] == "ARCHIVING"
                and s["transaction"] == req
                and load(receipt) == dict(request=req, preview=body["preview"]),
                "B 已消费或收据异常",
            )
            src, dest = remaining(s, body)
            for n, pair in body["preview"]["ops"].items():
                if pair[1] is None:
                    prune_empty_spec_dirs(clean_path(n))
            need(
                not src.exists()
                and all(file_hash(clean_path(n)) == pair[1] for n, pair in body["preview"]["ops"].items()),
                "已消费事务与现场不符",
            )
            s["stage"] = "ARCHIVED"
            write(s, "复核归档收据", request=req)
            cleanup_workspace_preview(s)
            return dict(stage=s["stage"], archive=body["preview"]["destination"])
        if s["stage"] != "ARCHIVING":
            need(not clean_path(body["preview"]["destination"]).exists(), "归档重名")
            s.update(stage="ARCHIVING", transaction=req, index=signature(git("ls-files", "--stage")))
            write(s, "开始归档", request=req)
        need(s["transaction"] == req, "事务编号不匹配")
        src, dest = remaining(s, body)
        source_dir = frozen_root(s) if s.get("frozenPreview") else preview_root(s)
        for name, (old, new) in body["preview"]["ops"].items():
            path = clean_path(name)
            if file_hash(path) == new:
                if new is None:
                    prune_empty_spec_dirs(path)
                continue
            need(src.exists() and file_hash(path) == old, "同步顺序或输入变化")
            approval.require(s, "A")
            approval.require(s, "B", body)
            if new is None:
                path.unlink()
                prune_empty_spec_dirs(path)
            else:
                data = (source_dir / name).read_bytes()
                need(sha(data) == new, "预览已变化")
                if old is None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    atomic(path, data, create_only=True)
                else:
                    atomic(path, data, old)
            write(s, "已应用目标", path=name)
        run("openspec", "validate", "--specs", "--strict")
        src, dest = remaining(s, body)
        approval.require(s, "A")
        approval.require(s, "B", body)
        if src.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            need(not dest.exists(), "归档重名")
            src.rename(dest)
            write(s, "已移动活动变更")
        run("openspec", "validate", "--all", "--strict")
        need(all(c["name"] != s["id"] for c in check.openspec("list")["changes"]), "活动列表仍有本变更")
        remaining(s, body)
        need(
            all(file_hash(clean_path(n)) == pair[1] for n, pair in body["preview"]["ops"].items()),
            "落盘结果不一致",
        )
        approval.require(s, "A")
        approval.require(s, "B", body)
        save(receipt, dict(request=req, preview=body["preview"]))
        s["stage"] = "ARCHIVED"
        write(s, "归档完成", request=req)
        cleanup_workspace_preview(s)
    return dict(stage=s["stage"], archive=body["preview"]["destination"])
