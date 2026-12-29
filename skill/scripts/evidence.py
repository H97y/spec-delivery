"""将本次进程的实际报告和审查记录绑定到输入快照。"""

import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from xml.etree import ElementTree

import check
import platform_compat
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


def requirements(plan, tasks, task_scenarios=None):
    # 规划时只解析验证条件。任意命令都必须由执行者在 test -- 后再次明确给出。
    lines = plan.read_text(encoding="utf-8").splitlines()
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
        if task_scenarios is not None and number in task_scenarios:
            scenarios = list(task_scenarios[number])
        else:
            scenarios = check.extract_ac_refs(task["description"])
        need(scenarios, f"{number} 缺少有效 AC 引用")
        expected[number] = dict(scenarios=scenarios, checks=tests)
    return expected


def normalize_report_file(raw_file):
    if not raw_file or not isinstance(raw_file, str):
        return None
    root = Path.cwd().resolve()
    p = Path(raw_file)
    try:
        resolved = (p if p.is_absolute() else root / p).resolve()
        return resolved.relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def normalize_arg_path(arg):
    if not arg or not isinstance(arg, str) or arg.startswith("-"):
        return None
    return normalize_report_file(arg)


def xml_cases(node, suite_file=None):
    tag = node.tag.split("}", 1)[-1]
    if tag == "testcase":
        yield node, node.get("file") or suite_file
        return
    next_file = (node.get("file") or suite_file) if tag == "testsuite" else suite_file
    for child in node:
        yield from xml_cases(child, next_file)


def count_report(path):
    data = path.read_bytes()
    if path.suffix == ".xml":
        need(b"<!DOCTYPE" not in data.upper(), "拒绝含 DTD 的测试报告")
        root = ElementTree.fromstring(data)
        need(root.tag.rsplit("}", 1)[-1] in ("testsuite", "testsuites"), "需要 JUnit XML 测试套件")
        entries = list(xml_cases(root))
        cases = [c for c, _ in entries]
        skipped = sum(c.find("{*}skipped") is not None for c in cases)
        errors = sum(c.find("{*}error") is not None for c in cases)
        failures = sum(c.find("{*}failure") is not None for c in cases)
        passed_entries = [
            (c, f)
            for c, f in entries
            if c.find("{*}skipped") is None
            and c.find("{*}failure") is None
            and c.find("{*}error") is None
        ]
        names = {c.get("classname", "") for c, _ in passed_entries if c.get("classname", "")}
        files = {nf for _, f in passed_entries if (nf := normalize_report_file(f))}
        summary = root.get("tests")
        conflict = any(root.get(key) is not None and int(root.get(key)) != value
                       for key, value in (("failures", failures), ("errors", errors), ("skipped", skipped)))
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
        passing_suites = [s for s in suites if any(c["status"] == "passed" for c in s["assertionResults"])]
        names = {s["name"] for s in passing_suites}
        files = {nf for s in passing_suites if (nf := normalize_report_file(s.get("name")))}
        summary = result.get("numTotalTests")
        conflict = any(key in result and int(result[key]) != value
                       for key, value in (("numFailedTests", failures), ("numPassedTests", len(cases) - skipped - failures)))
        conflict |= any(suite.get("status") == "failed" for suite in suites) and not failures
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
        files=sorted(files),
        summary=summary,
        mismatch=conflict or (summary is not None and int(summary) != len(cases)),
        digest=sha(data),
    )


def _classify_node_stats(stats, runner="node"):
    total = stats["tests"]
    passed = stats.get("pass", 0)
    failed = stats.get("fail", 0)
    cancelled = stats.get("cancelled", 0)
    if total == 0:
        return dict(runner=runner, status="zero", total=0, passed=0)
    if passed + failed + cancelled + stats.get("skipped", 0) + stats.get("todo", 0) != total:
        return dict(runner=runner, status="invalid", total=total, passed=passed)
    if failed > 0 or cancelled > 0:
        return dict(runner=runner, status="failed", total=total, passed=passed, failed=failed, cancelled=cancelled)
    if "pass" in stats and passed == 0:
        return dict(runner=runner, status="skipped", total=total, passed=0)
    if "pass" in stats and "fail" in stats:
        return dict(runner=runner, status="passed", total=total, passed=passed)
    return None


def _scan_node_blocks(text, prefixes=("ℹ", "#"), base_offset=0, runner="node"):
    """按行扫描 Node --test 汇总块，遇到非指标行、前缀切换或键重复时封口为独立批次。"""
    results = []
    metric_re = re.compile(r"^[ \t]*([ℹ#])[\ufe0e\ufe0f]?\s+(tests|suites|pass|fail|cancelled|skipped|todo|duration_ms)\s+([0-9.]+)\s*$")
    cur_prefix = None
    cur_stats = None
    cur_start = None
    cur_end = None

    def flush():
        nonlocal cur_prefix, cur_stats, cur_start, cur_end
        if cur_stats is None:
            return
        if {"tests", "pass", "fail"} <= set(cur_stats):
            item = _classify_node_stats(cur_stats, runner=runner)
            if item is not None:
                results.append((base_offset + cur_start, base_offset + cur_end, item))
        elif cur_stats.get("tests") == 0:
            results.append(
                (base_offset + cur_start, base_offset + cur_end, dict(runner=runner, status="zero", total=0, passed=0))
            )
        elif {"tests", "pass", "fail", "cancelled"} & set(cur_stats):
            results.append((base_offset + cur_start, base_offset + cur_end,
                            dict(runner=runner, status="invalid", total=0, passed=0)))
        cur_prefix = None
        cur_stats = None
        cur_start = None
        cur_end = None

    offset = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\n")
        line_start = offset
        line_end = offset + len(line)
        offset += len(raw_line)
        m = metric_re.match(line)
        if not m or m.group(1) not in prefixes:
            flush()
            continue
        prefix, key, val = m.group(1), m.group(2), m.group(3)
        if cur_stats is not None and (prefix != cur_prefix or key == "tests" or key in cur_stats):
            flush()
        if cur_stats is None:
            cur_prefix = prefix
            cur_stats = {}
            cur_start = line_start
        if key != "duration_ms" and not val.isdigit():
            flush()
            results.append((base_offset + line_start, base_offset + line_end,
                            dict(runner=runner, status="invalid", total=0, passed=0)))
            continue
        cur_stats[key] = 0 if key == "duration_ms" else int(val)
        cur_end = line_end
    flush()
    return results


def parse_runner_batches(output):
    """按独立批次切分常见运行器测试汇总，绝不让后续通过批次覆盖前序零用例/跳过/失败批次。"""
    clean = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", output).replace("\r\n", "\n")
    found = []

    def add_match(start, end, batch):
        found.append((start, end, batch))

    # 1. TAP 流分段：避免单次 node --test --test-reporter=tap 被同时计为 TAP 与 Node 两批。
    tap_starts = [m.start() for m in re.finditer(r"(?m)^TAP version \d+", clean)]
    tap_spans = []
    for i, start in enumerate(tap_starts):
        end = tap_starts[i + 1] if i + 1 < len(tap_starts) else len(clean)
        seg = clean[start:end]
        tap_spans.append((start, end))
        has_plan_zero = bool(re.search(r"(?m)^1\.\.0\s*$", seg))
        has_not_ok = bool(re.search(r"(?m)^not ok\b", seg))
        node_blocks = _scan_node_blocks(seg, prefixes=("#",), base_offset=start, runner="node-tap")
        if node_blocks:
            for bs, be, b in node_blocks:
                if has_plan_zero and b["status"] != "zero":
                    b = dict(b, status="zero", passed=0)
                elif has_not_ok and b["status"] not in ("zero", "failed"):
                    b = dict(b, status="failed")
                add_match(bs, be, b)
            # 同一 TAP 段内若还串联了 spec 汇总块（ℹ），继续单独提取。
            for bs, be, b in _scan_node_blocks(seg, prefixes=("ℹ",), base_offset=start, runner="node"):
                add_match(bs, be, b)
        else:
            if has_plan_zero:
                add_match(start, end, dict(runner="tap", status="zero", total=0, passed=0))
            elif has_not_ok:
                add_match(start, end, dict(runner="tap", status="failed", total=0, passed=0))
            else:
                ok_lines = re.findall(r"(?m)^ok\b.*$", seg)
                if ok_lines:
                    passed = sum(
                        1 for line in ok_lines if not re.search(r"#\s*(?:SKIP|TODO)\b", line, re.I)
                    )
                    if passed == 0:
                        add_match(start, end, dict(runner="tap", status="skipped", total=len(ok_lines), passed=0))
                    else:
                        add_match(start, end, dict(runner="tap", status="passed", total=len(ok_lines), passed=passed))

    def in_spans(pos, spans):
        return any(s <= pos < e for s, e in spans)

    # 2. Node 默认 spec (ℹ) 与 TAP 外独立 # 汇总块。
    for bs, be, b in _scan_node_blocks(clean, prefixes=("ℹ", "#"), base_offset=0, runner="node"):
        if in_spans(bs, tap_spans):
            continue
        add_match(bs, be, b)

    # 3. Python unittest 逐段汇总。
    for m in re.finditer(
        r"(?m)^Ran (\d+) tests? in [0-9.]+s\s*\n\s*(OK|FAILED)(?:\s*\(([^)]*)\))?", clean
    ):
        total = int(m.group(1))
        state = m.group(2)
        details = m.group(3) or ""
        if total == 0:
            batch = dict(runner="unittest", status="zero", total=0, passed=0)
        elif state == "FAILED":
            count = re.search(r"failures=(\d+)", details)
            batch = dict(runner="unittest", status="failed", total=total, passed=0,
                         failed=int(count.group(1)) if count else 0)
        else:
            ms = re.search(r"skipped=(\d+)", details)
            skipped = int(ms.group(1)) if ms else 0
            passed = total - skipped
            if passed <= 0:
                batch = dict(runner="unittest", status="skipped", total=total, passed=0)
            else:
                batch = dict(runner="unittest", status="passed", total=total, passed=passed)
        add_match(m.start(), m.end(), batch)

    # 4. Jest / Vitest 文本逐段汇总。
    for m in re.finditer(r"(?m)^Tests:\s+(.+?)\b(\d+)\s+total\b.*$", clean):
        parts, total = m.group(1), int(m.group(2))
        if total == 0:
            batch = dict(runner="jest", status="zero", total=0, passed=0)
        else:
            mf = re.search(r"(\d+)\s+failed\b", parts)
            mp = re.search(r"(\d+)\s+passed\b", parts)
            failed = int(mf.group(1)) if mf else 0
            passed = int(mp.group(1)) if mp else 0
            if failed > 0:
                batch = dict(runner="jest", status="failed", total=total, passed=passed)
            elif passed == 0:
                batch = dict(runner="jest", status="skipped", total=total, passed=0)
            else:
                batch = dict(runner="jest", status="passed", total=total, passed=passed)
        add_match(m.start(), m.end(), batch)

    # 5. Pytest 逐段汇总。
    for m in re.finditer(r"(?m)^=+\s*(.+?)\s+in\s+[0-9.]+s(?:\s+\([^)]+\))?\s*=+\s*$", clean):
        summary = m.group(1)
        if re.search(r"\bno tests ran\b", summary, re.I):
            batch = dict(runner="pytest", status="zero", total=0, passed=0)
        else:
            mf = re.search(r"(\d+)\s+(?:failed|errors?)\b", summary, re.I)
            mp = re.search(r"(\d+)\s+passed\b", summary, re.I)
            ms = re.search(r"(\d+)\s+(?:skipped|xfailed|xpassed|deselected)\b", summary, re.I)
            if mf and int(mf.group(1)) > 0:
                passed = int(mp.group(1)) if mp else 0
                batch = dict(runner="pytest", status="failed", total=passed + int(mf.group(1)),
                             failed=int(mf.group(1)) if "failed" in mf.group() else 0, passed=passed)
            elif mp and int(mp.group(1)) > 0:
                passed = int(mp.group(1))
                skipped = int(ms.group(1)) if ms else 0
                batch = dict(runner="pytest", status="passed", total=passed + skipped, passed=passed)
            elif ms and int(ms.group(1)) > 0:
                batch = dict(runner="pytest", status="skipped", total=int(ms.group(1)), passed=0)
            else:
                continue
        add_match(m.start(), m.end(), batch)

    # 去重重叠区间（优先保留具体批次）。
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    accepted = []
    accepted_spans = []
    for start, end, batch in found:
        if any(not (end <= s or start >= e) for s, e in accepted_spans):
            continue
        accepted.append((start, end, batch))
        accepted_spans.append((start, end))

    # 6. 独立单行零用例兜底（仅扫描未落在已匹配区间内的文本）。
    zero_re = re.compile(
        r"(?im)^(?:(?:ℹ|#)\s*tests\s+0\b|Tests:\s+0 total|0 tests?\b|No tests (?:found|to run)|Ran 0 tests\b|collected 0 items\b)"
    )
    for m in zero_re.finditer(clean):
        if any(s <= m.start() < e for s, e in accepted_spans):
            continue
        accepted.append((m.start(), m.end(), dict(runner="generic", status="zero", total=0, passed=0)))
        accepted_spans.append((m.start(), m.end()))

    accepted.sort(key=lambda item: item[0])
    return [b for _, _, b in accepted]


def summarize_batches(batches):
    """汇总多个独立批次；任何零用例/失败/跳过批次均阻断；多个通过批次标人工复核不伪造总数。"""
    if not batches:
        return None
    if any(b["status"] == "zero" for b in batches):
        return dict(status="zero", batches=batches)
    if any(b["status"] == "failed" for b in batches):
        return dict(status="failed", batches=batches)
    if any(b["status"] == "skipped" for b in batches):
        return dict(status="skipped", batches=batches)
    if any(b["status"] != "passed" or not 0 < b["passed"] <= b["total"] for b in batches):
        return dict(status="invalid", batches=batches)
    if len(batches) == 1:
        b = batches[0]
        return dict(status="passed", total=b["total"], passed=b["passed"], manual=False, batches=batches)
    return dict(
        status="multi_passed",
        manual=True,
        manualReason="多段测试汇总关系需人工复核",
        batches=batches,
    )


def parse_runner_summary(output):
    """兼容单入口调用：返回多批次综合结论。"""
    return summarize_batches(parse_runner_batches(output))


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
    if args.timezone and platform_compat.IS_WINDOWS:
        row["timezoneWarning"] = "Windows 子进程可能忽略 POSIX TZ 环境变量，请核对测试日志中的实际时区"
    # 先登记未完成的尝试，超时、中断或报告解析异常都不能让上一次绿灯继续生效。
    automatic = s.get("approvalMode") == "auto"
    if automatic:
        log.touch(mode=0o600, exist_ok=False)
        row.update(exit=None, reports=[], issues=["测试未完成，请修复后重跑"], manual=False)
        s["evidence"].append(row)
        write(s, "开始测试", test=identifier)
    try:
        return collect_result(s, args, argv, log, row, before, env, automatic)
    except (ValueError, OSError, TypeError, KeyError, AttributeError, ElementTree.ParseError,
            subprocess.SubprocessError) as exc:
        if automatic and row["exit"] is None:
            reason = f"运行或报告异常，检查命令与 JUnit XML / Jest JSON：{exc}"
            row.update(digest=file_hash(log), reports=[], issues=[reason])
            write(s, "测试未完成", test=identifier)
            raise ValueError(row["issues"][0]) from exc
        raise


def collect_result(s, args, argv, log, row, before, env, automatic):
    identifier = row["id"]
    start = row["inputs"]
    with log.open("ab" if automatic else "xb") as stream:
        proc = subprocess.run(
            platform_compat.resolve_command(argv),
            stdout=stream,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=args.timeout,
        )
    row.update(digest=file_hash(log), reports=[], issues=[])
    row["after"] = workspace(s, True)
    if row["after"] != start:
        row["issues"].append("测试输入发生变化")
    output = log.read_text(encoding="utf-8", errors="replace")
    row["summaries"] = re.findall(
        r"(?m)^.*(?:Tests run:|Tests:|(?:ℹ|#)\s+tests |Ran \d+ tests?).*$", output
    )[-30:]
    batches = parse_runner_batches(output)
    parsed = summarize_batches(batches)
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
        if parsed and parsed["status"] == "zero":
            row["issues"].append("明确零用例")
        elif parsed and parsed["status"] == "skipped":
            row["issues"].append("全部跳过或无通过用例")
        elif parsed and parsed["status"] == "failed":
            row["issues"].append("测试存在失败或取消")
        # Maven 日志常同时包含测试类和模块汇总，不把二者重复累加。
        summaries = [
            int(match)
            for match in re.findall(r"(?m)^.*?Tests run:\s*(\d+),.*?Time elapsed:.*? -+ in .+$", output)
        ]
        row["loggedCount"] = sum(summaries) if summaries else None
        row["manual"] = any(x["mismatch"] for x in row["reports"]) or (
            bool(summaries) and sum(summaries) != sum(x["tests"] for x in row["reports"])
        )
        if batches:
            row["batches"] = batches
    else:
        if not args.static:
            if not output.strip():
                row["issues"].append("缺少可核对的输出")
                row["manual"] = True
            elif parsed is None:
                row["manual"] = True
            elif parsed["status"] == "zero":
                row["manual"] = False
                row["issues"].append("明确零用例")
            elif parsed["status"] == "skipped":
                row["manual"] = False
                row["issues"].append("全部跳过或无通过用例")
            elif parsed["status"] == "failed":
                row["manual"] = False
                row["issues"].append("测试存在失败或取消")
            elif parsed["status"] == "invalid":
                row["manual"] = False
            elif parsed["status"] == "multi_passed":
                row["manual"] = True
                row["manualReason"] = parsed["manualReason"]
            else:
                row["manual"] = False
                row["count"] = parsed["passed"]
                row["loggedCount"] = parsed["total"]
            if batches:
                row["batches"] = batches
        else:
            row["manual"] = False
    if args.timezone and platform_compat.IS_WINDOWS and not args.static:
        tz_reason = "Windows 下 POSIX TZ 环境变量未必对子进程生效，需人工核对日志中的实际时区"
        row["manual"] = True
        prior = row.get("manualReason")
        row["manualReason"] = f"{prior}；{tz_reason}" if prior else tz_reason
    if automatic and args.report and parsed and parsed["status"] == "passed":
        if parsed["total"] != sum(report["tests"] for report in row["reports"]) or parsed["passed"] != row["count"]:
            row["issues"].append("报告与运行器的用例数不一致，请检查报告范围")
    if parsed and parsed["status"] == "invalid":
        row["issues"].append("测试汇总不完整或计数冲突，请核对报告")
    if automatic and row["manual"]:
        if (not args.report and parsed and parsed["status"] == "multi_passed"
                and "timezoneWarning" not in row):
            # 逐批验证，不将可能重叠的用例求和。
            row["manual"] = False
            row.pop("manualReason", None)
        else:
            if "timezoneWarning" in row:
                row["manualReason"] = "请在测试框架内验证时区，并通过 revise A 更新无法核验的 --timezone 声明"
            row["issues"].append(row.get("manualReason") or
                                 "无法核验用例数，请用 node --test --test-reporter=spec 或 --report 提供新鲜 JUnit XML / Jest JSON")
    if args.red:
        need(proc.returncode != 0, "RED 必须实际失败")
        if automatic:
            failed = any(report["failed"] for report in row["reports"]) or any(
                batch["status"] == "failed" and batch.get("failed", batch["total"]) > 0 for batch in batches
            )
            cancelled = any(batch.get("cancelled") for batch in batches)
            declared = any(rule["command"] == argv and not rule.get("static")
                           for rule in s["requirements"].get(args.task, {}).get("checks", []))
            need(declared and not args.static and proc.returncode > 0 and failed and not cancelled and start == row["after"]
                 and not row["manual"] and all(issue in ("测试存在失败或取消", "明确零用例、全部跳过或失败")
                                               for issue in row["issues"]),
                 "RED 需用任务声明的真实测试复现断言失败，不能以异常退出代替")
            row["expectedFailure"] = True
    elif proc.returncode:
        row["issues"].append(f"执行失败，退出码 {proc.returncode}")
    row["exit"] = proc.returncode
    if not automatic:
        s["evidence"].append(row)
    write(s, "记录执行", test=identifier, exit=proc.returncode)
    need(args.red or not row["issues"], f"{row['issues']}，见 {log}")
    return dict(log=str(log), **row)


def review(s, args):
    current = workspace(s, True)
    report = clean_path(args.file).read_bytes()
    need(report.strip() and len(report) < 512000, "审查记录为空或超出 500 KB")
    if s.get("approvalMode") == "auto":
        lines = report.decode("utf-8-sig").strip().splitlines()
        need(lines and lines[0] in ("Result: PASS", "Result: BLOCKED") and any(line.strip() for line in lines[1:])
             and not any(line.startswith("Result:") for line in lines[1:]),
             "审查记录首行须为 Result: PASS 或 Result: BLOCKED，后附核对依据、风险和未测项")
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
    if s.get("approvalMode") == "auto":
        row["result"] = lines[0].split()[1]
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
    baseline = "登记" if s.get("approvalMode") == "auto" else "批准"
    data = ("任务期间差异变化\n" + partial + f"\n\n相对{baseline}基线的完整差异\n" + diff).encode()
    need(workspace(s, True) == current, "审查包生成时输入变化")
    atomic(path, data)
    s["package"] = dict(
        inputs=current, task=task, id=identifier, digest=sha(data), startTree=start_tree, endTree=end_tree
    )
    write(s, "生成审查包", task=task)
    return dict(snapshot=current, path=str(path), base=s["base"], taskStart=start, current=current)


def command_covers(run_cmd, rule_cmd, rule, reported_classes, reported_files, is_final):
    """核对实际执行命令是否满足必验规则；final 阶段仅在报告中的类或文件可证明覆盖时才允许替代窄命令。"""
    if run_cmd == rule_cmd:
        return True
    if not is_final or rule.get("static", False):
        return False
    inline_flags = {"-c", "-e", "--eval", "/c"}
    if inline_flags & set(run_cmd[1:]):
        return False
    if rule.get("classes") and run_cmd[:1] == rule_cmd[:1] and set(rule["classes"]) <= reported_classes:
        return True
    if reported_files and len(run_cmd) < len(rule_cmd) and rule_cmd[: len(run_cmd)] == run_cmd:
        extra = rule_cmd[len(run_cmd) :]
        targets = [normalize_arg_path(arg) for arg in extra]
        if targets and all(t and t in reported_files for t in targets):
            return True
    return False


def _check_artifact(path, expected_digest, kind_label, item_id, task_name, verify_files, issues, msg):
    actual = None
    try:
        actual = file_hash(path)
    except ValueError:
        actual = "invalid"
    if actual != expected_digest:
        if verify_files:
            raise ValueError(msg)
        issues.append(
            dict(
                kind="missing" if actual is None else "corrupted",
                artifact=kind_label,
                id=item_id,
                task=task_name,
                message=msg,
            )
        )


def evaluate(s, task, verify_files=False):
    """共享的证据与审查评估逻辑；始终执行只读文件完整性核查，verify_files=True 时直接抛错。"""
    current = workspace(s, True)
    is_final = task == "final"
    latest = {}
    integrity_issues = []
    for r in s["evidence"]:
        # 自动模式以同一命令最后一次尝试为准，补充报告后允许正常恢复。
        patterns = [] if s.get("approvalMode") == "auto" else sorted(set(r["patterns"]))
        key = signature([r["task"], r["command"], r["timezone"], patterns, r["static"]])
        if "digest" not in r and r["exit"] is None and r["issues"]:
            # 上一次进程在写入日志前中断。该次永远不能作为有效证据。
            latest[key] = r
            continue
        _check_artifact(
            artifact(s, r["id"], ".log"),
            r["digest"],
            "log",
            r["id"],
            r["task"],
            verify_files,
            integrity_issues,
            "测试日志缺失或已变化",
        )
        for report in r["reports"]:
            copy = (
                instance_dir(s)
                / "evidence"
                / (r["id"] + "-" + report["digest"] + Path(report["path"]).suffix)
            )
            _check_artifact(
                copy,
                report["digest"],
                "report",
                r["id"],
                r["task"],
                verify_files,
                integrity_issues,
                "报告副本缺失或已变化",
            )
        if not r["red"] or (s.get("approvalMode") == "auto" and not r.get("expectedFailure")):
            latest[key] = r
    tests = [
        r
        for r in latest.values()
        if r["task"] == task and r["inputs"] == current and not r["issues"] and r["exit"] == 0
    ]
    has_actual = any(not r["static"] for r in tests)
    coverage = {}
    missing_checks = []
    expected_scenarios = set()
    for number, entry in s["requirements"].items():
        if task not in (number, "final"):
            continue
        expected_scenarios.update(entry["scenarios"])
        for rule in entry["checks"]:
            matches = []
            for r in tests:
                reported_classes = {c for x in r["reports"] for c in x["classes"]}
                reported_files = {f for x in r["reports"] for f in x.get("files", [])}
                if (
                    command_covers(
                        r["command"], rule["command"], rule, reported_classes, reported_files, is_final
                    )
                    and set(rule.get("reports", [])) <= set(r["patterns"])
                    and r["static"] == rule.get("static", False)
                    and ("timezone" not in rule or r["timezone"] == rule["timezone"])
                    and set(rule.get("classes", [])) <= reported_classes
                ):
                    matches.append(r)
            if matches:
                chosen = matches[-1]["id"]
                for scene in entry["scenarios"]:
                    bucket = coverage.setdefault(scene, [])
                    if chosen not in bucket:
                        bucket.append(chosen)
            else:
                missing_checks.append((number, rule))
    if is_final and s.get("scenarios"):
        expected_scenarios = set(s["scenarios"])
    missing_scenarios = sorted(expected_scenarios - set(coverage))
    for r in s["reviews"]:
        pkg = r["package"]
        _check_artifact(
            artifact(s, pkg["id"], ".diff"),
            pkg["digest"],
            "package",
            pkg["id"],
            r["task"],
            verify_files,
            integrity_issues,
            "审查包被改写",
        )
        _check_artifact(
            artifact(s, r["id"], ".md"),
            r["digest"],
            "review",
            r["id"],
            r["task"],
            verify_files,
            integrity_issues,
            "审查记录缺失或已变化",
        )
    reviews = [r for r in s["reviews"] if r["task"] == task and r["inputs"] == current]
    automatic = s.get("approvalMode") == "auto"
    review_blocked = automatic and bool(reviews) and reviews[-1].get("result") != "PASS"
    review_ok = bool(reviews) and not review_blocked and (s["mode"] != "sdd" or reviews[-1]["kind"] == "independent")
    red = [r for r in s["evidence"] if r["task"] == task and r.get("expectedFailure")]
    needs_red = automatic and not is_final and not red
    if automatic and not is_final and red:
        # 只有 RED 之后、输入已变化、同一命令的 GREEN 才能完成任务。
        subsequent = s["evidence"][s["evidence"].index(red[-1]) + 1:]
        has_actual = any(r in subsequent and not r["static"] and r["inputs"] != red[-1]["inputs"]
                         and r["command"] == red[-1]["command"] and r["timezone"] == red[-1]["timezone"]
                         for r in tests)
    failures = [r for r in latest.values() if automatic and r["task"] == task
                and r["inputs"] == current and (r["issues"] or r["exit"] != 0)]
    if failures or needs_red:
        has_actual = False
    if integrity_issues:
        ev_state = "corrupted"
    elif not has_actual or missing_checks or not expected_scenarios or missing_scenarios:
        has_stale = any(
            not r["red"] and not r["issues"] and r["exit"] == 0 and r["task"] == task and r["inputs"] != current
            for r in s["evidence"]
        )
        ev_state = "stale" if has_stale else "unexecuted"
    elif not review_ok:
        ev_state = "review_needed"
    else:
        ev_state = "ready"
    return dict(
        inputs=current,
        tests=tests,
        hasActualTest=has_actual,
        missingChecks=missing_checks,
        expectedScenarios=sorted(expected_scenarios),
        missingScenarios=missing_scenarios,
        coverage=coverage,
        reviews=reviews,
        reviewOk=review_ok,
        reviewBlocked=review_blocked,
        needsRed=needs_red,
        failures=failures,
        integrityIssues=integrity_issues,
        state=ev_state,
    )


def status(s, task):
    return evaluate(s, task, verify_files=False)


def check_required(s, task, tests):
    ev = evaluate(s, task, verify_files=False)
    if ev["missingChecks"]:
        number, rule = ev["missingChecks"][0]
        raise ValueError(f"{number} 缺少指定命令、报告、测试类或时区的有效证据 {rule}")
    need(
        ev["expectedScenarios"] and not ev["missingScenarios"],
        f"场景覆盖不完整，缺少 {ev['missingScenarios']}",
    )
    return ev["coverage"]


def verify(s, task):
    """只强制核验当前快照上的必验规则、完整场景覆盖与至少一条通过的实际测试，保留历史失败或临时命令日志而不阻塞流程。"""
    ev = evaluate(s, task, verify_files=True)
    need(not ev["needsRed"], "缺少任务的 RED 失败测试，请先复现")
    if ev["failures"]:
        raise ValueError(f"当前输入仍有失败验证，请修复后重跑 {ev['failures'][0]['command']}")
    need(not ev["reviewBlocked"], "审查存在阻塞项，修复后重新审查")
    need(ev["hasActualTest"], "缺少当前快照的实际测试证据")
    if ev["missingChecks"]:
        number, rule = ev["missingChecks"][0]
        raise ValueError(f"{number} 缺少指定命令、报告、测试类或时区的有效证据 {rule}")
    need(
        ev["expectedScenarios"] and not ev["missingScenarios"],
        f"场景覆盖不完整，缺少 {ev['missingScenarios']}",
    )
    need(ev["reviews"], "缺少对应快照的审查记录")
    need(ev["reviewOk"], "本项需独立审查")
    return dict(tests=ev["tests"], review=ev["reviews"][-1], coverage=ev["coverage"])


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
            reason=r.get("manualReason") or ("用例数未自动识别" if not r["reports"] else "报告汇总与明细不符"),
            log=str(artifact(s, r["id"], ".log")),
        )
        for r in candidates
        if r["manual"]
    ]
