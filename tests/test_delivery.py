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
        self.env["SD_SESSION"] = "agy-conv-secret-01"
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

        # Final: 只跑全量套件 full_cmd（覆盖 narrow_cmd）与逆序报告命令，无需重跑早期失败/临时命令。
        self.call("test", "final", "--", *full_cmd)
        self.call("test", "final", "--report", "target/b.xml", "--report", "target/a.xml", "--", *rep_cmd)
        self.call("review", "final", "--kind", "self", "--file", "target/review.md")
        prev = self.call("preview")
        self.assertTrue(Path(prev["copy"]).resolve().is_relative_to(self.repo))
        put(Path(prev["copy"]) / "openspec/specs/notice/spec.md", MAIN)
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

        call_wt("new", "--target", "page.txt")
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


if __name__ == "__main__":
    unittest.main()
