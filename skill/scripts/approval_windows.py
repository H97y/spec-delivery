#!/usr/bin/env python3
"""Windows 桌面独立审批队列（依赖 tkinter 与 Windows Hello / UserConsentVerifier）。不接受命令行批准参数。"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval_core

BASE = Path.home() / ".local/state/spec-delivery"
SD_SCRIPT = Path(__file__).resolve().with_name("sd.py")

_PS_CHECK = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
    "$null = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType=WindowsRuntime]; "
    "$op = [Windows.Security.Credentials.UI.UserConsentVerifier]::CheckAvailabilityAsync(); "
    "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 })[0]; "
    "$res = $asTask.MakeGenericMethod([Windows.Security.Credentials.UI.UserConsentVerifierAvailability]).Invoke($null, @($op)).GetAwaiter().GetResult(); "
    "Write-Output $res"
)

_PS_VERIFY = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
    "$null = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType=WindowsRuntime]; "
    "$op = [Windows.Security.Credentials.UI.UserConsentVerifier]::RequestVerificationAsync($env:SD_AUTH_REASON); "
    "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 })[0]; "
    "$res = $asTask.MakeGenericMethod([Windows.Security.Credentials.UI.UserConsentVerificationResult]).Invoke($null, @($op)).GetAwaiter().GetResult(); "
    "Write-Output $res"
)


def _powershell():
    return shutil.which("pwsh") or shutil.which("powershell.exe") or shutil.which("powershell")


def can_authenticate():
    if sys.platform != "win32":
        return False
    ps = _powershell()
    if not ps:
        return False
    try:
        proc = subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", _PS_CHECK],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=30,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "Available"
    except (OSError, subprocess.SubprocessError):
        return False


def authenticate(reason):
    ps = _powershell()
    if sys.platform != "win32" or not ps:
        raise ValueError("Windows Hello 系统认证不可用，保留原请求")
    # 通过环境变量传递原因文本，杜绝命令拼接注入。
    env = {**os.environ, "SD_AUTH_REASON": reason}
    proc = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", _PS_VERIFY],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        timeout=120,
    )
    if proc.returncode != 0 or proc.stdout.strip() != "Verified":
        raise ValueError("认证未完成，未写决定")


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if args:
        if len(args) != 2 or args[0] != "--check":
            return 2
        try:
            return approval_core.run_check_mode(BASE, args[1], SD_SCRIPT, can_authenticate)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if sys.platform != "win32" or not _powershell():
        print("Windows 独立审批队列需要 Windows Hello（PowerShell / WinRT）", file=sys.stderr)
        return 1
    approval_core.run_tk_queue(BASE, SD_SCRIPT, authenticate, title="OpenSpec · Windows 审批队列")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
