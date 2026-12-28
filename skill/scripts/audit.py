"""从受保护路径反查登记记录，暂存区与工作区分开核验。"""

import datetime
import re
import shlex
import sys
from pathlib import Path

import approval
from native import need, run, sha
from state import (
    ARCHIVE,
    CHANGES,
    ROOT,
    SPEC,
    clean_path,
    file_hash,
    git,
    head,
    instance_dir,
    items,
    load,
    repository,
    root_lock,
)


def parse_iso(value):
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def blob_bytes(ref, name):
    listing = (
        run("git", "ls-files", "-s", "-z", "--", ":(literal)" + name)
        if not ref
        else run("git", "ls-tree", "-z", ref, "--", ":(literal)" + name)
    )
    if not listing:
        return None
    need(
        listing.startswith((b"100644 ", b"100755 ")) and listing.count(b"\0") == 1,
        "受保护路径类型或暂存状态异常",
    )
    oid = listing.split()[1 if not ref else 2]
    return run("git", "cat-file", "blob", oid.decode())


def tracked(ref, name):
    data = blob_bytes(ref, name)
    return None if data is None else sha(data)


def raw_at(ref, name):
    if ref is None:
        path = clean_path(name)
        return path.read_bytes() if path.is_file() else None
    return blob_bytes(ref, name)


def valid_task_step(raw, a_data):
    """核验 tasks.md 是否为已批准计划在合法前缀进度 k (0 <= k <= N) 下的字节。"""
    if raw is None or "tasks.md" not in a_data.get("plan", {}):
        return None
    normalized = re.sub(rb"(?m)^- \[[xX]\] (?=\d+\.\d+ )", b"- [ ] ", raw)
    if sha(normalized) != a_data["plan"]["tasks.md"]:
        return None
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return None
    done_count = 0
    unfinished = False
    for item in a_data.get("tasks", []):
        idx = item["line"] - 1
        if idx < 0 or idx >= len(lines):
            return None
        line = lines[idx]
        if line == f"- [x] {item['description']}":
            if unfinished:
                return None
            done_count += 1
        elif line == f"- [ ] {item['description']}":
            unfinished = True
        else:
            return None
    return done_count


def verify_archived_gate(s, gate, archived_at):
    status, data = approval.record(s, gate)
    if status == "approved":
        return data
    if status == "revoked" and archived_at:
        uid = approval.valid_id(s["requests"][gate]["request"])
        decided_at = load(approval.DECISIONS / (uid + ".json")).get("time", "")
        if decided_at and parse_iso(decided_at) > parse_iso(archived_at):
            return data
    raise ValueError(f"{gate} 未获批准或已撤回：{status}")


def dest_present_in_checkout(dest):
    if clean_path(dest).exists():
        return True
    if run("git", "ls-tree", "HEAD", "--", ":(literal)" + dest):
        return True
    if run("git", "ls-files", "--", ":(literal)" + dest):
        return True
    return False


def records(change):
    known = {}
    active = {}
    archived_entries = []
    found = False
    project = repository()
    current_branch = git("branch", "--show-current")
    for state_file in root_lock().glob("*/state.json"):
        s = load(state_file)
        if change and s["id"] != change:
            continue
        need(s["project"] == project and instance_dir(s) == state_file.parent, "记录路径不符")
        rel = CHANGES + s["id"] + "/"
        if s["stage"] != "ARCHIVED":
            if s["root"] == str(ROOT) and s["branch"] == current_branch:
                found = True
                active[rel] = s
            continue
        found = True
        receipt = load(state_file.parent / "completed.json")
        archived_at = s.get("last", {}).get("time", "")
        a_data = verify_archived_gate(s, "A", archived_at)
        body = verify_archived_gate(s, "B", archived_at)
        preview = body["preview"]
        need(receipt == dict(request=s["requests"]["B"]["request"], preview=preview), "归档收据不匹配")
        entry_transitions = {}
        for name, pair in preview["ops"].items():
            t = tuple(pair)
            known.setdefault(name, set()).add(t)
            entry_transitions.setdefault(name, set()).add(t)
        for p, digest in preview["contents"].items():
            dest_path = preview["destination"] + "/" + p
            known.setdefault(dest_path, set()).add((None, digest))
            entry_transitions.setdefault(dest_path, set()).add((None, digest))
            active_path = rel + p
            known.setdefault(active_path, set()).update({(None, digest), (digest, None)})
            entry_transitions.setdefault(active_path, set()).update({(None, digest), (digest, None)})
        archived_entries.append(
            dict(
                id=s["id"],
                root=s["root"],
                branch=s["branch"],
                rel=rel,
                destination=preview["destination"],
                contents=preview["contents"],
                transitions=entry_transitions,
                a=a_data,
            )
        )
    need(not change or found, "没有登记记录")
    return known, active, archived_entries


def check(args):
    known, active, archived_entries = records(args.change)
    bad = []
    inspected = set()
    used_entries = set()
    current_branch = git("branch", "--show-current")

    def matches_archived_tasks(path, old, new, pair):
        matched_ids = []
        for idx, entry in enumerate(archived_entries):
            if path != entry["rel"] + "tasks.md":
                continue
            old_step = None if pair[0] is None else valid_task_step(raw_at(old, path), entry["a"])
            new_step = None if pair[1] is None else valid_task_step(raw_at(new, path), entry["a"])
            if pair[0] is None and new_step is not None:
                matched_ids.append(idx)
            elif pair[1] is None and old_step is not None:
                matched_ids.append(idx)
            elif pair[0] is not None and pair[1] is not None and old_step is not None and new_step is not None and old_step <= new_step:
                matched_ids.append(idx)
        return matched_ids

    def inspect(names, old, new, source, live_checkout=False):
        for path in sorted(names):
            if not path.startswith((SPEC, CHANGES)):
                continue
            if (
                args.change
                and path not in known
                and not path.startswith(CHANGES + args.change + "/")
                and not re.match(
                    re.escape(ARCHIVE) + r"\d{4}-\d\d-\d\d-" + re.escape(args.change) + "/", path
                )
            ):
                continue
            inspected.add(path)
            pair = (tracked(old, path), file_hash(clean_path(path)) if new is None else tracked(new, path))
            if pair[0] == pair[1]:
                continue
            if pair in known.get(path, set()):
                if live_checkout:
                    for idx, entry in enumerate(archived_entries):
                        if pair in entry["transitions"].get(path, set()):
                            used_entries.add(idx)
                continue
            task_matches = matches_archived_tasks(path, old, new, pair)
            if task_matches:
                if live_checkout:
                    used_entries.update(task_matches)
                continue
            match = next((key for key in active if path.startswith(key)), None)
            if match and pair[1] is not None:
                s = active[match]
                if s["stage"] == "DRAFT":
                    continue
                status, body = approval.record(s, "A")
                if status in ("pending", "approved"):
                    local = path[len(match) :]
                    if local == "tasks.md":
                        step = valid_task_step(raw_at(new, path), body)
                        if step is not None and (
                            (not live_checkout and step <= len(s["completed"]))
                            or (live_checkout and step == len(s["completed"]))
                        ):
                            continue
                    elif body["plan"].get(local) == pair[1]:
                        continue
            bad.append(f"{source} {path} 缺少匹配的登记或批准结果")

    if args.since:
        need(not args.since.startswith("-"), "非法基线")
        base = git("rev-parse", "--verify", args.since + "^{commit}")
        run("git", "merge-base", "--is-ancestor", base, "HEAD")
        for commit in git("rev-list", "--reverse", "--first-parent", base + "..HEAD").splitlines():
            inspect(
                items("diff", "--no-renames", "--name-only", commit + "^", commit),
                commit + "^",
                commit,
                commit[:8],
            )
    inspect(
        items("diff", "--cached", "--no-renames", "--name-only", "HEAD"),
        head(),
        "",
        "暂存",
        live_checkout=True,
    )
    if not args.staged:
        inspect(
            items("diff", "--no-renames", "--name-only", "HEAD")
            | items("ls-files", "--others", "--exclude-standard"),
            head(),
            None,
            "工作区",
            live_checkout=True,
        )
        for rel, s in active.items():
            need(clean_path(rel[:-1]).is_dir(), "活动目录已消失 " + rel)
        for idx, entry in enumerate(archived_entries):
            dest = entry["destination"]
            applicable = (
                args.change == entry["id"]
                or (entry["root"] == str(ROOT) and entry["branch"] == current_branch)
                or dest_present_in_checkout(dest)
                or idx in used_entries
            )
            if not applicable:
                continue
            for p, digest in entry["contents"].items():
                full = dest + "/" + p
                if file_hash(clean_path(full)) != digest:
                    bad.append("已归档文件不符 " + full)
    need(not bad, "；".join(bad[:12]) + "。请核对实际差异与审批记录，勿补造归档")
    return dict(result="通过", paths=len(inspected), active=list(active))


def hook(install):
    path = Path(git("rev-parse", "--git-path", "hooks/pre-commit")).absolute()
    need(path.resolve() == path, "拒绝链接钩子")
    command = shlex.join(
        [sys.executable, "-I", str(Path(__file__).resolve().with_name("sd.py")), "audit", "--staged"]
    )
    if install:
        need(
            path.parent.parent.resolve() == Path(git("rev-parse", "--git-common-dir")).resolve(),
            "自定义钩子目录，请手动衔接",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x") as f:
            f.write("#!/bin/sh\nexec " + command + "\n")
        path.chmod(0o700)
    return dict(hook=str(path), command=command, installed=install)
