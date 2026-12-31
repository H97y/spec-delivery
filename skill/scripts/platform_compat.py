"""跨平台兼容薄抽象层：仅使用 Python 标准库，对外保持统一接口且不增加模型上下文。"""

import contextlib
import errno
import hashlib
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400

_PS_HELLO_CHECK = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
    "$null = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType=WindowsRuntime]; "
    "$op = [Windows.Security.Credentials.UI.UserConsentVerifier]::CheckAvailabilityAsync(); "
    "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 })[0]; "
    "$res = $asTask.MakeGenericMethod([Windows.Security.Credentials.UI.UserConsentVerifierAvailability]).Invoke($null, @($op)).GetAwaiter().GetResult(); "
    "Write-Output $res"
)


def configure_utf8_stdio():
    """Windows 下将标准输出与错误流切换为 UTF-8，避免 cp936 导致输出中文或符号时异常。"""
    if not IS_WINDOWS:
        return
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def user_home(env=None, platform=None):
    """返回用户主目录；Windows 下优先尊重非空的 HOME 环境变量。"""
    environ = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    if plat == "win32":
        raw = environ.get("HOME")
        if raw and raw.strip():
            return Path(raw).expanduser().resolve()
    return Path.home().resolve()


def expand_user_path(raw, env=None, platform=None):
    """展开 ~ 前缀路径；Windows 下尊重非空 HOME 环境变量。"""
    text = str(raw)
    plat = sys.platform if platform is None else platform
    environ = os.environ if env is None else env
    if plat == "win32" and (text == "~" or text.startswith(("~/", "~\\"))):
        home_env = environ.get("HOME")
        if home_env and home_env.strip():
            base = user_home(environ, plat)
            return base if text == "~" else base / text[2:]
    return Path(text).expanduser()


def resolve_command(cmd, platform=None, which=None):
    """Windows 下通过 shutil.which 解析 npm .cmd/.bat/.exe 可执行 shim；POSIX 原样返回。"""
    args = [str(c) for c in cmd]
    plat = platform or sys.platform
    if not args or plat != "win32":
        return args
    exe = args[0]
    probe_which = which or shutil.which
    is_abs = exe.startswith(("/", "\\")) or (len(exe) >= 3 and exe[1] == ":" and exe[2] in ("/", "\\"))
    has_ext = bool(os.path.splitext(exe)[1])
    if is_abs and has_ext:
        return args
    resolved = probe_which(exe)
    if resolved:
        args[0] = resolved
    return args


def check_windows_hello(ps_bin=None, platform=None, runner=None):
    """探测 Windows Hello（UserConsentVerifier）实际可用性，返回 (available, detail)。"""
    plat = platform or sys.platform
    if plat != "win32":
        return False, "非 Windows 平台"
    ps = ps_bin or shutil.which("pwsh") or shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        return False, "缺少 PowerShell"
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(
            [ps, "-NoProfile", "-NonInteractive", "-Command", _PS_HELLO_CHECK],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out == "Available":
            return True, "Available"
        detail = (out or (proc.stderr or "").strip() or f"exit={proc.returncode}")[:120]
        return False, detail or "不可用"
    except (OSError, subprocess.SubprocessError):
        return False, "探测失败"


def require_python_version(minimum=(3, 9)):
    if sys.version_info < minimum:
        ver = ".".join(map(str, sys.version_info[:3]))
        req = ".".join(map(str, minimum))
        raise ValueError(f"需要 Python {req}+，当前版本为 {ver}")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_link_or_junction(path):
    """检测符号链接或 Windows NTFS 目录联接（兼容 Python 3.9–3.12+）。"""
    p = Path(path)
    if p.is_symlink():
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if is_junc is not None:
        try:
            if is_junc(p):
                return True
        except OSError:
            pass
    if IS_WINDOWS:
        try:
            st = os.lstat(p)
            return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
        except OSError:
            return False
    return False


def is_junction(path):
    if not IS_WINDOWS:
        return False
    p = Path(path)
    if p.is_symlink():
        return False
    return is_link_or_junction(p)


def create_dir_link(dest, raw_target):
    """创建目录软链；Windows 无提权/未开开发者模式时自动回退 NTFS 目录联接。"""
    dest = Path(dest)
    try:
        dest.symlink_to(raw_target, target_is_directory=True)
        return "link:" + raw_target
    except OSError as exc:
        if not IS_WINDOWS or getattr(exc, "winerror", None) not in (1314, 5):
            raise
        target_abs = Path(raw_target)
        if not target_abs.is_absolute():
            target_abs = (dest.parent / target_abs).resolve()
        else:
            target_abs = target_abs.resolve()
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dest), str(target_abs)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=30,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:240]
            raise OSError(f"无法创建目录软链或联接 {dest}: {detail}") from exc
        return "junction:" + str(target_abs)


def remove_dir_link(dest):
    """移除目录软链或 Windows 目录联接，绝不删除目标目录内容。"""
    dest = Path(dest)
    if is_junction(dest):
        os.rmdir(dest)
    elif dest.is_symlink():
        dest.unlink(missing_ok=True)


def _try_windows_restrict_acl(folder):
    """尽力收紧 Windows 私有目录为当前用户独占权限（非 NTFS 或受限策略下不崩溃）。"""
    username = os.getenv("USERNAME")
    if not username:
        return
    domain = os.getenv("USERDOMAIN")
    principal = f"{domain}\\{username}" if domain else username
    try:
        subprocess.run(
            ["icacls", str(folder), "/inheritance:r", "/grant:r", f"{principal}:(OI)(CI)F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def secure_private_dir(folder, base):
    """校验并创建仅当前用户可访问的私有目录。"""
    folder = Path(folder)
    base = Path(base)
    if not folder.is_relative_to(base):
        raise ValueError("私有目录路径异常")
    if is_link_or_junction(base) or is_link_or_junction(folder):
        raise ValueError("私有目录不能为链接")
    if folder.resolve() != folder:
        raise ValueError("私有目录路径异常")
    base_existed = base.exists()
    folder_existed = folder.exists()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if IS_WINDOWS:
        home = user_home()
        for p, existed in ((base, base_existed), (folder, folder_existed)):
            if is_link_or_junction(p) or not p.is_dir():
                raise ValueError("私有目录路径异常")
            if not p.resolve().is_relative_to(home):
                raise ValueError("Windows 私有目录须位于当前用户目录下")
            if not os.access(p, os.R_OK | os.W_OK | os.X_OK):
                raise ValueError("私有目录缺少读写权限")
            if not existed:
                _try_windows_restrict_acl(p)
        return
    for p in {base, folder}:
        st = p.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("私有目录权限应为 0700")


def read_regular_bytes(path, max_bytes=None, check_private_mode=False, label="文件", perm_msg=None):
    """安全非阻塞读取普通文件：先 lstat 拒绝 FIFO/设备/目录/链接，POSIX 使用 O_NOFOLLOW|O_NONBLOCK。"""
    p = Path(path)
    if is_link_or_junction(p):
        raise ValueError(f"{label}不能为链接")
    try:
        lst = os.lstat(p)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError(f"{label}不可读取")
    if p.resolve() != p:
        raise ValueError(f"{label}不能为链接")
    if not stat.S_ISREG(lst.st_mode):
        raise ValueError(f"{label}损坏")
    if IS_WINDOWS:
        if max_bytes is not None and not (0 < lst.st_size <= max_bytes):
            raise ValueError(f"{label}损坏")
        raw = p.read_bytes()
        if max_bytes is not None and not (0 < len(raw) <= max_bytes):
            raise ValueError(f"{label}损坏")
        return raw
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(p, flags)
    except OSError:
        raise ValueError(f"{label}不能为链接或不可读取")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{label}损坏")
        if check_private_mode and (st.st_uid != os.getuid() or (st.st_mode & 0o077)):
            raise ValueError(perm_msg or f"{label}权限异常，应为当前用户 0600")
        if max_bytes is not None and not (0 < st.st_size <= max_bytes):
            raise ValueError(f"{label}损坏")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            raw = handle.read(max_bytes + 1) if max_bytes is not None else handle.read()
    finally:
        if fd >= 0:
            os.close(fd)
    if max_bytes is not None and not (0 < len(raw) <= max_bytes):
        raise ValueError(f"{label}损坏")
    return raw


@contextlib.contextmanager
def open_private_lock(lock_path, shared=False):
    """跨平台非阻塞文件锁；冲突时统一抛出 ValueError('有未结束的操作，禁止抢占')。"""
    lock_path = Path(lock_path)
    if is_link_or_junction(lock_path):
        raise ValueError("拒绝锁定符号链接")
    if IS_WINDOWS:
        import msvcrt

        flags = os.O_CREAT | os.O_RDWR
        fd = os.open(lock_path, flags)
        try:
            with os.fdopen(fd, "r+b") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise ValueError("有未结束的操作，禁止抢占")
                try:
                    yield
                finally:
                    handle.seek(0)
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
        except Exception:
            raise
        return
    import fcntl

    try:
        lst = os.lstat(lock_path)
        if not stat.S_ISREG(lst.st_mode):
            raise ValueError("锁文件类型异常")
    except FileNotFoundError:
        pass
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    fd = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
        0o600,
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("锁文件类型异常")
        with os.fdopen(fd, "r+") as handle:
            fd = -1
            try:
                fcntl.flock(handle, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("有未结束的操作，禁止抢占")
            yield
    finally:
        if fd >= 0:
            os.close(fd)


def atomic_write_bytes(path, data, expected_hash=None, hash_fn=None, create_only=False, mode=None):
    """跨平台原子写入普通文件；拒绝符号链接与 Windows 目录联接。"""
    path = Path(path)
    if is_link_or_junction(path) or path.resolve() != path:
        raise ValueError("拒绝写入链接")
    if create_only and expected_hash is not None:
        raise ValueError("create_only 不能同时指定 expected_hash")
    hasher = hash_fn or _sha256
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if create_only and IS_WINDOWS:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return
    file_mode = (0o600 if mode is None else mode) & 0o777
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if expected_hash is not None:
            if not path.exists():
                actual = None
            else:
                if is_link_or_junction(path) or not path.is_file():
                    raise ValueError("写入前目标已变化")
                actual = hasher(path.read_bytes())
            if actual != expected_hash:
                raise ValueError("写入前目标已变化")
            if not IS_WINDOWS:
                os.chmod(name, (mode if mode is not None else path.stat().st_mode) & 0o777)
        elif (create_only or mode is not None) and not IS_WINDOWS:
            os.chmod(name, file_mode)
        if create_only:
            try:
                os.link(name, path)
            except FileExistsError:
                raise
            except OSError as exc:
                # 仅在文件系统明确不支持硬链接且目标尚不存在时回退 O_CREAT|O_EXCL。
                if (
                    exc.errno not in (errno.EOPNOTSUPP, errno.ENOTSUP, errno.EPERM, errno.EMLINK)
                    or path.exists()
                    or is_link_or_junction(path)
                ):
                    raise
                fallback_fd = os.open(
                    path,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    file_mode,
                )
                try:
                    with os.fdopen(fallback_fd, "wb") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def append_private_line(path, text):
    """跨平台私有日志单行追加，拒绝符号链接与特殊文件。"""
    path = Path(path)
    if is_link_or_junction(path):
        raise ValueError("拒绝追加到符号链接")
    if IS_WINDOWS:
        with path.open("a", encoding="utf-8", newline="\n") as log:
            log.write(text)
            log.flush()
        return
    try:
        lst = os.lstat(path)
        if not stat.S_ISREG(lst.st_mode):
            raise ValueError("拒绝追加到非普通文件")
    except FileNotFoundError:
        pass
    fd = os.open(
        path,
        os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
        0o600,
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("拒绝追加到非普通文件")
        with os.fdopen(fd, "a", encoding="utf-8") as log:
            fd = -1
            log.write(text)
    finally:
        if fd >= 0:
            os.close(fd)


def _ps_quote(arg):
    return "'" + str(arg).replace("'", "''") + "'"


def shell_quote_argv(argv, platform=None):
    """按目标平台生成安全的命令字符串（POSIX shlex / Windows PowerShell）。"""
    plat = platform or sys.platform
    if plat == "win32":
        if not argv:
            return ""
        return "& " + " ".join(_ps_quote(a) for a in argv)
    return shlex.join([str(a) for a in argv])


def _tkinter_available():
    try:
        import tkinter  # noqa: F401

        return True
    except ImportError:
        return False


def approval_backend(scripts_dir, platform=None, which=None, has_tk=None, env=None, win_auth_check=None):
    """按平台返回独立审批队列后端信息；缺少系统认证或桌面依赖时明确标 blocked。"""
    plat = platform or sys.platform
    probe_which = which or shutil.which
    environ = env if env is not None else os.environ
    scripts = Path(scripts_dir)
    tk_ok = _tkinter_available() if has_tk is None else bool(has_tk)

    if plat == "darwin":
        swift_bin = probe_which("swift")
        if swift_bin:
            argv = ["swift", str(scripts / "Approval.swift")]
            return dict(
                supported=True,
                platform=plat,
                argv=argv,
                command=shell_quote_argv(argv, plat),
                label="需实测系统认证",
                capability="needs_manual_verify(macOS)",
                missing=[],
            )
        return dict(
            supported=False,
            platform=plat,
            argv=[],
            command=None,
            label="无本机审批端（缺少 swift 工具链），只可等待",
            capability="blocked(缺少 swift 工具链)",
            missing=["swift"],
        )

    if plat.startswith("linux"):
        missing = []
        if not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY")):
            missing.append("图形会话(DISPLAY/WAYLAND_DISPLAY)")
        if not probe_which("pkexec"):
            missing.append("pkexec(polkit)")
        if not tk_ok:
            missing.append("tkinter")
        if not missing:
            argv = [sys.executable, "-I", "-B", str(scripts / "approval_linux.py")]
            return dict(
                supported=True,
                platform=plat,
                argv=argv,
                command=shell_quote_argv(argv, plat),
                label="需实测 polkit 系统认证",
                capability="needs_manual_verify(Linux/polkit)",
                missing=[],
            )
        reason = "、".join(missing)
        return dict(
            supported=False,
            platform=plat,
            argv=[],
            command=None,
            label=f"无可用本机审批端（缺少 {reason}），只可等待",
            capability=f"blocked(缺少 {reason})",
            missing=missing,
        )

    if plat == "win32":
        missing = []
        ps_bin = probe_which("pwsh") or probe_which("powershell.exe") or probe_which("powershell")
        if not ps_bin:
            missing.append("PowerShell(pwsh/powershell.exe)")
        if not tk_ok:
            missing.append("tkinter")
        if not missing:
            if win_auth_check is not None:
                res = win_auth_check() if callable(win_auth_check) else win_auth_check
                if isinstance(res, tuple):
                    auth_ok, auth_detail = bool(res[0]), str(res[1])
                else:
                    auth_ok, auth_detail = bool(res), ""
            else:
                auth_ok, auth_detail = check_windows_hello(ps_bin=ps_bin, platform=plat)
            if not auth_ok:
                suffix = f": {auth_detail}" if auth_detail else ""
                return dict(
                    supported=False,
                    platform=plat,
                    argv=[],
                    command=None,
                    label=f"无可用本机审批端（Windows Hello 不可用{suffix}），只可等待",
                    capability=f"blocked(Windows Hello 不可用{suffix})",
                    missing=["Windows Hello(UserConsentVerifier)"],
                )
            argv = [sys.executable, "-I", "-B", str(scripts / "approval_windows.py")]
            return dict(
                supported=True,
                platform=plat,
                argv=argv,
                command=shell_quote_argv(argv, plat),
                label="需实测 Windows Hello 系统认证",
                capability="needs_manual_verify(Windows/Hello)",
                missing=[],
            )
        reason = "、".join(missing)
        return dict(
            supported=False,
            platform=plat,
            argv=[],
            command=None,
            label=f"无可用本机审批端（缺少 {reason}），只可等待",
            capability=f"blocked(缺少 {reason})",
            missing=missing,
        )

    return dict(
        supported=False,
        platform=plat,
        argv=[],
        command=None,
        label="无本机审批端，只可等待",
        capability="blocked(当前平台无本机审批端)",
        missing=[f"unsupported-platform:{plat}"],
    )
