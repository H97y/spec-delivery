import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from platform_compat import expand_user_path, resolve_command, user_home

HOME = user_home()
CLAUDE = expand_user_path(os.getenv("CLAUDE_CONFIG_DIR") or HOME / ".claude")
CODEX = expand_user_path(os.getenv("CODEX_HOME") or HOME / ".codex")
SHARED = HOME / ".agents/skills"
GEMINI = HOME / ".gemini"
PUBLIC = (SHARED, CLAUDE / "skills", CODEX / "skills", GEMINI / "skills")
GRILL = HOME / ".local/share/spec-delivery/grilling/SKILL.md"
MARKET = "superpowers@superpowers-marketplace"
CORE = (
    "executing-plans",
    "subagent-driven-development",
    "test-driven-development",
    "systematic-debugging",
    "verification-before-completion",
    "requesting-code-review",
)


def need(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


# 先固定 JSON 键顺序与分隔符，让两个客户端对相同输入得到相同摘要。列表顺序仍有意义。
def signature(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


# 调用方逐项传参，不让 shell 解释变更 ID 或路径。保留原始字节供 Git 二进制差异计算。
# 关闭 OpenSpec 遥测与更新检查，失败时只回传有限长度的诊断信息。
def run(*cmd, cwd=None):
    p = subprocess.run(
        resolve_command(cmd),
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
        env={
            **os.environ,
            "OPENSPEC_TELEMETRY": "0",
            "OPENSPEC_NO_UPDATE_CHECK": "1",
            "DO_NOT_TRACK": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
    )
    need(p.returncode == 0, f"{cmd[0]} {cmd[1]} 失败 " + p.stderr.decode(errors="replace")[:320])
    return p.stdout


# 只接受约定的简单 frontmatter 和明确的技能名。正文由 Agent 按需读取，不执行其中的命令。
def header(path, name):
    need(path.is_file(), f"找不到 {path}")
    text = path.read_text(encoding="utf-8")
    meta, sep, body = text.partition("\n---\n")
    need(
        sep
        and meta.startswith("---\n")
        and body.strip()
        and re.search(r'^name:\s*["\']?' + re.escape(name) + r'["\']?\s*$', meta, re.M),
        f"技能名或格式不匹配 {path}",
    )
    return body.strip()


# 同一主版本内允许达到下限的正式版。预发布版或跨主版本要先验证脚本接口，再调整下限。
def version(text, minimum):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:\+[^\s]+)?", text)
    need(
        m and int(m[1]) == minimum[0] and tuple(map(int, m.groups())) >= minimum,
        f"版本 {text} 不在兼容范围 {minimum[0]}.x，最低 {'.'.join(map(str, minimum))}，请先验证适配",
    )
    return text


# 两个客户端共用同一份上游文件。优先读取 Claude 用户安装记录，禁用插件不会移除缓存。
# 没有记录时仅接受唯一的 Codex 缓存候选，不能按目录名猜最新版，以免使用过期或未启用的副本。
def plugin():
    db = CLAUDE / "plugins/installed_plugins.json"
    entries = json.loads(db.read_text(encoding="utf-8"))["plugins"] if db.is_file() else {}
    for key in (MARKET, "superpowers@claude-plugins-official"):
        active = [x for x in entries.get(key, []) if x.get("scope") == "user"]
        if not active:
            continue
        need(len(active) == 1, "发现多个用户级 Superpowers 安装记录")
        p = Path(active[0]["installPath"]).resolve()
        parent = (CLAUDE / "plugins/cache" / key.split("@")[1] / "superpowers").resolve()
        need(p.parent == parent, "Claude 插件记录路径异常，请检查安装来源")
        return p, active[0]["version"], key
    locations = [
        p.parent.parent for p in (CODEX / "plugins/cache").glob("*/superpowers/*/.codex-plugin/plugin.json")
    ]
    need(len(locations) == 1, "无法唯一确定 Superpowers 版本，请核对用户安装记录或 Codex 缓存")
    return locations[0].resolve(), None, "codex"


# 交叉核对插件清单与安装记录。返回技能根目录、版本和来源，供发现策略与执行校验共同使用。
def sp_root():
    base, recorded, provider = plugin()
    manifest = base / (".codex-plugin" if provider == "codex" else ".claude-plugin") / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    need(
        data["name"] == "superpowers" and (not recorded or recorded == data["version"]),
        "插件记录与清单不一致",
    )
    return base / "skills", version(data["version"], (7, 1, 0)), provider


def grilling_status():
    """探测可选 grilling，区分缺失、格式不兼容、来源异常与可用，避免可选方法阻断核心流程。"""
    paths = [d / "grilling" / "SKILL.md" for d in PUBLIC] + [GRILL]
    for p in paths:
        if not p.exists() and not p.is_symlink():
            continue
        if p.is_symlink() and not p.exists():
            return p, "source_error", f"grilling 来源异常（悬空软链）: {p}"
        if not p.is_file():
            return p, "source_error", f"grilling 来源异常（不是普通文件）: {p}"
        try:
            header(p, "grilling")
        except (OSError, UnicodeDecodeError) as e:
            return p, "source_error", f"grilling 来源不可读: {p} ({e})"
        except ValueError as e:
            return p, "format_error", str(e)
        return p.resolve(), "ok", None
    return None, "missing", None


# 按共享目录、Claude、Codex 的顺序查找。grilling 的私有下载副本最后使用，避免抢占用户安装。
def only_native(name):
    need(re.fullmatch(r"openspec(?:-[a-z0-9-]+)?|grilling", name), "未知技能")
    if name == "grilling":
        path, status, warning = grilling_status()
        if status == "ok":
            return path
        if status == "missing":
            return None
        raise ValueError(warning)
    for p in [d / name / "SKILL.md" for d in PUBLIC]:
        if p.is_file():
            header(p, name)
            return p.resolve()
    return None


# 计算需要限制自动发现的名称集合。扫描缓存仅为覆盖发现规则，实际执行来源由 plugin 唯一决定。
# 保留普通领域技能，带 openspec- 前缀的扩展还要检查作者。grill-me 是旧发现名称。
def names(root):
    powers = {f.parent.name for f in root.glob("*/SKILL.md")} if root else set()
    for cache in (CODEX / "plugins/cache", CLAUDE / "plugins/cache"):
        for p in cache.glob("*/superpowers/*/skills/*/SKILL.md"):
            powers.add(p.parent.name)
    ordinary = {"grilling", "grill-me"}
    for d in PUBLIC:
        for f in d.glob("openspec*/SKILL.md"):
            key = f.parent.name
            # 保留同名自定义封装。
            if key == "openspec" or (
                key.startswith("openspec-")
                and re.search(
                    r"^\s+author:\s*openspec\s*$", f.read_text(encoding="utf-8").partition("\n---\n")[0], re.M
                )
            ):
                ordinary.add(key)
    for n in powers | ordinary:
        need(re.fullmatch(r"[a-z][a-z0-9-]*", n), f"技能名称异常 {n}")
    return powers, ordinary


# 把受支持的技能名解析为真实文件和正文。限定 Superpowers 路径边界，拒绝把任意路径当作技能。
def resolve(key):
    if key.startswith("superpowers:"):
        name = key.split(":", 1)[1]
        need(re.fullmatch("[a-z][a-z0-9-]*", name), "技能名非法")
        root, _, _ = sp_root()
        f = (root / name / "SKILL.md").resolve()
        need(f.is_relative_to(root.resolve()), "技能路径越界")
    else:
        name = key
        f = only_native(name)
        need(f, f"未安装 {name}，请检查来源")
    return f, header(f, name)


def plugin_absent():
    db = CLAUDE / "plugins/installed_plugins.json"
    if db.is_file():
        try:
            entries = json.loads(db.read_text(encoding="utf-8")).get("plugins", {})
        except (OSError, ValueError, TypeError, AttributeError):
            return False
        for key in (MARKET, "superpowers@claude-plugins-official"):
            if any(isinstance(x, dict) and x.get("scope") == "user" for x in entries.get(key, [])):
                return False
    return not list((CODEX / "plugins/cache").glob("*/superpowers/*/.codex-plugin/plugin.json"))


def plugin_status():
    """探测可选 Superpowers 插件；版本不兼容或缓存多份时降级为 unavailable 并保留告警。"""
    try:
        root, sp, provider = sp_root()
        return root, sp, provider, None
    except (ValueError, OSError, KeyError, TypeError) as error:
        if plugin_absent():
            return None, None, None, None
        return None, None, "unavailable", str(error)


def optional_plugin():
    root, sp, provider, _ = plugin_status()
    return root, sp, provider


def controller():
    here = Path(__file__).resolve().parent
    return signature({p.name: sha(p.read_bytes()) for p in here.iterdir() if p.suffix in {".py", ".swift"}})


def fingerprint():
    root, sp, provider = optional_plugin()
    files = {}
    for name in ("openspec", "openspec-archive-change", "openspec-sync-specs"):
        path = only_native(name)
        if path:
            files[name] = sha(path.read_bytes())
    g_path, g_status, _ = grilling_status()
    if g_status == "ok" and g_path is not None:
        files["grilling"] = sha(g_path.read_bytes())
    if root:
        for name in CORE:
            path = root / name / "SKILL.md"
            if path.is_file():
                need(path.resolve().is_relative_to(root.resolve()), "上游路径越界")
                files[name] = sha(path.read_bytes())
    return dict(
        openspec=version(run("openspec", "--version").decode().strip(), (2, 4, 2)),
        superpowers=sp,
        source=provider,
        methods=files,
        controller=controller(),
    )


def doctor():
    # 用真实 CLI 和独立样例探测行为，不解析上游脚本源码。
    result = fingerprint()
    with tempfile.TemporaryDirectory() as directory:
        trial = Path(directory).resolve()
        (trial / "openspec/changes").mkdir(parents=True)
        (trial / "openspec/config.yaml").write_text("schema: spec-driven\n", encoding="utf-8")
        run("openspec", "new", "change", "probe-delivery", cwd=trial)
        plan = json.loads(run("openspec", "status", "--change", "probe-delivery", "--json", cwd=trial))
        need(
            plan["schemaName"] == "spec-driven"
            and set(plan["artifactPaths"]) == {"proposal", "design", "specs", "tasks"},
            "规划协议不兼容",
        )
        instructions = json.loads(
            run("openspec", "instructions", "proposal", "--change", "probe-delivery", "--json", cwd=trial)
        )
        need(
            instructions["outputPath"] == "proposal.md" and instructions["template"],
            "无法取得 OpenSpec 模板",
        )
        root, _, _, warning = plugin_status()
        if warning:
            result["superpowersWarning"] = warning
        brief = root / "subagent-driven-development/scripts/task-brief" if root else None
        result["brief"] = "Superpowers 不可用，使用内置任务映射" if warning else "使用内置任务映射"
        if brief and brief.is_file() and brief.resolve().is_relative_to(root.resolve()) and shutil.which("bash"):
            sample = trial / "tasks.md"
            sample.write_text(
                "# Tasks\n\n## Global Constraints\n\nBOUND\n\n## 1. Test\n\n### Task 1.1: Alpha\n\n- [ ] 1.1 AC-01 Alpha\n\n### Task 1.2: Beta\n\n- [ ] 1.2 AC-02 Beta\n",
                encoding="utf-8",
            )
            try:
                run("bash", str(brief), str(sample), "1.1", str(trial / "brief"), cwd=trial)
                body = (trial / "brief").read_text(encoding="utf-8")
                if "BOUND" in body and "Alpha" in body and "Beta" not in body:
                    result["brief"] = "ok"
            except (ValueError, OSError, subprocess.SubprocessError):
                result["brief"] = "可选提取器不兼容，使用内置任务映射"
    result["project"] = "未在 OpenSpec 项目根，已用临时项目探测"
    if (Path.cwd() / "openspec").is_dir():
        context = json.loads(run("openspec", "list", "--json"))
        need(Path(context["root"]["path"]).resolve() == Path.cwd(), "当前 OpenSpec 根不一致")
        result["project"] = dict(root=str(Path.cwd()), active=len(context["changes"]))
    _, g_status, g_warning = grilling_status()
    if g_warning:
        result["grillingWarning"] = g_warning
    from platform_compat import approval_backend

    backend = approval_backend(Path(__file__).resolve().parent)
    has_sync = "openspec-sync-specs" in result["methods"]
    impl_cap = (
        "ok"
        if root
        else ("degraded(Superpowers 不可用，使用内置流程)" if result.get("superpowersWarning") else "ok(内置流程)")
    )
    result.update(
        platform=sys.platform,
        grilling="grilling" in result["methods"],
        grillingStatus=g_status,
        planning="ok",
        sync=has_sync,
        approval=backend["label"],
        capabilities=dict(
            planning="ok",
            implement=impl_cap,
            sync="ok" if has_sync else "blocked(缺少 openspec-sync-specs)",
            approval=backend["capability"],
            archive="ok" if has_sync else "blocked(缺少 openspec-sync-specs，预览同步指引不可用)",
        ),
        clients={
            str(p): p.is_file() and "spec-delivery:start" in p.read_text(encoding="utf-8")
            for p in (CLAUDE / "CLAUDE.md", CODEX / "AGENTS.md", GEMINI / "AGENTS.md")
        },
    )
    return result
