"""本地仓库持久随机身份、重复标记检测与跨历史关联存储。

本模块仅依赖 Python 标准库、native 与 platform_compat，不引入上层状态或审计模块，避免循环依赖。
"""

import contextlib
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

from native import need, sha, signature
from platform_compat import (
    atomic_write_bytes,
    is_link_or_junction,
    open_private_lock,
    read_regular_bytes,
    resolve_command,
    secure_private_dir,
)

MARKER_NAME = "spec-delivery-id"
IDENTITY_FILE = "identity.json"
HISTORY_LINKS_FILE = "history-links.json"
HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
HEX32_RE = re.compile(r"^[a-f0-9]{32}$")
OID_RE = re.compile(r"^[0-9a-f]{40,64}$")
CHANGE_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_MARKER_BYTES = 1024
MAX_IDENTITY_BYTES = 1024 * 1024
MAX_LINKS_BYTES = 16 * 1024 * 1024
LOCK_CONTENTION_MSG = "有未结束的操作，禁止抢占"


def is_valid_hex64(value):
    return isinstance(value, str) and bool(HEX64_RE.fullmatch(value))


def is_valid_hex32(value):
    return isinstance(value, str) and bool(HEX32_RE.fullmatch(value))


def is_valid_oid(value):
    return isinstance(value, str) and bool(OID_RE.fullmatch(value))


def is_same_dir(p1, p2):
    try:
        a = Path(p1)
        b = Path(p2)
        if str(a) == str(b):
            return True
        return os.path.samefile(a, b)
    except OSError:
        return False


def git_common_dir(root, git_fn):
    need(Path(git_fn("rev-parse", "--show-toplevel")).resolve() == root, "请在 Git 项目根目录执行")
    raw = git_fn("rev-parse", "--git-common-dir")
    need(raw, "无法定位 Git 公共目录")
    common = Path(raw)
    if not common.is_absolute():
        common = root / common
    need(not is_link_or_junction(common), "Git 公共目录不能为链接")
    common = common.resolve()
    need(common.is_dir(), "Git 公共目录不存在")
    return common


def list_worktrees(root, git_fn):
    """解析 git worktree list --porcelain，兼容含空格与中文路径的工作树。"""
    raw = git_fn("worktree", "list", "--porcelain")
    entries = []
    current = None
    for line in raw.splitlines():
        if line.startswith("worktree "):
            if current is not None:
                entries.append(current)
            wt_raw = line[len("worktree ") :]
            wt_path = Path(wt_raw)
            exists = wt_path.is_dir()
            try:
                resolved = wt_path.resolve()
            except OSError:
                resolved = wt_path
            current = dict(path=wt_path, resolved=resolved, exists=exists, prunable=False)
        elif line == "prunable" or line.startswith("prunable "):
            if current is not None:
                current["prunable"] = True
        elif not line.strip() and current is not None:
            entries.append(current)
            current = None
    if current is not None:
        entries.append(current)
    all_paths = set()
    live_paths = set()
    for item in entries:
        variants = {str(item["path"]), str(item["resolved"])}
        all_paths.update(variants)
        if item["exists"] and not item["prunable"]:
            live_paths.update(variants)
    # 至少包含当前根目录本身。
    root_vars = {str(root), str(root.resolve())}
    all_paths.update(root_vars)
    live_paths.update(root_vars)
    return dict(entries=entries, all_paths=all_paths, live_paths=live_paths)


def legacy_repository(common):
    """仅用于只读兼容旧版按路径+设备号+inode 生成的项目标识。"""
    st = common.stat()
    return signature([str(common), st.st_dev, st.st_ino])


def _parse_marker_payload(raw_bytes):
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        raise ValueError("仓库身份标记格式损坏")
    need(
        isinstance(data, dict)
        and set(data.keys()) == {"version", "id"}
        and type(data["version"]) is int
        and data["version"] == 1
        and is_valid_hex64(data["id"]),
        "仓库身份标记格式损坏",
    )
    return data["id"]


def _read_private_file_bytes(path, max_bytes, label, check_mode=True, perm_msg=None):
    """安全非阻塞读取私有普通文件（拒绝 FIFO/链接/特殊文件、校验属主与 0600 及体积上限）。"""
    return read_regular_bytes(
        path,
        max_bytes=max_bytes,
        check_private_mode=check_mode,
        label=label,
        perm_msg=perm_msg,
    )


def read_marker(common):
    """严格只读校验 <common>/spec-delivery-id；不存在返回 None，损坏/越界/权限异常直接报错。"""
    common = Path(common)
    raw = _read_private_file_bytes(
        common / MARKER_NAME,
        MAX_MARKER_BYTES,
        "仓库身份标记",
        check_mode=True,
        perm_msg="仓库身份标记权限异常，应为当前用户 0600",
    )
    if raw is None:
        return None
    return _parse_marker_payload(raw)


def _peek_marker_id(common):
    """仅用于重复标识检测：安全读取其他目录中的 marker id，不可读或损坏时返回 None。"""
    try:
        raw = _read_private_file_bytes(
            Path(common) / MARKER_NAME, MAX_MARKER_BYTES, "仓库身份标记", check_mode=False
        )
        if raw is None:
            return None
        return _parse_marker_payload(raw)
    except (OSError, ValueError):
        return None


def write_marker_atomic(common, project_id):
    need(is_valid_hex64(project_id), "仓库身份标识格式非法")
    common = Path(common)
    need(common.is_dir() and not is_link_or_junction(common), "Git 公共目录异常")
    marker = common / MARKER_NAME
    need(not is_link_or_junction(marker) and not marker.exists(), "仓库身份标记已存在")
    payload = (json.dumps({"id": project_id, "version": 1}, sort_keys=True) + "\n").encode("utf-8")
    atomic_write_bytes(marker, payload, create_only=True, mode=0o600)


def read_identity_with_hash(store, project_id):
    """单次安全读取并校验 STORE/<project>/identity.json，返回 (data, raw_hash) 或 (None, None)。"""
    need(is_valid_hex64(project_id), "项目标识格式非法")
    ident_path = Path(store) / project_id / IDENTITY_FILE
    raw = _read_private_file_bytes(ident_path, MAX_IDENTITY_BYTES, "仓库身份登记", check_mode=True)
    if raw is None:
        return None, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        raise ValueError("仓库身份登记格式损坏")
    need(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] == 1
        and data.get("project") == project_id
        and isinstance(data.get("commonDir"), str)
        and bool(data["commonDir"].strip()),
        "仓库身份登记格式损坏",
    )
    if "previousCommonDirs" in data:
        need(
            isinstance(data["previousCommonDirs"], list)
            and all(isinstance(x, str) and x for x in data["previousCommonDirs"]),
            "仓库身份登记格式损坏",
        )
    return data, sha(raw)


def read_identity(store, project_id):
    """读取并校验 STORE/<project>/identity.json；不存在返回 None，损坏或链接报错。"""
    data, _ = read_identity_with_hash(store, project_id)
    return data


def is_live_git_common_dir(path):
    """判断路径是否仍为存在的 Git 公共目录（即使其 spec-delivery-id 缺失、损坏或为 FIFO）。"""
    p = Path(path)
    if not p.is_dir():
        return False
    marker = p / MARKER_NAME
    if marker.exists() or is_link_or_junction(marker):
        return True
    head_file = p / "HEAD"
    if head_file.exists() or is_link_or_junction(head_file):
        return True
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")
    }
    clean_env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        proc = subprocess.run(
            resolve_command(["git", "--git-dir", str(p), "rev-parse", "--git-dir"]),
            capture_output=True,
            timeout=15,
            env=clean_env,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_project_claiming_as_linked_source(store, target_project, exclude_project=None):
    """检查 target_project 是否已被任一其他项目的 history-links.json 关联（兄弟文件损坏时 fail-closed）。"""
    store = Path(store)
    if not store.is_dir():
        return None
    for child in sorted(store.iterdir()):
        if not is_valid_hex64(child.name) or child.name in (exclude_project, target_project):
            continue
        if is_link_or_junction(child) or not child.is_dir():
            continue
        other_links = child / HISTORY_LINKS_FILE
        if not other_links.exists() and not is_link_or_junction(other_links):
            continue
        try:
            other_data, _ = read_history_links(store, child.name)
        except (OSError, ValueError) as exc:
            return f"无法核验其他项目 {child.name[:12]} 的 {HISTORY_LINKS_FILE}（{exc}），拒绝继续以防冲突映射"
        if other_data and any(e["sourceProject"] == target_project for e in other_data["links"]):
            return f"冲突映射：历史项目 {target_project[:12]} 已关联到另一仓库 {child.name[:12]}"
    return None


def verify_repo_identity(store, project_id, common):
    """核对 marker 与 identity.json：拒绝缺失登记、已被关联的旧 ID、以及原仓仍存在时的跨仓复用。"""
    ident = read_identity(store, project_id)
    need(
        ident is not None,
        f"仓库身份标记 {project_id[:12]} 缺少有效的本地身份登记（{IDENTITY_FILE}），拒绝信任；"
        f"请勿手工伪造 .git/{MARKER_NAME}，旧仓库请移除无效标记后运行 SD relink",
    )
    claimed = find_project_claiming_as_linked_source(store, project_id, exclude_project=project_id)
    need(claimed is None, claimed)
    recorded = Path(ident["commonDir"])
    if not is_same_dir(recorded, common) and is_live_git_common_dir(recorded):
        raise ValueError(
            f"检测到重复仓库身份标识：当前 {common} 与仍存在的 Git 仓库 {recorded} 登记了同一 {MARKER_NAME}（{project_id[:12]}），"
            f"拒绝混用；请核对后移除独立副本中的 {common / MARKER_NAME}"
        )
    return ident


def write_identity(base, store, project_id, common, now_fn, expected_hash=None, previous=None):
    need(is_valid_hex64(project_id), "项目标识格式非法")
    proj_dir = Path(store) / project_id
    secure_private_dir(proj_dir, Path(base))
    payload = dict(
        version=1,
        project=project_id,
        commonDir=str(common),
        updatedAt=now_fn(),
    )
    if previous:
        deduped = []
        for item in previous:
            if item and item != str(common) and item not in deduped:
                deduped.append(item)
        if deduped:
            payload["previousCommonDirs"] = deduped[-20:]
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(
        proj_dir / IDENTITY_FILE,
        raw,
        expected_hash=expected_hash,
        hash_fn=sha,
        mode=0o600,
    )
    return payload


@contextlib.contextmanager
def acquire_named_lock(base, name, timeout=2.0):
    """跨进程命名排他锁（有限重试等待后报 LOCK_CONTENTION_MSG）。"""
    need(bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", name or "")), "锁名称非法")
    lock_dir = Path(base) / "locks"
    secure_private_dir(lock_dir, Path(base))
    lock_path = lock_dir / f"{name}.lock"
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        ctx = open_private_lock(lock_path, shared=False)
        try:
            ctx.__enter__()
        except ValueError as exc:
            if str(exc) != LOCK_CONTENTION_MSG or time.monotonic() >= deadline:
                raise
            time.sleep(0.02)
            continue
        try:
            yield
        finally:
            ctx.__exit__(None, None, None)
        return


def allocate_project_id(store):
    store = Path(store)
    for _ in range(16):
        candidate = secrets.token_hex(32)
        if not (store / candidate).exists() and not is_link_or_junction(store / candidate):
            return candidate
    raise ValueError("无法分配唯一仓库身份标识")


def cleanup_new_project_dir(proj_dir, created_files):
    for fp in reversed(created_files):
        try:
            if fp.exists() and not is_link_or_junction(fp):
                fp.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        if proj_dir.is_dir() and not is_link_or_junction(proj_dir) and not any(proj_dir.iterdir()):
            proj_dir.rmdir()
    except OSError:
        pass


def init_repository(base, store, common, now_fn, pre_init_check=None, timeout=2.0):
    """原子初始化仓库持久标识：先写 identity.json，再 create_only 写 marker，失败完整回滚。"""
    existing = read_marker(common)
    if existing is not None:
        verify_repo_identity(store, existing, common)
        return existing, False
    lock_name = "repo-init-" + signature([str(common)])
    with acquire_named_lock(base, lock_name, timeout=timeout):
        existing = read_marker(common)
        if existing is not None:
            verify_repo_identity(store, existing, common)
            return existing, False
        if callable(pre_init_check):
            pre_init_check(common)
        new_id = allocate_project_id(store)
        proj_dir = Path(store) / new_id
        created_files = []
        try:
            secure_private_dir(proj_dir, Path(base))
            write_identity(base, store, new_id, common, now_fn)
            created_files.append(proj_dir / IDENTITY_FILE)
            write_marker_atomic(common, new_id)
            return new_id, True
        except BaseException:
            cleanup_new_project_dir(proj_dir, created_files)
            raise


def _is_clean_rel_path(name):
    return (
        isinstance(name, str)
        and bool(name)
        and not name.startswith("/")
        and "\\" not in name
        and ":" not in name
        and not any(ord(c) < 32 for c in name)
        and all(part not in ("", ".", "..") for part in name.split("/"))
    )


def _validate_history_links_obj(data, project_id):
    need(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] == 1
        and data.get("project") == project_id
        and isinstance(data.get("links"), list),
        "历史关联记录格式损坏",
    )
    seen_sources = set()
    seen_instances = set()
    for entry in data["links"]:
        need(isinstance(entry, dict), "历史关联条目格式损坏")
        src = entry.get("sourceProject")
        need(
            is_valid_hex64(src) and src != project_id and src not in seen_sources,
            "历史关联源项目标识非法或重复",
        )
        seen_sources.add(src)
        verified = entry.get("verifiedInstances")
        need(isinstance(verified, list) and len(verified) > 0, "历史关联缺少已核验实例列表")
        for item in verified:
            need(isinstance(item, dict), "历史关联实例格式损坏")
            inst = item.get("instance")
            need(is_valid_hex32(inst) and inst not in seen_instances, "历史关联实例编号非法或重复")
            seen_instances.add(inst)
            cid = item.get("id")
            need(
                isinstance(cid, str)
                and cid != "archive"
                and bool(CHANGE_ID_RE.fullmatch(cid))
                and is_valid_oid(item.get("base"))
                and _is_clean_rel_path(item.get("destination"))
                and is_valid_hex32(item.get("requestB"))
                and is_valid_hex64(item.get("stateDigest"))
                and is_valid_hex64(item.get("completedDigest")),
                "历史关联实例字段损坏",
            )


def read_history_links(store, project_id):
    """读取并严格校验 STORE/<project>/history-links.json；返回 (data, raw_hash) 或 (None, None)。"""
    need(is_valid_hex64(project_id), "项目标识格式非法")
    links_path = Path(store) / project_id / HISTORY_LINKS_FILE
    raw = _read_private_file_bytes(links_path, MAX_LINKS_BYTES, "历史关联记录", check_mode=True)
    if raw is None:
        return None, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        raise ValueError("历史关联记录格式损坏")
    _validate_history_links_obj(data, project_id)
    return data, sha(raw)


def find_other_repo_claiming_source(store, current_project, source_project, common):
    """检测 source_project 是否已被另一活动仓库或另一历史关联声明，防止跨仓库冲突或级联关联。"""
    store = Path(store)
    need(is_valid_hex64(source_project), "源项目标识格式非法")
    # 1. 拒绝级联关联（源项目自身包含 history-links.json）。
    src_links = store / source_project / HISTORY_LINKS_FILE
    if src_links.exists() or is_link_or_junction(src_links):
        return f"源项目 {source_project[:12]} 自身包含历史关联链，禁止级联关联"
    # 2. 检查 source_project 自身是否仍登记在另一仍存在的 Git 仓库上（即使其 marker 缺失或损坏）。
    try:
        src_ident = read_identity(store, source_project)
    except ValueError:
        return f"源项目 {source_project[:12]} 身份登记损坏"
    if src_ident is not None:
        recorded = Path(src_ident["commonDir"])
        if not is_same_dir(recorded, common) and is_live_git_common_dir(recorded):
            return f"源项目 {source_project[:12]} 仍属于另一活动仓库 {recorded}"
    # 3. 检查是否已被其他项目关联（兄弟 history-links.json 损坏时 fail-closed）。
    return find_project_claiming_as_linked_source(store, source_project, exclude_project=current_project)


def write_history_links_atomic(base, store, project_id, payload_obj, expected_hash=None):
    _validate_history_links_obj(payload_obj, project_id)
    proj_dir = Path(store) / project_id
    secure_private_dir(proj_dir, Path(base))
    raw = (json.dumps(payload_obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(
        proj_dir / HISTORY_LINKS_FILE,
        raw,
        expected_hash=expected_hash,
        hash_fn=sha,
        mode=0o600,
    )
    return raw
