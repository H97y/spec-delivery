"""本地项目、不可混用的变更实例和原子状态。"""

import contextlib
import datetime
import json
import os
import re
import subprocess
import tempfile
import unicodedata
import uuid
from pathlib import Path

import identity
from native import HOME, header, need, run, sha, signature
from platform_compat import (
    append_private_line,
    atomic_write_bytes,
    is_link_or_junction,
    open_private_lock,
    read_regular_bytes,
    resolve_command,
    secure_private_dir,
)

ROOT = Path.cwd()
BASE = HOME / ".local/state/spec-delivery"
STORE = BASE / "approvals"
PROTOCOL = 3
SPEC = "openspec/specs/"
CHANGES = "openspec/changes/"
ARCHIVE = CHANGES + "archive/"
SDD_SCRATCH = ".superpowers/sdd/"
MANAGED_MOUNT_PATHS = (".agents/skills/spec-delivery", ".claude/skills/spec-delivery")
CLIENT_SESSION_VARS = (
    ("CODEX_THREAD_ID", "codex"),
    ("ANTIGRAVITY_CONVERSATION_ID", "antigravity"),
    ("CLAUDE_SESSION_ID", "claude"),
    ("CLAUDE_CODE_SESSION_ID", "claude"),
)
PUBLIC_EVENT_FIELDS = (
    "time",
    "action",
    "artifact",
    "epoch",
    "gate",
    "task",
    "request",
    "decision",
    "test",
    "exit",
    "review",
    "path",
    "sources",
    "paths",
)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def git(*args):
    return run("git", *args).decode().rstrip("\n")


def git_common_dir():
    return identity.git_common_dir(ROOT, git)


def worktrees():
    return identity.list_worktrees(ROOT, git)


def repository():
    """只读解析当前仓库标识：优先持久 marker，其次仅只读回退旧版哈希目录；绝不写入 .git。"""
    common = git_common_dir()
    marker_id = identity.read_marker(common)
    if marker_id is not None:
        identity.verify_repo_identity(STORE, marker_id, common)
        return marker_id
    legacy = identity.legacy_repository(common)
    legacy_dir = STORE / legacy
    if legacy_dir.is_dir() and not is_link_or_junction(legacy_dir):
        return legacy
    return None


def _commit_exists(oid):
    if not identity.is_valid_oid(oid):
        return False
    return (
        subprocess.run(
            resolve_command(["git", "cat-file", "-e", oid + "^{commit}"]),
            capture_output=True,
        ).returncode
        == 0
    )


def find_unlinked_legacy_projects(common):
    """查找尚未通过持久 marker 关联、但属于当前仓库工作树且基线可达的历史项目目录。"""
    if not STORE.is_dir():
        return []
    wt_paths = worktrees()["all_paths"]
    legacy = identity.legacy_repository(common)
    matched = set()
    for child in sorted(STORE.iterdir()):
        if not identity.is_valid_hex64(child.name):
            continue
        if is_link_or_junction(child) or not child.is_dir():
            continue
        if child.name == legacy:
            matched.add(child.name)
            continue
        # 已绑定到其他仍存在仓库的 marker 目录不算本仓库未关联旧记录。
        try:
            ident = identity.read_identity(STORE, child.name)
        except ValueError:
            ident = None
        if ident is not None:
            recorded = Path(ident["commonDir"])
            if not identity.is_same_dir(recorded, common) and identity.is_live_git_common_dir(recorded):
                continue
        for sf in child.glob("*/state.json"):
            try:
                raw = read_regular_bytes(sf, check_private_mode=False, label=sf.name)
                if raw is None:
                    continue
                s = json.loads(raw)
            except (OSError, ValueError, TypeError):
                continue
            if (
                isinstance(s, dict)
                and s.get("project") == child.name
                and s.get("root") in wt_paths
                and _commit_exists(s.get("base"))
            ):
                matched.add(child.name)
                break
    return sorted(matched)


def refresh_identity_location(project_id):
    """当仓库在保留合法 marker 与登记的前提下被移动/重挂载时，安全刷新 identity.json；绝不补写缺失登记。"""
    common = git_common_dir()
    marker_id = identity.read_marker(common)
    if marker_id != project_id:
        return
    ident = identity.verify_repo_identity(STORE, project_id, common)
    if identity.is_same_dir(Path(ident["commonDir"]), common):
        return
    lock_name = "repo-init-" + signature([str(common)])
    with identity.acquire_named_lock(BASE, lock_name, timeout=2.0):
        # 锁内复核避免并发移动或重复 marker 竞争。
        cur_marker = identity.read_marker(common)
        if cur_marker != project_id:
            return
        identity.verify_repo_identity(STORE, project_id, common)
        ident, ident_hash = identity.read_identity_with_hash(STORE, project_id)
        need(
            ident is not None,
            f"仓库身份标记 {project_id[:12]} 缺少有效的本地身份登记（{identity.IDENTITY_FILE}），禁止自动补写",
        )
        if identity.is_same_dir(Path(ident["commonDir"]), common):
            return
        prev = list(ident.get("previousCommonDirs", []))
        if ident.get("commonDir"):
            prev.append(ident["commonDir"])
        identity.write_identity(BASE, STORE, project_id, common, now, expected_hash=ident_hash, previous=prev)


def ensure_repository_for_new():
    """在新建变更前确保仓库具有持久随机标识；若存在未关联历史记录则阻断并提示先执行 relink。"""
    common = git_common_dir()

    def _guard(common_dir):
        unlinked = find_unlinked_legacy_projects(common_dir)
        if unlinked:
            preview = ", ".join(p[:12] for p in unlinked[:6])
            raise ValueError(
                f"检测到该仓库存在未关联的历史记录（{preview}），"
                "请先运行 SD relink 预览并执行 SD relink --apply 建立持久仓库标识后再新建变更"
            )

    project_id, created = identity.init_repository(BASE, STORE, common, now, pre_init_check=_guard)
    if not created:
        refresh_identity_location(project_id)
    return project_id


def branch():
    return git("branch", "--show-current")


def head():
    return git("rev-parse", "--verify", "HEAD")


def clean_path(name):
    need(
        isinstance(name, str)
        and name
        and all(i not in ("", ".", "..") for i in name.split("/"))
        and not any(ord(c) < 32 for c in name)
        and "\\" not in name
        and ":" not in name
        and name.split("/")[0].lower() != ".git",
        f"非法路径 {name!r}",
    )
    path = ROOT / name
    need(path.resolve() == path and not is_link_or_junction(path), f"拒绝链接或越界路径 {name}")
    return path


def change_id(name):
    need(
        name != "archive" and re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", name or ""), "变更 ID 须为 kebab-case"
    )
    return name


def secure(folder):
    secure_private_dir(folder, BASE)


def load(path):
    raw = read_regular_bytes(path, check_private_mode=False, label=path.name)
    need(raw is not None, f"缺少可信路径 {path.name}")
    return json.loads(raw)


def atomic(path, data, expected=None, create_only=False):
    # 工程文件使用写前摘要复核，意外冲突保留现场。
    atomic_write_bytes(path, data, expected_hash=expected, hash_fn=sha, create_only=create_only)


def save(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2).encode())


@contextlib.contextmanager
def lock(directory, shared=False):
    secure(directory)
    with open_private_lock(directory / ".lock", shared=shared):
        yield


def file_hash(path):
    need(path.resolve() == path and not is_link_or_junction(path), "拒绝读取链接")
    if not path.exists():
        return None
    need(path.is_file(), f"不支持的文件 {path}")
    return sha(path.read_bytes())


def tree(directory):
    need(directory.resolve() == directory and not is_link_or_junction(directory), "目录不能为链接")
    return {
        p.relative_to(directory).as_posix(): file_hash(p)
        for p in sorted(directory.rglob("*"))
        if is_link_or_junction(p) or not p.is_dir()
    }


def items(*args):
    return {os.fsdecode(x) for x in run("git", *args, "-z", "--").split(b"\0") if x}


def is_managed_skill_mount(rel_path):
    """仅识别未跟踪且经核实的单项目 spec-delivery 技能挂载软链，保留对普通业务软链的保护。"""
    if rel_path not in MANAGED_MOUNT_PATHS:
        return False
    p = ROOT / rel_path
    if not is_link_or_junction(p) or p.parent.resolve() != p.parent:
        return False
    if git("ls-files", "--", ":(literal)" + rel_path):
        return False
    try:
        target = p.resolve()
        if not target.is_dir():
            return False
        skill_md = target / "SKILL.md"
        sd_py = target / "scripts/sd.py"
        state_py = target / "scripts/state.py"
        if (
            not skill_md.is_file()
            or not sd_py.is_file()
            or sd_py.is_symlink()
            or not state_py.is_file()
            or state_py.is_symlink()
        ):
            return False
        header(skill_md, "spec-delivery")
        return True
    except (ValueError, OSError):
        return False


def changes(base):
    names = items("diff", "--no-renames", "--name-only", base) | items(
        "diff", "--no-renames", "--name-only", "--cached", base
    )
    untracked = {p for p in items("ls-files", "--others", "--exclude-standard") if not is_managed_skill_mount(p)}
    return names | untracked


def scope_key(name):
    return unicodedata.normalize("NFC", name).casefold()


def scope(paths):
    for p in paths:
        clean_path(p)
        need(not set("*?[]").intersection(p), "请列出具体文件路径")
    need(len({scope_key(p) for p in paths}) == len(paths), "路径重复或别名冲突")
    return sorted(paths)


def protected(p):
    key = scope_key(p)
    return key.startswith("openspec/") or re.fullmatch(
        r"pom\.xml|package(?:-lock)?\.json|(?:ts|js)config[^/]*\.json|pnpm-lock\.yaml|yarn\.lock|\.gitignore|(?:build|settings)\.gradle(?:\.kts)?|.*\.lock|requirements.*\.txt|pyproject\.toml|mvnw|\.npmrc",
        key.split("/")[-1],
    )


def validate_scope(s):
    all_scoped = scope(s["targets"] + s["inputs"])
    for p in all_scoped:
        need(not scope_key(p).startswith(SDD_SCRATCH), f"禁止将内部暂存目录纳入范围 {p}")
    included = {scope_key(p) for p in all_scoped}
    for p in scope(list(s["exclude"]) + s["generated"]):
        need(not scope_key(p).startswith(SDD_SCRATCH), f"禁止将内部暂存目录纳入范围 {p}")
        need(not protected(p) and scope_key(p) not in included, f"禁止排除目标、规格或构建文件 {p}")
        need(not clean_path(p).is_dir(), "不能排除整个目录")
        if p in s["generated"]:
            need(not git("ls-files", "--", ":(literal)" + p), "不能将已跟踪文件声明为生成物")
        if p in s["exclude"]:
            need(p in s["initial"] and s["exclude"][p].strip(), f"只能排除明确说明的已有差异 {p}")


def manifest(names):
    return {p: file_hash(clean_path(p)) for p in sorted(names)}


def workspace(s, testing=False, planning=False):
    # 以批准的基线计算净差异。即使文件已提交或刚被删除也能检出；始终排除内部暂存目录。
    raw_changes = {p for p in changes(s["base"]) if not scope_key(p).startswith(SDD_SCRATCH)}
    paths = raw_changes | set(s["inputs"]) | set(s["targets"])
    skip = set(s["exclude"])
    if planning:
        paths = {p for p in paths if not p.startswith(CHANGES + s["id"] + "/")}
    if testing:
        skip.update(s["generated"])
    selected = sorted(paths - skip)
    records = manifest(selected)
    if testing:
        tasks = CHANGES + s["id"] + "/tasks.md"
        if tasks in records:
            records[tasks] = sha(
                re.sub(rb"(?m)^- \[[xX]\] (?=\d+\.\d+ )", b"- [ ] ", clean_path(tasks).read_bytes())
            )
        return signature(
            [
                s["base"],
                s["inputs"],
                s["generated"],
                s["exclude"],
                records,
                {p: clean_path(p).stat().st_mode for p in selected if records[p]},
            ]
        )
    paths = [f":(literal){p}" for p in selected]
    patches = []
    for extra in ([], ["--cached"]):
        patch = (
            run(
                "git", "diff", "--binary", "--no-ext-diff", "--no-textconv", *extra, s["base"], "--", *paths
            )
            if paths
            else b""
        )
        patches.append(sha(patch))
    return dict(
        head=head(),
        files=records,
        modes={p: clean_path(p).stat().st_mode for p in selected if records[p]},
        patches=patches,
    )


def snapshot_tree(s):
    """基于临时 GIT_INDEX_FILE 生成当前范围内工作区文件的 Git tree 对象，不触碰真实暂存区。"""
    current = workspace(s)
    selected = sorted(current["files"])
    if not selected:
        return git("rev-parse", "--verify", s["base"] + "^{tree}")
    present = [f":(literal){p}" for p in selected if current["files"][p] is not None]
    missing = [f":(literal){p}" for p in selected if current["files"][p] is None]
    with tempfile.TemporaryDirectory() as tmp:
        index_env = {
            **os.environ,
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
            "GIT_OPTIONAL_LOCKS": "0",
        }

        def run_idx(*cmd):
            p = subprocess.run(
                resolve_command(["git", *cmd]),
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                env=index_env,
            )
            need(p.returncode == 0, f"git {cmd[0]} 失败 " + p.stderr.decode(errors="replace")[:320])
            return p.stdout

        run_idx("read-tree", s["base"])
        for i in range(0, len(missing), 200):
            run_idx("rm", "--cached", "--ignore-unmatch", "-q", "--", *missing[i : i + 200])
        for i in range(0, len(present), 200):
            run_idx("add", "-f", "--", *present[i : i + 200])
        return run_idx("write-tree").decode().strip()


def diff_text(s):
    current = workspace(s)
    if not current["files"]:
        return ""
    work_tree = snapshot_tree(s)
    result = []
    main_diff = git("diff", "--no-ext-diff", "--no-textconv", s["base"], work_tree)
    if main_diff:
        result.append(main_diff)
    # 仅当某文件的已暂存版本同时异于基线和当前工作区时单列，避免已暂存改动重复打印两遍。
    staged = items("diff", "--cached", "--no-renames", "--name-only", s["base"]) & set(current["files"])
    diverged = sorted(staged & items("diff", "--no-renames", "--name-only"))
    if diverged:
        extra = git(
            "diff",
            "--cached",
            "--no-ext-diff",
            "--no-textconv",
            s["base"],
            "--",
            *[f":(literal){p}" for p in diverged],
        )
        if extra:
            result.append("暂存区与工作区不一致的已暂存差异\n" + extra)
    return "\n".join(result)


def resolve_session():
    """解析来源绑定的会话 key、客户端、来源类型与原始 ID；客户端变量严格优先于 SD_SESSION。"""
    found = [(var, cli, os.getenv(var)) for var, cli in CLIENT_SESSION_VARS if os.getenv(var)]
    if len(found) > 1 and len({(cli, value) for _, cli, value in found}) == 1:
        found = found[:1]
    if len(found) > 1:
        names = ", ".join(var for var, _, _ in found)
        raise ValueError(f"检测到多个客户端会话变量冲突（{names}），请清理多余变量以明确当前会话")
    if len(found) == 1:
        _, cli, raw_id = found[0]
        return f"env:{cli}:{raw_id}", cli, "env", raw_id
    raw_id = os.getenv("SD_SESSION")
    explicit_client = os.getenv("SD_CLIENT")
    if explicit_client is not None:
        need(re.fullmatch(r"[a-z0-9_-]{1,32}", explicit_client), "SD_CLIENT 格式非法")
    cli = explicit_client or (
        "claude"
        if os.getenv("CLAUDECODE")
        else "antigravity"
        if os.getenv("ANTIGRAVITY_AGENT")
        else "terminal"
    )
    if not raw_id:
        return None, cli, None, None
    return f"sd:{cli}:{raw_id}", cli, "sd", raw_id


def parse_owner_key(value):
    if not isinstance(value, str):
        return None, None, None
    parts = value.split(":", 2)
    if len(parts) == 3 and parts[0] in ("env", "sd"):
        return parts[0], parts[1], parts[2]
    return None, None, value


def client():
    return resolve_session()[1]


def current_session():
    return resolve_session()[0]


def is_owner(s, current_key=None):
    """核对持有人身份；新记录严格比对来源+客户端+ID，旧无前缀记录仅在同客户端同源下兼容。"""
    owner_val = s.get("owner")
    if not owner_val:
        return False
    cur = current_key if current_key is not None else current_session()
    if not cur:
        return False
    if ":" in owner_val:
        return owner_val == cur
    kind, cli, raw_id = parse_owner_key(cur)
    owner_cli = s.get("client")
    if raw_id != owner_val or cli != owner_cli:
        return False
    if owner_cli == "terminal":
        return kind == "sd"
    return True


def is_retired(s, current_key):
    retired = s.get("retired", [])
    if current_key in retired:
        return True
    _, _, raw_id = parse_owner_key(current_key)
    return raw_id in retired


def public_event(event):
    if not isinstance(event, dict):
        return None
    return {k: event[k] for k in PUBLIC_EVENT_FIELDS if k in event}


def owner_display(s):
    if not s.get("owner"):
        return None
    return f"{s.get('client') or 'session'}:{sha(s['owner'].encode())[:8]}"


def session():
    key, _, _, raw_id = resolve_session()
    need(raw_id and re.fullmatch(r"[\w.-]{1,128}", raw_id), "请为本会话设置唯一 SD_SESSION 并保持不变")
    return key


def instance_dir(s):
    need(
        identity.is_valid_hex32(s["instance"]) and identity.is_valid_hex64(s["project"]),
        "实例路径非法",
    )
    return STORE / s["project"] / s["instance"]


def root_lock(project=None):
    project = repository() if project is None else project
    if project is None:
        return None
    need(identity.is_valid_hex64(project), "项目标识非法")
    return STORE / project


def worktree_lock(project=None):
    project = repository() if project is None else project
    need(project is not None, "尚未登记仓库身份")
    return root_lock(project) / "worktrees" / signature([str(ROOT)])


def unfinished_transactions():
    """发现当前工作区和分支下处于 ARCHIVING 阶段的未完成事务。"""
    project = repository()
    if project is None:
        return []
    root_dir = root_lock(project)
    if not root_dir.exists():
        return []
    cur_branch = branch()
    cur_root = str(ROOT)
    found = set()
    for state_file in root_dir.glob("*/state.json"):
        try:
            s = load(state_file)
        except (ValueError, OSError):
            continue
        if (
            s.get("project") == project
            and s.get("root") == cur_root
            and s.get("branch") == cur_branch
            and s.get("stage") == "ARCHIVING"
            and s.get("id")
            and s.get("instance")
        ):
            ref = root_dir / "index" / signature([cur_root, cur_branch, s["id"]])
            try:
                if ref.exists() and load(ref) == s["instance"]:
                    found.add(s["id"])
            except (ValueError, OSError):
                continue
    return sorted(found)


def lookup(name):
    project = repository()
    if project is None:
        return None
    key = signature([str(ROOT), branch(), change_id(name)])
    ref = STORE / project / "index" / key
    if not ref.exists():
        return None
    uid = load(ref)
    path = instance_dir(dict(project=project, instance=uid))
    state = load(path / "state.json")
    need(
        (state["instance"], state["project"], state["id"], state["root"], state["branch"])
        == (uid, project, name, str(ROOT), branch()),
        "工作区、实例或分支不匹配",
    )
    need(state["protocol"] == PROTOCOL, "审批协议不兼容，暂停核对迁移")
    return state


def write(s, event, **details):
    path = instance_dir(s)
    secure(path)
    s["last"] = dict(time=now(), action=event, **details)
    if event != "提交审批" or details.get("gate") != "takeover":
        s["lastWork"] = s["last"]
    save(path / "state.json", s)
    append_private_line(path / "events.jsonl", json.dumps(s["last"], ensure_ascii=False) + "\n")


def create(name, project=None):
    need(branch() not in {"", "main", "master"}, "业务实施请先使用专用分支")
    project = ensure_repository_for_new() if project is None else project
    need(identity.is_valid_hex64(project), "项目标识非法")
    base = head()
    s = dict(
        protocol=PROTOCOL,
        id=change_id(name),
        project=project,
        instance=uuid.uuid4().hex,
        root=str(ROOT),
        branch=branch(),
        base=base,
        initial=manifest(changes(base)),
        owner=session(),
        client=client(),
        epoch=1,
        retired=[],
        stage="DRAFT",
        requests={},
        history=[],
        instructions={},
        completed=[],
        evidence=[],
        reviews=[],
        revision=1,
        targets=[],
        inputs=[],
        exclude={},
        generated=[],
        also=[],
        mode="inline",
    )
    return s


def register(s):
    write(s, "登记基线")
    save(instance_dir(s).parent / "index" / signature([s["root"], s["branch"], s["id"]]), s["instance"])


def check_branch(s):
    need(
        not subprocess.run(
            resolve_command(["git", "merge-base", "--is-ancestor", s["base"], "HEAD"]), capture_output=True
        ).returncode,
        "HEAD 偏离基线",
    )
    need(not git("ls-files", "-u"), "存在未解决的 Git 冲突")
    validate_scope(s)
