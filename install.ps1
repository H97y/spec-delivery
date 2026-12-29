# Windows PowerShell 安装与单项目挂载入口（PowerShell 5.1+ / 7+）。
# 自动探测 Python 3.9+（py -3 -> python3 -> python），严格校验参数且拒绝静默全局安装。
$ErrorActionPreference = "Stop"

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$ManagePy = Join-Path $Here "manage.py"

function Show-Help {
    Write-Output @"
新交付默认自动质量检查。仅需独立审批时使用 SD new ID --approval-mode strict。
用法：
  .\install.ps1                                        交互式选择客户端或单项目
  .\install.ps1 --clients <LIST> [--offline] [--dry-run]
                                                       按需配置 claude,codex,antigravity 或 all
  .\install.ps1 --project <目标项目路径> [--dry-run]   挂载 skill/ 到单个项目（无软链权限时回退 NTFS 联接）
  .\install.ps1 --list | --check | --rollback | --update-grilling [--offline] [--dry-run]
  .\install.ps1 -h | --help                            显示帮助并退出（不修改任何文件）
"@
}

function Fail-Arg([string]$Message) {
    [Console]::Error.WriteLine($Message)
    exit 2
}

function Find-Python {
    $candidates = @(
        @{ Exe = "py"; Prefix = @("-3") },
        @{ Exe = "python3"; Prefix = @() },
        @{ Exe = "python"; Prefix = @() }
    )
    foreach ($c in $candidates) {
        $cmd = Get-Command $c.Exe -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $probeArgs = @($c.Prefix + @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"))
        try {
            & $c.Exe @probeArgs *> $null
            if ($LASTEXITCODE -eq 0) {
                return $c
            }
        } catch {
            continue
        }
    }
    [Console]::Error.WriteLine("未找到可用的 Python 3.9+（已探测 py -3、python3 与 python）")
    exit 1
}

function Parse-Multi([string]$Raw) {
    $mappedList = New-Object System.Collections.Generic.List[string]
    foreach ($part in ($Raw -split ",")) {
        $tok = ($part.Trim().ToLowerInvariant() -replace "\s+", "")
        if (-not $tok) { continue }
        switch ($tok) {
            { $_ -in @("1", "claude") } { $m = "claude" }
            { $_ -in @("2", "codex") } { $m = "codex" }
            { $_ -in @("3", "antigravity", "gemini") } { $m = "antigravity" }
            default { Fail-Arg "未知选项: $tok" }
        }
        if (-not $mappedList.Contains($m)) {
            $mappedList.Add($m)
        }
    }
    if ($mappedList.Count -eq 0) { Fail-Arg "未选择任何客户端" }
    return ($mappedList -join ",")
}

$action = ""
$clients = ""
$projectPath = ""
$hasDryRun = $false
$hasOffline = $false
$hasClients = $false
$hasProject = $false

function Set-Action([string]$NewAction) {
    if ($script:action -ne "") {
        Fail-Arg "参数冲突或重复：已指定 --$($script:action)，不能再指定 --$NewAction"
    }
    $script:action = $NewAction
}

$i = 0
while ($i -lt $args.Count) {
    $arg = [string]$args[$i]
    switch -Regex ($arg) {
        '^(-h|--help)$' {
            Show-Help
            exit 0
        }
        '^(--project|--link-project)$' {
            if ($i + 1 -ge $args.Count) { Fail-Arg "用法: .\install.ps1 $arg <目标项目路径> [--dry-run]" }
            $val = [string]$args[$i + 1]
            if ($val -in @("-h", "--help")) { Show-Help; exit 0 }
            if (-not $val -or $val.StartsWith("-")) { Fail-Arg "$arg 缺少有效项目路径: $val" }
            if ($hasProject) { Fail-Arg "不能重复指定 --project / --link-project" }
            Set-Action "link-project"
            $hasProject = $true
            $projectPath = $val
            $i += 2
            continue
        }
        '^(--project|--link-project)=(.*)$' {
            $val = $Matches[2]
            if (-not $val -or $val.StartsWith("-")) { Fail-Arg "$arg 项目路径无效: $val" }
            if ($hasProject) { Fail-Arg "不能重复指定 --project / --link-project" }
            Set-Action "link-project"
            $hasProject = $true
            $projectPath = $val
            $i += 1
            continue
        }
        '^--clients$' {
            if ($i + 1 -ge $args.Count) { Fail-Arg "用法: .\install.ps1 --clients <LIST>" }
            $val = [string]$args[$i + 1]
            if ($val -in @("-h", "--help")) { Show-Help; exit 0 }
            if (-not $val -or $val.StartsWith("-")) { Fail-Arg "--clients 缺少有效值: $val" }
            if ($hasClients) { Fail-Arg "不能重复指定 --clients" }
            $hasClients = $true
            $clients = $val
            $i += 2
            continue
        }
        '^--clients=(.*)$' {
            $val = $Matches[1]
            if (-not $val -or $val.StartsWith("-")) { Fail-Arg "--clients 值无效: $val" }
            if ($hasClients) { Fail-Arg "不能重复指定 --clients" }
            $hasClients = $true
            $clients = $val
            $i += 1
            continue
        }
        '^--sync$' { Set-Action "sync"; $i += 1; continue }
        '^--list$' { Set-Action "list"; $i += 1; continue }
        '^--check$' { Set-Action "check"; $i += 1; continue }
        '^--rollback$' { Set-Action "rollback"; $i += 1; continue }
        '^--update-grilling$' { Set-Action "update-grilling"; $i += 1; continue }
        '^--dry-run$' {
            if ($hasDryRun) { Fail-Arg "不能重复指定 --dry-run" }
            $hasDryRun = $true
            $i += 1
            continue
        }
        '^--offline$' {
            if ($hasOffline) { Fail-Arg "不能重复指定 --offline" }
            $hasOffline = $true
            $i += 1
            continue
        }
        default {
            Fail-Arg "未知参数: $arg（运行 .\install.ps1 --help 查看用法）"
        }
    }
}

if ($hasDryRun -and $action -in @("sync", "list", "check", "rollback")) {
    Fail-Arg "--dry-run 不能与 --$action 同时使用"
}

$py = Find-Python
function Invoke-Manage([string[]]$ManageArgs) {
    $prevUtf8 = $env:PYTHONUTF8
    $env:PYTHONUTF8 = "1"
    try {
        $fullArgs = @($py.Prefix + @("-B", $ManagePy) + $ManageArgs)
        & $py.Exe @fullArgs
        $code = $LASTEXITCODE
    } finally {
        if ($null -eq $prevUtf8) {
            Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
        } else {
            $env:PYTHONUTF8 = $prevUtf8
        }
    }
    exit $code
}

if ($hasProject) {
    if ($hasClients) { Fail-Arg "--project 不能与 --clients 同时使用" }
    if ($hasOffline) { Fail-Arg "--project 不支持与 --offline 组合" }
    $mArgs = @("--link-project", $projectPath)
    if ($hasDryRun) { $mArgs += "--dry-run" }
    Invoke-Manage $mArgs
}

if ($action -eq "update-grilling") {
    if ($hasClients) { Fail-Arg "--update-grilling 只更新私有 grilling 副本，不能与 --clients 同时使用" }
    if ($hasOffline) { Fail-Arg "--update-grilling 不能与 --offline 同时使用" }
    $mArgs = @("--update-grilling")
    if ($hasDryRun) { $mArgs += "--dry-run" }
    Invoke-Manage $mArgs
}

if ($action -in @("list", "check", "rollback")) {
    $mArgs = @("--$action")
    if ($hasClients) { $mArgs += @("--clients", $clients) }
    if ($hasOffline) { $mArgs += "--offline" }
    Invoke-Manage $mArgs
}

if ($hasClients) {
    $mArgs = @($(if ($hasDryRun) { "--dry-run" } else { "--sync" }), "--clients", $clients)
    if ($hasOffline) { $mArgs += "--offline" }
    Invoke-Manage $mArgs
}

if ([Console]::IsInputRedirected) {
    [Console]::Error.WriteLine("未指定目标客户端，已拒绝静默全局安装。请使用 .\install.ps1 --clients <LIST> 或 --project <PATH>。")
    exit 2
}

Write-Output "请选择要安装/配置的 Agent（不会修改未选中的客户端）："
Write-Output "  1) 仅 Claude Code"
Write-Output "  2) 仅 Codex"
Write-Output "  3) 仅 Antigravity"
Write-Output "  4) 多选客户端（例如输入 1,2 或 claude,codex）"
Write-Output "  5) 全部客户端（Claude Code + Codex + Antigravity）"
Write-Output "  6) 仅挂载到单个项目（不修改任何全局客户端配置）"
Write-Output "  0) 取消"
$choice = Read-Host "输入编号 [0-6]"

$selected = ""
switch ($choice) {
    "1" { $selected = "claude" }
    "2" { $selected = "codex" }
    "3" { $selected = "antigravity" }
    "4" {
        $rawMulti = Read-Host "请输入编号或名称（逗号分隔，如 1,2 或 codex,antigravity）"
        $selected = Parse-Multi $rawMulti
    }
    "5" { $selected = "all" }
    "6" {
        $proj = Read-Host "请输入目标项目路径"
        if (-not $proj) { Fail-Arg "项目路径不能为空" }
        $mArgs = @("--link-project", $proj)
        if ($hasDryRun) { $mArgs += "--dry-run" }
        Invoke-Manage $mArgs
    }
    { $_ -in @("0", "") } {
        Write-Output "已取消，未修改任何文件。"
        exit 0
    }
    default { Fail-Arg "无效选择: $choice" }
}

$mArgs = @($(if ($hasDryRun) { "--dry-run" } else { "--sync" }), "--clients", $selected)
if ($hasOffline) { $mArgs += "--offline" }
Invoke-Manage $mArgs
