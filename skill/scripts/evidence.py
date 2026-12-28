"""将本次进程的实际报告和审查记录绑定到输入快照。"""

import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from xml.etree import ElementTree

from native import need, sha, signature
from state import (
    atomic,
    clean_path,
    diff_text,
    file_hash,
    git,
    instance_dir,
    now,
    snapshot_tree,
    workspace,
    write,
)


def requirements(plan, tasks):
    # 规划时只解析验证条件。任意命令都必须由执行者在 test -- 后再次明确给出。
    lines = plan.read_text().splitlines()
    expected = {}
    for i, task in enumerate(tasks):
        number = task["description"].split()[0]
        end = tasks[i + 1]["line"] - 1 if i + 1 < len(tasks) else len(lines)
        tests = []
        for line in lines[task["line"] : end]:
            if not line.startswith("- Verify: "):
                continue
            rule = json.loads(line[len("- Verify: ") :])
            need(
                isinstance(rule, dict)
                and set(rule) <= {"command", "timezone", "classes", "reports", "static"}
                and rule.get("command"),
                "验证声明字段错误",
            )
            for key in ("command", "classes", "reports"):
                values = rule.get(key, [])
                need(
                    isinstance(values, list) and all(isinstance(x, str) and x for x in values),
                    "验证参数须为字符串数组",
                )
            need(not rule.get("classes") or rule.get("reports"), "指定测试类需提供报告")
            need(
                isinstance(rule.get("static", False), bool)
                and not (rule.get("static") and rule.get("reports")),
                "静态检查声明错误",
            )
            need(
                "timezone" not in rule or isinstance(rule["timezone"], str) and rule["timezone"],
                "时区格式错误",
            )
            tests.append(rule)
        need(any(not test.get("static") for test in tests), f"{number} 缺少实际测试声明 - Verify: ...")
        expected[number] = dict(scenarios=re.findall(r"\bAC-\d+\b", task["description"]), checks=tests)
    return expected


def count_report(path):
    data = path.read_bytes()
    if path.suffix == ".xml":
        need(b"<!DOCTYPE" not in data.upper(), "拒绝含 DTD 的测试报告")
        root = ElementTree.fromstring(data)
        cases = root.findall(".//{*}testcase")
        skipped = sum(c.find("{*}skipped") is not None for c in cases)
        errors = sum(c.find("{*}error") is not None for c in cases)
        failures = sum(c.find("{*}failure") is not None for c in cases)
        names = {c.get("classname", "") for c in cases if c.find("{*}skipped") is None}
        summary = root.get("tests")
    elif path.suffix == ".json":
        result = json.loads(data)
        suites = result["testResults"]
        cases = [case for suite in suites for case in suite["assertionResults"]]
        skipped = sum(c["status"] in {"pending", "skipped", "disabled", "todo"} for c in cases)
        failures = sum(c["status"] == "failed" for c in cases)
        errors = int(
            result.get("numRuntimeErrorTestSuites", 0) or (not failures and result.get("success") is False)
        )
        need(
            all(
                c["status"] in {"passed", "failed", "skipped", "pending", "disabled", "todo"} for c in cases
            ),
            "未知 Jest 结果",
        )
        names = {s["name"] for s in suites if any(c["status"] == "passed" for c in s["assertionResults"])}
        summary = result.get("numTotalTests")
    else:
        raise ValueError("只支持 JUnit XML 或 Jest JSON")
    return dict(
        path=str(path),
        tests=len(cases),
        skipped=skipped,
        failed=failures,
        errors=errors,
        passed=len(cases) - skipped - failures - errors,
        classes=sorted(names),
        summary=summary,
        mismatch=summary is not None and int(summary) != len(cases),
        digest=sha(data),
    )


def reports(globs):
    files = {}
    for pattern in globs:
        need(not Path(pattern).is_absolute() and ".." not in Path(pattern).parts, "报告路径须在项目内")
        for path in Path.cwd().glob(pattern):
            p = clean_path(path.relative_to(Path.cwd()).as_posix())
            need(p.is_file() and p.stat().st_nlink == 1, "需要普通报告文件")
            files[p] = (p.stat().st_mtime_ns, p.stat().st_ino, file_hash(p))
    return files


def artifact(s, identifier, suffix):
    need(len(identifier) == 32 and identifier.isalnum(), "证据编号异常")
    return instance_dir(s) / "evidence" / (identifier + suffix)


def run_test(s, args, argv):
    need(argv, "请在 -- 后显式指定命令")
    need(not args.static or not args.report, "静态检查不得同时登记为测试")
    start = workspace(s, True)
    before = reports(args.report)
    identifier = uuid.uuid4().hex
    log = artifact(s, identifier, ".log")
    log.parent.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ)
    if args.timezone:
        env["TZ"] = args.timezone
    # 原始命令会进入审阅页，拒绝常见的明文凭证参数。日志只保存在私有目录。
    need(
        not any(
            re.search(r"(?i)(?:^|[.-])(?:password|api[_-]?key|access[_-]?token|secret)(?:=|$)", v)
            for v in argv
        ),
        "禁止明文凭证参数",
    )
    row = dict(
        id=identifier,
        time=now(),
        task=args.task,
        command=argv,
        timezone=env.get("TZ"),
        static=args.static,
        patterns=args.report,
        inputs=start,
        red=args.red,
    )
    with log.open("xb") as stream:
        proc = subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT, env=env, timeout=args.timeout)
    row.update(exit=proc.returncode, digest=file_hash(log), reports=[], issues=[])
    row["after"] = workspace(s, True)
    if row["after"] != start:
        row["issues"].append("测试输入发生变化")
    output = log.read_text(errors="replace")
    row["summaries"] = re.findall(r"(?m)^.*(?:Tests run:|Tests:|# tests ).*$", output)[-30:]
    if args.report:
        fresh = [p for p, stat in reports(args.report).items() if before.get(p) != stat]
        if not fresh or not all(
            any(p.match(glob) or p in Path.cwd().glob(glob) for p in fresh) for glob in args.report
        ):
            row["issues"].append("缺少本次运行的新报告")
        row["reports"] = [count_report(p) for p in sorted(fresh)]
        for path, report in zip(sorted(fresh), row["reports"]):
            raw = path.read_bytes()
            need(sha(raw) == report["digest"], "读取报告期间文件变化")
            atomic(log.parent / (identifier + "-" + report["digest"] + path.suffix), raw)
        row["count"] = sum(x["tests"] - x["skipped"] for x in row["reports"])
        if row["count"] == 0 or any(x["failed"] or x["errors"] for x in row["reports"]):
            row["issues"].append("明确零用例、全部跳过或失败")
        # Maven 日志常同时包含测试类和模块汇总，不把二者重复累加。
        summaries = [
            int(match)
            for match in re.findall(r"(?m)^.*?Tests run:\s*(\d+),.*?Time elapsed:.*? -+ in .+$", output)
        ]
        row["loggedCount"] = sum(summaries) if summaries else None
        row["manual"] = any(x["mismatch"] for x in row["reports"]) or (
            bool(summaries) and sum(summaries) != sum(x["tests"] for x in row["reports"])
        )
    else:
        row["manual"] = not args.static
        if not args.static:
            if not output.strip():
                row["issues"].append("缺少可核对的输出")
            if re.search(
                r"(?im)^(?:# tests 0\b|Tests:\s+0 total|0 tests?\b|No tests (?:found|to run)|Ran 0 tests\b)",
                output,
            ):
                row["issues"].append("明确零用例")
    if args.red:
        need(proc.returncode != 0, "RED 必须实际失败")
    elif proc.returncode:
        row["issues"].append("执行失败")
    s["evidence"].append(row)
    write(s, "记录执行", test=identifier, exit=proc.returncode)
    need(args.red or not row["issues"], f"{row['issues']}，见 {log}")
    return dict(log=str(log), **row)


def review(s, args):
    current = workspace(s, True)
    report = clean_path(args.file).read_bytes()
    need(report.strip() and len(report) < 512000, "审查记录为空或超出 500 KB")
    source = s.get("package", {})
    if args.kind == "independent":
        need(args.snapshot, "独立审查必须显式指定 --snapshot")
    elif not args.snapshot and (source.get("inputs") != current or source.get("task") != args.task):
        package(s, args.task)
        source = s["package"]
    expected = args.snapshot or current
    need(
        expected == current == source.get("inputs") and source.get("task") == args.task,
        "审查后输入变化或缺少对应审查包",
    )
    need(file_hash(artifact(s, source["id"], ".diff")) == source["digest"], "审查包失效")
    identifier = uuid.uuid4().hex
    atomic(artifact(s, identifier, ".md"), report)
    row = dict(
        id=identifier,
        task=args.task,
        kind=args.kind,
        package=source,
        inputs=current,
        digest=sha(report),
        time=now(),
    )
    s["reviews"].append(row)
    write(s, "登记审查", review=identifier)
    return row


def begin_task(s):
    identifier = uuid.uuid4().hex
    tree_oid = snapshot_tree(s)
    data = (tree_oid + "\n").encode()
    atomic(artifact(s, identifier, ".start"), data)
    s["taskStart"] = dict(id=identifier, tree=tree_oid, digest=sha(data))
    s.pop("package", None)


def package(s, task):
    current = workspace(s, True)
    identifier = uuid.uuid4().hex
    path = artifact(s, identifier, ".diff")
    start = s["taskStart"]
    initial = artifact(s, start["id"], ".start").read_bytes()
    need(sha(initial) == start["digest"], "任务开始快照缺失或被改写")
    start_tree = initial.decode().strip()
    need(re.fullmatch(r"[0-9a-f]{40,64}", start_tree), "任务开始树对象异常")
    end_tree = snapshot_tree(s)
    partial = git("diff", "--no-ext-diff", "--no-textconv", start_tree, end_tree)
    diff = diff_text(s)
    data = ("任务期间差异变化\n" + partial + "\n\n相对批准基线的完整差异\n" + diff).encode()
    need(workspace(s, True) == current, "审查包生成时输入变化")
    atomic(path, data)
    s["package"] = dict(
        inputs=current, task=task, id=identifier, digest=sha(data), startTree=start_tree, endTree=end_tree
    )
    write(s, "生成审查包", task=task)
    return dict(snapshot=current, path=str(path), base=s["base"], taskStart=start, current=current)


def command_covers(run_cmd, rule_cmd, rule, reported_classes, is_final):
    """核对实际执行命令是否满足必验规则；final 阶段允许经报告类或位置目标证明的全量套件覆盖任务窄命令。"""
    if run_cmd == rule_cmd:
        return True
    if not is_final or rule.get("static", False):
        return False
    if rule.get("classes"):
        inline_flags = {"-c", "-e", "--eval", "/c"}
        if (
            run_cmd[:1] == rule_cmd[:1]
            and not (inline_flags & set(run_cmd[1:]))
            and set(rule["classes"]) <= reported_classes
        ):
            return True
    if len(run_cmd) < len(rule_cmd) and rule_cmd[: len(run_cmd)] == run_cmd:
        extra = rule_cmd[len(run_cmd) :]
        if all(not arg.startswith("-") for arg in extra):
            return True
    return False


def check_required(s, task, tests):
    covered = {}
    is_final = task == "final"
    for number, entry in s["requirements"].items():
        if task not in (number, "final"):
            continue
        for rule in entry["checks"]:
            matches = []
            for r in tests:
                reported = {c for x in r["reports"] for c in x["classes"]}
                if (
                    command_covers(r["command"], rule["command"], rule, reported, is_final)
                    and set(rule.get("reports", [])) <= set(r["patterns"])
                    and r["static"] == rule.get("static", False)
                    and ("timezone" not in rule or r["timezone"] == rule["timezone"])
                    and set(rule.get("classes", [])) <= reported
                ):
                    matches.append(r)
            need(matches, f"{number} 缺少指定命令、报告、测试类或时区的有效证据 {rule}")
            for scene in entry["scenarios"]:
                covered.setdefault(scene, []).append(matches[-1]["id"])
    return covered


def verify(s, task):
    """只强制核验当前快照上的必验规则与至少一条通过的实际测试，保留历史失败或临时命令日志而不阻塞流程。"""
    current = workspace(s, True)
    latest = {}
    for r in s["evidence"]:
        need(file_hash(artifact(s, r["id"], ".log")) == r["digest"], "测试日志缺失或已变化")
        for report in r["reports"]:
            copy = (
                instance_dir(s)
                / "evidence"
                / (r["id"] + "-" + report["digest"] + Path(report["path"]).suffix)
            )
            need(file_hash(copy) == report["digest"], "报告副本缺失或已变化")
        if not r["red"]:
            key = signature(
                [r["task"], r["command"], r["timezone"], sorted(set(r["patterns"])), r["static"]]
            )
            latest[key] = r
    tests = [
        r
        for r in latest.values()
        if r["task"] == task and r["inputs"] == current and not r["issues"] and r["exit"] == 0
    ]
    need(any(not r["static"] for r in tests), "缺少当前快照的实际测试证据")
    coverage = check_required(s, task, tests)
    for r in s["reviews"]:
        pkg = r["package"]
        need(file_hash(artifact(s, pkg["id"], ".diff")) == pkg["digest"], "审查包被改写")
        need(file_hash(artifact(s, r["id"], ".md")) == r["digest"], "审查记录缺失或已变化")
    reviews = [r for r in s["reviews"] if r["task"] == task and r["inputs"] == current]
    need(reviews, "缺少对应快照的审查记录")
    need(s["mode"] != "sdd" or reviews[-1]["kind"] == "independent", "本项需独立审查")
    return dict(tests=tests, review=reviews[-1], coverage=coverage)


def manual(s, final_tests=None):
    if final_tests is None:
        candidates = [r for r in s["evidence"] if not r["red"] and not r["issues"] and r["exit"] == 0]
    else:
        active_ids = {
            r["id"] for row in s["completed"] for r in row["tests"]
        } | {r["id"] for r in final_tests}
        candidates = [r for r in s["evidence"] if r["id"] in active_ids]
    return [
        dict(
            id=r["id"],
            command=r["command"],
            timezone=r["timezone"],
            task=r["task"],
            reason="用例数未自动识别" if not r["reports"] else "报告汇总与明细不符",
            log=str(artifact(s, r["id"], ".log")),
        )
        for r in candidates
        if r["manual"]
    ]
