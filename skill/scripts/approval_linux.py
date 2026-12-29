#!/usr/bin/env python3
"""Linux 桌面独立审批队列（依赖图形会话、tkinter 与 polkit/pkexec）。不接受命令行批准参数。"""

import getpass
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval_core
from platform_compat import configure_utf8_stdio, user_home

BASE = user_home() / ".local/state/spec-delivery"
SD_SCRIPT = Path(__file__).resolve().with_name("sd.py")


def can_authenticate():
    return (
        sys.platform.startswith("linux")
        and bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
        and bool(shutil.which("pkexec"))
    )


def authenticate(reason):
    if not can_authenticate():
        raise ValueError("系统认证（polkit/pkexec）或图形会话不可用，保留原请求")
    user = getpass.getuser()
    proc = subprocess.run(
        ["pkexec", "--user", user, "/usr/bin/env", "true"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0:
        raise ValueError("认证未完成，未写决定")


def main(argv=None):
    configure_utf8_stdio()
    args = sys.argv[1:] if argv is None else list(argv)
    if args:
        if len(args) != 2 or args[0] != "--check":
            return 2
        try:
            return approval_core.run_check_mode(BASE, args[1], SD_SCRIPT, can_authenticate)
        except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if not can_authenticate():
        print("Linux 独立审批队列需要图形会话（DISPLAY/WAYLAND_DISPLAY）与 polkit（pkexec）", file=sys.stderr)
        return 1
    approval_core.run_tk_queue(BASE, SD_SCRIPT, authenticate, title="OpenSpec · Linux 审批队列")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
