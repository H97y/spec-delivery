"""通过独立 HOME、一次性 Git 仓库和真实 OpenSpec CLI 检查交付协议。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
SD = SOURCE / "skill/scripts/sd.py"
NAME = "sample-message"
ARTIFACTS = {
    "proposal.md": "## Why\n\n需要显示消息。\n\n## What Changes\n\n- 新增消息\n\n## Capabilities\n\n### New Capabilities\n- "
    + "`notice`"
    + ": 消息展示\n\n## Impact\n\n只改提示。\n",
    "design.md": "## Decisions\n\n显示静态文字。\n",
    "specs/notice/spec.md": "## ADDED Requirements\n\n### Requirement: 显示消息\n\n系统 SHALL 展示通知。\n\n#### Scenario: 首页提醒\n- **WHEN** 用户访问首页\n- **THEN** 显示通知\n",
    "tasks.md": "# Tasks\n\n## Global Constraints\n\n- AC-01 | notice | 显示消息 | 首页提醒\n\n## 1. 提醒\n\n### Task 1.1: 验证提示\n\n- [ ] 1.1 AC-01 显示通知，运行测试验证。\n",
}
MAIN = (
    "# 通知\n\n## Purpose\n\n为访问首页的用户展示重要消息并告知当前状态。用户首次进入首页或刷新页面时都应当看到消息，确保无需跳转即可获知该通知的主要内容和相关提示。\n\n"
    + ARTIFACTS["specs/notice/spec.md"].replace("ADDED ", "")
)
PASS = [
    sys.executable,
    "-c",
    'from pathlib import Path; assert Path("page.txt").read_text()=="显示通知"; print("首页提醒通过")',
]

ARTIFACTS["tasks.md"] += "- Verify: " + json.dumps(dict(command=PASS)) + "\n"


def put(path, text):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(text)


class Delivery(unittest.TestCase):
    strict_by_default = True

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.sd = SD
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "SD_SESSION": "claude",
            "OPENSPEC_TELEMETRY": "0",
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "CODEX_HOME": str(self.home / ".codex"),
            "DO_NOT_TRACK": "1",
            "OPENSPEC_NO_UPDATE_CHECK": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in (
            "GIT_DIR",
            "GIT_INDEX_FILE",
            "GIT_WORK_TREE",
            "GIT_CONFIG_GLOBAL",
            "PYTHONPATH",
            "CODEX_THREAD_ID",
            "CLAUDE_SESSION_ID",
            "CLAUDE_CODE_SESSION_ID",
            "CLAUDECODE",
            "ANTIGRAVITY_CONVERSATION_ID",
            "ANTIGRAVITY_AGENT",
            "SD_CLIENT",
        ):
            self.env.pop(name, None)
        self.directory = self.repo / "openspec/changes" / NAME
        self.store = self.home / ".local/state/spec-delivery"
        self.git("init", "-q", "-b", "feat/example")
        self.git("config", "user.name", "隔离验证")
        self.git("config", "user.email", "fixture@example.invalid")
        put(self.repo / "openspec/config.yaml", "schema: spec-driven\n")
        put(self.repo / ".gitignore", "target/\n.superpowers/\n")
        put(self.repo / "page.txt", "首页")
        self.git("add", ".")
        self.git("commit", "-qm", "测试基线")

    def execute(self, *args, ok=True):
        p = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=90)
        self.assertEqual(p.returncode == 0, ok, (args, p.stdout[-500:], p.stderr[-500:]))
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout if ok else p.stderr

    def git(self, *args):
        return self.execute("git", *args).strip()

    def call(self, action, *args, ok=True):
        # 原回归覆盖独立认证协议，新默认路径由 test_quality.py 验证。
        if action == "new" and self.strict_by_default and "--approval-mode" not in args:
            args = (*args, "--approval-mode", "strict")
        data = self.execute(sys.executable, "-I", self.sd, action, NAME, *args, ok=ok)
        return json.loads(data) if ok else data

    def plan(self, *args):
        self.call("new", *args)
        remaining = dict(ARTIFACTS)
        while remaining:
            info = self.call("plan")
            path = next(
                path for path in remaining if path.split(".")[0].split("/")[0] == info["artifactId"]
            )
            content = remaining.pop(path)
            self.assertEqual(info["artifactId"], path.split(".")[0].split("/")[0])
            put(self.directory / path, content)

    def decide(self, req, decision="approved", note="已核对隔离样例日志"):
        # 仅测试夹具代替外部审批服务。拒绝向临时 HOME 以外写入，不安装到技能。
        self.assertTrue(self.store.resolve().is_relative_to(self.base))
        self.assertEqual(req["root"], str(self.repo))
        put(
            self.store / "authority" / (req["request"] + ".json"),
            json.dumps(dict(request=req, decision=decision, note=note)),
        )

    def begin(self, *args):
        self.plan(*args)
        a = self.call("request", "A")
        self.decide(a)
        put(self.repo / "page.txt", "显示通知")
        return a

    def review(self, num):
        package = self.call("package")
        self.assertIn("显示通知", Path(package["path"]).read_text())
        put(self.repo / "target/review.md", "已核对首页提醒场景及差异。")
        self.call(
            "review", num, "--file", "target/review.md", "--kind", "self", "--snapshot", package["snapshot"]
        )

    def verify(self):
        for num in ("1.1", "final"):
            self.call("test", num, "--", *PASS)
            self.review(num)
            if num == "1.1":
                self.call("done", num)
        preview = self.call("preview")
        self.out = Path(preview["copy"]) / "openspec/specs/notice/spec.md"
        put(self.out, MAIN)
        return self.call("request", "B")

    def test_T18_normal(self):
        previous = self.git("rev-parse", "HEAD")
        a = self.begin()
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")
        b = self.verify()
        inspect = self.call("inspect", b["request"])
        self.assertIn("显示通知", inspect["text"])
        self.decide(b)
        self.assertEqual(self.call("next")["stage"], "ACCEPTED")
        archive = self.call("archive")
        self.assertEqual(archive["stage"], "ARCHIVED")
        self.assertEqual(previous, self.git("rev-parse", "HEAD"))
        self.assertEqual((self.repo / "openspec/specs/notice/spec.md").read_text(), MAIN)
        self.execute(sys.executable, self.sd, "audit", "--change", NAME)
        self.git("add", "openspec")
        self.execute(sys.executable, self.sd, "audit", "--staged")
        self.execute(sys.executable, self.sd, "hook", "--install")
        self.execute(sys.executable, self.sd, "hook", "--install", ok=False)
        self.call("archive", ok=False)
        self.assertEqual(a["gate"], "A")

    def test_T01_T02_T03_T04_T05_T07_T15(self):
        self.plan()
        a = self.call("request", "A")
        for param in ("--approved", "--accepted"):
            self.call("request", "A", param, a["digest"], ok=False)
        self.call("test", "1.1", "--", *PASS, ok=False)
        self.call("archive", ok=False)
        self.assertEqual(self.call("request", "A")["request"], a["request"])
        self.assertIn("批准本次实施", self.call("inspect", a["request"])["text"])
        self.assertEqual(self.call("next")["stage"], "AWAITING_A")
        local = self.store / "approvals" / a["project"] / a["instance"]
        cache = local / "approvals" / (a["request"] + ".json")
        good = cache.read_text()
        state = local / "state.json"
        current = json.loads(state.read_bytes())
        put(state, json.dumps(dict(current, stage="IMPLEMENTING", approved=True)))
        self.call("test", "1.1", "--", *PASS, ok=False)
        put(state, json.dumps(current))
        for key, value in [("project", "1" * 64), ("gate", "B"), ("revision", 0)]:
            self.decide(dict(a, **{key: value}))
            self.call("package", ok=False)
        self.decide(dict(a, instance="0" * 32))
        self.call("package", ok=False)
        self.decide(a)
        put(cache, "{}")
        self.call("package", ok=False)
        put(cache, good)
        decision = self.store / "authority" / (a["request"] + ".json")
        decision.rename(self.base / "offline")
        self.call("package", ok=False)
        self.assertEqual(self.call("next")["A"], "pending")
        (self.base / "offline").rename(decision)
        self.env["TMPDIR"] = str(self.base)
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")
        self.decide(a, "revoked")
        self.call("package", ok=False)
        self.assertEqual(self.call("next")["stage"], "DRAFT")
        self.call("revise", "A")
        other = self.call("request", "A")
        self.assertNotEqual(a["request"], other["request"])
        self.decide(other, "rejected")
        self.call("test", "1.1", "--", *PASS, ok=False)

    def test_T06_T13_switch(self):
        self.begin()
        self.env["SD_SESSION"] = "codex"
        self.call("claim", ok=False)
        takeover = self.call("claim", "--request-takeover")
        self.call("package", ok=False)
        self.decide(takeover)
        self.call("claim")
        self.env["SD_SESSION"] = "claude"
        self.call("package", ok=False)
        self.call("claim", ok=False)
        self.env["SD_SESSION"] = "codex"
        self.call("release")
        self.env["SD_SESSION"] = "antigravity"
        self.call("claim")
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")

    def test_T08_T10_T12(self):
        self.plan()
        path = self.directory / "tasks.md"
        original = path.read_text()
        put(path, original.replace("验证提示", "同步主规格并归档"))
        self.call("request", "A", ok=False)
        put(path, original)
        self.decide(self.call("request", "A"))
        put(path, original.replace("[ ]", "[x]"))
        self.call("preview", ok=False)
        put(path, original)
        design = self.directory / "design.md"
        put(design, "方案变化")
        self.call("package", ok=False)
        self.assertEqual(self.call("next")["stage"], "DRAFT")
        put(design, ARTIFACTS["design.md"])
        put(self.repo / "openspec/specs/notice/spec.md", MAIN)
        self.call("package", ok=False)
        self.git("add", "openspec/specs")
        (self.repo / "openspec/specs/notice/spec.md").unlink()
        self.assertIn("暂存区", self.call("package", ok=False))
        self.execute(sys.executable, self.sd, "audit", "--staged", ok=False)

    def test_T09_T20_T25(self):
        self.begin()
        b = self.verify()
        self.call("archive", ok=False)
        self.call("request", "B", "--accepted", b["digest"], ok=False)
        self.decide(b, note="")
        self.call("archive", ok=False)
        self.decide(b)
        self.git("add", "page.txt")
        self.call("archive", ok=False)
        self.git("restore", "--staged", "page.txt")
        log = next((self.store / "approvals").glob("*/*/evidence/*.log"))
        original = log.read_text()
        put(log, "证据已替换")
        self.call("archive", ok=False)
        put(log, original)
        put(self.out, MAIN + "额外内容")
        self.call("archive", ok=False)
        put(self.out, MAIN)
        put(self.repo / "extra", "未知变动")
        self.call("archive", ok=False)
        self.assertFalse((self.repo / "openspec/specs/notice/spec.md").exists())

    def test_T11_audit(self):
        self.git("add", "page.txt")
        target = self.repo / "openspec/changes/archive/2026-12-28-pretend"
        for path, data in ARTIFACTS.items():
            put(target / path, data)
        put(self.repo / "openspec/specs/notice/spec.md", MAIN)
        self.execute("openspec", "validate", "--all", "--strict")
        self.execute(sys.executable, self.sd, "audit", ok=False)
        self.git("add", "openspec")
        self.execute(sys.executable, self.sd, "audit", "--staged", ok=False)
        base = self.git("rev-parse", "HEAD")
        self.git("commit", "-qm", "异常归档测试")
        self.execute(sys.executable, self.sd, "audit", "--since", base, ok=False)
        previous = self.git("rev-parse", "HEAD")
        put(self.repo / "notes.md", "说明")
        self.git("add", "notes.md")
        self.git("commit", "-qm", "普通说明")
        self.execute(sys.executable, self.sd, "audit", "--since", previous)
        self.execute(sys.executable, self.sd, "audit")

    def test_T14_T23_T24_T25(self):
        self.begin("--input", "target/external-input", "--generated", "build.tmp")
        self.call(
            "test",
            "1.1",
            "--",
            sys.executable,
            "-c",
            'from pathlib import Path; Path("build.tmp").write_text("产物"); Path(".superpowers/sdd").mkdir(parents=True); Path(".superpowers/sdd/test.log").write_text("日志"); print("OK")',
        )
        put(self.repo / "target/external-input", "原始")

        def run_file(name, content, ok=True, output=""):
            script = (
                'from pathlib import Path;Path("target/' + name + '").write_text(' + repr(content) + ")"
            )
            script += ";print(" + repr(output) + ")"
            return self.call(
                "test", "1.1", "--report", "target/" + name, "--", sys.executable, "-c", script, ok=ok
            )

        row = run_file(
            "test.xml",
            '<testsuite tests="1">' + "<testcase/>" * 8 + "</testsuite>",
            output="Tests run: 7, Failures: 0, Time elapsed: 1 s -- in A\nTests run: 1, Failures: 0, Time elapsed: 1 s -- in B",
        )
        self.assertEqual(row["loggedCount"], 8)
        self.assertEqual(row["count"], 8)
        self.assertTrue(row["manual"])
        self.call("test", "1.1", "--report", "target/test.xml", "--", *PASS, ok=False)
        self.call("test", "1.1", "--", sys.executable, "-c", 'print("# tests 0")', ok=False)
        row = run_file(
            "jest.json",
            json.dumps(
                {
                    "numTotalTests": 1,
                    "testResults": [{"name": "首页", "assertionResults": [{"status": "passed"}]}],
                }
            ),
        )
        self.assertEqual(row["count"], 1)
        self.assertFalse(row["manual"])
        row = run_file(
            "jest.json",
            json.dumps(
                {
                    "numTotalTests": 2,
                    "testResults": [{"name": "首页", "assertionResults": [{"status": "passed"}]}],
                }
            ),
        )
        self.assertEqual(row["count"], 1)
        self.assertTrue(row["manual"])
        run_file("zero.xml", '<testsuite tests="0"/>', ok=False)
        self.call("test", "1.1", "--", sys.executable, "-c", "pass", ok=False)
        self.call("test", "1.1", "--", sys.executable, "-c", "raise SystemExit(2)", ok=False)
        self.call(
            "test",
            "1.1",
            "--",
            sys.executable,
            "-c",
            'open("target/external-input","w").write("变动");print(1)',
            ok=False,
        )
        self.assertTrue(self.call("test", "1.1", "--", *PASS)["manual"])
        self.assertIn(
            "测试输入发生变化",
            self.call(
                "test",
                "1.1",
                "--",
                sys.executable,
                "-c",
                'open("page.txt","w").write("又变更了");print(1)',
                ok=False,
            ),
        )

    def test_T10_proof_and_order(self):
        self.begin()
        self.call("test", "final", "--", *PASS, ok=False)
        result = self.call("test", "1.1", "--", *PASS)
        self.review("1.1")
        self.call("done", "1.1")
        Path(result["log"]).unlink()
        self.assertIn("缺少证据", self.call("preview", ok=False))

    def test_T19_scope(self):
        for name in [
            "openspec/config.yaml",
            "mod/pom.xml",
            "web/package.json",
            "web/tsconfig.prod.json",
            "page.txt",
        ]:
            put(self.repo / name, "schema: spec-driven\n")
            self.call("new", "--exclude", name + "=禁止", "--target", "page.txt", ok=False)
        put(self.repo / "unrelated", "其他任务")
        self.begin("--exclude", "unrelated=原有任务")
        b = self.verify()
        page = self.call("inspect", b["request"])
        self.assertIn("unrelated", page["exclusions"])
        self.assertIn("原有任务", page["text"])
        self.decide(b)
        put(self.repo / "unrelated", "其他修改")
        self.assertEqual(self.call("next")["stage"], "ACCEPTED")
        self.decide(b, "rescope", note="unrelated")
        self.assertEqual(self.call("next")["include"], "unrelated")
        self.call("revise", "B", ok=False)
        self.call("revise", "A", ok=False)
        self.call("revise", "A", "--target", "unrelated")
        self.assertEqual(self.call("next")["stage"], "DRAFT")
        self.call("archive", ok=False)
        self.call("revise", "A", "--exclude", "openspec/config.yaml=不允许", ok=False)

    def test_T16_recovery(self):
        self.begin()
        b = self.verify()
        self.decide(b)
        # 故障注入只在测试工作区内，模拟目标写入后的进程退出。
        runner = (
            'import sys;sys.path.insert(0,sys.argv[1]);import sd,archive;sys.argv=["sd.py","archive","'
            + NAME
            + '"];orig=archive.remaining;archive.remaining=lambda s,b:sys.exit(9) if (archive.ROOT/"openspec/specs/notice/spec.md").exists() else orig(s,b);sd.main()'
        )
        self.execute(sys.executable, "-I", "-B", "-c", runner, str(self.sd.parent), ok=False)
        out = self.repo / "openspec/specs/notice/spec.md"
        before = out.stat().st_mtime_ns
        self.assertEqual(self.call("archive")["stage"], "ARCHIVED")
        self.assertEqual(before, out.stat().st_mtime_ns)

    def test_T16_moved(self):
        self.begin()
        b = self.verify()
        self.decide(b)
        runner = (
            'import sys;sys.path.insert(0,sys.argv[1]);import sd,archive;sys.argv=["sd.py","archive","'
            + NAME
            + '"];orig=archive.run;archive.run=lambda *a,**k:sys.exit(9) if "--all" in a else orig(*a,**k);sd.main()'
        )
        self.execute(sys.executable, "-I", "-B", "-c", runner, str(self.sd.parent), ok=False)
        self.assertFalse(self.directory.exists())
        unarg = json.loads(self.execute(sys.executable, "-I", self.sd, "next"))
        self.assertEqual(unarg["stage"], "ARCHIVING")
        self.assertEqual(unarg["next"], f"SD archive {NAME}")
        self.assertEqual(self.call("archive")["stage"], "ARCHIVED")
        self.call("archive", ok=False)

    def test_T13_changed_owner(self):
        self.begin()
        self.env["SD_SESSION"] = "other"
        initial = self.call("claim", "--request-takeover")
        self.call("inspect", initial["request"])
        self.env["SD_SESSION"] = "claude"
        self.call("release")
        self.env["SD_SESSION"] = "second"
        self.call("claim")
        self.decide(initial)
        self.env["SD_SESSION"] = "other"
        self.call("claim", ok=False)

    def test_T17_T21_integrity(self):
        methods = self.home / ".agents/skills/openspec/SKILL.md"
        put(methods, "---\nname: openspec\n---\n方法正文")
        self.sd = self.base / "scripts/sd.py"
        shutil.copytree(SD.parent, self.sd.parent)
        req = self.begin()
        folder = self.store / "approvals" / req["project"] / req["instance"]
        file = folder / "state.json"
        content = json.loads(file.read_text())
        put(file, json.dumps(dict(content, protocol=99)))
        self.assertIn("协议不兼容", self.call("next", ok=False))
        put(file, json.dumps(content))
        put(methods, methods.read_text() + "\n<!-- 新注释 -->")
        self.call("package")
        self.assertIn("工具探测", (folder / "events.jsonl").read_text())
        self.assertEqual(self.call("next")["A"], "approved")
        checker = self.sd.parent / "check.py"
        put(checker, checker.read_text() + "\n# 未核验的改动\n")
        self.assertIn("校验器", self.call("package", ok=False))

    def test_T22_clients(self):
        route = self.home / ".gemini/AGENTS.md"
        put(route, "其他指令\n")
        settings = self.home / ".claude/settings.json"
        user = {
            "enabledPlugins": {"superpowers@superpowers-marketplace": True},
            "skillOverrides": {"grilling": "off"},
        }
        put(settings, json.dumps(user))
        put(self.home / ".agents/skills/openspec/SKILL.md", "---\nname: openspec\n---\n上游要求自动收尾")
        manager = SOURCE / "manage.py"
        installed = self.home / ".local/share/spec-delivery/manage.py"

        def manage(path, op):
            return self.execute(sys.executable, "-B", path, op, "--offline")

        self.assertIn("客户端路由", manage(manager, "--list"))
        self.assertIn(str(route), manage(manager, "--dry-run"))
        self.assertFalse(installed.exists())
        manage(manager, "--sync")
        self.assertIn("无需写入", manage(manager, "--sync"))
        manage(installed, "--check")
        self.assertEqual(json.loads(settings.read_bytes())["enabledPlugins"], user["enabledPlugins"])
        self.assertEqual(json.loads(settings.read_bytes())["skillOverrides"]["grilling"], "off")
        self.assertTrue(route.read_text().startswith("其他指令"))
        self.sd = self.home / ".agents/skills/spec-delivery/scripts/sd.py"
        self.assertNotIn("test_delivery.py", [p.name for p in self.sd.parents[1].rglob("*")])
        self.assertFalse((self.store / "authority").exists())
        self.assertTrue(
            all(json.loads(self.execute(sys.executable, self.sd, "doctor"))["clients"].values())
        )
        for client in ("claude", "codex", "antigravity"):
            self.env["SD_CLIENT"] = client
            read = self.execute(sys.executable, self.sd, "read", "openspec")
            self.assertLess(read.index("禁止擅自"), read.index("上游要求"))
            self.assertIn("SD new", self.execute(sys.executable, self.sd, "next"))
            self.execute(sys.executable, self.sd, "read", "superpowers:test-driven-development", ok=False)
        manage(installed, "--rollback")
        self.assertFalse(installed.exists())
        self.assertEqual(route.read_text(), "其他指令\n")
        self.assertEqual(json.loads(settings.read_bytes()), user)

        # 按单客户端安装：只修改 codex，不碰 claude 与 antigravity；后续 --check 沿用选择。
        only_home = self.home / "only-codex-home"
        only_home.mkdir()
        only_env = {**self.env, "HOME": str(only_home)}
        only_env.pop("CLAUDE_CONFIG_DIR", None)
        only_env.pop("CODEX_HOME", None)
        proc = subprocess.run(
            [sys.executable, "-B", str(manager), "--sync", "--clients", "codex", "--offline"],
            env=only_env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertTrue((only_home / ".codex/AGENTS.md").is_file())
        self.assertTrue((only_home / ".codex/config.toml").is_file())
        self.assertTrue((only_home / ".agents/skills/spec-delivery/scripts/sd.py").is_file())
        self.assertFalse((only_home / ".claude").exists())
        self.assertFalse((only_home / ".gemini").exists())
        chk = subprocess.run(
            [
                sys.executable,
                "-B",
                str(only_home / ".local/share/spec-delivery/manage.py"),
                "--check",
                "--offline",
            ],
            env=only_env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(chk.returncode, 0, chk.stderr + chk.stdout)
        refuse = subprocess.run(
            [str(SOURCE / "install.sh"), "--offline"],
            input="",
            env=only_env,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(refuse.returncode, 0)
        self.assertIn("拒绝静默全局安装", refuse.stderr)

        # 项目级软链挂载：幂等、不覆盖已有文件，且 SKILL.md / run.md 不硬编码全局路径。
        target = self.home / "another-project"
        target.mkdir()
        self.execute(sys.executable, "-B", manager, "--link-project", target)
        shared_link = target / ".agents/skills/spec-delivery"
        claude_link = target / ".claude/skills/spec-delivery"
        self.assertTrue(shared_link.is_symlink() and shared_link.resolve() == (SOURCE / "skill").resolve())
        self.assertTrue(claude_link.is_symlink() and claude_link.resolve() == (SOURCE / "skill").resolve())
        self.assertIn("已挂载", self.execute(sys.executable, "-B", manager, "--link-project", target))
        self.assertNotIn(
            '"$HOME/.agents/skills/spec-delivery/scripts/sd.py"', (SOURCE / "skill/SKILL.md").read_text()
        )
        self.assertNotIn(
            '"$HOME/.agents/skills/spec-delivery/scripts/Approval.swift"',
            (SOURCE / "skill/references/run.md").read_text(),
        )
        blocked = self.home / "blocked-project"
        put(blocked / ".agents/skills/spec-delivery/SKILL.md", "existing")
        self.assertIn(
            "保留已有", self.execute(sys.executable, "-B", manager, "--link-project", blocked, ok=False)
        )

    def test_T14_requirements(self):
        self.plan()
        task = self.directory / "tasks.md"
        command = [
            sys.executable,
            "-c",
            'from pathlib import Path;p=Path("target");p.mkdir(exist_ok=True);(p/"result.xml").write_text(Path("target/input.xml").read_text())',
        ]
        report = "target/result.xml"
        rule = dict(command=command, classes=["demo.Test"], reports=[report], timezone="UTC")
        put(task, task.read_text().split("- Verify: ")[0] + "- Verify: " + json.dumps(rule) + "\n")
        self.decide(self.call("request", "A"))
        put(self.repo / "page.txt", "显示通知")
        for zone, cls in [("UTC", "demo.Other"), ("Asia/Shanghai", "demo.Test"), ("UTC", "demo.Test")]:
            put(self.repo / "target/input.xml", f'<testsuite><testcase classname="{cls}"/></testsuite>')
            self.call("test", "1.1", "--report", report, "--timezone", zone, "--", *command)
            self.review("1.1")
            self.call("done", "1.1", ok=cls == "demo.Test" and zone == "UTC")

    def test_regression_planning_scope_and_session(self):
        # Item 11d-1: 无参数运行 manage.py 存在差异时应提示仅预览，而非检查通过。
        put(self.home / ".gemini/AGENTS.md", "初始路由\n")
        preview_out = self.execute(sys.executable, "-B", SOURCE / "manage.py", "--offline")
        self.assertIn("仅预览，未改文件", preview_out)
        self.assertNotIn("检查通过", preview_out)

        # Item 10: 自动识别 ANTIGRAVITY_CONVERSATION_ID，且 SD next 对 owner 脱敏防抄用。
        self.env.pop("SD_SESSION", None)
        self.env["ANTIGRAVITY_CONVERSATION_ID"] = "agy-conv-secret-01"
        put(self.repo / "unrelated", "已有无关修改")
        created = self.call("new", "--exclude", "unrelated=原有任务", "--input", "target/in.txt")
        self.assertEqual(created["client"], "antigravity")
        self.assertTrue(created["owned"])
        self.assertNotEqual(created["owner"], "agy-conv-secret-01")
        self.assertTrue(created["owner"].startswith("antigravity:"))
        # Item 2 & 11a: SD new 已登记首个产物 plan，而只读 SD next 不泄露未登记 instructions。
        self.assertEqual(created["plan"]["artifactId"], "proposal")
        nxt = self.call("next")
        self.assertNotIn("instructions", nxt)
        # 直接按 SD new 返回的 plan 写 proposal.md，后续 SD plan 不死锁并推进到下一产物。
        put(self.directory / "proposal.md", ARTIFACTS["proposal.md"])
        remaining = {k: v for k, v in ARTIFACTS.items() if k != "proposal.md"}
        while remaining:
            self.assertNotIn("instructions", self.call("next"))
            info = self.call("plan")
            path = next(
                p for p in remaining if p.split(".")[0].split("/")[0] == info["artifactId"]
            )
            put(self.directory / path, remaining.pop(path))

        # Item 7a & 11c: DRAFT/revise A 增量更新范围与模式，不静默清空已有配置；--reset-scope 才整体替换。
        self.call("revise", "A", "--target", "page.txt")
        self.call("revise", "A", "--mode", "sdd")
        self.call("revise", "A", "--mode", "inline")
        a = self.call("request", "A")
        snap_a = json.loads(
            (self.store / "approvals" / a["project"] / a["instance"] / "snapshots" / (a["request"] + ".json")).read_text()
        )
        self.assertEqual(snap_a["targets"], ["page.txt"])
        self.assertEqual(snap_a["inputs"], ["target/in.txt"])
        self.assertEqual(snap_a["exclude"], {"unrelated": "原有任务"})
        self.assertEqual(snap_a["mode"], "inline")

        # 验证另一会话即使抄用 SD next 中的脱敏 owner 也无法冒充持有人。
        masked_owner = nxt["owner"]
        self.env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        self.env["SD_SESSION"] = masked_owner
        spoof = self.call("next")
        self.assertFalse(spoof["owned"])
        self.assertEqual(spoof["next"], "SD claim " + NAME)
        self.call("revise", "A", ok=False)

        # Item 7b: 变更出现规划漂移时，只读 SD read --change 仍可正常读取技能正文。
        # 同时验证 P2-1：SD_SESSION 与 ANTIGRAVITY_CONVERSATION_ID 同值不同源不得冒充持有人。
        self.env["SD_SESSION"] = "agy-conv-secret-01"
        self.assertFalse(self.call("next")["owned"])
        self.call("revise", "A", ok=False)
        self.env.pop("SD_SESSION", None)
        self.env["ANTIGRAVITY_CONVERSATION_ID"] = "agy-conv-secret-01"
        self.decide(a)
        put(self.home / ".agents/skills/openspec/SKILL.md", "---\nname: openspec\n---\n只读参考正文")
        put(self.directory / "design.md", "## Decisions\n\n临时漂移改动。\n")
        read_out = self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--change", NAME)
        self.assertIn("只读参考正文", read_out)
        self.call("revise", "A", "--reset-scope", "--target", "page.txt")
        a2 = self.call("request", "A")
        snap_a2 = json.loads(
            (self.store / "approvals" / a2["project"] / a2["instance"] / "snapshots" / (a2["request"] + ".json")).read_text()
        )
        self.assertEqual(snap_a2["inputs"], [])
        self.assertEqual(snap_a2["exclude"], {})

    def test_regression_evidence_diff_and_plugin(self):
        # Item 4: Superpowers 存在多份缓存或跨主版本 8.0.0 时降级告警，不阻断主流程。
        for ver in ("7.1.0", "8.0.0"):
            pdir = self.home / f".codex/plugins/cache/market/superpowers/{ver}"
            put(pdir / ".codex-plugin/plugin.json", json.dumps({"name": "superpowers", "version": ver}))
            put(
                pdir / "skills/test-driven-development/SKILL.md",
                "---\nname: test-driven-development\n---\nTDD",
            )
        doc = json.loads(self.execute(sys.executable, "-I", self.sd, "doctor"))
        self.assertEqual(doc["source"], "unavailable")
        self.assertIn("superpowersWarning", doc)
        self.execute(
            sys.executable, "-I", self.sd, "read", "superpowers:test-driven-development", ok=False
        )

        # 双任务修改同一文件，验证：失败/拼错命令不毒化（Item 1）、单任务真实 diff（Item 8a）、
        # 暂存不重复打印（Item 8b）、--report 无序与 final 全量套件覆盖窄命令（Item 8c）、自审自动打包（Item 11a）。
        put(
            self.repo / "test_page.py",
            "import unittest\nfrom pathlib import Path\nclass PageTest(unittest.TestCase):\n"
            "    def test_content(self):\n        self.assertIn('显示通知', Path('page.txt').read_text())\n",
        )
        self.git("add", "test_page.py")
        self.git("commit", "-qm", "添加套件")
        narrow_cmd = [sys.executable, "-m", "unittest", "test_page.py"]
        full_cmd = [sys.executable, "-m", "unittest"]
        rep_cmd = [
            sys.executable,
            "-c",
            'from pathlib import Path;p=Path("target");p.mkdir(exist_ok=True);'
            '(p/"a.xml").write_text("<testsuite><testcase classname=\\"c.A\\"/></testsuite>");'
            '(p/"b.xml").write_text("<testsuite><testcase classname=\\"c.B\\"/></testsuite>")',
        ]
        two_tasks = (
            "# Tasks\n\n## Global Constraints\n\n- AC-01 | notice | 显示消息 | 首页提醒\n\n"
            "## 1. 提醒\n\n### Task 1.1: 初版文案\n\n- [ ] 1.1 AC-01 写入初版通知。\n"
            f"- Verify: {json.dumps({'command': narrow_cmd})}\n"
            f"- Verify: {json.dumps({'command': rep_cmd, 'reports': ['target/a.xml', 'target/b.xml'], 'classes': ['c.A', 'c.B']})}\n\n"
            "### Task 1.2: 补充文案\n\n- [ ] 1.2 AC-01 追加说明并保持通过。\n"
            f"- Verify: {json.dumps({'command': narrow_cmd})}\n"
        )
        self.call("new", "--target", "page.txt")
        custom = dict(ARTIFACTS, **{"tasks.md": two_tasks})
        while custom:
            info = self.call("plan")
            path = next(p for p in custom if p.split(".")[0].split("/")[0] == info["artifactId"])
            put(self.directory / path, custom.pop(path))
        self.decide(self.call("request", "A"))

        # Task 1.1: 先故意执行失败命令与旧快照临时命令，验证不会毒化实例。
        self.call("test", "1.1", "--", sys.executable, "-c", "import sys; sys.exit(3)", ok=False)
        put(self.repo / "page.txt", "显示通知-临时")
        self.call("test", "1.1", "--", sys.executable, "-c", "print('临时探索通过')")
        put(self.repo / "page.txt", "显示通知\n第一行\n")
        self.git("add", "page.txt")
        self.call("test", "1.1", "--", *narrow_cmd)
        # 故意调换 --report 顺序
        self.call("test", "1.1", "--report", "target/b.xml", "--report", "target/a.xml", "--", *rep_cmd)
        pkg1 = self.call("package")
        diff1 = Path(pkg1["path"]).read_text()
        # 已暂存的 page.txt 在“相对批准基线的完整差异”部分只应出现一次
        base_section1 = diff1.split("相对批准基线的完整差异\n", 1)[1]
        self.assertEqual(base_section1.count("diff --git a/page.txt b/page.txt"), 1)
        put(self.repo / "target/review.md", "1.1 审查通过")
        # Item 11a: 自审省略 --snapshot（甚至在快照更新后自动重打包）
        self.call("review", "1.1", "--kind", "self", "--file", "target/review.md")
        self.call("done", "1.1")

        # Task 1.2: 再次修改同一文件，检查单任务差异无双层 ++/-+
        put(self.repo / "page.txt", "显示通知\n第一行\n第二行\n")
        self.call("test", "1.2", "--", *narrow_cmd)
        self.call("review", "1.2", "--kind", "self", "--file", "target/review.md")
        pkg2_meta = json.loads(
            next((self.store / "approvals").glob("*/*/state.json")).read_text()
        )["package"]
        diff2 = (
            next((self.store / "approvals").glob("*/*/evidence/" + pkg2_meta["id"] + ".diff"))
        ).read_text()
        task_section2 = diff2.split("相对批准基线的完整差异\n", 1)[0]
        self.assertIn("+第二行", task_section2)
        self.assertNotIn("++第二行", task_section2)
        self.assertNotIn("+第一行", task_section2)
        self.call("done", "1.2")

        # Final: 无报告的 full_cmd 不得盲目覆盖任务窄命令；补跑 narrow_cmd 与逆序报告命令后放行。
        self.call("test", "final", "--", *full_cmd)
        self.call("test", "final", "--report", "target/b.xml", "--report", "target/a.xml", "--", *rep_cmd)
        self.call("review", "final", "--kind", "self", "--file", "target/review.md")
        prev = self.call("preview")
        self.assertTrue(Path(prev["copy"]).resolve().is_relative_to(self.repo))
        put(Path(prev["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        self.call("request", "B", ok=False)
        self.call("test", "final", "--", *narrow_cmd)
        self.call("review", "final", "--kind", "self", "--file", "target/review.md")
        b = self.call("request", "B")
        self.assertEqual(b["gate"], "B")

    def test_regression_archive_audit_and_approval(self):
        # 准备既有主规格（含代码围栏内的 ## / ### 标题）与待退役嵌套能力规格。
        existing_spec = (
            "# 既有通知\n\n## Purpose\n\n保持既有通知用途说明不被篡改，满足严格校验至少五十个字符的长度要求，确保所有用户在进入首页和刷新页面时都能看到稳定可靠的提示信息与完整上下文说明。\n\n"
            "## Requirements\n\n### Requirement: 模板消息\n\n系统 SHALL 按以下模板输出：\n\n"
            "```markdown\n## 围栏内二级标题\n### Requirement: 围栏内伪需求\n```\n\n"
            "#### Scenario: 默认模板\n- **WHEN** 渲染通知\n- **THEN** 保留代码围栏内容\n"
        )
        retire_spec = (
            "# 旧版横幅\n\n## Purpose\n\n旧版横幅能力的完整用途描述文本，满足至少五十个字符的严格校验长度要求，现按业务演进计划正式下线退役并不再保留任何需求项。\n\n"
            "## Requirements\n\n### Requirement: 旧横幅展示\n\n系统 SHALL 显示旧横幅。\n\n"
            "#### Scenario: 旧首页\n- **WHEN** 打开旧版\n- **THEN** 显示横幅\n"
        )
        put(self.repo / "openspec/specs/existing/spec.md", existing_spec)
        put(self.repo / "openspec/specs/legacy/sub/spec.md", retire_spec)
        self.git("add", "openspec/specs")
        self.git("commit", "-qm", "既有主规格基线")
        baseline_commit = self.git("rev-parse", "HEAD")

        mod_delta = (
            "## MODIFIED Requirements\n\n### Requirement: 模板消息\n\n系统 SHALL 按新模板输出：\n\n"
            "```markdown\n## 围栏内二级标题\n### Requirement: 围栏内伪需求\n```\n\n"
            "#### Scenario: 默认模板\n- **WHEN** 渲染通知\n- **THEN** 输出新模板与围栏\n"
        )
        rem_delta = "## REMOVED Requirements\n\n### Requirement: 旧横幅展示\n"
        custom_artifacts = {
            "proposal.md": "## Why\n\n更新模板并下线旧横幅。\n\n## What Changes\n\n- 更新 existing\n- 退役 legacy/sub\n\n"
            "## Capabilities\n\n### Modified Capabilities\n- `existing`: 更新模板\n- `legacy/sub`: 退役旧横幅\n\n## Impact\n\n规格同步。\n",
            "design.md": "## Decisions\n\n直接替换模板并退役旧目录。\n",
            "specs/existing/spec.md": mod_delta,
            "specs/legacy/sub/spec.md": rem_delta,
            "tasks.md": "# Tasks\n\n## Global Constraints\n\n"
            "- AC-01 | existing | 模板消息 | 默认模板\n"
            "- AC-02 | legacy/sub | 旧横幅展示 | REMOVED\n\n"
            "## 1. 实施\n\n### Task 1.1: 更新页面\n\n- [ ] 1.1 AC-01 AC-02 更新通知并下线旧横幅。\n"
            + "- Verify: "
            + json.dumps(dict(command=PASS))
            + "\n",
        }
        self.call("new", "--target", "page.txt")
        meta_file = self.directory / ".openspec.yaml"
        put(meta_file, meta_file.read_text() + "retire_capabilities: true\n")
        pending = dict(custom_artifacts)
        while pending:
            info = self.call("plan")
            paths = [p for p in list(pending) if p.split(".")[0].split("/")[0] == info["artifactId"]]
            self.assertTrue(paths)
            for path in paths:
                put(self.directory / path, pending.pop(path))
        a = self.call("request", "A")
        self.decide(a)

        # Item 3d: A 获批后授权提交未勾选的中间 tasks.md 与活动变更目录。
        self.git("add", "openspec/changes/" + NAME)
        self.execute(sys.executable, "-I", self.sd, "audit", "--staged")
        self.git("commit", "-qm", "提交未勾完的中间规划产物")

        put(self.repo / "page.txt", "显示通知")
        self.call("test", "1.1", "--", *PASS)
        put(self.repo / "target/review.md", "已核对代码围栏与退役项")
        self.call("review", "1.1", "--kind", "self", "--file", "target/review.md")
        self.call("done", "1.1")
        self.call("test", "final", "--", *PASS)
        self.call("review", "final", "--kind", "self", "--file", "target/review.md")

        # Item 9 & Item 6a/6b: 预览位于工作区内；篡改既有主规格标题或 Purpose 会被拦截。
        prev = self.call("preview")
        copy_root = Path(prev["copy"])
        self.assertTrue(copy_root.resolve().is_relative_to(self.repo))
        merged_good = existing_spec.split("## Requirements\n", 1)[0] + mod_delta.replace("MODIFIED ", "")
        merged_bad_purpose = merged_good.replace("保持既有通知用途说明不被篡改", "偷偷改掉既有用途说明")
        put(copy_root / "openspec/specs/existing/spec.md", merged_bad_purpose)
        (copy_root / "openspec/specs/legacy/sub/spec.md").unlink()
        self.assertIn("标题或 Purpose 被改动", self.call("request", "B", ok=False))
        put(copy_root / "openspec/specs/existing/spec.md", merged_good)
        b = self.call("request", "B")

        # Item 5a: Approval.swift 拆分 stdout/stderr 后在失败时能透出 sd.py 的具体报错文本。
        swift_script = SOURCE / "skill/scripts/Approval.swift"
        if shutil.which("swift"):
            put(self.repo / "page.txt", "审阅前意外改动")
            err_proc = subprocess.run(
                ["swift", str(swift_script), "--check", b["request"]],
                cwd=self.repo,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertNotEqual(err_proc.returncode, 0)
            self.assertIn("交付停止", err_proc.stdout + err_proc.stderr)
            put(self.repo / "page.txt", "显示通知")

        self.decide(b)
        archived = self.call("archive")
        self.assertEqual(archived["stage"], "ARCHIVED")
        # Item 6c: 退役能力遗留的空目录 legacy/sub 与 legacy 均被递归清理，且工作区临时预览已清理。
        self.assertFalse((self.repo / "openspec/specs/legacy").exists())
        self.assertFalse(copy_root.exists())
        self.assertIn("## 围栏内二级标题", (self.repo / "openspec/specs/existing/spec.md").read_text())

        # Item 3d: 提交过中间未勾完 tasks.md 后，归档态工作区审计、暂存审计与 --since 历史审计均通过。
        self.execute(sys.executable, "-I", self.sd, "audit")
        self.git("add", "-A", "openspec", "page.txt")
        self.execute(sys.executable, "-I", self.sd, "audit", "--staged")
        self.git("commit", "-qm", "完成归档提交")
        self.execute(sys.executable, "-I", self.sd, "audit", "--since", baseline_commit)

        # Item 3a: 切到未合入该归档的兄弟分支，SD audit 与 --staged 不得跨分支误报。
        self.git("checkout", "-qb", "feat/sibling", baseline_commit)
        self.execute(sys.executable, "-I", self.sd, "audit")
        self.execute(sys.executable, "-I", self.sd, "audit", "--staged")

        # Item 3b: 在独立 worktree 完成另一项归档并合入当前分支后，主仓库 SD audit --since 能正确识别。
        wt = self.base / "wt-other"
        self.git("worktree", "add", "-q", "-b", "feat/wt", str(wt), baseline_commit)
        wt_change = "wt-notice"
        def call_wt(action, *extra):
            out = subprocess.run(
                [sys.executable, "-I", str(self.sd), action, wt_change, *extra],
                cwd=wt,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(out.returncode, 0, (action, out.stdout, out.stderr))
            return json.loads(out.stdout)

        call_wt("new", "--approval-mode", "strict", "--target", "page.txt")
        wt_files = dict(ARTIFACTS)
        while wt_files:
            info = call_wt("plan")
            path = next(p for p in wt_files if p.split(".")[0].split("/")[0] == info["artifactId"])
            put(wt / "openspec/changes" / wt_change / path, wt_files.pop(path))
        wt_a = call_wt("request", "A")
        put(
            self.store / "authority" / (wt_a["request"] + ".json"),
            json.dumps(dict(request=wt_a, decision="approved", note="ok")),
        )
        put(wt / "page.txt", "显示通知")
        for step in ("1.1", "final"):
            call_wt("test", step, "--", *PASS)
            put(wt / "target/review.md", "wt 审查通过")
            call_wt("review", step, "--kind", "self", "--file", "target/review.md")
            if step == "1.1":
                call_wt("done", step)
        wt_prev = call_wt("preview")
        put(Path(wt_prev["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        wt_b = call_wt("request", "B")
        put(
            self.store / "authority" / (wt_b["request"] + ".json"),
            json.dumps(dict(request=wt_b, decision="approved", note="已核对 wt 日志")),
        )
        call_wt("archive")
        subprocess.run(["git", "add", "-A"], cwd=wt, env=self.env, check=True)
        subprocess.run(["git", "commit", "-qm", "worktree 归档"], cwd=wt, env=self.env, check=True)
        self.git("merge", "--ff-only", "feat/wt")
        self.execute(sys.executable, "-I", self.sd, "audit", "--since", baseline_commit)
        self.execute(sys.executable, "-I", self.sd, "audit", "--change", wt_change)

        # Item 3c: 归档完成后即使历史记录被标为晚于归档时间的 revoked，全仓审计也不砖化；早于归档时间的 revoked 仍拒绝。
        put(
            self.store / "authority" / (wt_b["request"] + ".json"),
            json.dumps(dict(request=wt_b, decision="revoked", time="2099-01-01T00:00:00Z", note="")),
        )
        self.execute(sys.executable, "-I", self.sd, "audit")
        put(
            self.store / "authority" / (wt_b["request"] + ".json"),
            json.dumps(dict(request=wt_b, decision="revoked", time="2000-01-01T00:00:00Z", note="")),
        )
        self.execute(sys.executable, "-I", self.sd, "audit", ok=False)

    def _plan_change(self, change_id, artifacts, *new_args):
        data = self.execute(sys.executable, "-I", self.sd, "new", change_id, "--approval-mode", "strict", *new_args)
        json.loads(data)
        remaining = dict(artifacts)
        change_dir = self.repo / "openspec/changes" / change_id
        while remaining:
            info = json.loads(self.execute(sys.executable, "-I", self.sd, "plan", change_id))
            paths = [p for p in list(remaining) if p.split(".")[0].split("/")[0] == info["artifactId"]]
            self.assertTrue(paths)
            for path in paths:
                put(change_dir / path, remaining.pop(path))

    def _call_change(self, change_id, action, *args, ok=True):
        data = self.execute(sys.executable, "-I", self.sd, action, change_id, *args, ok=ok)
        return json.loads(data) if ok else data

    def test_review_p1_final_coverage_and_node_zero(self):
        """回归 #1 与 #7：final 无文件证明不得覆盖窄命令；明确零用例/全部跳过直接阻断。"""
        if not shutil.which("node"):
            self.skipTest("node unavailable")
        put(
            self.repo / "checks/notice.mjs",
            'import test from "node:test";\n'
            'import assert from "node:assert";\n'
            'import fs from "node:fs";\n'
            'test("NOTICE", () => { assert.equal(fs.readFileSync("page.txt","utf8").trim(), "显示通知"); });\n',
        )
        put(
            self.repo / "unrelated.test.mjs",
            'import test from "node:test";\ntest("UNRELATED", () => {});\n',
        )
        put(
            self.repo / "skip.test.mjs",
            'import test from "node:test";\ntest.skip("SKIPPED", () => {});\n',
        )
        self.git("add", "checks", "unrelated.test.mjs", "skip.test.mjs")
        self.git("commit", "-qm", "添加 Node 测试样例")
        junit_target = "target/junit.xml"
        narrow_cmd = [
            "node",
            "--test",
            "--test-reporter=junit",
            f"--test-reporter-destination={junit_target}",
            "checks/notice.mjs",
        ]
        wide_cmd = [
            "node",
            "--test",
            "--test-reporter=junit",
            f"--test-reporter-destination={junit_target}",
        ]
        arts = dict(
            ARTIFACTS,
            **{
                "tasks.md": "# Tasks\n\n## Global Constraints\n\n"
                "- AC-01 | notice | 显示消息 | 首页提醒\n\n"
                "## 1. 提醒\n\n### Task 1.1: 验证提示\n\n"
                "- [ ] 1.1 AC-01显示通知，运行测试验证。\n"
                + f"- Verify: {json.dumps({'command': narrow_cmd, 'reports': [junit_target]})}\n"
            },
        )
        self._plan_change(NAME, arts, "--target", "page.txt")
        self.decide(self.call("request", "A"))
        put(self.repo / "page.txt", "显示通知")

        # #7: 空目录运行真实 node --test（默认文本与 TAP）及全部跳过均直接报错阻断。
        empty_dir = self.repo / "target/empty-tests"
        empty_dir.mkdir(parents=True, exist_ok=True)
        for cmd in (
            ["node", "--test", "skip.test.mjs"],
            ["node", "--test", "--test-reporter=tap", "skip.test.mjs"],
        ):
            self.call("test", "1.1", "--", *cmd, ok=False)
        # 实际运行空目录 node --test（默认 spec 产出 ℹ tests 0；TAP 产出 # tests 0）
        for reporter in ((), ("--test-reporter=tap",)):
            args_list = ["node", "--test", *reporter]
            empty_err = self.call(
                "test",
                "1.1",
                "--",
                sys.executable,
                "-c",
                f"import subprocess,sys;r=subprocess.run({args_list!r},cwd={str(empty_dir)!r});sys.exit(r.returncode)",
                ok=False,
            )
            self.assertIn("明确零用例", empty_err)
        # 真实通过的 node --test 无需人工复核
        node_ok = self.call("test", "1.1", "--", "node", "--test", "unrelated.test.mjs")
        self.assertFalse(node_ok["manual"])
        self.assertEqual(node_ok["count"], 1)

        # 任务 1.1 正常通过指定文件并完成。
        self.call("test", "1.1", "--report", junit_target, "--", *narrow_cmd)
        self.review("1.1")
        self.call("done", "1.1")

        # #1 反例：破坏实现使 checks/notice.mjs 失败，final 去掉末尾文件名只跑到 unrelated.test.mjs，必须阻断 B。
        put(self.repo / "page.txt", "已损坏")
        self.call("test", "final", "--report", junit_target, "--", *wide_cmd)
        self.review("final")
        prev = self.call("preview")
        put(Path(prev["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        self.assertIn("缺少指定命令", self.call("request", "B", ok=False))
        # #9b: SD next 不应误导进入 preview/request B，而应要求补测（P2-4 紧凑接口）。
        nxt = self.call("next")
        self.assertTrue(nxt["next"].startswith(f"SD test {NAME} final"))
        self.assertGreater(nxt["evidence"]["missingCount"], 0)
        self.assertIn("nextCheck", nxt)

        # #1 正例：再验证宽命令在报告确实包含目标文件（checks/notice.test.mjs）时可以覆盖窄命令。
        put(self.repo / "page.txt", "显示通知")
        self.call("test", "final", "--report", junit_target, "--", *narrow_cmd)
        self.review("final")
        prev2 = self.call("preview")
        put(Path(prev2["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        b = self.call("request", "B")
        self.assertIn("AC-01", json.loads(
            (self.store / "approvals" / b["project"] / b["instance"] / "snapshots" / (b["request"] + ".json")).read_text()
        )["coverage"])

        # 独立验证 wide_cmd 通过 JUnit file 属性覆盖 checks/notice.test.mjs 的正例函数。
        put(
            self.repo / "checks/notice.test.mjs",
            'import test from "node:test";\n'
            'import assert from "node:assert";\n'
            'import fs from "node:fs";\n'
            'test("NOTICE_AUTO", () => { assert.equal(fs.readFileSync("page.txt","utf8").trim(), "显示通知"); });\n',
        )
        wide_junit = self.repo / "target/wide-junit.xml"
        subprocess.run(
            [
                "node",
                "--test",
                "--test-reporter=junit",
                f"--test-reporter-destination={wide_junit}",
            ],
            cwd=self.repo,
            check=True,
        )
        sys.path.insert(0, str(self.sd.parent))
        import evidence
        orig_cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            rep = evidence.count_report(wide_junit)
        finally:
            os.chdir(orig_cwd)
        self.assertIn("checks/notice.test.mjs", rep["files"])
        self.assertNotIn("checks/notice.mjs", rep["files"])
        auto_rule = {"command": wide_cmd + ["checks/notice.test.mjs"], "reports": [junit_target]}
        orig_cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            self.assertTrue(
                evidence.command_covers(wide_cmd, auto_rule["command"], auto_rule, set(), set(rep["files"]), True)
            )
            self.assertFalse(
                evidence.command_covers(wide_cmd, narrow_cmd, {"command": narrow_cmd, "reports": [junit_target]}, set(), set(rep["files"]), True)
            )
        finally:
            os.chdir(orig_cwd)

    def test_review_p1_audit_missing_spec_and_staged_receipt(self):
        """回归 #2：归档收据存在时，缺失主规格、仅暂存归档目录均必须被审计检出；后续合法更新放行。"""
        base_commit = self.git("rev-parse", "HEAD")
        self.begin()
        b = self.verify()
        self.decide(b)
        self.call("archive")

        # 仅暂存归档目录、不暂存新增主规格 -> audit --staged 失败。
        arch_dir = next((self.repo / "openspec/changes/archive").glob(f"*-{NAME}"))
        self.git("add", str(arch_dir.relative_to(self.repo)))
        self.execute(sys.executable, self.sd, "audit", "--staged", ok=False)
        # 同时暂存主规格 -> 通过。
        self.git("add", "openspec/specs/notice/spec.md")
        self.execute(sys.executable, self.sd, "audit", "--staged")
        self.git("restore", "--staged", "openspec")

        # 普通业务文件暂存不触及归档 -> 零误报通过。
        put(self.repo / "notes.md", "普通业务说明")
        self.git("add", "notes.md")
        self.execute(sys.executable, self.sd, "audit", "--staged")
        self.git("restore", "--staged", "notes.md")

        # 将未跟踪的新增主规格移出仓库，保留全部归档文件 -> 三种审计均必须失败。
        spec_path = self.repo / "openspec/specs/notice/spec.md"
        backup = self.base / "moved-notice-spec.md"
        spec_path.rename(backup)
        for extra in ((), ("--change", NAME), ("--since", base_commit)):
            self.execute(sys.executable, self.sd, "audit", *extra, ok=False)
        backup.rename(spec_path)
        self.execute(sys.executable, self.sd, "audit", "--change", NAME)

        # 提交第一笔归档后，再用第二笔已批准变更合法更新同一主规格，所有审计均通过。
        self.git("add", "openspec", "page.txt")
        self.git("commit", "-qm", "归档第一笔 notice")
        second = "update-notice"
        mod_delta = (
            "## MODIFIED Requirements\n\n### Requirement: 显示消息\n\n系统 SHALL 展示最新通知。\n\n"
            "#### Scenario: 首页提醒\n- **WHEN** 用户访问首页\n- **THEN** 显示最新通知\n"
        )
        second_arts = dict(
            ARTIFACTS,
            **{
                "proposal.md": "## Why\n\n更新消息文案。\n\n## What Changes\n\n- 更新消息\n\n"
                "## Capabilities\n\n### Modified Capabilities\n- `notice`: 更新文案\n\n## Impact\n\n仅改提示。\n",
                "specs/notice/spec.md": mod_delta,
            },
        )
        self._plan_change(second, second_arts, "--target", "page.txt")
        self.decide(self._call_change(second, "request", "A"))
        put(self.repo / "page.txt", "显示通知")
        for num in ("1.1", "final"):
            self._call_change(second, "test", num, "--", *PASS)
            pkg = self._call_change(second, "package")
            put(self.repo / "target/review2.md", "第二笔审查通过")
            self._call_change(
                second, "review", num, "--kind", "self", "--file", "target/review2.md", "--snapshot", pkg["snapshot"]
            )
            if num == "1.1":
                self._call_change(second, "done", num)
        prev2 = self._call_change(second, "preview")
        merged2 = MAIN.split("## Requirements\n", 1)[0] + mod_delta.replace("MODIFIED ", "")
        put(Path(prev2["copy"]) / "openspec/specs/notice/spec.md", merged2)
        b2 = self._call_change(second, "request", "B")
        self.decide(b2)
        self._call_change(second, "archive")

        self.execute(sys.executable, self.sd, "audit")
        self.execute(sys.executable, self.sd, "audit", "--change", NAME)
        self.execute(sys.executable, self.sd, "audit", "--change", second)
        self.git("add", "openspec")
        self.execute(sys.executable, self.sd, "audit", "--staged")
        self.git("commit", "-qm", "归档第二笔 notice")
        self.execute(sys.executable, self.sd, "audit", "--since", base_commit)

    def test_review_p1_parallel_changes_and_archiving_discovery(self):
        """回归 #3：写前全仓预检、并行变更可审计基线刷新、无参数发现 ARCHIVING 事务。"""
        # 先创建无关草稿（无增量）。
        other = "unrelated-feature"
        self._call_change(other, "new", "--target", "page.txt")

        # 另一变更完成 A、实现、B 后尝试归档 -> 应在首次写入前被预检阻断，状态不进入 ARCHIVING。
        self.begin("--target", "page.txt")
        b = self.verify()
        self.decide(b)
        err = self.call("archive", ok=False)
        self.assertIn("归档前全仓严格校验未通过", err)
        self.assertIn(other, err)
        self.assertFalse((self.repo / "openspec/specs/notice/spec.md").exists())
        self.assertTrue(self.directory.is_dir())
        self.assertEqual(self.call("next")["stage"], "ACCEPTED")

        # 补齐无关草稿使其自身合法（仍保持 DRAFT），再修订 B 后完成 notice 归档。
        draft_dir = self.repo / "openspec/changes" / other
        put(
            draft_dir / "specs/other/spec.md",
            "## ADDED Requirements\n\n### Requirement: 其他功能\n\n系统 SHALL 支持其他功能。\n\n"
            "#### Scenario: 默认\n- **WHEN** 触发\n- **THEN** 完成\n",
        )
        self.call("revise", "B")
        self.call("test", "final", "--", *PASS)
        self.review("final")
        prev_ok = self.call("preview")
        put(Path(prev_ok["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        b_ok = self.call("request", "B")
        self.decide(b_ok)

        # 真实模拟归档移动目录后在 --all 校验中断：此时处于真实 ARCHIVING 状态。
        runner = (
            'import sys;sys.path.insert(0,sys.argv[1]);import sd,archive;sys.argv=["sd.py","archive","'
            + NAME
            + '"];orig=archive.run;archive.run=lambda *a,**k:sys.exit(9) if "--all" in a else orig(*a,**k);sd.main()'
        )
        self.execute(sys.executable, "-I", "-B", "-c", runner, str(self.sd.parent), ok=False)
        self.assertFalse(self.directory.exists())
        unarg = json.loads(self.execute(sys.executable, "-I", self.sd, "next"))
        self.assertEqual(unarg["archiving"], [NAME])
        self.assertEqual(unarg["next"], f"SD archive {NAME}")
        self.assertEqual(self.call("archive")["stage"], "ARCHIVED")

        # 并行草稿查询 next 应识别 refreshable=True 并提示 --refresh-baseline。
        blocked = self._call_change(other, "next")
        self.assertTrue(blocked["blocked"])
        self.assertTrue(blocked["refreshable"])
        self.assertIn(NAME, blocked["approvedSources"])
        self.assertEqual(blocked["next"], f"SD revise {other} A --refresh-baseline")
        self._call_change(other, "revise", "A", "--refresh-baseline")
        self.assertEqual(self._call_change(other, "next")["stage"], "DRAFT")

        # 手工未批准改动主规格时，--refresh-baseline 必须拒绝。
        spec_file = self.repo / "openspec/specs/notice/spec.md"
        good_spec = spec_file.read_text()
        put(spec_file, good_spec + "\n手动篡改\n")
        self._call_change(other, "revise", "A", "--refresh-baseline", ok=False)
        put(spec_file, good_spec)

    def test_review_p1_session_precedence_and_event_redaction(self):
        """回归 #4：客户端会话变量优先于 SD_SESSION，多客户端冲突报错，对外事件脱敏不含完整 owner。"""
        self.env["SD_SESSION"] = "inherited-wrapper"
        self.env["CODEX_THREAD_ID"] = "thread-secret-alpha-01"
        created = self.call("new", "--target", "page.txt")
        self.assertEqual(created["client"], "codex")
        self.assertTrue(created["owned"])
        self.assertNotIn("thread-secret-alpha-01", json.dumps(created, ensure_ascii=False))

        # 切换 CODEX_THREAD_ID（保持继承 SD_SESSION 不变）-> 第二线程不得被视为拥有执行权。
        self.env["CODEX_THREAD_ID"] = "thread-secret-beta-02"
        second = self.call("next")
        self.assertFalse(second["owned"])
        self.call("plan", ok=False)

        # 同时设置多个客户端会话变量 -> 明确冲突诊断。
        self.env["CLAUDE_SESSION_ID"] = "claude-conflict-03"
        conflict_err = self.call("next", ok=False)
        self.assertIn("会话变量冲突", conflict_err)
        self.env.pop("CLAUDE_SESSION_ID", None)

        # 正常 release / claim 后由第三旁观会话查询 next，完整 JSON 中不得泄露任何原始持有人 ID。
        self.env["CODEX_THREAD_ID"] = "thread-secret-alpha-01"
        self.call("release")
        self.env["CODEX_THREAD_ID"] = "thread-secret-beta-02"
        claim_res = self.call("claim")
        self.assertNotIn("thread-secret-beta-02", json.dumps(claim_res, ensure_ascii=False))
        self.env["CODEX_THREAD_ID"] = "thread-observer-gamma-03"
        obs = self.call("next")
        dumped = json.dumps(obs, ensure_ascii=False)
        for secret in ("thread-secret-alpha-01", "thread-secret-beta-02", "inherited-wrapper"):
            self.assertNotIn(secret, dumped)
        self.assertNotIn("owner", obs.get("last") or {})

    def test_review_p1_installer_dry_run_and_isolated_grilling_update(self):
        """回归 #5：交互预览选择 6 不写入项目；单独 --update-grilling 只写私有副本及备份。"""
        import pty
        import select
        import time

        # #5a: 在伪终端运行 ./install.sh --dry-run --offline，选择 6 并输入临时项目。
        target_proj = self.base / "dry-run-project"
        target_proj.mkdir()
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [str(SOURCE / "install.sh"), "--dry-run", "--offline"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=self.env,
            close_fds=True,
        )
        os.close(slave)
        output = b""
        sent_choice = False
        sent_path = False
        deadline = time.time() + 15
        while time.time() < deadline:
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
                text = output.decode("utf-8", errors="replace")
                if not sent_choice and "输入编号" in text:
                    os.write(master, b"6\n")
                    sent_choice = True
                elif sent_choice and not sent_path and "目标项目路径" in text:
                    os.write(master, (str(target_proj) + "\n").encode())
                    sent_path = True
            elif proc.poll() is not None:
                break
        os.close(master)
        proc.wait(timeout=10)
        self.assertEqual(proc.returncode, 0, output.decode("utf-8", errors="replace"))
        self.assertEqual(list(target_proj.iterdir()), [])
        self.assertFalse((target_proj / ".agents").exists())
        self.assertFalse((target_proj / ".claude").exists())

        # #5b: 空 HOME 中仅运行 --update-grilling（替代 fetch_grill），只写私有副本与备份。
        g_home = self.base / "grilling-only-home"
        g_home.mkdir()
        sample_grill = "---\nname: grilling\ndescription: sample\n---\n" + ("访谈正文 " * 30) + "\n"
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); import manage; "
            f"manage.fetch_grill = lambda: {sample_grill.encode()!r}; "
            'sys.argv = ["manage.py", "--update-grilling"]; manage.main()'
        )
        g_env = {**self.env, "HOME": str(g_home)}
        g_env.pop("CLAUDE_CONFIG_DIR", None)
        g_env.pop("CODEX_HOME", None)
        g_proc = subprocess.run(
            [sys.executable, "-B", "-c", script, str(SOURCE)],
            env=g_env,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(g_proc.returncode, 0, g_proc.stdout + g_proc.stderr)
        self.assertTrue((g_home / ".local/share/spec-delivery/grilling/SKILL.md").is_file())
        self.assertFalse((g_home / ".agents").exists())
        self.assertFalse((g_home / ".claude").exists())
        self.assertFalse((g_home / ".codex").exists())
        self.assertFalse((g_home / ".local/state/spec-delivery/clients.json").exists())

    def test_review_p2_chinese_ac_mount_read_revise_grilling_and_zsh(self):
        """回归 #6, #8, #9a, #10, #11, #12。"""
        # #11: 不兼容的 grilling/SKILL.md 与悬空软链不阻断 doctor 和 new，显式 read grilling 报原始诊断。
        bad_grill = self.home / ".agents/skills/grilling/SKILL.md"
        put(bad_grill, "缺少 frontmatter 的正文")
        doc = json.loads(self.execute(sys.executable, "-I", self.sd, "doctor"))
        self.assertFalse(doc["grilling"])
        self.assertEqual(doc["grillingStatus"], "format_error")
        self.assertIn("grillingWarning", doc)
        read_grill_err = self.execute(sys.executable, "-I", self.sd, "read", "grilling", ok=False)
        self.assertIn("技能名或格式不匹配", read_grill_err)
        bad_grill.unlink()

        # #6: 中文紧邻与中文标点多编号 AC 解析一致，A/B 均完整覆盖全部场景。
        multi_spec = (
            "## ADDED Requirements\n\n### Requirement: 显示消息\n\n系统 SHALL 展示通知。\n\n"
            "#### Scenario: 首页提醒\n- **WHEN** 用户访问首页\n- **THEN** 显示通知\n\n"
            "#### Scenario: 空消息\n- **WHEN** 无新通知\n- **THEN** 不显示红点\n\n"
            "#### Scenario: 错误提示\n- **WHEN** 加载失败\n- **THEN** 显示重试\n"
        )
        multi_arts = dict(
            ARTIFACTS,
            **{
                "specs/notice/spec.md": multi_spec,
                "tasks.md": "# Tasks\n\n## Global Constraints\n\n"
                "- AC-01 | notice | 显示消息 | 首页提醒\n"
                "- AC-02 | notice | 显示消息 | 空消息\n"
                "- AC-03 | notice | 显示消息 | 错误提示\n\n"
                "## 1. 提醒\n\n### Task 1.1: 中文 AC 解析\n\n"
                "- [ ] 1.1 AC-01显示通知、AC-02：空态（AC-03）。\n"
                + f"- Verify: {json.dumps({'command': PASS})}\n",
            },
        )
        self._plan_change(NAME, multi_arts, "--target", "page.txt")
        a = self.call("request", "A")
        snap_a = json.loads(
            (self.store / "approvals" / a["project"] / a["instance"] / "snapshots" / (a["request"] + ".json")).read_text()
        )
        self.assertEqual(snap_a["requirements"]["1.1"]["scenarios"], ["AC-01", "AC-02", "AC-03"])
        self.decide(a)

        # #9a: 批准 A 后 SD read --change 应与 SD next 实时一致显示 IMPLEMENTING；漂移后明示未核实但仍可读。
        put(self.home / ".agents/skills/openspec/SKILL.md", "---\nname: openspec\n---\n方法正文")
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")
        read_live = self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--change", NAME)
        self.assertIn("当前阶段 IMPLEMENTING", read_live)
        orig_design = (self.directory / "design.md").read_text()
        put(self.directory / "design.md", orig_design + "\n漂移\n")
        read_drift = self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--change", NAME)
        self.assertIn("未核实", read_drift)
        self.assertIn("方法正文", read_drift)
        put(self.directory / "design.md", orig_design)

        # 完成任务与最终验证，进入待审 B。
        put(self.repo / "page.txt", "显示通知")
        for num in ("1.1", "final"):
            self.call("test", num, "--", *PASS)
            self.review(num)
            if num == "1.1":
                self.call("done", num)
        prev = self.call("preview")
        put(
            Path(prev["copy"]) / "openspec/specs/notice/spec.md",
            MAIN.split("## Requirements\n", 1)[0] + multi_spec.replace("ADDED ", ""),
        )
        b = self.call("request", "B")
        snap_b = json.loads(
            (self.store / "approvals" / b["project"] / b["instance"] / "snapshots" / (b["request"] + ".json")).read_text()
        )
        self.assertEqual(set(snap_b["coverage"]), {"AC-01", "AC-02", "AC-03"})

        # #10: revise B 携带范围/模式参数必须被拒绝，原请求与状态保持不变。
        rev_err = self.call("revise", "B", "--mode", "sdd", "--target", "other.txt", ok=False)
        self.assertIn(f"SD revise {NAME} A", rev_err)
        after_b = self.call("next")
        self.assertEqual(after_b["stage"], "AWAITING_B")
        self.assertEqual(after_b["request"], b["request"])

        # #8: 在普通未忽略 .agents/.claude 的干净 Git 项目上挂载并直接从挂载入口连续执行 next/new/plan。
        fresh = self.base / "fresh-mounted-project"
        fresh.mkdir()
        self.execute("git", "-C", str(fresh), "init", "-q", "-b", "feat/mount")
        self.execute("git", "-C", str(fresh), "config", "user.name", "挂载测试")
        self.execute("git", "-C", str(fresh), "config", "user.email", "mount@example.invalid")
        put(fresh / "openspec/config.yaml", "schema: spec-driven\n")
        put(fresh / "page.txt", "首页")
        self.execute("git", "-C", str(fresh), "add", ".")
        self.execute("git", "-C", str(fresh), "commit", "-qm", "init")
        self.execute(sys.executable, "-B", SOURCE / "manage.py", "--link-project", fresh)
        mounted_sd = fresh / ".agents/skills/spec-delivery/scripts/sd.py"
        self.assertEqual(
            subprocess.run(["git", "-C", str(fresh), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "",
        )
        for cmd in (["next"], ["new", "mount-demo", "--target", "page.txt"], ["plan", "mount-demo"]):
            p = subprocess.run(
                [sys.executable, "-I", "-B", str(mounted_sd), *cmd],
                cwd=fresh,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(p.returncode, 0, (cmd, p.stdout, p.stderr))

        # 伪造的同名技能软链仍应被拒绝。
        fake = self.base / "fake-mounted-project"
        fake.mkdir()
        self.execute("git", "-C", str(fake), "init", "-q", "-b", "feat/fake")
        self.execute("git", "-C", str(fake), "config", "user.name", "挂载测试")
        self.execute("git", "-C", str(fake), "config", "user.email", "mount@example.invalid")
        put(fake / "openspec/config.yaml", "schema: spec-driven\n")
        self.execute("git", "-C", str(fake), "add", ".")
        self.execute("git", "-C", str(fake), "commit", "-qm", "init")
        evil = self.base / "evil-skill"
        evil.mkdir()
        (fake / ".agents/skills").mkdir(parents=True)
        (fake / ".agents/skills/spec-delivery").symlink_to(evil)
        p_fake = subprocess.run(
            [sys.executable, "-I", "-B", str(SOURCE / "skill/scripts/sd.py"), "new", "evil-demo"],
            cwd=fake,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertNotEqual(p_fake.returncode, 0)
        self.assertIn("拒绝链接或越界路径", p_fake.stderr)

        # #12: zsh -f 下使用 README 中的 SD() 函数可执行 SD next。
        if shutil.which("zsh"):
            zsh_cmd = f'SD() {{ python3 -I -B "{self.sd}" "$@"; }}; SD next'
            z = subprocess.run(["zsh", "-f", "-c", zsh_cmd], cwd=self.repo, env=self.env, capture_output=True, text=True)
            self.assertEqual(z.returncode, 0, z.stdout + z.stderr)
            self.assertIn("AWAITING_B", z.stdout)

    def test_round2_p1_1_multibatch_runner_parsing(self):
        """二轮 P1-1：多段输出按独立批次解析，禁止后续通过覆盖前序零用例/跳过/失败；双通过标人工复核。"""
        if not shutil.which("node"):
            self.skipTest("node unavailable")
        sys.path.insert(0, str(self.sd.parent))
        import evidence

        # 单元测试：顺序反转、多 runner、ANSI、TAP、失败/跳过、多通过批次。
        ansi_zero_then_pass = "\x1b[33mℹ tests 0\nℹ suites 0\nℹ pass 0\nℹ fail 0\x1b[0m\nℹ tests 1\nℹ pass 1\nℹ fail 0\n"
        self.assertEqual(evidence.parse_runner_summary(ansi_zero_then_pass)["status"], "zero")

        pass_then_zero = "ℹ tests 2\nℹ pass 2\nℹ fail 0\nℹ tests 0\nℹ pass 0\nℹ fail 0\n"
        self.assertEqual(evidence.parse_runner_summary(pass_then_zero)["status"], "zero")

        tap_zero_then_pass = (
            "TAP version 13\n1..0\n# tests 0\n# pass 0\n# fail 0\n"
            "TAP version 13\n1..1\nok 1 - ok\n# tests 1\n# pass 1\n# fail 0\n"
        )
        self.assertEqual(evidence.parse_runner_summary(tap_zero_then_pass)["status"], "zero")

        # 单次 node TAP 输出只能算 1 批（manual=False），不得被重复计为 2 批。
        single_tap = "TAP version 13\n# Subtest: A\nok 1 - A\n1..1\n# tests 1\n# suites 0\n# pass 1\n# fail 0\n"
        s_tap = evidence.parse_runner_summary(single_tap)
        self.assertEqual(s_tap["status"], "passed")
        self.assertFalse(s_tap["manual"])

        # 多 runner：unittest 通过 + node 失败 -> failed
        multi_fail = "Ran 3 tests in 0.01s\n\nOK\nℹ tests 2\nℹ pass 1\nℹ fail 1\n"
        self.assertEqual(evidence.parse_runner_summary(multi_fail)["status"], "failed")

        # 多 runner：unittest 通过 + node 全部跳过 -> skipped
        multi_skip = "Ran 3 tests in 0.01s\n\nOK\nℹ tests 1\nℹ pass 0\nℹ fail 0\nℹ skipped 1\n"
        self.assertEqual(evidence.parse_runner_summary(multi_skip)["status"], "skipped")

        # 双通过多批次 -> manual=True（不伪造总数）
        multi_pass = "Ran 2 tests in 0.01s\n\nOK\nℹ tests 1\nℹ pass 1\nℹ fail 0\n"
        s_multi = evidence.parse_runner_summary(multi_pass)
        self.assertEqual(s_multi["status"], "multi_passed")
        self.assertTrue(s_multi["manual"])

        # 端到端真实 sh -c 双批次：空目录 node --test + other.test.mjs 必须阻断；两段独立 Verify 均通过。
        empty_dir = self.repo / "target/empty"
        empty_dir.mkdir(parents=True, exist_ok=True)
        put(self.repo / "other.test.mjs", 'import test from "node:test"; test("OTHER", () => {});\n')
        put(self.repo / "second.test.mjs", 'import test from "node:test"; test("SECOND", () => {});\n')
        self.git("add", "other.test.mjs", "second.test.mjs")
        self.git("commit", "-qm", "add node tests")
        bad_combo = ["sh", "-c", "(cd target/empty && node --test) && node --test other.test.mjs"]
        rev_combo = ["sh", "-c", "node --test other.test.mjs && (cd target/empty && node --test)"]
        both_pass = ["sh", "-c", "node --test other.test.mjs && node --test second.test.mjs"]
        v1 = ["node", "--test", "other.test.mjs"]
        v2 = ["node", "--test", "second.test.mjs"]
        junit_target = "target/junit.xml"
        combo_junit = [
            "sh",
            "-c",
            f"(cd target/empty && node --test) && node --test --test-reporter=junit --test-reporter-destination={junit_target} other.test.mjs",
        ]
        arts = dict(
            ARTIFACTS,
            **{
                "tasks.md": "# Tasks\n\n## Global Constraints\n\n"
                "- AC-01 | notice | 显示消息 | 首页提醒\n\n"
                "## 1. 提醒\n\n### Task 1.1: 多批次验证\n\n- [ ] 1.1 AC-01 显示通知。\n"
                f"- Verify: {json.dumps({'command': v1})}\n"
                f"- Verify: {json.dumps({'command': v2})}\n"
            },
        )
        self._plan_change(NAME, arts, "--target", "page.txt")
        self.decide(self.call("request", "A"))
        put(self.repo / "page.txt", "显示通知")
        self.assertIn("明确零用例", self.call("test", "1.1", "--", *bad_combo, ok=False))
        self.assertIn("明确零用例", self.call("test", "1.1", "--", *rev_combo, ok=False))
        self.assertIn("明确零用例", self.call("test", "1.1", "--report", junit_target, "--", *combo_junit, ok=False))
        # 双通过组合命令应标 manual=True，提示多段汇总关系需人工复核。
        mp = self.call("test", "1.1", "--", *both_pass)
        self.assertTrue(mp["manual"])
        self.assertIn("多段测试汇总", mp["manualReason"])
        # 两个独立 Verify 均 manual=False 且正常通过。
        r1 = self.call("test", "1.1", "--", *v1)
        r2 = self.call("test", "1.1", "--", *v2)
        self.assertFalse(r1["manual"])
        self.assertFalse(r2["manual"])
        self.review("1.1")
        self.call("done", "1.1")

    def test_round2_p1_2_archive_race_and_untouched_exit(self):
        """二轮 P1-2：归档工作树锁互斥、预检后二次核验、未落盘事务可安全退出，已落盘禁止重置。"""
        self.begin("--target", "page.txt")
        b = self.verify()
        self.decide(b)

        # 场景 A：预检返回后并发 SD new parallel-draft -> 被 worktree_lock 排他锁阻断，归档正常成功。
        race_new = self.base / "race_new.py"
        race_new.write_text(
            f"""
import os, subprocess, sys
sys.path.insert(0, {str(self.sd.parent)!r})
import sd, archive
orig = archive.preflight_all_strict
def hooked(*a, **k):
    orig(*a, **k)
    env = dict(os.environ, SD_SESSION='parallel-sess')
    r = subprocess.run([sys.executable, '-I', '-B', {str(self.sd)!r}, 'new', 'parallel-draft'], env=env, capture_output=True, text=True)
    assert r.returncode != 0, ('expected lock block', r.stdout, r.stderr)
    assert '有未结束的操作' in r.stderr, r.stderr
archive.preflight_all_strict = hooked
sys.argv = ['sd.py', 'archive', {NAME!r}]
import json
print(json.dumps(sd.main(), ensure_ascii=False))
"""
        )
        res_a = self.execute(sys.executable, "-I", "-B", str(race_new))
        self.assertEqual(json.loads(res_a)["stage"], "ARCHIVED")
        self.assertFalse((self.repo / "openspec/changes/parallel-draft").exists())

        # 场景 B、C、D 在独立仓库执行，避免与已归档 notice 冲突。
        alt = self.base / "repo-race-b"
        alt.mkdir()
        self.execute("git", "-C", str(alt), "init", "-q", "-b", "feat/race")
        self.execute("git", "-C", str(alt), "config", "user.name", "race")
        self.execute("git", "-C", str(alt), "config", "user.email", "race@example.invalid")
        put(alt / "openspec/config.yaml", "schema: spec-driven\n")
        put(alt / ".gitignore", "target/\n.superpowers/\n")
        put(alt / "page.txt", "首页")
        self.execute("git", "-C", str(alt), "add", ".")
        self.execute("git", "-C", str(alt), "commit", "-qm", "init")

        def alt_sd(action, *args, ok=True):
            p = subprocess.run(
                [sys.executable, "-I", "-B", str(self.sd), action, *args],
                cwd=alt,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(p.returncode == 0, ok, (action, args, p.stdout, p.stderr))
            return json.loads(p.stdout) if ok else p.stderr

        alt_sd("new", NAME, "--approval-mode", "strict", "--target", "page.txt")
        rem = dict(ARTIFACTS)
        while rem:
            info = alt_sd("plan", NAME)
            k = next(p for p in rem if p.split(".")[0].split("/")[0] == info["artifactId"])
            put(alt / "openspec/changes" / NAME / k, rem.pop(k))
        alt_a = alt_sd("request", NAME, "A")
        put(
            self.store / "authority" / (alt_a["request"] + ".json"),
            json.dumps(dict(request=alt_a, decision="approved", note="ok")),
        )
        put(alt / "page.txt", "显示通知")
        for step in ("1.1", "final"):
            alt_sd("test", NAME, step, "--", *PASS)
            put(alt / "target/review.md", "ok")
            alt_sd("review", NAME, step, "--kind", "self", "--file", "target/review.md")
            if step == "1.1":
                alt_sd("done", NAME, step)
        alt_prev = alt_sd("preview", NAME)
        put(Path(alt_prev["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        alt_b = alt_sd("request", NAME, "B")
        put(
            self.store / "authority" / (alt_b["request"] + ".json"),
            json.dumps(dict(request=alt_b, decision="approved", note="ok")),
        )
        race_ext = self.base / "race_ext.py"
        race_ext.write_text(
            f"""
import pathlib, sys
sys.path.insert(0, {str(self.sd.parent)!r})
import sd, archive
orig = archive.preflight_all_strict
def hooked(*a, **k):
    orig(*a, **k)
    (pathlib.Path.cwd() / 'outside-concurrent.txt').write_text('ext')
archive.preflight_all_strict = hooked
sys.argv = ['sd.py', 'archive', {NAME!r}]
try:
    sd.main()
except ValueError as e:
    sys.exit('交付停止 — ' + str(e))
"""
        )
        pe = subprocess.run([sys.executable, "-I", "-B", str(race_ext)], cwd=alt, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(pe.returncode, 0)
        self.assertIn("尚未写入任何文件", pe.stderr)
        (alt / "outside-concurrent.txt").unlink()
        self.assertEqual(alt_sd("next", NAME)["stage"], "ACCEPTED")
        self.assertFalse((alt / "openspec/specs/notice/spec.md").exists())

        # 场景 C：模拟写入 开始归档 后、零落盘前崩溃且外部改动 -> next 提示 untouchedTransaction，revise B 可安全退出。
        race_zero = self.base / "race_zero.py"
        race_zero.write_text(
            f"""
import pathlib, sys
sys.path.insert(0, {str(self.sd.parent)!r})
import sd, archive
orig = archive.remaining
def hooked(*a, **k):
    (pathlib.Path.cwd() / 'drift-before-write.txt').write_text('drift')
    sys.exit(9)
archive.remaining = hooked
sys.argv = ['sd.py', 'archive', {NAME!r}]
sd.main()
"""
        )
        subprocess.run([sys.executable, "-I", "-B", str(race_zero)], cwd=alt, env=self.env, capture_output=True, text=True)
        nxt_u = alt_sd("next", NAME)
        self.assertTrue(nxt_u["untouchedTransaction"])
        self.assertEqual(nxt_u["next"], f"SD revise {NAME} B")
        alt_sd("revise", NAME, "B")
        self.assertEqual(alt_sd("next", NAME)["stage"], "VERIFYING")
        (alt / "drift-before-write.txt").unlink()
        alt_sd("test", NAME, "final", "--", *PASS)
        alt_sd("review", NAME, "final", "--kind", "self", "--file", "target/review.md")
        alt_prev2 = alt_sd("preview", NAME)
        put(Path(alt_prev2["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        alt_b2 = alt_sd("request", NAME, "B")
        put(
            self.store / "authority" / (alt_b2["request"] + ".json"),
            json.dumps(dict(request=alt_b2, decision="approved", note="ok")),
        )

        # 场景 D：一旦已写入首份主规格后中断 -> revise B 必须严格拒绝，只能 SD archive 恢复。
        race_written = self.base / "race_written.py"
        race_written.write_text(
            f"""
import pathlib, sys
sys.path.insert(0, {str(self.sd.parent)!r})
import sd, archive
orig = archive.remaining
archive.remaining = lambda s, b: sys.exit(9) if (pathlib.Path.cwd() / 'openspec/specs/notice/spec.md').exists() else orig(s, b)
sys.argv = ['sd.py', 'archive', {NAME!r}]
sd.main()
"""
        )
        subprocess.run([sys.executable, "-I", "-B", str(race_written)], cwd=alt, env=self.env, capture_output=True, text=True)
        self.assertTrue((alt / "openspec/specs/notice/spec.md").exists())
        self.assertIn("禁止重置", alt_sd("revise", NAME, "B", ok=False))
        self.assertEqual(alt_sd("archive", NAME)["stage"], "ARCHIVED")

    def test_round2_p1_3_link_project_boundary_and_atomicity(self):
        """二轮 P1-3：拒绝符号链接父目录越界、预览与执行统一拦截非目录父路径、第二步失败原子回滚。"""
        manager = SOURCE / "manage.py"
        # 越界 .agents 软链 -> 预览与执行均拒绝，outside 零写入。
        outside = self.base / "outside-target"
        outside.mkdir()
        proj_out = self.base / "proj-symlink-parent"
        proj_out.mkdir()
        (proj_out / ".agents").symlink_to(outside)
        for extra in (("--dry-run",), ()):
            p = subprocess.run(
                [sys.executable, "-B", str(manager), "--link-project", str(proj_out), *extra],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("符号链接父目录", p.stderr)
        self.assertEqual(list(outside.iterdir()), [])

        # .claude/skills 为普通文件 -> 预览与执行均拒绝，零残留。
        proj_file = self.base / "proj-file-parent"
        proj_file.mkdir()
        self.execute("git", "-C", str(proj_file), "init", "-q", "-b", "feat/link")
        put(proj_file / ".claude/skills", "user plain file")
        for extra in (("--dry-run",), ()):
            p = subprocess.run(
                [sys.executable, "-B", str(manager), "--link-project", str(proj_file), *extra],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("父路径不是目录", p.stderr)
        self.assertFalse((proj_file / ".agents").exists())
        ex = proj_file / ".git/info/exclude"
        if ex.exists():
            self.assertNotIn("spec-delivery-project", ex.read_text())
        self.assertEqual((proj_file / ".claude/skills").read_text(), "user plain file")

        # 注入第二步 symlink 失败 -> 完整回滚第一软链、新建空目录及 .git/info/exclude。
        proj_rb = self.base / "proj-rollback space"
        proj_rb.mkdir()
        self.execute("git", "-C", str(proj_rb), "init", "-q", "-b", "feat/link")
        ex_rb = proj_rb / ".git/info/exclude"
        orig_ex = ex_rb.read_text() if ex_rb.exists() else None
        rb_script = (
            f"import pathlib, sys; sys.path.insert(0, {str(SOURCE)!r}); import manage; "
            "orig = pathlib.Path.symlink_to; count = [0]; "
            "def fail_second(self, target, target_is_directory=False): "
            "  count[0] += 1; "
            "  raise OSError('injected second link failure') if count[0] == 2 else orig(self, target, target_is_directory=target_is_directory); "
            "pathlib.Path.symlink_to = fail_second; "
            f"manage.link_project({str(proj_rb)!r})"
        )
        p_rb = subprocess.run([sys.executable, "-B", "-c", rb_script], capture_output=True, text=True)
        self.assertNotEqual(p_rb.returncode, 0)
        self.assertFalse((proj_rb / ".agents").exists())
        self.assertFalse((proj_rb / ".claude").exists())
        self.assertEqual(ex_rb.read_text() if ex_rb.exists() else None, orig_ex)

        # 正常含空格项目挂载 + 幂等。
        self.execute(sys.executable, "-B", manager, "--link-project", proj_rb)
        self.execute(sys.executable, "-B", manager, "--link-project", proj_rb)
        self.assertTrue((proj_rb / ".agents/skills/spec-delivery").is_symlink())
        self.assertTrue((proj_rb / ".claude/skills/spec-delivery").is_symlink())

    def test_round2_p1_4_install_sh_strict_args(self):
        """二轮 P1-4：sh/bash/zsh 下 install.sh 帮助零写入，未知/拼错/重复/冲突参数拒绝。"""
        installer = str(SOURCE / "install.sh")
        shells = [s for s in ("sh", "bash", "zsh") if shutil.which(s)]
        self.assertTrue(shells)
        for sh_bin in shells:
            p_help = self.base / f"inst-help-{sh_bin}"
            p_help.mkdir()
            r_help = subprocess.run([sh_bin, installer, "--project", str(p_help), "--help"], env=self.env, capture_output=True, text=True)
            self.assertEqual(r_help.returncode, 0, (sh_bin, r_help.stderr))
            self.assertEqual(list(p_help.iterdir()), [])

            p_typo = self.base / f"inst-typo-{sh_bin}"
            p_typo.mkdir()
            r_typo = subprocess.run([sh_bin, installer, "--project", str(p_typo), "--dryrun"], env=self.env, capture_output=True, text=True)
            self.assertEqual(r_typo.returncode, 2, (sh_bin, r_typo.stdout, r_typo.stderr))
            self.assertEqual(list(p_typo.iterdir()), [])

            p_dry = self.base / f"inst-dry-{sh_bin}"
            p_dry.mkdir()
            r_dry = subprocess.run([sh_bin, installer, "--project", str(p_dry), "--dry-run"], env=self.env, capture_output=True, text=True)
            self.assertEqual(r_dry.returncode, 0, (sh_bin, r_dry.stderr))
            self.assertEqual(list(p_dry.iterdir()), [])

            for bad_args in (
                ["--project", str(p_dry), "--clients", "codex"],
                ["--project", str(p_dry), "--project", str(p_dry)],
                ["--clients", "codex", "--clients", "claude"],
                ["--sync", "--dry-run"],
                ["--update-grilling", "--offline"],
                ["--unknown"],
            ):
                r_bad = subprocess.run([sh_bin, installer, *bad_args], env=self.env, capture_output=True, text=True)
                self.assertEqual(r_bad.returncode, 2, (sh_bin, bad_args, r_bad.stdout, r_bad.stderr))

    def test_round2_p2_1_session_source_isolation_and_legacy(self):
        """二轮 P2-1：会话持有人绑定来源+客户端+ID，旧无前缀记录不放宽执行权。"""
        self.env["SD_SESSION"] = "terminal-01"
        created = self.call("new", "--target", "page.txt")
        # 同值不同来源：CLAUDE_SESSION_ID=terminal-01 不得通过。
        self.env.pop("SD_SESSION", None)
        self.env["CLAUDE_SESSION_ID"] = "terminal-01"
        self.assertFalse(self.call("next")["owned"])
        self.call("plan", ok=False)
        # 即使伪造 SD_CLIENT=claude + SD_SESSION=terminal-01 也因来源类型不同（sd vs env）被拒绝。
        self.env.pop("CLAUDE_SESSION_ID", None)
        self.env["SD_SESSION"] = "terminal-01"
        self.env["SD_CLIENT"] = "claude"
        self.assertFalse(self.call("next")["owned"])
        # 恢复同源同客户端同值 -> 通过。
        self.env.pop("SD_CLIENT", None)
        self.assertTrue(self.call("next")["owned"])

        # 旧格式无前缀 owner 迁移检查：同源同客户端放行，跨客户端或 terminal 被 env 冒充拒绝。
        st_path = self.store / "approvals" / (
            next((self.store / "approvals").glob("*/*/state.json")).relative_to(self.store / "approvals")
        )
        st = json.loads(st_path.read_text())
        st["owner"] = "terminal-01"
        st["client"] = "terminal"
        put(st_path, json.dumps(st))
        self.assertTrue(self.call("next")["owned"])
        self.env.pop("SD_SESSION", None)
        self.env["CLAUDE_SESSION_ID"] = "terminal-01"
        self.assertFalse(self.call("next")["owned"])
        st["client"] = "claude"
        put(st_path, json.dumps(st))
        self.assertTrue(self.call("next")["owned"])
        self.env.pop("CLAUDE_SESSION_ID", None)
        self.env["SD_SESSION"] = "terminal-01"
        self.env["SD_CLIENT"] = "terminal"
        self.assertFalse(self.call("next")["owned"])

    def test_round2_p2_2_quoted_approval_queue(self):
        """二轮 P2-2：技能路径含空格与单引号时 next.queue 安全引用，并输出 queueArgv。"""
        weird_skill = self.base / "space new/a'b/skill"
        shutil.copytree(SOURCE / "skill", weird_skill)
        self.sd = weird_skill / "scripts/sd.py"
        self.plan("--target", "page.txt")
        a = self.call("request", "A")
        nxt = self.call("next")
        expected_swift = str(weird_skill / "scripts/Approval.swift")
        self.assertEqual(nxt["queueArgv"], ["swift", expected_swift])
        for sh_bin in [s for s in ("sh", "bash", "zsh") if shutil.which(s)]:
            p = subprocess.run(
                [sh_bin, "-c", 'eval "set -- $QUEUE"; printf "%s\\n" "$#" "$1" "$2"'],
                env={**self.env, "QUEUE": nxt["queue"]},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(p.stdout.splitlines(), ["2", "swift", expected_swift])
        if shutil.which("swift"):
            chk = subprocess.run(
                [*nxt["queueArgv"], "--check", a["request"]],
                cwd=self.repo,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

    def test_round2_p2_3_next_gate_consistency_and_archiving_owner(self):
        """二轮 P2-3：证据缺失/损坏/过期时 next 与门禁一致；多个 ARCHIVING 或非持有人不盲目建议 archive。"""
        self.begin("--target", "page.txt")
        final_log = None
        for num in ("1.1", "final"):
            res = self.call("test", num, "--", *PASS)
            self.review(num)
            if num == "1.1":
                self.call("done", num)
            else:
                final_log = Path(res["log"])
        prev = self.call("preview")
        self.out = Path(prev["copy"]) / "openspec/specs/notice/spec.md"
        # 未写合并主规格前，next 不得盲目建议 request B。
        nxt_unmerged = self.call("next")
        self.assertFalse(nxt_unmerged["previewReady"])
        self.assertNotIn("request", nxt_unmerged["next"])
        put(self.out, MAIN)
        self.assertTrue(self.call("next")["previewReady"])
        self.assertEqual(self.call("next")["next"], f"SD request {NAME} B")

        # 移走 final 日志后，next 必须识别 corrupted 并阻断，不再建议 request B。
        saved_log = self.base / "saved-final.log"
        final_log.rename(saved_log)
        nxt_bad = self.call("next")
        self.assertTrue(nxt_bad["blocked"])
        self.assertEqual(nxt_bad["evidence"]["state"], "corrupted")
        self.assertNotEqual(nxt_bad["next"], f"SD request {NAME} B")
        self.call("request", "B", ok=False)
        saved_log.rename(final_log)

        # 修改代码使现有证据过期 -> state == stale。
        put(self.repo / "page.txt", "显示通知-已变更")
        nxt_stale = self.call("next")
        self.assertEqual(nxt_stale["evidence"]["state"], "stale")
        put(self.repo / "page.txt", "显示通知")

        # ARCHIVING 非持有人查询无参数 next 不盲目建议 SD archive。
        b = self.call("request", "B")
        self.decide(b)
        other_draft = "second-draft"
        self._call_change(other_draft, "new", "--target", "page.txt")
        draft_dir = self.repo / "openspec/changes" / other_draft
        put(
            draft_dir / "specs/other/spec.md",
            "## ADDED Requirements\n\n### Requirement: 其他\n\nS SHALL x.\n\n#### Scenario: D\n- **WHEN** a\n- **THEN** b\n",
        )
        self.call("revise", "B")
        self.call("test", "final", "--", *PASS)
        self.review("final")
        pv2 = self.call("preview")
        put(Path(pv2["copy"]) / "openspec/specs/notice/spec.md", MAIN)
        b2 = self.call("request", "B")
        self.decide(b2)
        runner = (
            'import sys;sys.path.insert(0,sys.argv[1]);import sd,archive;sys.argv=["sd.py","archive","'
            + NAME
            + '"];orig=archive.run;archive.run=lambda *a,**k:sys.exit(9) if "--all" in a else orig(*a,**k);sd.main()'
        )
        self.execute(sys.executable, "-I", "-B", "-c", runner, str(self.sd.parent), ok=False)
        self.env["SD_SESSION"] = "observer-other"
        unarg_obs = json.loads(self.execute(sys.executable, "-I", self.sd, "next"))
        self.assertEqual(unarg_obs["archiving"], [NAME])
        self.assertFalse(unarg_obs["archivingOwners"][NAME]["owned"])
        self.assertEqual(unarg_obs["next"], f"SD next {NAME}")

    def test_round2_p2_4_bounded_output_and_doctor_matrix(self):
        """二轮 P2-4：250 条 Verify next 输出有界且可分页，100 KB 正文 read 有界且支持按需读取，doctor 返回分阶段能力矩阵。"""
        verifies = "\n".join(
            "- Verify: " + json.dumps({"command": ["node", "--test", f"tests/mod_{i:03d}/case_{i:03d}.test.mjs"]})
            for i in range(250)
        )
        arts = dict(
            ARTIFACTS,
            **{
                "tasks.md": "# Tasks\n\n## Global Constraints\n\n"
                "- AC-01 | notice | 显示消息 | 首页提醒\n\n"
                "## 1. 提醒\n\n### Task 1.1: 大量校验\n\n- [ ] 1.1 AC-01 显示通知。\n"
                + verifies
                + "\n"
            },
        )
        self._plan_change(NAME, arts, "--target", "page.txt")
        self.decide(self.call("request", "A"))
        raw_next = self.execute(sys.executable, "-I", self.sd, "next", NAME)
        self.assertLess(len(raw_next.encode("utf-8")), 4096)
        nxt = json.loads(raw_next)
        self.assertEqual(nxt["evidence"]["missingCount"], 250)
        self.assertEqual(nxt["nextCheck"]["command"][-1], "tests/mod_000/case_000.test.mjs")
        self.assertIn("detailsHint", nxt)
        paged = json.loads(
            self.execute(sys.executable, "-I", self.sd, "next", NAME, "--details", "--offset", "0", "--limit", "10")
        )
        self.assertEqual(len(paged["missing"]), 10)
        self.assertEqual(paged["pagination"]["totalMissing"], 250)
        self.assertTrue(paged["pagination"]["hasMore"])

        # 100,000 ASCII 字符正文：默认提示大纲与按需参数；--section / --offset / --full 均可用。
        big_body = (
            "# Big Method\n\n## Alpha Section\n\n"
            + ("A" * 50000)
            + "\n\n## Beta Target\n\nTARGET_SENTINEL\n\n"
            + ("B" * 50000)
            + "\n"
        )
        put(self.home / ".agents/skills/openspec/SKILL.md", "---\nname: openspec\n---\n" + big_body)
        raw_read = self.execute(sys.executable, "-I", self.sd, "read", "openspec")
        self.assertLess(len(raw_read.encode("utf-8")), 4096)
        self.assertIn("Alpha Section", raw_read)
        self.assertIn("--section", raw_read)
        self.assertIn("TARGET_SENTINEL", self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--section", "Beta Target"))
        sliced = self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--offset", "0", "--limit", "120")
        self.assertIn("# Big Method", sliced)
        self.assertIn("继续读取", sliced)
        full = self.execute(sys.executable, "-I", self.sd, "read", "openspec", "--full")
        self.assertGreater(len(full), 100000)

        # doctor 分阶段能力矩阵：缺少 openspec-sync-specs 时明确标 blocked。
        doc = json.loads(self.execute(sys.executable, "-I", self.sd, "doctor"))
        caps = doc["capabilities"]
        self.assertEqual(set(caps), {"planning", "implement", "sync", "approval", "archive"})
        self.assertEqual(caps["planning"], "ok")
        self.assertTrue(caps["sync"].startswith("blocked"))
        self.assertTrue(caps["archive"].startswith("blocked"))

    def test_cross_platform_python_fallback_and_installers(self):
        """跨平台解释器回退：仅含 python（无 python3）及旧版 python3 (3.8) 时自动回退到合格 python 3.9+。"""
        installer = str(SOURCE / "install.sh")
        proj = self.base / "py-fallback-proj"
        proj.mkdir()

        # 1. 仅有 python（无 python3）的隔离 PATH。
        bin_only_py = self.base / "bin-only-py"
        bin_only_py.mkdir()
        (bin_only_py / "python").symlink_to(sys.executable)
        for tool in ("sh", "bash", "zsh", "swift", "git", "dirname", "pwd", "cd", "cat", "tr", "printf", "env"):
            found = shutil.which(tool)
            if found:
                dst = bin_only_py / tool
                if not dst.exists():
                    dst.symlink_to(found)
        env_only_py = {**self.env, "PATH": str(bin_only_py)}
        for sh_bin in [s for s in ("sh", "bash", "zsh") if shutil.which(s)]:
            r = subprocess.run(
                [sh_bin, installer, "--project", str(proj), "--dry-run"],
                env=env_only_py,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, (sh_bin, r.stdout, r.stderr))
            self.assertIn("仅预览，未改文件", r.stdout)

        # Approval.swift --check 在仅有 python 时正常通过。
        if shutil.which("swift"):
            self.plan("--target", "page.txt")
            a = self.call("request", "A")
            chk = subprocess.run(
                ["swift", str(SOURCE / "skill/scripts/Approval.swift"), "--check", a["request"]],
                cwd=self.repo,
                env=env_only_py,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        # 2. python3 指向旧版本（退出 1）而 python 合格时，install.sh 跳过 python3 回退 python。
        bin_old_py3 = self.base / "bin-old-py3"
        bin_old_py3.mkdir()
        fake_py3 = bin_old_py3 / "python3"
        fake_py3.write_text("#!/bin/sh\nexit 1\n")
        fake_py3.chmod(0o755)
        (bin_old_py3 / "python").symlink_to(sys.executable)
        r2 = subprocess.run(
            ["sh", installer, "--project", str(proj), "--dry-run"],
            env={**self.env, "PATH": f"{bin_old_py3}:/usr/bin:/bin"},
            capture_output=True,
            text=True,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("仅预览，未改文件", r2.stdout)

        # 3. 两者均不合格时清晰报错退出 1。
        bin_none = self.base / "bin-none"
        bin_none.mkdir()
        fake_bad = bin_none / "python3"
        fake_bad.write_text("#!/bin/sh\nexit 1\n")
        fake_bad.chmod(0o755)
        r3 = subprocess.run(
            ["/bin/sh", installer, "--project", str(proj), "--dry-run"],
            env={**self.env, "PATH": f"{bin_none}:/nonexistent"},
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("未找到可用的 Python 3.9+", r3.stderr)

    def test_cross_platform_compat_and_approval_core(self):
        """跨平台抽象层、三端审批后端探测、approval_core 安全校验与零上下文膨胀守卫。"""
        sys.path.insert(0, str(SOURCE / "skill/scripts"))
        import approval_core
        import approval_linux
        import approval_windows
        import platform_compat

        scripts = SOURCE / "skill/scripts"
        # shell_quote_argv
        self.assertEqual(
            platform_compat.shell_quote_argv(["pwsh", "C:\\space dir\\a'b.py"], platform="win32"),
            "& 'pwsh' 'C:\\space dir\\a''b.py'",
        )
        self.assertEqual(
            platform_compat.shell_quote_argv(["swift", "/tmp/space dir/Approval.swift"], platform="darwin"),
            "swift '/tmp/space dir/Approval.swift'",
        )

        # approval_backend 覆盖 darwin / linux / win32 全部可用与缺失分支。
        self.assertTrue(
            platform_compat.approval_backend(scripts, platform="darwin", which=lambda x: "/usr/bin/swift")["supported"]
        )
        self.assertTrue(
            platform_compat.approval_backend(scripts, platform="darwin", which=lambda x: None)["capability"].startswith("blocked")
        )
        linux_ok = platform_compat.approval_backend(
            scripts, platform="linux", which=lambda x: "/usr/bin/pkexec" if x == "pkexec" else None, has_tk=True, env={"DISPLAY": ":0"}
        )
        self.assertTrue(linux_ok["supported"])
        self.assertEqual(linux_ok["capability"], "needs_manual_verify(Linux/polkit)")
        linux_no_disp = platform_compat.approval_backend(
            scripts, platform="linux", which=lambda x: "/usr/bin/pkexec" if x == "pkexec" else None, has_tk=True, env={}
        )
        self.assertFalse(linux_no_disp["supported"])
        self.assertIn("图形会话", linux_no_disp["capability"])
        linux_no_pk = platform_compat.approval_backend(
            scripts, platform="linux", which=lambda x: None, has_tk=False, env={"WAYLAND_DISPLAY": "wayland-0"}
        )
        self.assertFalse(linux_no_pk["supported"])
        self.assertIn("pkexec", linux_no_pk["capability"])
        self.assertIn("tkinter", linux_no_pk["capability"])

        win_ok = platform_compat.approval_backend(
            scripts,
            platform="win32",
            which=lambda x: "pwsh.exe" if x == "pwsh" else None,
            has_tk=True,
            win_auth_check=lambda: (True, "Available"),
        )
        self.assertTrue(win_ok["supported"])
        self.assertEqual(win_ok["capability"], "needs_manual_verify(Windows/Hello)")
        win_no_hello = platform_compat.approval_backend(
            scripts,
            platform="win32",
            which=lambda x: "pwsh.exe" if x == "pwsh" else None,
            has_tk=True,
            win_auth_check=lambda: (False, "NotConfiguredForUser"),
        )
        self.assertFalse(win_no_hello["supported"])
        self.assertEqual(win_no_hello["capability"], "blocked(Windows Hello 不可用: NotConfiguredForUser)")
        win_miss = platform_compat.approval_backend(scripts, platform="win32", which=lambda x: None, has_tk=False)
        self.assertFalse(win_miss["supported"])
        self.assertIn("PowerShell", win_miss["capability"])
        self.assertIn("tkinter", win_miss["capability"])

        # 非法参数（包括任何自批参数）必须返回 2。
        self.assertEqual(approval_linux.main(["--approved", "deadbeef"]), 2)
        self.assertEqual(approval_windows.main(["--approved", "deadbeef"]), 2)

        # approval_core 端到端安全协议测试。
        put(self.repo / "unrelated", "原有任务")
        self.plan("--target", "page.txt", "--exclude", "unrelated=原有任务")
        a = self.call("request", "A")
        entry_path = self.store / "queue" / (a["request"] + ".json")
        from unittest.mock import patch

        orig_cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            with patch.dict(os.environ, self.env, clear=True):
                self.assertEqual(approval_core.run_check_mode(self.store, a["request"], self.sd, lambda: True), 0)
                self.assertEqual(approval_core.run_check_mode(self.store, a["request"], self.sd, lambda: False), 1)
                pending, decided = approval_core.load_entries(self.store)
                self.assertEqual(len(pending), 1)
                self.assertEqual(len(decided), 0)
                first = approval_core.inspect_request(a, self.sd)
                # 非法 rescope 路径必须拒绝。
                with self.assertRaises(ValueError):
                    approval_core.validate_and_write_decision(
                        self.store, entry_path, "rescope", "bad-path", first, self.sd, lambda r: None
                    )
                # 认证期间工作区变化 -> 第二次 inspect 拦截。
                def drift_auth(_reason):
                    put(self.repo / "page.txt", "审阅期间改动")

                with self.assertRaisesRegex(ValueError, "无法核对原请求|审阅期间内容变化"):
                    approval_core.validate_and_write_decision(
                        self.store, entry_path, "approved", "ok", first, self.sd, drift_auth
                    )
                put(self.repo / "page.txt", "首页")
                # 正常通过后原子写入，且重复批准被拒绝（create_only）。
                res = approval_core.validate_and_write_decision(
                    self.store, entry_path, "approved", "ok", first, self.sd, lambda r: None
                )
                self.assertEqual(res["decision"], "approved")
                with self.assertRaises(ValueError):
                    approval_core.validate_and_write_decision(
                        self.store, entry_path, "approved", "ok", first, self.sd, lambda r: None
                    )
        finally:
            os.chdir(orig_cwd)

        # 零上下文膨胀守卫：SKILL.md 与 manage.py RULE 保持紧凑精简。
        self.assertLessEqual(len((SOURCE / "skill/SKILL.md").read_bytes()), 2048)
        manage_text = (SOURCE / "manage.py").read_text(encoding="utf-8")
        rule_block = manage_text.split('RULE = """', 1)[1].split('"""', 1)[0]
        self.assertLessEqual(len(rule_block.encode("utf-8")), 512)

    def test_windows_compat_fixes(self):
        """Windows 9 项兼容修复回归：UTF-8 编码、Hello 探测、联接回退、.cmd 解析、HOME、SKILL.md、preview 无 sync、TypeError、TZ。"""
        import ast
        import importlib
        import types
        from unittest.mock import patch

        scripts_dir = SOURCE / "skill/scripts"
        sys.path.insert(0, str(SOURCE))
        sys.path.insert(0, str(scripts_dir))
        import approval_core
        import approval_windows
        import platform_compat

        # 1. 静态检查 manage.py 与 skill/scripts/*.py 所有 read_text/write_text/subprocess.run(text=True) 均指定 encoding="utf-8"（mklink 允许 errors="replace"）。
        py_files = [SOURCE / "manage.py", *sorted(scripts_dir.glob("*.py"))]
        encoding_issues = []
        for pf in py_files:
            tree = ast.parse(pf.read_text(encoding="utf-8"), filename=str(pf))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                kws = {kw.arg: kw.value for kw in node.keywords if kw.arg}
                if isinstance(node.func, ast.Attribute) and node.func.attr in ("read_text", "write_text"):
                    enc = kws.get("encoding")
                    if not (isinstance(enc, ast.Constant) and enc.value == "utf-8"):
                        encoding_issues.append(f"{pf.name}:{node.lineno} {node.func.attr} missing encoding='utf-8'")
                if (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr == "run"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "subprocess"
                ):
                    text_kw = kws.get("text")
                    if isinstance(text_kw, ast.Constant) and text_kw.value is True:
                        enc = kws.get("encoding")
                        err = kws.get("errors")
                        has_utf8 = isinstance(enc, ast.Constant) and enc.value == "utf-8"
                        is_mklink = (
                            pf.name == "platform_compat.py"
                            and isinstance(err, ast.Constant)
                            and err.value == "replace"
                            and node.args
                            and isinstance(node.args[0], ast.List)
                            and any(isinstance(el, ast.Constant) and el.value == "mklink" for el in node.args[0].elts)
                        )
                        if not (has_utf8 or is_mklink):
                            encoding_issues.append(
                                f"{pf.name}:{node.lineno} subprocess.run(text=True) missing encoding='utf-8'"
                            )
        self.assertEqual(encoding_issues, [])

        # 2. Windows Hello 真实探测：NotConfiguredForUser / 非零退出报 blocked，Available 报 needs_manual_verify。
        def _fake_hello_not_ready(*a, **kw):
            return types.SimpleNamespace(returncode=0, stdout="NotConfiguredForUser\n", stderr="")

        def _fake_hello_error(*a, **kw):
            return types.SimpleNamespace(returncode=1, stdout="", stderr="WinRT unavailable")

        def _fake_hello_ok(*a, **kw):
            return types.SimpleNamespace(returncode=0, stdout="Available\n", stderr="")

        with patch.object(platform_compat.subprocess, "run", side_effect=_fake_hello_not_ready):
            res_nr = platform_compat.approval_backend(
                scripts_dir, platform="win32", which=lambda x: "pwsh.exe" if x == "pwsh" else None, has_tk=True
            )
            self.assertFalse(res_nr["supported"])
            self.assertIn("NotConfiguredForUser", res_nr["capability"])
        with patch.object(platform_compat.subprocess, "run", side_effect=_fake_hello_error):
            res_er = platform_compat.approval_backend(
                scripts_dir, platform="win32", which=lambda x: "pwsh.exe" if x == "pwsh" else None, has_tk=True
            )
            self.assertFalse(res_er["supported"])
            self.assertTrue(res_er["capability"].startswith("blocked"))
        with patch.object(platform_compat.subprocess, "run", side_effect=_fake_hello_ok):
            res_ok = platform_compat.approval_backend(
                scripts_dir, platform="win32", which=lambda x: "pwsh.exe" if x == "pwsh" else None, has_tk=True
            )
            self.assertTrue(res_ok["supported"])
            self.assertEqual(res_ok["capability"], "needs_manual_verify(Windows/Hello)")

        # 3. Claude 全局 LINK 在 Windows 目录联接回退时的 commit / active.json / 幂等 / rollback。
        win_home = self.base / "win-junction-home"
        win_sk = win_home / ".agents/skills/spec-delivery"
        win_sk.mkdir(parents=True)
        win_link = win_home / ".claude/skills/spec-delivery"
        win_history = win_home / ".local/state/spec-delivery"
        probe_script = self.base / "fake_doctor.py"
        probe_script.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
        manage = importlib.import_module("manage")
        rel_target = os.path.relpath(win_sk, win_link.parent)
        junction_target = "junction:" + str(win_sk.resolve())
        dummy_file = win_sk / "SKILL.md"
        dummy_bytes = b"demo"

        def _fake_create_link(dest, raw_target):
            dest_p = Path(dest)
            dest_p.parent.mkdir(parents=True, exist_ok=True)
            resolved = (dest_p.parent / raw_target).resolve() if not Path(raw_target).is_absolute() else Path(raw_target).resolve()
            dest_p.symlink_to(resolved, target_is_directory=True)
            return "junction:" + str(resolved)

        with (
            patch.object(manage, "HOME", win_home),
            patch.object(manage, "SK", win_sk),
            patch.object(manage, "LINK", win_link),
            patch.object(manage, "HISTORY", win_history),
            patch.object(manage, "create_dir_link", side_effect=_fake_create_link),
            patch.object(manage, "is_junction", side_effect=lambda p: Path(p) == win_link and win_link.is_symlink()),
        ):
            manage.commit(
                [(dummy_file, None, dummy_bytes), (win_link, None, "link:" + rel_target)],
                check_link=True,
                doctor_script=probe_script,
            )
            manifests = manage.journal()
            self.assertEqual(len(manifests), 1)
            meta = json.loads(manifests[0].read_text(encoding="utf-8"))
            link_rec = next(r for r in meta if Path(r["path"]) == win_link)
            self.assertEqual(link_rec["new"], junction_target)
            # 幂等复核：readback 返回 junction:，与 active.json 中记录一致。
            self.assertEqual(manage.readback(win_link), junction_target)
            self.assertTrue(manage._link_matches(win_link, junction_target, "link:" + rel_target))
            # 回滚后联接与文件均恢复不存在。
            manage.rollback()
            self.assertFalse(win_link.exists() or win_link.is_symlink())
            self.assertFalse(dummy_file.exists())

        # 4. Windows .cmd 解析。
        resolved_win = platform_compat.resolve_command(
            ["openspec", "--version"],
            platform="win32",
            which=lambda x: r"C:\npm\openspec.cmd" if x == "openspec" else None,
        )
        self.assertEqual(resolved_win, [r"C:\npm\openspec.cmd", "--version"])
        self.assertEqual(
            platform_compat.resolve_command(
                ["openspec", "--version"],
                platform="darwin",
                which=lambda x: "/should/not/be/called",
            ),
            ["openspec", "--version"],
        )

        # 5. Windows 下 user_home / expand_user_path 尊重非空 HOME。
        custom_home = self.base / "custom-win-home"
        custom_home.mkdir()
        self.assertEqual(
            platform_compat.user_home(env={"HOME": str(custom_home)}, platform="win32"),
            custom_home.resolve(),
        )
        self.assertEqual(
            platform_compat.expand_user_path("~/.claude", env={"HOME": str(custom_home)}, platform="win32"),
            custom_home.resolve() / ".claude",
        )

        # 6. SKILL.md 兼容 <python3或python> 且字节数不大于修复前 1994 B。
        skill_bytes = (SOURCE / "skill/SKILL.md").read_bytes()
        self.assertLessEqual(len(skill_bytes), 1994)
        self.assertIn("<python3或python> -I -B", skill_bytes.decode("utf-8"))

        # 8. approval_core 在 subprocess stdout=None 时捕获 TypeError 并转为规范 ValueError。
        req = {
            "root": str(self.repo),
            "change": NAME,
            "request": "a" * 32,
            "project": "b" * 64,
            "instance": "c" * 32,
            "gate": "A",
        }
        with patch.object(
            approval_core.subprocess,
            "run",
            return_value=types.SimpleNamespace(returncode=0, stdout=None, stderr=""),
        ):
            with self.assertRaisesRegex(ValueError, "无法解析审阅内容"):
                approval_core.inspect_request(req, self.sd)
        # approval_windows --check 遇 TypeError 返回 1，不抛栈。
        import io
        from contextlib import redirect_stderr

        buf = io.StringIO()
        with (
            patch.object(approval_core, "run_check_mode", side_effect=TypeError("boom")),
            redirect_stderr(buf),
        ):
            self.assertEqual(approval_windows.main(["--check", "a" * 32]), 1)
        self.assertIn("boom", buf.getvalue())
        self.assertNotIn("Traceback", buf.getvalue())

        # 7. SD preview 在未安装 / 已安装 openspec-sync-specs 时给出不同指引，不误导执行会失败的命令。
        self.begin("--target", "page.txt")
        put(self.repo / "page.txt", "显示通知")
        self.call("test", "1.1", "--", *PASS)
        self.review("1.1")
        self.call("done", "1.1")
        self.call("test", "final", "--", *PASS)
        self.review("final")
        prev_no_sync = self.call("preview")
        self.assertFalse(prev_no_sync["syncSkill"])
        self.assertNotIn("SD read openspec-sync-specs", prev_no_sync["next"])
        self.assertIn("未安装 openspec-sync-specs", prev_no_sync["next"])
        put(
            self.home / ".agents/skills/openspec-sync-specs/SKILL.md",
            "---\nname: openspec-sync-specs\nmetadata:\n  author: openspec\n---\n# Sync\n",
        )
        prev_with_sync = self.call("preview")
        self.assertTrue(prev_with_sync["syncSkill"])
        self.assertIn("SD read openspec-sync-specs", prev_with_sync["next"])

        # 9. Windows 下 --timezone 保留 TZ 并强制标 manual=True + timezoneWarning；POSIX 下不误标。
        tz_script = self.base / "check_tz.py"
        tz_script.write_text(
            f"""
import json, os, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, {str(scripts_dir)!r})
import evidence, platform_compat, state
s = state.lookup({NAME!r})
args = SimpleNamespace(task="final", static=False, report=[], timezone="UTC", red=False, timeout=30)
cmd = [sys.executable, "-c", "import os; print('Ran 1 test in 0.001s'); print('OK')"]
os_row = evidence.run_test(s, args, cmd)
with patch.object(platform_compat, "IS_WINDOWS", True):
    win_row = evidence.run_test(s, args, cmd)
print(json.dumps({{"posix": os_row, "win": win_row}}, ensure_ascii=False))
""",
            encoding="utf-8",
        )
        tz_res = json.loads(self.execute(sys.executable, "-I", "-B", str(tz_script)))
        self.assertNotIn("timezoneWarning", tz_res["posix"])
        self.assertFalse(tz_res["posix"]["manual"])
        self.assertEqual(tz_res["win"]["timezone"], "UTC")
        self.assertTrue(tz_res["win"]["manual"])
        self.assertIn("timezoneWarning", tz_res["win"])
        self.assertIn("TZ", tz_res["win"]["manualReason"])


if __name__ == "__main__":
    unittest.main()
