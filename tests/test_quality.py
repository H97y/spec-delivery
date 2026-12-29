"""通过用户命令入口、临时 HOME 和真实 Node 进程验证自动质量门禁。"""

import json
import shutil
import sys
import unittest
from pathlib import Path

import test_delivery as fixture

COMMAND = ["node", "--test", "--test-reporter=spec", "notice.test.mjs"]
NODE_TEST = """import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
test('首页', () => assert.equal(readFileSync('page.txt','utf8'), '显示通知'));
"""


class Quality(unittest.TestCase):
    def setUp(self):
        case = fixture.Delivery()
        case.strict_by_default = False
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case = case
        self.call = case.call
        self.repo = case.repo

    def plan(self, *options):
        if not shutil.which("node"):
            self.skipTest("需要 Node")
        self.case.plan("--target", "notice.test.mjs", "--target", "page.txt", *options)
        path = self.case.directory / "tasks.md"
        fixture.put(path, path.read_text().split("- Verify: ")[0] + "- Verify: " + json.dumps(dict(command=COMMAND)) + "\n")
        result = self.call("request", "A")
        self.assertEqual(result["status"], "passed")
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")
        fixture.put(self.repo / "notice.test.mjs", NODE_TEST)

    def review(self, task, result="PASS", kind="self"):
        package = self.call("package")
        fixture.put(self.repo / "target/review.md", f"Result: {result}\n检查首页输出与测试断言。")
        return self.call("review", task, "--kind", kind, "--snapshot", package["snapshot"],
                         "--file", "target/review.md")

    def red_green(self):
        red = self.call("test", "1.1", "--red", "--", *COMMAND)
        self.assertNotEqual(red["exit"], 0)
        fixture.put(self.repo / "page.txt", "显示通知")
        green = self.call("test", "1.1", "--", *COMMAND)
        self.assertEqual(green["count"], 1)
        self.assertFalse(green["manual"])

    def test_installed_flow_resume_and_audit(self):
        # 真正安装到一次性 HOME，不调用远端模型、不创建专有客户端钩子。
        case = self.case
        case.execute(sys.executable, "-B", fixture.SOURCE / "manage.py", "--sync", "--offline",
                     "--clients", "codex,claude,antigravity")
        case.sd = case.home / ".agents/skills/spec-delivery/scripts/sd.py"
        self.assertFalse((case.home / ".codex/hooks.json").exists())
        self.assertNotIn("hooks", json.loads((case.home / ".claude/settings.json").read_text()))
        case.env.update(CODEX_THREAD_ID="a")
        self.plan()
        self.red_green()
        self.review("1.1")
        self.call("done", "1.1")
        self.call("release")
        case.env.pop("CODEX_THREAD_ID")
        case.env["CLAUDE_CODE_SESSION_ID"] = "b"
        self.call("claim")
        self.assertEqual(self.call("next")["stage"], "VERIFYING")
        self.call("test", "final", "--", *COMMAND)
        self.review("final")
        preview = Path(self.call("preview")["copy"]) / "openspec/specs/notice/spec.md"
        fixture.put(preview, fixture.MAIN)
        self.assertEqual(self.call("request", "B")["status"], "passed")
        self.assertEqual(self.call("next")["stage"], "READY_TO_ARCHIVE")
        self.assertNotIn("queue", self.call("next"))
        fixture.put(preview, fixture.MAIN + "漂移")
        self.call("archive", ok=False)
        fixture.put(preview, fixture.MAIN)
        self.call("release")
        case.env.pop("CLAUDE_CODE_SESSION_ID")
        case.env["ANTIGRAVITY_CONVERSATION_ID"] = "c"
        self.call("claim")
        self.assertEqual(self.call("archive")["stage"], "ARCHIVED")
        self.call("archive", ok=False)
        case.execute(sys.executable, "-I", case.sd, "audit", "--change", fixture.NAME)
        for directory in ("queue", "authority"):
            self.assertFalse((case.store / directory).exists())
        self.assertFalse(list((case.store / "approvals").glob("*/*/approvals/*.json")))
        self.assertEqual((self.repo / "openspec/specs/notice/spec.md").read_text(), fixture.MAIN)

    def test_blocked_review_scope_and_missing_evidence(self):
        self.plan("--mode", "sdd")
        self.red_green()
        self.review("1.1", kind="self")
        self.call("done", "1.1", ok=False)
        self.review("1.1", "BLOCKED", "independent")
        self.call("done", "1.1", ok=False)
        self.assertTrue(self.call("next")["blocked"])
        self.review("1.1", kind="independent")
        fixture.put(self.repo / "unrelated", "范围外")
        self.assertTrue(self.call("next")["blocked"])
        self.call("done", "1.1", ok=False)
        (self.repo / "unrelated").rename(self.case.base / "away")
        log = next((self.case.store / "approvals").glob("*/*/evidence/*.log"))
        log.rename(self.case.base / "missing")
        self.call("done", "1.1", ok=False)
        self.assertTrue(self.call("next")["blocked"])

    def test_fail_closed_and_retry(self):
        self.plan()
        self.call("test", "1.1", "--", *COMMAND, ok=False)
        self.assertIn("JUnit", self.call("test", "1.1", "--", sys.executable, "-c", "print('done')", ok=False))
        output = "ℹ tests 1\nℹ pass 1\nℹ fail 0"
        for text, code in ((output, 7), (output.replace("pass 1", "pass 2"), 0),
                           (output + "\nℹ tests 5", 0), (output.replace("fail 0", "fail 1"), 0)):
            self.call("test", "1.1", "--", sys.executable, "-c", f"print({text!r});exit({code})", ok=False)
        self.call("test", "1.1", "--red", "--", sys.executable, "-c", "exit(2)", ok=False)
        self.call("done", "1.1", ok=False)
        self.red_green()
        self.review("1.1")
        self.assertEqual(self.call("done", "1.1")["stage"], "VERIFYING")
        self.call("request", "B", ok=False)

    def test_retry_timeout_and_invalid_reports(self):
        self.plan()
        self.assertIn("--red", self.call("next")["next"])
        self.red_green()
        self.review("1.1")
        self.call("test", "1.1", "--timeout", "0", "--", *COMMAND, ok=False)
        self.assertTrue(self.call("next")["blocked"])
        self.call("done", "1.1", ok=False)
        self.call("test", "1.1", "--", *COMMAND)
        self.assertEqual(self.call("next")["next"], "SD done " + fixture.NAME + " 1.1")
        for data in ("<unknown><testcase/></unknown>", '<testsuite tests="1" failures="1"><testcase/></testsuite>',
                     '<testsuite tests="1"><testcase/></testsuite>'):
            script = ("from pathlib import Path;Path('target/report.xml').write_text(" + repr(data) +
                      ");print('ℹ tests 2\\nℹ pass 2\\nℹ fail 0')")
            self.call("test", "1.1", "--report", "target/report.xml", "--",
                      sys.executable, "-c", script, ok=False)
        self.call("done", "1.1", ok=False)

    def test_auto_rejects_shortcuts(self):
        self.plan()
        fixture.put(self.repo / "page.txt", "显示通知")
        self.call("test", "1.1", "--", *COMMAND)
        self.review("1.1")
        self.assertIn("RED", self.call("done", "1.1", ok=False))
        fixture.put(self.repo / "notice.test.mjs", "import test from 'node:test';test('cancel',{timeout:5},()=>new Promise(()=>{}))")
        self.call("test", "1.1", "--red", "--", *COMMAND, ok=False)
        self.call("done", "1.1", ok=False)
        self.case.env["SD_SESSION"] = "other"
        transfer = self.call("claim", "--request-takeover")
        self.assertEqual(transfer["gate"], "takeover")
        self.call("claim", ok=False)
        self.assertFalse((self.case.store / "authority").exists())

    def test_strict_and_legacy_are_isolated(self):
        case = self.case
        case.plan("--approval-mode", "strict")
        state_file, = (case.store / "approvals").glob("*/*/state.json")
        draft = json.loads(state_file.read_bytes())
        self.assertEqual(draft.pop("approvalMode"), "strict")
        fixture.put(state_file, json.dumps(draft))
        request = self.call("request", "A")
        self.assertEqual(self.call("next")["A"], "pending")
        self.assertIn("queue", self.call("next"))
        self.call("package", ok=False)
        case.decide(request)
        self.assertEqual(self.call("next")["stage"], "IMPLEMENTING")
        previous = state_file.read_bytes()
        new = case.execute(sys.executable, "-I", case.sd, "new", "second-change")
        self.assertEqual(json.loads(new)["approvalMode"], "auto")
        self.assertEqual(previous, state_file.read_bytes())

    def test_upgrade_keeps_pending_strict_instance(self):
        case = self.case
        command = ["--sync", "--offline", "--clients", "codex"]
        case.execute(sys.executable, "-B", fixture.SOURCE / "manage.py", *command)
        case.sd = case.home / ".agents/skills/spec-delivery/scripts/sd.py"
        case.plan("--approval-mode", "strict")
        request = self.call("request", "A")
        queue = case.store / "queue" / (request["request"] + ".json")
        original = (queue.read_bytes(), case.sd.read_bytes())
        # 在临时副本模拟下一版控制器，验证安装器阻止在途版本替换。
        updated = case.base / "candidate"
        shutil.copytree(fixture.SOURCE / "skill", updated / "skill")
        shutil.copy(fixture.SOURCE / "manage.py", updated)
        with (updated / "skill/scripts/sd.py").open("a") as script:
            script.write("\n# 测试升级\n")
        reason = case.execute(sys.executable, "-B", updated / "manage.py", *command, ok=False)
        self.assertIn("在途事务", reason)
        self.assertEqual((queue.read_bytes(), case.sd.read_bytes()), original)
        self.assertEqual(self.call("next")["A"], "pending")
        self.assertFalse((case.store / "authority").exists())

    def test_node_text_variants(self):
        sys.path.insert(0, str(self.case.sd.parent))
        import evidence
        for prefix in ("  ℹ️ ", "ℹ ", "# "):
            stream = "\r\n".join("\x1b[34m" + prefix + metric + "\x1b[0m"
                                 for metric in ("tests 2", "suites 0", "pass 1", "fail 0", "skipped 1"))
            self.assertEqual(evidence.parse_runner_summary(stream)["passed"], 1)
        for suffix in ("\nℹ cancelled 1", "\nℹ tests 1", "\nℹ pass 0", "\nℹ fail 1"):
            result = evidence.parse_runner_summary("ℹ tests 1\nℹ pass 1\nℹ fail 0" + suffix)
            self.assertNotEqual(result["status"], "passed")


if __name__ == "__main__":
    unittest.main()
