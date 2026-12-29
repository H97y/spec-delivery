"""从受保护路径反查登记记录，暂存区与工作区分开核验。"""

import collections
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
    if status in ("approved", "passed"):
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


def entry_present_in_index(entry):
    return all(tracked("", entry["destination"] + "/" + p) == d for p, d in entry["contents"].items())


def entry_present_in_workspace(entry):
    return all(file_hash(clean_path(entry["destination"] + "/" + p)) == d for p, d in entry["contents"].items())


def entry_present_in_commit(ref, entry):
    return all(tracked(ref, entry["destination"] + "/" + p) == d for p, d in entry["contents"].items())


def reachable_spec_state(path, start_hash, target_hash, start_time, candidates, exclude_uid=None):
    """检查主规格是否可由后续已批准归档收据按时间单调链式转移到目标哈希。"""
    if start_hash == target_hash:
        return []
    start_dt = parse_iso(start_time) if start_time else None
    queue = collections.deque([(start_hash, start_dt, ())])
    visited = {(start_hash, start_time or "")}
    while queue:
        cur_hash, cur_dt, used = queue.popleft()
        for cand in candidates:
            uid = cand["instance"]
            if uid == exclude_uid or uid in used:
                continue
            op = cand["ops"].get(path)
            if not op or op[0] != cur_hash:
                continue
            cand_time = cand.get("archived_at", "")
            cand_dt = parse_iso(cand_time) if cand_time else None
            if cur_dt is not None and cand_dt is not None and cand_dt < cur_dt:
                continue
            next_hash = op[1]
            new_used = used + (uid,)
            if next_hash == target_hash:
                return list(new_used)
            key = (next_hash, cand_time)
            if key not in visited:
                visited.add(key)
                queue.append((next_hash, cand_dt or cur_dt, new_used))
    return None


def records(change):
    known = {}
    active = {}
    archived_entries = []
    all_archived = []
    found = False
    project = repository()
    current_branch = git("branch", "--show-current")
    for state_file in root_lock().glob("*/state.json"):
        s = load(state_file)
        is_target = not change or s["id"] == change
        if s["stage"] != "ARCHIVED":
            if not is_target:
                continue
            need(s["project"] == project and instance_dir(s) == state_file.parent, "记录路径不符")
            if s["root"] == str(ROOT) and s["branch"] == current_branch:
                found = True
                active[CHANGES + s["id"] + "/"] = s
            continue
        try:
            need(s["project"] == project and instance_dir(s) == state_file.parent, "记录路径不符")
            receipt = load(state_file.parent / "completed.json")
            archived_at = s.get("last", {}).get("time", "")
            a_data = verify_archived_gate(s, "A", archived_at)
            body = verify_archived_gate(s, "B", archived_at)
            preview = body["preview"]
            need(receipt == dict(request=s["requests"]["B"]["request"], preview=preview), "归档收据不匹配")
        except ValueError:
            if is_target:
                raise
            continue
        rel = CHANGES + s["id"] + "/"
        entry_transitions = {}
        for name, pair in preview["ops"].items():
            t = tuple(pair)
            entry_transitions.setdefault(name, set()).add(t)
        for p, digest in preview["contents"].items():
            dest_path = preview["destination"] + "/" + p
            entry_transitions.setdefault(dest_path, set()).add((None, digest))
            active_path = rel + p
            entry_transitions.setdefault(active_path, set()).update({(None, digest), (digest, None)})
        entry = dict(
            id=s["id"],
            instance=s["instance"],
            root=s["root"],
            branch=s["branch"],
            rel=rel,
            destination=preview["destination"],
            contents=preview["contents"],
            ops=preview["ops"],
            archived_at=archived_at,
            transitions=entry_transitions,
            a=a_data,
        )
        all_archived.append(entry)
        if not is_target:
            continue
        found = True
        for name, trans in entry_transitions.items():
            known.setdefault(name, set()).update(trans)
        archived_entries.append(entry)
    need(not change or found, "没有登记记录")
    return known, active, archived_entries, all_archived


def check(args):
    known, active, archived_entries, all_archived = records(args.change)
    bad = []
    inspected = set()
    staged_used = set()
    work_used = set()
    current_branch = git("branch", "--show-current")
    staged_candidates = [e for e in all_archived if entry_present_in_index(e)]
    workspace_candidates = [
        e
        for e in all_archived
        if (
            (e["root"] == str(ROOT) and e["branch"] == current_branch)
            or dest_present_in_checkout(e["destination"])
        )
        and entry_present_in_workspace(e)
    ]

    def matches_archived_tasks(path, old, new, pair):
        matched_ids = []
        for entry in archived_entries:
            if path != entry["rel"] + "tasks.md":
                continue
            old_step = None if pair[0] is None else valid_task_step(raw_at(old, path), entry["a"])
            new_step = None if pair[1] is None else valid_task_step(raw_at(new, path), entry["a"])
            if pair[0] is None and new_step is not None:
                matched_ids.append(entry["instance"])
            elif pair[1] is None and old_step is not None:
                matched_ids.append(entry["instance"])
            elif (
                pair[0] is not None
                and pair[1] is not None
                and old_step is not None
                and new_step is not None
                and old_step <= new_step
            ):
                matched_ids.append(entry["instance"])
        return matched_ids

    def inspect(names, old, new, source, live_checkout=False, used_set=None):
        commit_candidates = None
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
                if live_checkout and used_set is not None:
                    for entry in archived_entries:
                        if pair in entry["transitions"].get(path, set()):
                            used_set.add(entry["instance"])
                continue
            if path.startswith(SPEC):
                if new == "":
                    pool = staged_candidates
                elif new is None:
                    pool = workspace_candidates
                else:
                    if commit_candidates is None:
                        commit_candidates = [e for e in all_archived if entry_present_in_commit(new, e)]
                    pool = commit_candidates
                chain = reachable_spec_state(path, pair[0], pair[1], "", pool)
                if chain is not None:
                    if live_checkout and used_set is not None:
                        used_set.update(chain)
                    continue
            task_matches = matches_archived_tasks(path, old, new, pair)
            if task_matches:
                if live_checkout and used_set is not None:
                    used_set.update(task_matches)
                continue
            match = next((key for key in active if path.startswith(key)), None)
            if match and pair[1] is not None:
                s = active[match]
                if s["stage"] == "DRAFT":
                    continue
                status, body = approval.record(s, "A")
                if status in ("pending", "approved", "passed"):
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
        used_set=staged_used,
    )
    if args.staged:
        for entry in archived_entries:
            if entry["instance"] not in staged_used:
                continue
            dest = entry["destination"]
            for p, digest in entry["contents"].items():
                full = dest + "/" + p
                inspected.add(full)
                if tracked("", full) != digest:
                    bad.append("暂存区已归档文件不符 " + full)
            for spec_path, (_, new_hash) in entry["ops"].items():
                inspected.add(spec_path)
                if (
                    reachable_spec_state(
                        spec_path,
                        new_hash,
                        tracked("", spec_path),
                        entry["archived_at"],
                        staged_candidates,
                        entry["instance"],
                    )
                    is None
                ):
                    bad.append("暂存区主规格与归档收据不符 " + spec_path)
            for p in entry["contents"]:
                active_path = entry["rel"] + p
                inspected.add(active_path)
                if tracked("", active_path) is not None:
                    bad.append("暂存区仍保留已归档的活动变更 " + active_path)
    else:
        inspect(
            items("diff", "--no-renames", "--name-only", "HEAD")
            | items("ls-files", "--others", "--exclude-standard"),
            head(),
            None,
            "工作区",
            live_checkout=True,
            used_set=work_used,
        )
        for rel, s in active.items():
            need(clean_path(rel[:-1]).is_dir(), "活动目录已消失 " + rel)
        for entry in archived_entries:
            dest = entry["destination"]
            applicable = (
                args.change == entry["id"]
                or (entry["root"] == str(ROOT) and entry["branch"] == current_branch)
                or dest_present_in_checkout(dest)
                or entry["instance"] in work_used
            )
            if not applicable:
                continue
            for p, digest in entry["contents"].items():
                full = dest + "/" + p
                inspected.add(full)
                if file_hash(clean_path(full)) != digest:
                    bad.append("已归档文件不符 " + full)
            for spec_path, (_, new_hash) in entry["ops"].items():
                inspected.add(spec_path)
                if (
                    reachable_spec_state(
                        spec_path,
                        new_hash,
                        file_hash(clean_path(spec_path)),
                        entry["archived_at"],
                        workspace_candidates,
                        entry["instance"],
                    )
                    is None
                ):
                    bad.append("主规格与归档收据不符 " + spec_path)
    need(not bad, "；".join(bad[:12]) + "。请核对实际差异与质量快照或审批记录，勿补造归档")
    return dict(result="通过", paths=len(inspected), active=list(active))


def verify_protected_refresh(s, current_protected, current_index):
    """核验受保护路径变化是否全部来自其他已批准且不重叠的归档收据，防止静默刷新未授权改动。"""
    _, active, _, all_archived = records(None)
    current_branch = git("branch", "--show-current")
    if current_index != s["protectedIndex"]:
        staged_candidates = [e for e in all_archived if entry_present_in_index(e)]
        staged_paths = items("diff", "--cached", "--no-renames", "--name-only", "HEAD")
        for path in sorted(staged_paths):
            if not path.startswith((SPEC, CHANGES)):
                continue
            pair = (tracked(head(), path), tracked("", path))
            if pair[0] == pair[1]:
                continue
            if path.startswith(SPEC):
                need(
                    reachable_spec_state(path, pair[0], pair[1], "", staged_candidates) is not None,
                    f"暂存区主规格存在未批准改动 {path}",
                )
                continue
            if any(pair in e["transitions"].get(path, set()) for e in all_archived):
                continue
            match = next((key for key in active if path.startswith(key)), None)
            if match and pair[1] is not None and active[match]["stage"] == "DRAFT":
                continue
            raise ValueError(f"暂存区受保护路径存在未批准改动 {path}")
    related_caps = set(s.get("caps", [])) | set(s.get("also", []))
    change_specs = clean_path(CHANGES + s["id"] + "/specs")
    if change_specs.is_dir():
        for spec_file in change_specs.rglob("spec.md"):
            related_caps.add(spec_file.parent.relative_to(change_specs).as_posix())
    for p in list(s.get("targets", [])) + list(s.get("inputs", [])):
        if p.startswith(SPEC):
            related_caps.add(p)
            rel = p[len(SPEC) :]
            if rel.endswith("/spec.md"):
                related_caps.add(rel[: -len("/spec.md")])
    workspace_candidates = [
        e
        for e in all_archived
        if e["id"] != s["id"]
        and (
            (e["root"] == str(ROOT) and e["branch"] == current_branch)
            or dest_present_in_checkout(e["destination"])
        )
        and entry_present_in_workspace(e)
    ]
    sources = set()
    changed_paths = set()
    uid_to_id = {e["instance"]: e["id"] for e in workspace_candidates}
    old_specs, new_specs = s["protected"][SPEC], current_protected[SPEC]
    for rel in sorted(set(old_specs) | set(new_specs)):
        old_hash, new_hash = old_specs.get(rel), new_specs.get(rel)
        if old_hash == new_hash:
            continue
        full = SPEC + rel
        cap = rel[: -len("/spec.md")] if rel.endswith("/spec.md") else rel
        need(
            cap not in related_caps and full not in related_caps,
            f"受保护路径涉及当前变更相关能力 {full}，请人工核对增量",
        )
        chain = reachable_spec_state(full, old_hash, new_hash, "", workspace_candidates)
        need(chain is not None, f"主规格变化缺少其他已批准归档收据 {full}")
        sources.update(uid_to_id[uid] for uid in chain if uid in uid_to_id)
        changed_paths.add(full)
    old_arch, new_arch = s["protected"][ARCHIVE], current_protected[ARCHIVE]
    for rel in sorted(set(old_arch) | set(new_arch)):
        old_hash, new_hash = old_arch.get(rel), new_arch.get(rel)
        if old_hash == new_hash:
            continue
        full = ARCHIVE + rel
        need(old_hash is None, f"历史归档被修改或删除 {full}")
        matched = [
            e["id"]
            for e in workspace_candidates
            if full.startswith(e["destination"] + "/")
            and e["contents"].get(full[len(e["destination"]) + 1 :]) == new_hash
        ]
        need(matched, f"新增归档缺少已批准收据 {full}")
        sources.update(matched)
        changed_paths.add(full)
    return dict(sources=sorted(sources), paths=sorted(changed_paths))


def hook(install):
    path = Path(git("rev-parse", "--git-path", "hooks/pre-commit")).absolute()
    need(path.resolve() == path, "拒绝链接钩子")
    py_exe = Path(sys.executable).as_posix() if sys.platform == "win32" else sys.executable
    sd_path = (
        Path(__file__).resolve().with_name("sd.py").as_posix()
        if sys.platform == "win32"
        else str(Path(__file__).resolve().with_name("sd.py"))
    )
    command = shlex.join([py_exe, "-I", sd_path, "audit", "--staged"])
    if install:
        need(
            path.parent.parent.resolve() == Path(git("rev-parse", "--git-common-dir")).resolve(),
            "自定义钩子目录，请手动衔接",
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\nexec " + command + "\n")
        try:
            path.chmod(0o700)
        except OSError:
            pass
    return dict(hook=str(path), command=command, installed=install)
