"""从受保护路径反查登记记录，暂存区与工作区分开核验。"""

import collections
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import approval
import identity
from native import need, run, sha, signature
from platform_compat import is_link_or_junction, read_regular_bytes, resolve_command
from state import (
    ARCHIVE,
    BASE,
    CHANGES,
    PROTOCOL,
    ROOT,
    SPEC,
    STORE,
    branch,
    change_id,
    clean_path,
    file_hash,
    git,
    git_common_dir,
    head,
    instance_dir,
    items,
    load,
    now,
    repository,
    worktrees,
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
        if isinstance(decided_at, str) and decided_at and parse_iso(decided_at) > parse_iso(archived_at):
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


def commit_exists(oid):
    if not identity.is_valid_oid(oid):
        return False
    return (
        subprocess.run(
            resolve_command(["git", "cat-file", "-e", oid + "^{commit}"]),
            capture_output=True,
        ).returncode
        == 0
    )


def is_ancestor(base_oid, ref):
    if not commit_exists(base_oid):
        return False
    return (
        subprocess.run(
            resolve_command(["git", "merge-base", "--is-ancestor", base_oid, ref]),
            capture_output=True,
        ).returncode
        == 0
    )


def branch_ref_exists(name):
    if not name or not isinstance(name, str):
        return False
    return (
        subprocess.run(
            resolve_command(["git", "show-ref", "--verify", "--quiet", "refs/heads/" + name]),
            capture_output=True,
        ).returncode
        == 0
    )


def entry_evidenced_in_repo(entry):
    if entry_present_in_workspace(entry):
        return True
    if entry_present_in_commit("HEAD", entry):
        return True
    if entry.get("branch") and branch_ref_exists(entry["branch"]):
        if entry_present_in_commit("refs/heads/" + entry["branch"], entry):
            return True
    proc = subprocess.run(
        resolve_command(["git", "rev-list", "-n", "5", "HEAD", "--", ":(literal)" + entry["destination"]]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if proc.returncode == 0:
        for oid in proc.stdout.splitlines():
            oid = oid.strip()
            if identity.is_valid_oid(oid) and entry_present_in_commit(oid, entry):
                return True
    return False


def path_belongs_to_other_live_git_repo(raw_root, current_common):
    if not raw_root or not isinstance(raw_root, str):
        return False
    p = Path(raw_root)
    if not p.is_dir():
        return False
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")
    }
    clean_env["GIT_OPTIONAL_LOCKS"] = "0"
    proc = subprocess.run(
        resolve_command(["git", "-C", str(p), "rev-parse", "--git-common-dir"]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        env=clean_env,
    )
    if proc.returncode != 0:
        return False
    other_raw = (proc.stdout or "").strip()
    if not other_raw:
        return False
    other_common = Path(other_raw)
    if not other_common.is_absolute():
        other_common = p / other_common
    try:
        other_common = other_common.resolve()
    except OSError:
        return False
    return not identity.is_same_dir(other_common, current_common)


def _read_json_with_digest(path, label):
    raw = read_regular_bytes(path, check_private_mode=False, label=label)
    need(raw is not None, f"缺少可信文件 {label}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        raise ValueError(f"文件格式损坏 {label}")
    return data, sha(raw)


def verify_archived_instance(state_file, expected_project, linked=False):
    """严格核验单个已归档实例：状态、原身份绑定、A/B 门禁快照与 completed.json 收据。"""
    s, state_digest = _read_json_with_digest(state_file, state_file.name)
    need(isinstance(s, dict), "状态记录格式损坏")
    need(s.get("protocol") == PROTOCOL, "审批协议不兼容，暂停核对迁移")
    need(s.get("stage") == "ARCHIVED", "实例尚未归档")
    change_id(s.get("id"))
    need(
        s.get("project") == expected_project
        and s.get("instance") == state_file.parent.name
        and instance_dir(s) == state_file.parent,
        "记录路径或项目绑定不符",
    )
    receipt_file = state_file.parent / "completed.json"
    receipt, completed_digest = _read_json_with_digest(receipt_file, "completed.json")
    archived_at = s.get("last", {}).get("time", "")
    a_data = verify_archived_gate(s, "A", archived_at)
    body = verify_archived_gate(s, "B", archived_at)
    for gate_name, gate_data in (("A", a_data), ("B", body)):
        for key in ("project", "instance", "id", "root", "branch", "base"):
            need(gate_data.get(key) == s.get(key), f"{gate_name} 快照与状态绑定不符 ({key})")
    preview = body["preview"]
    need(receipt == dict(request=s["requests"]["B"]["request"], preview=preview), "归档收据不匹配")
    dest = preview.get("destination", "")
    need(
        isinstance(dest, str)
        and dest.startswith(ARCHIVE)
        and identity._is_clean_rel_path(dest),
        "归档目标路径非法",
    )
    rel = CHANGES + s["id"] + "/"
    entry_transitions = {}
    for name, pair in preview["ops"].items():
        t = tuple(pair)
        entry_transitions.setdefault(name, set()).add(t)
    for p, digest in preview["contents"].items():
        dest_path = dest + "/" + p
        entry_transitions.setdefault(dest_path, set()).add((None, digest))
        active_path = rel + p
        entry_transitions.setdefault(active_path, set()).update({(None, digest), (digest, None)})
    entry = dict(
        id=s["id"],
        instance=s["instance"],
        project=s["project"],
        root=s["root"],
        branch=s["branch"],
        base=s["base"],
        approvalMode=s.get("approvalMode", "strict"),
        rel=rel,
        destination=dest,
        contents=preview["contents"],
        ops=preview["ops"],
        archived_at=archived_at,
        transitions=entry_transitions,
        a=a_data,
        linked=linked,
    )
    meta = dict(
        instance=s["instance"],
        id=s["id"],
        base=s["base"],
        destination=dest,
        requestB=s["requests"]["B"]["request"],
        stateDigest=state_digest,
        completedDigest=completed_digest,
    )
    return entry, meta


def _is_linked_reachable(entry, ref):
    if not entry.get("linked"):
        return True
    return is_ancestor(entry["base"], ref)


def _record_entry(entry, is_target, known, archived_entries, all_archived):
    all_archived.append(entry)
    if not is_target:
        return False
    for name, trans in entry["transitions"].items():
        known.setdefault(name, set()).update(trans)
    archived_entries.append(entry)
    return True


def records(change):
    known = {}
    active = {}
    archived_entries = []
    all_archived = []
    seen_instances = set()
    found = False
    common = git_common_dir()
    project = repository()
    current_branch = branch()
    if project is not None:
        proj_dir = STORE / project
        if proj_dir.is_dir() and not is_link_or_junction(proj_dir):
            for state_file in sorted(proj_dir.glob("*/state.json")):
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
                    entry, _ = verify_archived_instance(state_file, project, linked=False)
                    need(commit_exists(entry["base"]), "归档基线提交在当前仓库不可达")
                except ValueError:
                    if is_target:
                        raise
                    continue
                seen_instances.add(entry["instance"])
                if _record_entry(entry, is_target, known, archived_entries, all_archived):
                    found = True
        links_data, _ = identity.read_history_links(STORE, project)
        if links_data is not None:
            for link in links_data["links"]:
                src_proj = link["sourceProject"]
                conflict = identity.find_other_repo_claiming_source(STORE, project, src_proj, common)
                need(conflict is None, conflict)
                src_dir = STORE / src_proj
                need(
                    src_dir.is_dir() and not is_link_or_junction(src_dir),
                    f"历史关联源目录缺失或异常 {src_proj[:12]}",
                )
                for item in link["verifiedInstances"]:
                    inst_dir = src_dir / item["instance"]
                    need(
                        inst_dir.is_dir() and not is_link_or_junction(inst_dir),
                        f"历史关联实例目录缺失或异常 {item['instance']}",
                    )
                    state_file = inst_dir / "state.json"
                    entry, meta = verify_archived_instance(state_file, src_proj, linked=True)
                    need(meta == item, f"历史关联实例摘要或绑定变化 {item['instance']}")
                    need(commit_exists(entry["base"]), f"历史关联实例基线在当前仓库不可达 {item['id']}")
                    need(entry["instance"] not in seen_instances, f"重复的归档实例编号 {entry['instance']}")
                    seen_instances.add(entry["instance"])
                    is_target = not change or entry["id"] == change
                    if _record_entry(entry, is_target, known, archived_entries, all_archived):
                        found = True
    need(not change or found, "没有登记记录")
    return known, active, archived_entries, all_archived


def lookup_linked_archived(name):
    """只读查询经 history-links.json 核验的历史已归档记录；绝不返回未归档记录。"""
    project = repository()
    if project is None:
        return None
    links_data, _ = identity.read_history_links(STORE, project)
    if links_data is None:
        return None
    common = git_common_dir()
    matches = []
    for link in links_data["links"]:
        src_proj = link["sourceProject"]
        conflict = identity.find_other_repo_claiming_source(STORE, project, src_proj, common)
        need(conflict is None, conflict)
        src_dir = STORE / src_proj
        need(
            src_dir.is_dir() and not is_link_or_junction(src_dir),
            f"历史关联源目录缺失或异常 {src_proj[:12]}",
        )
        for item in link["verifiedInstances"]:
            if item["id"] != name:
                continue
            state_file = src_dir / item["instance"] / "state.json"
            entry, meta = verify_archived_instance(state_file, src_proj, linked=True)
            need(meta == item, f"历史关联实例摘要或绑定变化 {item['instance']}")
            need(commit_exists(entry["base"]), f"历史关联实例基线在当前仓库不可达 {item['id']}")
            matches.append(entry)
    if not matches:
        return None
    need(len(matches) == 1, f"存在多个同名的历史归档记录 {name}，请核对")
    entry = matches[0]
    return dict(
        change=entry["id"],
        instance=entry["instance"],
        project=entry["project"],
        stage="ARCHIVED",
        approvalMode=entry["approvalMode"],
        linked=True,
        linkedFrom=entry["project"],
        next=f"SD audit --change {entry['id']}",
    )


def check(args):
    known, active, archived_entries, all_archived = records(args.change)
    bad = []
    inspected = set()
    staged_used = set()
    work_used = set()
    current_branch = branch()
    staged_candidates = [
        e for e in all_archived if entry_present_in_index(e) and _is_linked_reachable(e, "HEAD")
    ]
    workspace_candidates = [
        e
        for e in all_archived
        if (
            (e["root"] == str(ROOT) and e["branch"] == current_branch)
            or dest_present_in_checkout(e["destination"])
        )
        and entry_present_in_workspace(e)
        and _is_linked_reachable(e, "HEAD")
    ]

    def matches_archived_tasks(path, old, new, pair, target_ref):
        matched_ids = []
        for entry in archived_entries:
            if path != entry["rel"] + "tasks.md":
                continue
            if not _is_linked_reachable(entry, target_ref):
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
        target_ref = "HEAD" if (new is None or new == "") else new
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
            matched_known = [
                entry["instance"]
                for entry in archived_entries
                if pair in entry["transitions"].get(path, set())
                and _is_linked_reachable(entry, target_ref)
            ]
            if matched_known:
                if live_checkout and used_set is not None:
                    used_set.update(matched_known)
                continue
            if path.startswith(SPEC):
                if new == "":
                    pool = staged_candidates
                elif new is None:
                    pool = workspace_candidates
                else:
                    if commit_candidates is None:
                        commit_candidates = [
                            e
                            for e in all_archived
                            if entry_present_in_commit(new, e) and _is_linked_reachable(e, new)
                        ]
                    pool = commit_candidates
                chain = reachable_spec_state(path, pair[0], pair[1], "", pool)
                if chain is not None:
                    if live_checkout and used_set is not None:
                        used_set.update(chain)
                    continue
            task_matches = matches_archived_tasks(path, old, new, pair, target_ref)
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
            if entry.get("linked") and not is_ancestor(entry["base"], "HEAD"):
                bad.append("暂存区历史归档基线在当前 HEAD 不可达 " + entry["id"])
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
            if entry.get("linked") and not is_ancestor(entry["base"], "HEAD"):
                bad.append("历史归档基线在当前 HEAD 不可达 " + entry["id"])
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
        staged_candidates = [
            e for e in all_archived if entry_present_in_index(e) and _is_linked_reachable(e, "HEAD")
        ]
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
            if any(
                pair in e["transitions"].get(path, set())
                and entry_present_in_index(e)
                and _is_linked_reachable(e, "HEAD")
                for e in all_archived
            ):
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
        and _is_linked_reachable(e, "HEAD")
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


def _inspect_relink_candidate(
    src_project, current_project, common, wt_info, current_branch, allow_moved, existing_links
):
    if not identity.is_valid_hex64(src_project):
        return dict(sourceProject=str(src_project), ok=False, reason="源项目标识格式非法")
    if current_project and src_project == current_project:
        return dict(sourceProject=src_project, ok=False, reason="不能将当前仓库标识关联到自身")
    src_dir = STORE / src_project
    if is_link_or_junction(src_dir) or not src_dir.is_dir() or src_dir.resolve() != src_dir:
        return dict(sourceProject=src_project, ok=False, reason="源项目目录不存在或为链接")
    conflict = identity.find_other_repo_claiming_source(STORE, current_project, src_project, common)
    if conflict is not None:
        return dict(sourceProject=src_project, ok=False, reason=conflict)

    # 校验 index 目录中不存在越界、链接或指向缺失实例的条目。
    index_dir = src_dir / "index"
    if is_link_or_junction(index_dir):
        return dict(sourceProject=src_project, ok=False, reason="源项目索引目录为链接")
    if index_dir.is_dir():
        for ref in sorted(index_dir.iterdir()):
            try:
                raw_ref = read_regular_bytes(ref, check_private_mode=False, label=ref.name)
                if raw_ref is None:
                    return dict(sourceProject=src_project, ok=False, reason=f"源项目索引条目异常 {ref.name}")
                uid = json.loads(raw_ref.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, TypeError):
                return dict(sourceProject=src_project, ok=False, reason=f"源项目索引格式损坏 {ref.name}")
            if not identity.is_valid_hex32(uid):
                return dict(sourceProject=src_project, ok=False, reason=f"源项目索引引用非法 {ref.name}")
            target = src_dir / uid
            if is_link_or_junction(target) or not target.is_dir() or not (target / "state.json").is_file():
                return dict(sourceProject=src_project, ok=False, reason=f"源项目索引指向缺失实例 {uid}")

    verified_instances = []
    skipped_other_root = []
    for child in sorted(src_dir.iterdir()):
        if child.name in ("index", "worktrees", identity.IDENTITY_FILE, identity.HISTORY_LINKS_FILE):
            continue
        if is_link_or_junction(child):
            return dict(sourceProject=src_project, ok=False, reason=f"源项目包含符号链接条目 {child.name}")
        if not child.is_dir():
            continue
        state_file = child / "state.json"
        comp_file = child / "completed.json"
        has_state = state_file.exists() or is_link_or_junction(state_file)
        has_comp = comp_file.exists() or is_link_or_junction(comp_file)
        if has_comp and not has_state:
            return dict(sourceProject=src_project, ok=False, reason=f"实例缺少 state.json {child.name}")
        if not has_state:
            continue
        if not identity.is_valid_hex32(child.name):
            return dict(sourceProject=src_project, ok=False, reason=f"实例目录名称非法 {child.name}")
        try:
            s, _ = _read_json_with_digest(state_file, f"{child.name}/state.json")
            need(isinstance(s, dict), "状态记录格式损坏")
            need(s.get("protocol") == PROTOCOL, "审批协议不兼容")
            need(
                s.get("project") == src_project
                and s.get("instance") == child.name
                and instance_dir(s) == child,
                "记录路径或项目绑定不符",
            )
            if path_belongs_to_other_live_git_repo(s.get("root"), common):
                raise ValueError("源项目包含属于其他活动 Git 仓库的记录，拒绝跨 clone 关联")
            stage = s.get("stage")
            if stage == "ARCHIVING":
                raise ValueError(f"源项目存在未完成归档事务 {s.get('id')}")
            if stage != "ARCHIVED":
                if s.get("root") in wt_info["live_paths"]:
                    raise ValueError(f"源项目在当前仓库工作树存在未归档在途实例 {s.get('id')} ({stage})")
                skipped_other_root.append(
                    dict(id=s.get("id"), instance=s.get("instance"), stage=stage)
                )
                continue
            if s.get("root") not in wt_info["all_paths"] and not allow_moved:
                raise ValueError(
                    "记录原路径与当前工作区不一致；若仓库曾移动且原目录已不存在，请核对后显式指定 --from <id> --allow-moved"
                )
            entry, meta = verify_archived_instance(state_file, src_project, linked=True)
            if not commit_exists(entry["base"]):
                raise ValueError(f"归档基线提交在当前仓库不可达 {entry['id']}")
            reachable = is_ancestor(entry["base"], "HEAD") or (
                entry["branch"] != current_branch
                and branch_ref_exists(entry["branch"])
                and is_ancestor(entry["base"], "refs/heads/" + entry["branch"])
            )
            if not reachable:
                raise ValueError(f"归档基线提交不在当前分支可达历史中 {entry['id']}")
            if not entry_evidenced_in_repo(entry):
                raise ValueError(f"当前仓库缺少归档内容证据 {entry['id']}")
            verified_instances.append(meta)
        except ValueError as exc:
            return dict(sourceProject=src_project, ok=False, reason=str(exc))

    if not verified_instances:
        return dict(sourceProject=src_project, ok=False, reason="源项目不包含可关联的已归档记录")

    verified_instances.sort(key=lambda x: (x["id"], x["instance"]))
    already_linked = False
    if existing_links is not None:
        existing_entry = next(
            (e for e in existing_links["links"] if e["sourceProject"] == src_project), None
        )
        if existing_entry is not None:
            prior = sorted(existing_entry["verifiedInstances"], key=lambda x: (x["id"], x["instance"]))
            if prior == verified_instances:
                already_linked = True
            else:
                return dict(
                    sourceProject=src_project,
                    ok=False,
                    reason="已关联的历史项目内容变化或新增实例，请先核查现场",
                )
    return dict(
        sourceProject=src_project,
        ok=True,
        alreadyLinked=already_linked,
        verifiedInstances=verified_instances,
        instanceCount=len(verified_instances),
        skippedOtherRootActive=skipped_other_root,
    )


def _discover_relink_sources(current_project, wt_info):
    if not STORE.is_dir():
        return []
    wt_paths = wt_info["all_paths"]
    found = []
    for child in sorted(STORE.iterdir()):
        if not identity.is_valid_hex64(child.name) or child.name == current_project:
            continue
        if is_link_or_junction(child) or not child.is_dir():
            continue
        matched = False
        for sf in child.glob("*/state.json"):
            try:
                raw_sf = read_regular_bytes(sf, check_private_mode=False, label=sf.name)
                if raw_sf is None:
                    continue
                s = json.loads(raw_sf.decode("utf-8"))
            except (OSError, UnicodeDecodeError, ValueError, TypeError):
                continue
            if isinstance(s, dict) and s.get("project") == child.name and s.get("root") in wt_paths:
                matched = True
                break
        if matched:
            found.append(child.name)
    return found


def _collect_relink_plan(sources, allow_moved, marker_id, common, wt_info, current_branch, existing_links):
    if sources:
        candidates = []
        seen = set()
        for src in sources:
            need(identity.is_valid_hex64(src), f"源项目标识非法 {src!r}")
            if src not in seen:
                candidates.append(src)
                seen.add(src)
    else:
        need(not allow_moved, "--allow-moved 必须与显式 --from 配合使用")
        candidates = _discover_relink_sources(marker_id, wt_info)

    eligible = []
    already_linked = []
    rejected = []
    seen_instances = {}
    if marker_id is not None and (STORE / marker_id).is_dir():
        for sf in (STORE / marker_id).glob("*/state.json"):
            if sf.is_file() and not is_link_or_junction(sf):
                seen_instances[sf.parent.name] = marker_id
    if existing_links is not None:
        for entry in existing_links["links"]:
            for item in entry["verifiedInstances"]:
                seen_instances[item["instance"]] = entry["sourceProject"]

    for src in candidates:
        res = _inspect_relink_candidate(
            src, marker_id, common, wt_info, current_branch, allow_moved, existing_links
        )
        if not res["ok"]:
            rejected.append(res)
            continue
        if res["alreadyLinked"]:
            already_linked.append(res)
            continue
        dup = next((m["instance"] for m in res["verifiedInstances"] if m["instance"] in seen_instances), None)
        if dup is not None:
            rejected.append(
                dict(
                    sourceProject=src,
                    ok=False,
                    reason=f"冲突映射：实例编号 {dup} 与项目 {seen_instances[dup][:12]} 重复",
                )
            )
            continue
        for m in res["verifiedInstances"]:
            seen_instances[m["instance"]] = src
        eligible.append(res)

    return eligible, already_linked, rejected


def _summarize_relink_item(item):
    out = dict(sourceProject=item["sourceProject"])
    if item["ok"]:
        out.update(
            instanceCount=item["instanceCount"],
            instances=[dict(id=m["id"], instance=m["instance"], base=m["base"][:8]) for m in item["verifiedInstances"]],
        )
        if item.get("skippedOtherRootActive"):
            out["skippedOtherRootActive"] = item["skippedOtherRootActive"]
    else:
        out["reason"] = item["reason"]
    return out


def relink(args):
    """只读预览或安全应用历史项目重新关联；绝不修改任何源历史记录、queue 或 authority。"""
    sources = list(getattr(args, "sources", []) or [])
    allow_moved = bool(getattr(args, "allow_moved", False))
    apply_mode = bool(getattr(args, "apply", False))

    common = git_common_dir()
    wt_info = worktrees()
    current_branch = branch()
    if not sources:
        need(not allow_moved, "--allow-moved 必须与显式 --from 配合使用")
    for src in sources:
        need(identity.is_valid_hex64(src), f"源项目标识非法 {src!r}")

    if not apply_mode:
        marker_id = identity.read_marker(common)
        if marker_id is not None:
            identity.verify_repo_identity(STORE, marker_id, common)
        legacy = identity.legacy_repository(common)
        existing_links, _ = (
            identity.read_history_links(STORE, marker_id) if marker_id is not None else (None, None)
        )
        eligible, already_linked, rejected = _collect_relink_plan(
            sources, allow_moved, marker_id, common, wt_info, current_branch, existing_links
        )
        if rejected:
            next_hint = "请先核对并解决 rejected 中的冲突、损坏或未完成实例后再执行 --apply"
        elif eligible:
            cmd_parts = ["SD", "relink"]
            for src in sources:
                cmd_parts.extend(["--from", src])
            if allow_moved:
                cmd_parts.append("--allow-moved")
            cmd_parts.append("--apply")
            next_hint = shlex.join(cmd_parts)
        elif already_linked or marker_id is not None:
            next_hint = "无需变更"
        else:
            next_hint = "未发现可关联的历史记录"
        return dict(
            mode="preview",
            project=marker_id,
            markerExists=marker_id is not None,
            legacyProject=legacy,
            worktreeCount=len(wt_info["entries"]),
            alreadyLinked=[_summarize_relink_item(x) for x in already_linked],
            eligible=[_summarize_relink_item(x) for x in eligible],
            rejected=[_summarize_relink_item(x) for x in rejected],
            next=next_hint,
        )

    with identity.acquire_named_lock(BASE, "relink", timeout=2.0):
        with identity.acquire_named_lock(BASE, "repo-init-" + signature([str(common)]), timeout=2.0):
            marker_id = identity.read_marker(common)
            if marker_id is not None:
                identity.verify_repo_identity(STORE, marker_id, common)
            existing_links, existing_links_hash = (
                identity.read_history_links(STORE, marker_id) if marker_id is not None else (None, None)
            )
            eligible, already_linked, rejected = _collect_relink_plan(
                sources, allow_moved, marker_id, common, wt_info, current_branch, existing_links
            )
            need(
                not rejected,
                "历史重新关联已拒绝："
                + "；".join(f"{r['sourceProject'][:12]}: {r['reason']}" for r in rejected[:6]),
            )
            if marker_id is None:
                need(
                    eligible,
                    "未发现可关联的已归档历史记录；若只是新建变更，请直接运行 SD new",
                )
                new_id = identity.allocate_project_id(STORE)
                proj_dir = STORE / new_id
                created_files = []
                ts = now()
                links_obj = dict(
                    version=1,
                    project=new_id,
                    links=[
                        dict(
                            sourceProject=e["sourceProject"],
                            linkedAt=ts,
                            verifiedInstances=e["verifiedInstances"],
                        )
                        for e in sorted(eligible, key=lambda x: x["sourceProject"])
                    ],
                )
                try:
                    identity.secure_private_dir(proj_dir, BASE)
                    identity.write_identity(BASE, STORE, new_id, common, now)
                    created_files.append(proj_dir / identity.IDENTITY_FILE)
                    identity.write_history_links_atomic(BASE, STORE, new_id, links_obj)
                    created_files.append(proj_dir / identity.HISTORY_LINKS_FILE)
                    identity.write_marker_atomic(common, new_id)
                except BaseException:
                    identity.cleanup_new_project_dir(proj_dir, created_files)
                    raise
                return dict(
                    mode="apply",
                    applied=True,
                    project=new_id,
                    markerCreated=True,
                    linked=[_summarize_relink_item(x) for x in eligible],
                    alreadyLinked=[],
                )

            # marker 已存在：幂等更新 history-links.json（仅在合法移动时刷新 commonDir，绝不补写缺失 identity.json）。
            ident, ident_hash = identity.read_identity_with_hash(STORE, marker_id)
            need(
                ident is not None,
                f"仓库身份标记 {marker_id[:12]} 缺少有效的本地身份登记（{identity.IDENTITY_FILE}），禁止自动补写",
            )
            if not identity.is_same_dir(Path(ident["commonDir"]), common):
                prev = list(ident.get("previousCommonDirs", []))
                if ident.get("commonDir"):
                    prev.append(ident["commonDir"])
                identity.write_identity(
                    BASE, STORE, marker_id, common, now, expected_hash=ident_hash, previous=prev
                )
            if not eligible:
                return dict(
                    mode="apply",
                    applied=False,
                    project=marker_id,
                    markerCreated=False,
                    linked=[],
                    alreadyLinked=[_summarize_relink_item(x) for x in already_linked],
                )
            ts = now()
            merged = list(existing_links["links"]) if existing_links is not None else []
            for e in eligible:
                merged.append(
                    dict(
                        sourceProject=e["sourceProject"],
                        linkedAt=ts,
                        verifiedInstances=e["verifiedInstances"],
                    )
                )
            merged.sort(key=lambda x: x["sourceProject"])
            new_links_obj = dict(version=1, project=marker_id, links=merged)
            identity.write_history_links_atomic(
                BASE, STORE, marker_id, new_links_obj, expected_hash=existing_links_hash
            )
            return dict(
                mode="apply",
                applied=True,
                project=marker_id,
                markerCreated=False,
                linked=[_summarize_relink_item(x) for x in eligible],
                alreadyLinked=[_summarize_relink_item(x) for x in already_linked],
            )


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
