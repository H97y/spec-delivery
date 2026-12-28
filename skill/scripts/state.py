"""本地项目、不可混用的变更实例和原子状态。"""

import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import tempfile
import unicodedata
import uuid
from pathlib import Path

from native import HOME, need, run, sha, signature

ROOT = Path.cwd()
BASE = HOME / ".local/state/spec-delivery"
STORE = BASE / "approvals"
PROTOCOL = 3
SPEC = "openspec/specs/"
CHANGES = "openspec/changes/"
ARCHIVE = CHANGES + "archive/"
SDD_SCRATCH = ".superpowers/sdd/"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def git(*args):
    return run("git", *args).decode().rstrip("\n")


def repository():
    need(Path(git("rev-parse", "--show-toplevel")).resolve() == ROOT, "请在 Git 项目根目录执行")
    common = Path(git("rev-parse", "--git-common-dir")).resolve()
    return signature([str(common), common.stat().st_dev, common.stat().st_ino])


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
    need(path.resolve() == path and not path.is_symlink(), f"拒绝链接或越界路径 {name}")
    return path


def change_id(name):
    need(
        name != "archive" and re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", name or ""), "变更 ID 须为 kebab-case"
    )
    return name


def secure(folder):
    need(folder.is_relative_to(BASE) and folder.resolve() == folder, "私有目录路径异常")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for p in {BASE, folder}:
        need(p.stat().st_uid == os.getuid() and not p.stat().st_mode & 0o077, "私有目录权限应为 0700")


def load(path):
    need(path.resolve() == path and path.is_file(), f"缺少可信路径 {path.name}")
    return json.loads(path.read_bytes())


def atomic(path, data, expected=None, create_only=False):
    # 工程文件使用写前摘要复核，意外冲突保留现场。
    need(path.resolve() == path, "拒绝写入链接")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if expected is not None:
            need(file_hash(path) == expected, "写入前目标已变化")
            os.chmod(name, path.stat().st_mode & 0o777)
        if create_only:
            os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def save(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2).encode())


@contextlib.contextmanager
def lock(directory):
    secure(directory)
    with os.fdopen(
        os.open(directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+"
    ) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("有未结束的操作，禁止抢占")
        yield


def file_hash(path):
    need(path.resolve() == path, "拒绝读取链接")
    if not path.exists():
        return None
    need(path.is_file(), f"不支持的文件 {path}")
    return sha(path.read_bytes())


def tree(directory):
    need(directory.resolve() == directory, "目录不能为链接")
    return {
        p.relative_to(directory).as_posix(): file_hash(p)
        for p in sorted(directory.rglob("*"))
        if p.is_symlink() or not p.is_dir()
    }


def items(*args):
    return {os.fsdecode(x) for x in run("git", *args, "-z", "--").split(b"\0") if x}


def changes(base):
    names = items("diff", "--no-renames", "--name-only", base) | items(
        "diff", "--no-renames", "--name-only", "--cached", base
    )
    return names | items("ls-files", "--others", "--exclude-standard")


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
                ["git", *cmd],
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


def client():
    return os.getenv("SD_CLIENT") or (
        "codex"
        if os.getenv("CODEX_THREAD_ID")
        else "claude"
        if os.getenv("CLAUDE_SESSION_ID") or os.getenv("CLAUDECODE")
        else "antigravity"
        if os.getenv("ANTIGRAVITY_CONVERSATION_ID") or os.getenv("ANTIGRAVITY_AGENT")
        else "terminal"
    )


def current_session():
    return (
        os.getenv("SD_SESSION")
        or os.getenv("CODEX_THREAD_ID")
        or os.getenv("CLAUDE_SESSION_ID")
        or os.getenv("ANTIGRAVITY_CONVERSATION_ID")
    )


def owner_display(s):
    if not s.get("owner"):
        return None
    return f"{s.get('client') or 'session'}:{sha(s['owner'].encode())[:8]}"


def session():
    value = current_session()
    need(value and re.fullmatch(r"[\w.-]{1,128}", value), "请为本会话设置唯一 SD_SESSION 并保持不变")
    return value


def instance_dir(s):
    need(
        re.fullmatch("[a-f0-9]{32}", s["instance"]) and re.fullmatch("[a-f0-9]{64}", s["project"]),
        "实例路径非法",
    )
    return STORE / s["project"] / s["instance"]


def root_lock():
    return STORE / repository()


def lookup(name):
    project = repository()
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
    with os.fdopen(
        os.open(path / "events.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), "a"
    ) as log:
        log.write(json.dumps(s["last"], ensure_ascii=False) + "\n")


def create(name):
    need(branch() not in {"", "main", "master"}, "业务实施请先使用专用分支")
    project = repository()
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
            ["git", "merge-base", "--is-ancestor", s["base"], "HEAD"], capture_output=True
        ).returncode,
        "HEAD 偏离基线",
    )
    need(not git("ls-files", "-u"), "存在未解决的 Git 冲突")
    validate_scope(s)
