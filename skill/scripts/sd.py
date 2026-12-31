#!/usr/bin/env python3
"""OpenSpec 交付控制器。默认核验计划与交付证据，严格实例保留独立审批。"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import argparse
import json
import re
import shlex
import subprocess
from types import SimpleNamespace
from xml.etree import ElementTree

import approval
import archive
import audit
import check
import evidence
import native
import platform_compat
from native import need, run, signature
from state import (
    CHANGES,
    ROOT,
    atomic,
    branch,
    change_id,
    check_branch,
    clean_path,
    client,
    create,
    current_session,
    diff_text,
    ensure_repository_for_new,
    file_hash,
    git,
    instance_dir,
    is_owner,
    is_retired,
    load,
    lock,
    lookup,
    manifest,
    owner_display,
    public_event,
    refresh_identity_location,
    register,
    scope,
    scope_key,
    session,
    tree,
    unfinished_transactions,
    validate_scope,
    workspace,
    worktree_lock,
    write,
)

READ_INLINE_LIMIT = 16000


def folder(s):
    return clean_path(CHANGES + s["id"])


def plan_files(s):
    data = tree(folder(s))
    tasks = folder(s) / "tasks.md"
    if "tasks.md" in data:
        data["tasks.md"] = native.sha(
            re.sub(rb"(?m)^- \[[xX]\] (?=\d+\.\d+ )", b"- [ ] ", tasks.read_bytes())
        )
    return data


def initial(s):
    result = {
        k: s[k] for k in ("id", "root", "instance", "branch", "base", "protocol", "project", "revision")
    }
    if approval.automatic(s, "A"):
        result["approvalMode"] = "auto"
    return result


def rule_hash(info):
    # 产物存在性会随规划变化，只绑定指导正文、模板、配置与输出位置。
    fields = (
        "schemaName",
        "artifactId",
        "instruction",
        "template",
        "context",
        "rules",
        "outputPath",
        "resolvedOutputPath",
    )
    return signature({k: info.get(k) for k in fields})


def instructions(s):
    status = check.openspec("status", "--change", s["id"])
    need(
        status["schemaName"] == "spec-driven"
        and Path(status["changeRoot"]) == folder(s)
        and status["planningHome"]["kind"] == "repo",
        "仅支持本地 spec-driven，有其他 store/schema 时请只读核对",
    )
    for item in status["artifacts"]:
        name = item["id"]
        if name not in s["instructions"]:
            need(item["status"] == "ready", f"产物 {name} 已提前写入或依赖未满足，请核对")
            info = check.openspec("instructions", name, "--change", s["id"])
            need(
                info["artifactId"] == name
                and not info["existingOutputPaths"]
                and not info.get("lifecycleError"),
                "规划输入冲突",
            )
            s["instructions"][name] = rule_hash(info)
            write(s, "读取产物规则", artifact=name)
            return info
        if item["status"] != "done":
            return check.openspec("instructions", name, "--change", s["id"])
    return None


def configure(s, args, incremental=False):
    """配置变更范围与执行模式。修订默认增量合并，显式 --reset-scope 才整体替换。"""
    reset = not incremental or getattr(args, "reset_scope", False)
    targets = scope(args.target) if reset else scope(sorted(set(s["targets"]) | set(args.target)))
    inputs = scope(args.input) if reset else scope(sorted(set(s["inputs"]) | set(args.input)))
    generated = (
        scope(args.generated) if reset else scope(sorted(set(s["generated"]) | set(args.generated)))
    )
    also = scope(args.also) if reset else scope(sorted(set(s["also"]) | set(args.also)))
    explicit_exclude = {}
    for exclusion in args.exclude:
        path, sep, why = exclusion.partition("=")
        need(sep and why, "排除格式为 path=原因")
        explicit_exclude[path] = why
    if reset:
        exclude = explicit_exclude
    else:
        promoted = {scope_key(p) for p in (args.target + args.input)} - {
            scope_key(p) for p in explicit_exclude
        }
        exclude = {p: why for p, why in s["exclude"].items() if scope_key(p) not in promoted}
        exclude.update(explicit_exclude)
    s.update(
        mode=args.mode or s["mode"],
        targets=targets,
        inputs=inputs,
        generated=generated,
        also=also,
        exclude=exclude,
    )
    validate_scope(s)


def new(args, project=None):
    name = change_id(args.change)
    need(not lookup(name), "同一工作区已有此实例，请用 next")
    active = check.openspec("list")["changes"]
    need(
        not any(c["name"] == name for c in active) and not clean_path(CHANGES + name).exists(),
        "已有同名变更，禁止补登记",
    )
    need(
        not any(
            re.fullmatch(r"\d{4}-\d{2}-\d{2}-" + re.escape(name), p.name)
            for p in (ROOT / "openspec/changes/archive").glob("*")
        ),
        "已有同名归档",
    )
    config = next(
        (
            clean_path("openspec/config." + ext)
            for ext in ("yaml", "yml")
            if clean_path("openspec/config." + ext).is_file()
        ),
        None,
    )
    need(
        config and re.search(r"(?m)^schema:[ \t]*spec-driven[ \t]*(?:#.*)?$", config.read_text(encoding="utf-8")),
        "请先核实本地 spec-driven 项目配置",
    )
    s = create(name, project=project)
    s["approvalMode"] = args.approval_mode
    check_branch(s)
    s["tools"] = native.fingerprint()
    configure(s, args)
    s["protected"] = archive.protected_snapshot()
    s["protectedIndex"] = archive.protected_index()
    s["beforePlan"] = workspace(s, planning=True)
    run("openspec", "new", "change", name)
    register(s)
    first = instructions(s)
    return dict(active=[c["name"] for c in active], **guide(s), plan=first)


def prepare_a(s):
    need(set(s["instructions"]) == {"proposal", "design", "specs", "tasks"}, "缺少产物前指令记录")
    for name, digest in s["instructions"].items():
        need(
            rule_hash(check.openspec("instructions", name, "--change", s["id"])) == digest,
            "规划规则变化，请 revise A 后逐项核对 " + name,
        )
    need(workspace(s, planning=True) == s["beforePlan"], "规划期间工作区有额外改动，请核对来源后 revise A")
    info, _ = check.check(SimpleNamespace(change=s["id"], also=s["also"]))
    need(not info["done"], "初次申请 A 需全部任务未勾选")
    # 快照只归一化任务进度，文件范围、实际规则与依赖均是审批内容。
    s["tasks"] = info["tasks"]
    s["planHash"] = info["plan_sha256"]
    s["plan"] = plan_files(s)
    s["config"] = manifest(["openspec/config.yaml", "openspec/config.yml"])
    s["start"] = workspace(s)
    s["excludedAtA"] = manifest(s["exclude"])
    s["caps"] = info["capabilities"]
    s["scenarios"] = info["scenarios"]
    s["requirements"] = evidence.requirements(folder(s) / "tasks.md", s["tasks"], info["task_scenarios"])
    evidence.begin_task(s)


def check_scope(s):
    """计划外的已有差异须保持原样，新增或修改文件必须已登记为目标。"""
    if not approval.automatic(s, "A"):
        return
    need(s["targets"], f"请先用 SD revise {s['id']} A --target 文件 逐项登记实现和测试目标")
    before, current = s["start"], workspace(s)
    allowed = set(s["targets"] + s["generated"]) | {CHANGES + s["id"] + "/tasks.md"}
    drift = sorted(path for path in set(before["files"]) | set(current["files"])
                   if path not in allowed and any(before[key].get(path) != current[key].get(path)
                                                  for key in ("files", "modes")))
    need(not drift, f"范围外文件变化 {drift[:8]}，请核对来源，必要时 revise A")


def a_body(s):
    check_scope(s)
    need(
        s["plan"] == plan_files(s) and s["config"] == manifest(s["config"]),
        "A 产物或配置变化，回到 DRAFT 重新检查",
    )
    return dict(
        **initial(s),
        **{
            k: s[k]
            for k in (
                "targets",
                "inputs",
                "exclude",
                "generated",
                "also",
                "mode",
                "plan",
                "planHash",
                "tasks",
                "requirements",
                "excludedAtA",
                "initial",
                "beforePlan",
                "start",
                "instructions",
                "config",
                "protected",
                "protectedIndex",
                "caps",
            )
        },
    )


def verify_progress(s):
    raw = (folder(s) / "tasks.md").read_text(encoding="utf-8").splitlines()
    completed = s["completed"]
    need(len(completed) <= len(s["tasks"]), "进度超出任务总数")
    for i, item in enumerate(s["tasks"]):
        number = item["description"].split()[0]
        mark = "x" if i < len(completed) else " "
        need(
            raw[item["line"] - 1] == f"- [{mark}] {item['description']}",
            "存在手动勾选或异常任务行 " + number,
        )
        if mark == "x":
            row = completed[i]
            rev = row["review"]
            need(
                row["task"] == number
                and rev in s["reviews"]
                and file_hash(evidence.artifact(s, rev["id"], ".md")) == rev["digest"]
                and file_hash(evidence.artifact(s, rev["package"]["id"], ".diff")) == rev["package"]["digest"]
                and row["tests"]
                and all(
                    r in s["evidence"]
                    and r["task"] == number
                    and not r["red"]
                    and not r["issues"]
                    and file_hash(evidence.artifact(s, r["id"], ".log")) == r["digest"]
                    and all(
                        file_hash(
                            instance_dir(s)
                            / "evidence"
                            / (r["id"] + "-" + rep["digest"] + Path(rep["path"]).suffix)
                        )
                        == rep["digest"]
                        for rep in r["reports"]
                    )
                    for r in row["tests"]
                ),
                "已完成任务缺少证据 " + number,
            )
    if len(completed) < len(s["tasks"]):
        return s["tasks"][len(completed)]["description"].split()[0]
    return "final"


def execution(s):
    archive.assert_unchanged(s)
    approval.require(s, "A", a_body(s))
    if "B" in s["requests"]:
        need(approval.record(s, "B")[0] != "rescope", "审批端要求修改范围，须重新申请 A")
    return verify_progress(s)


def b_body(s):
    need(execution(s) == "final", "尚有任务未完成")
    need("preview" in s, "还未生成预览")
    final = evidence.verify(s, "final")
    return dict(
        **initial(s),
        coverage=final["coverage"],
        a=s["requests"]["A"],
        candidate=workspace(s),
        completed=s["completed"],
        reviews=s["reviews"],
        tests=s["evidence"],
        manual=evidence.manual(s, final["tests"]),
        preview=archive.preview(s),
    )


def takeover(s, applicant):
    return dict(
        **initial(s),
        applicant=applicant,
        owner=s["owner"],
        epoch=s["epoch"],
        stage=s["stage"],
        current=workspace(s),
        last=s.get("lastWork"),
        transaction=s.get("transaction"),
    )


def owner(s):
    need(is_owner(s, session()), "当前会话没有执行权，先 claim 或交接")


def claim(s, args):
    who = session()
    need(not is_retired(s, who), "旧会话已失效，请使用新的会话 ID")
    if is_owner(s, who):
        return dict(owner=owner_display(s), epoch=s["epoch"])
    if s["owner"]:
        body = takeover(s, who)
        if args.request_takeover:
            return approval.submit(s, "takeover", body)
        approval.require(s, "takeover", body)
        s["retired"].append(s["owner"])
        s["requests"].pop("takeover", None)
    s["owner"] = who
    s["client"] = client()
    s["epoch"] += 1
    masked = owner_display(s)
    write(s, "交接执行权", owner=masked, epoch=s["epoch"])
    return dict(owner=masked, epoch=s["epoch"])


def inspect(s, uid):
    request = load(approval.file_for(uid))
    gate = request["gate"]
    if gate == "takeover":
        _, old = approval.record(s, gate)
        body = takeover(s, old["applicant"])
        details = "只移交执行权。请先核对原会话、后台任务和未完成事务。"
    else:
        archive.assert_unchanged(s)
        need(s["stage"] == "AWAITING_" + gate, "此版本未等待审批")
        if gate == "A":
            need(workspace(s) == s["start"] and not s["completed"], "申请后已修改，须重新申请 A")
            verify_progress(s)
            body = a_body(s)
            details = "批准本次实施，不含提交、推送及归档。"
        else:
            body = b_body(s)
            details = "授权按以下预览同步与归档，不含提交或推送。\n" + archive.summary(s, body["preview"])
            for row in s["reviews"]:
                details += "\n审查记录\n" + evidence.artifact(s, row["id"], ".md").read_text(encoding="utf-8")
        if s["exclude"]:
            details += "\n⚠ 排除项，逐一核对构建和测试依赖\n"
            for p, why in s["exclude"].items():
                delta = git("diff", "--numstat", s["base"], "--", ":(literal)" + p)
                current = file_hash(clean_path(p))
                details += f"{p} · {why} · {delta or '无已跟踪净差异'}\n登记时 {s['initial'][p]} · A 时 {s['excludedAtA'][p]} · 当前 {current}\n"
        for name in sorted(s["plan"]):
            details += "\n" + name + "\n" + (folder(s) / name).read_text(encoding="utf-8")
        details += "\n工作区差异（含暂存区）\n" + diff_text(s)
    return approval.display(s, uid, body, details)


def _format_test_command(name, progress, rule, red=False):
    parts = ["SD", "test", name, progress]
    if red:
        parts.append("--red")
    if rule.get("static"):
        parts.append("--static")
    if rule.get("timezone"):
        parts.extend(["--timezone", rule["timezone"]])
    for rep in rule.get("reports", []):
        parts.extend(["--report", rep])
    parts.append("--")
    cmd_str = shlex.join(rule["command"])
    full = shlex.join(parts) + " " + cmd_str
    if len(full) > 512:
        return f"SD next {name} --details --offset 0 --limit 1"
    return full


def _extract_headings(body):
    headings = []
    fence = None
    for idx, line in enumerate(body.splitlines(), 1):
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if fence is None:
            m_f = indent <= 3 and re.match(r"^(`{3,}|~{3,})", stripped)
            if m_f:
                fence = (m_f.group(1)[0], len(m_f.group(1)))
                continue
            m_h = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
            if m_h:
                headings.append((idx, len(m_h.group(1)), m_h.group(2)))
        else:
            ch, count = fence
            if indent <= 3 and re.match(rf"^{re.escape(ch)}{{{count},}}\s*$", stripped):
                fence = None
    return headings


def _extract_section(body, query):
    lines = body.splitlines()
    headings = _extract_headings(body)
    q = query.strip().lower()
    matched = []
    for i, (line_no, level, title) in enumerate(headings):
        if q not in title.lower():
            continue
        end_line = len(lines)
        for next_line, next_level, _ in headings[i + 1 :]:
            if next_level <= level:
                end_line = next_line - 1
                break
        matched.append("\n".join(lines[line_no - 1 : end_line]))
    if not matched:
        avail = "、".join(title for _, _, title in headings[:20]) or "无 Markdown 标题"
        raise ValueError(f"未找到匹配章节 {query!r}；可用标题：{avail}")
    return "\n\n".join(matched)


def guide(s, details=False, offset=0, limit=20):
    need(offset >= 0 and 1 <= limit <= 100, "--offset 须 >= 0 且 --limit 须在 1..100")
    name = s["id"]
    stage = s["stage"]
    who = current_session()
    result = dict(
        change=name,
        instance=s["instance"],
        client=s["client"],
        stage=stage,
        owner=owner_display(s),
        owned=bool(who and is_owner(s, who)),
        epoch=s["epoch"],
        last=public_event(s.get("last")),
        progress=len(s["completed"]),
        approvalMode=s.get("approvalMode", "strict"),
    )
    if stage == "ARCHIVED":
        need(
            load(instance_dir(s) / "completed.json")["request"] == s["requests"]["B"]["request"],
            "归档收据异常",
        )
        return dict(**result, next=f"SD audit --change {name}")
    if stage == "ARCHIVING":
        approval.require(s, "A")
        body = approval.require(s, "B")
        archive.remaining(s, body)
        return dict(**result, next=f"SD archive {name}", transaction=s["transaction"])
    archive.assert_unchanged(s)
    if stage == "DRAFT":
        status = check.openspec("status", "--change", name)
        todo = next((a for a in status["artifacts"] if a["status"] != "done"), None)
        result["next"] = f"SD plan {name}" if todo else f"SD request {name} A"
        if todo:
            result["artifact"] = todo["id"]
    else:
        need("A" in s["requests"], "无 A 请求，拒绝接续")
        a = a_body(s)
        progress = verify_progress(s)
        for gate in ("A", "B"):
            if gate not in s["requests"]:
                break
            status, data = approval.record(s, gate)
            result[gate] = status
            if status == "rescope":
                result["stage"] = "DRAFT"
                result["next"] = f"SD revise {name} A"
                result["include"] = load(approval.DECISIONS / (s["requests"][gate]["request"] + ".json"))[
                    "note"
                ]
                return result
            if status in ("rejected", "revoked"):
                result["stage"] = "DRAFT" if gate == "A" else "VERIFYING"
                result["next"] = f"SD revise {name} {gate}"
                return result
            if gate == "A":
                need(data == a, "A 输入不匹配")
            else:
                need(data == b_body(s), "B 输入变化，请重新验收")
            if status == "pending":
                if gate == "A":
                    need(workspace(s) == s["start"], "待批 A 工作区变化")
                backend = platform_compat.approval_backend(Path(__file__).resolve().parent)
                result["queueArgv"] = backend["argv"]
                result["queue"] = backend["command"]
                result["request"] = s["requests"][gate]["request"]
                if backend["supported"]:
                    result["next"] = "请用户打开审批队列"
                else:
                    result["approvalBlocked"] = backend["capability"]
                    result["next"] = "当前环境无可用本机审批端，保留待审请求供具备系统认证的环境处理"
                return result
        if "B" in s["requests"]:
            result.update(stage="READY_TO_ARCHIVE" if status == "passed" else "ACCEPTED", next=f"SD archive {name}")
        else:
            final = progress == "final"
            result.update(stage="VERIFYING" if final else "IMPLEMENTING", task=progress)
            ev = evidence.status(s, progress)
            if ev["integrityIssues"]:
                first_issue = ev["integrityIssues"][0]
                result.update(
                    blocked=True,
                    reason=first_issue["message"],
                    evidence=dict(
                        state="corrupted",
                        issueCount=len(ev["integrityIssues"]),
                        firstIssue=first_issue,
                    ),
                    next=f"核对缺失或损坏的证据现场（禁止补造）；如需重验可执行 SD revise {name} A",
                )
                return result
            total_checks = sum(
                len(entry["checks"])
                for num, entry in s["requirements"].items()
                if progress in (num, "final")
            )
            missing_list = [dict(task=num, **rule) for num, rule in ev["missingChecks"]]
            ev_summary = dict(
                state=ev["state"],
                requiredCount=total_checks,
                satisfiedCount=max(0, total_checks - len(missing_list)),
                missingCount=len(missing_list),
                reviewOk=ev["reviewOk"],
            )
            if ev["missingScenarios"]:
                ev_summary["missingScenarios"] = ev["missingScenarios"]
            result["evidence"] = ev_summary
            current = ev["inputs"]
            if ev["reviewBlocked"]:
                result.update(blocked=True, reason="审查存在阻塞项，修复后重测并重新审查",
                              next=f"核对审查记录并修复，再执行 SD package {name}")
                return result
            if ev["failures"]:
                failure = ev["failures"][0]
                result.update(blocked=True, reason=str(failure["issues"])[:500],
                              next=_format_test_command(name, progress, dict(
                                  command=failure["command"], reports=failure["patterns"],
                                  static=failure["static"], timezone=failure["timezone"]), red=failure["red"]))
                return result
            if ev["needsRed"]:
                rule = next(rule for rule in s["requirements"][progress]["checks"] if not rule.get("static"))
                result["next"] = _format_test_command(name, progress, rule, red=True)
                result["nextCheck"] = rule
                result["evidence"]["state"] = "red_needed"
                return result
            if not ev["hasActualTest"] or missing_list or ev["missingScenarios"]:
                if details:
                    result["missing"] = missing_list[offset : offset + limit]
                    result["pagination"] = dict(
                        offset=offset,
                        limit=limit,
                        totalMissing=len(missing_list),
                        hasMore=(offset + limit) < len(missing_list),
                    )
                    result["requiredCounts"] = {
                        num: len(entry["checks"])
                        for num, entry in s["requirements"].items()
                        if progress in (num, "final")
                    }
                    result["next"] = (
                        _format_test_command(name, progress, missing_list[0])
                        if missing_list
                        else f"SD test {name} {progress} -- <命令>"
                    )
                elif missing_list:
                    first = missing_list[0]
                    result["nextCheck"] = {
                        k: v for k, v in first.items() if v not in (None, [], False) or k in ("task", "command")
                    }
                    result["next"] = _format_test_command(name, progress, first)
                    if len(missing_list) > 1:
                        result["detailsHint"] = f"SD next {name} --details --offset 0 --limit 20"
                else:
                    result["next"] = f"SD test {name} {progress} -- <命令>"
            elif not ev["reviewOk"]:
                package = s.get("package", {})
                if package.get("inputs") == current and package["task"] == progress:
                    kind_hint = "independent" if s["mode"] == "sdd" else "<self或independent>"
                    result["next"] = (
                        f"SD review {name} {progress} --kind {kind_hint} --file <记录> --snapshot {package['inputs']}"
                    )
                    result["package"] = str(evidence.artifact(s, package["id"], ".diff"))
                elif s["mode"] == "inline":
                    result["next"] = f"SD review {name} {progress} --kind self --file <记录>"
                else:
                    result["next"] = f"SD package {name}"
            elif not final:
                result["next"] = f"SD done {name} {progress}"
            elif "preview" not in s:
                result["next"] = f"SD preview {name}"
            else:
                try:
                    archive.preview(s)
                except ValueError as e:
                    result["previewReady"] = False
                    result["previewReason"] = str(e)
                    result["next"] = f"在隔离预览副本完成主规格合并或重跑 SD preview {name}"
                else:
                    result["previewReady"] = True
                    result["next"] = f"SD request {name} B"
    return result


def effective_stage(s):
    """只读计算与 SD next 一致的实时阶段；漂移或校验失败时返回 (持久化阶段, False, 原因)。"""
    try:
        check_branch(s)
        need(s["tools"]["controller"] == native.controller(), "关键校验器指纹变化")
        return guide(s)["stage"], True, None
    except ValueError as e:
        return s["stage"], False, str(e)


def revise(s, args):
    need(s["stage"] != "ARCHIVED", "已归档的变更不能重置")
    if s["stage"] == "ARCHIVING":
        archive.assert_untouched_transaction(s)
        write(s, "退出未落盘归档事务", transaction=s.get("transaction"))
        for k in ("transaction", "index", "archiveWrites"):
            s.pop(k, None)
    gates = ("A", "B") if args.gate == "A" else ("B",)
    if args.gate == "B":
        bad_opts = [
            flag
            for flag, active in (
                ("--target", args.target),
                ("--input", args.input),
                ("--generated", args.generated),
                ("--exclude", args.exclude),
                ("--also", args.also),
                ("--mode", args.mode),
                ("--reset-scope", args.reset_scope),
                ("--refresh-baseline", args.refresh_baseline),
            )
            if active
        ]
        need(
            not bad_opts,
            f"revise B 不支持修改范围、模式或基线参数（{', '.join(bad_opts)}）；请改用 SD revise {s['id']} A",
        )
        need(execution(s) == "final", "不能跳过 A 或未完成任务")
    else:
        if args.refresh_baseline:
            refreshed = archive.refresh_protected_baseline(s)
            if refreshed["changed"]:
                write(s, "刷新受保护基线", sources=refreshed["sources"], paths=refreshed["paths"])
        else:
            archive.assert_unchanged(s)
        required = set()
        for gate in ("A", "B"):
            if gate in s["requests"] and approval.record(s, gate)[0] == "rescope":
                required.add(load(approval.DECISIONS / (s["requests"][gate]["request"] + ".json"))["note"])
        if any(
            [
                args.target,
                args.input,
                args.generated,
                args.exclude,
                args.also,
                args.mode,
                args.reset_scope,
            ]
        ):
            configure(s, args, incremental=True)
        need(required.issubset(s["targets"]), "请把审批端指定路径列入 --target")
        s["beforePlan"] = workspace(s, planning=True)
        if s["completed"]:
            plan = folder(s) / "tasks.md"
            raw = plan.read_bytes()
            lines = raw.splitlines(keepends=True)
            for item in s["tasks"][: len(s["completed"])]:
                i = item["line"] - 1
                need(
                    lines[i].rstrip() == ("- [x] " + item["description"]).encode(),
                    "只可撤销本实例写入的勾选，请核对任务表",
                )
                lines[i] = b"- [ ]" + lines[i][5:]
            atomic(plan, b"".join(lines), native.sha(raw))
        for k in ("tasks", "start", "plan", "config"):
            s.pop(k, None)
        s.update(completed=[], evidence=[], reviews=[], revision=s["revision"] + 1)
        for name in s["instructions"]:
            s["instructions"][name] = rule_hash(check.openspec("instructions", name, "--change", s["id"]))
    for gate in gates:
        if gate in s["requests"]:
            s["history"].append(s["requests"].pop(gate))
    s.pop("preview", None)
    s.pop("frozenPreview", None)
    s["stage"] = "DRAFT" if args.gate == "A" else "VERIFYING"
    write(s, "重新检查" if approval.automatic(s, args.gate) else "重新送审", gate=args.gate)
    return guide(s)


def dispatch(s, args, argv):
    op = args.action
    if op == "claim":
        return claim(s, args)
    owner(s)
    if op == "release":
        s["retired"].append(s["owner"])
        s["owner"] = None
        write(s, "释放执行权")
        return dict(released=True)
    if op == "revise":
        return revise(s, args)
    if op == "archive":
        need(s["stage"] in ("AWAITING_B", "READY_TO_ARCHIVE", "ARCHIVING"), "没有可归档候选")
        if s["stage"] == "ARCHIVING":
            approval.require(s, "A")
            body = approval.require(s, "B")
        else:
            body = approval.require(s, "B", b_body(s))
        return archive.apply(s, body)
    archive.assert_unchanged(s)
    if op == "plan":
        need(s["stage"] == "DRAFT", "仅可在规划阶段读取产物指令")
        return instructions(s) or guide(s)
    if op == "request" and args.gate in s["requests"]:
        return dict(guide(s), request=s["requests"][args.gate]["request"])
    if op == "request" and args.gate == "A":
        need(s["stage"] == "DRAFT", "当前不可发起 A")
        prepare_a(s)
        return approval.submit(s, "A", a_body(s))
    need(
        s["stage"] not in ("ARCHIVING", "ARCHIVED") and "B" not in s["requests"],
        "候选已冻结，请先重新申请验收",
    )
    current = execution(s)
    if op == "request":
        need(args.gate == "B", "检查阶段错误")
        body = b_body(s)
        if approval.automatic(s, "B"):
            need(not body["manual"], "证据无法自动核验，请分开运行或提供新鲜 JUnit XML / Jest JSON")
        archive.freeze(s, body["preview"])
        return approval.submit(s, "B", body)
    if op == "preview":
        need(current == "final", "任务未完成")
        if approval.automatic(s, "B"):
            evidence.verify(s, "final")
        return archive.prepare(s)
    if op == "package":
        return evidence.package(s, current)
    need(current == args.task, "当前任务为 " + current)
    if op == "test":
        return evidence.run_test(s, args, argv)
    if op == "review":
        return evidence.review(s, args)
    if op == "done":
        need(current != "final", "最终验收不能手动勾选")
        proof = evidence.verify(s, current)
        row = s["tasks"][len(s["completed"])]
        path = folder(s) / "tasks.md"
        raw = path.read_bytes()
        lines = raw.splitlines(keepends=True)
        i = row["line"] - 1
        need(lines[i].rstrip() == ("- [ ] " + row["description"]).encode(), "任务正文发生变化")
        lines[i] = b"- [x]" + lines[i][5:]
        atomic(path, b"".join(lines), native.sha(raw))
        s["completed"].append(dict(task=current, **proof))
        evidence.begin_task(s)
        s["stage"] = "VERIFYING" if len(s["completed"]) == len(s["tasks"]) else "IMPLEMENTING"
        write(s, "完成任务", task=current)
        return guide(s)
    raise ValueError("不支持的操作")


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    for op in (
        "doctor",
        "read",
        "path",
        "new",
        "plan",
        "next",
        "claim",
        "release",
        "inspect",
        "request",
        "revise",
        "test",
        "review",
        "package",
        "done",
        "preview",
        "archive",
        "audit",
        "relink",
        "hook",
    ):
        cmd = sub.add_parser(op, allow_abbrev=False)
        if op in ("read", "path"):
            cmd.add_argument("skill")
            cmd.add_argument("--change")
        elif op == "audit":
            cmd.add_argument("--change")
            cmd.add_argument("--since")
            cmd.add_argument("--staged", action="store_true")
        elif op == "relink":
            cmd.add_argument("--from", dest="sources", action="append", default=[])
            cmd.add_argument("--allow-moved", action="store_true")
            cmd.add_argument("--apply", action="store_true")
        elif op == "hook":
            cmd.add_argument("--install", action="store_true")
        elif op not in ("doctor", "relink"):
            if op == "next":
                cmd.add_argument("change", nargs="?")
            else:
                cmd.add_argument("change")
        if op == "read":
            cmd.add_argument("--full", action="store_true")
            cmd.add_argument("--section")
            cmd.add_argument("--offset", type=int)
            cmd.add_argument("--limit", type=int)
        if op == "next":
            cmd.add_argument("--details", action="store_true")
            cmd.add_argument("--offset", type=int, default=0)
            cmd.add_argument("--limit", type=int, default=20)
        if op == "new":
            cmd.add_argument("--approval-mode", choices=["auto", "strict"], default="auto")
        if op in ("new", "revise"):
            for key in ("target", "input", "generated", "exclude", "also"):
                cmd.add_argument("--" + key, action="append", default=[])
            cmd.add_argument("--mode", choices=["inline", "sdd"], default="inline" if op == "new" else None)
        if op == "revise":
            cmd.add_argument("--reset-scope", action="store_true")
            cmd.add_argument("--refresh-baseline", action="store_true")
        if op in ("request", "revise"):
            cmd.add_argument("gate", choices=["A", "B"])
        if op == "claim":
            cmd.add_argument("--request-takeover", action="store_true")
        if op == "inspect":
            cmd.add_argument("uid")
        if op in ("test", "review", "done"):
            cmd.add_argument("task")
        if op == "test":
            cmd.add_argument("--red", action="store_true")
            cmd.add_argument("--static", action="store_true")
            cmd.add_argument("--report", action="append", default=[])
            cmd.add_argument("--timezone")
            cmd.add_argument("--timeout", type=int, default=1200)
        if op == "review":
            cmd.add_argument("--file", required=True)
            cmd.add_argument("--snapshot")
            cmd.add_argument("--kind", choices=["self", "independent"], required=True)
    return p


def main():
    params = sys.argv[1:]
    argv = []
    if params[:1] == ["test"] and "--" in params:
        pos = params.index("--")
        argv = params[pos + 1 :]
        params = params[:pos]
    args = parser().parse_args(params)
    op = args.action
    if op == "doctor":
        return native.doctor()
    if op in ("read", "path"):
        file, body = native.resolve(args.skill)
        print(file)
        if op == "read":
            context = lookup(args.change) if args.change else None
            need(not args.change or context, "此变更未登记")
            if context:
                stage, verified, reason = effective_stage(context)
                header_line = (
                    f"当前阶段 {stage}。仅采用本阶段方法，权限以项目及用户授权为准。"
                    if verified
                    else f"当前阶段 未核实（持久化阶段 {stage}；{reason}）。仅作只读参考，权限以项目及用户授权为准。"
                )
            else:
                header_line = "当前阶段 只读。仅采用本阶段方法，权限以项目及用户授权为准。"
            prefix = (
                header_line
                + "\n禁止擅自建 worktree、提交、删除执行证据或自动收尾。\n合并规格只在隔离副本。完成后返回 SD next。"
            )
            print(prefix)
            if args.section:
                print(_extract_section(body, args.section))
            elif args.offset is not None or args.limit is not None:
                start = args.offset if args.offset is not None else 0
                span = args.limit if args.limit is not None else 8000
                need(start >= 0 and span >= 1, "--offset 须 >= 0 且 --limit 须 >= 1")
                end = min(len(body), start + span)
                print(body[start:end])
                if end < len(body):
                    print(
                        f"\n[已显示字符 {start}..{end} / {len(body)}；继续读取：SD read {args.skill} --offset {end} --limit {span}]"
                    )
                else:
                    print(f"\n[已显示字符 {start}..{end} / {len(body)}（已到末尾）]")
            elif args.full or len(body) <= READ_INLINE_LIMIT:
                print(body)
            else:
                byte_len = len(body.encode("utf-8"))
                line_len = len(body.splitlines())
                headings = _extract_headings(body)
                print(
                    f"[正文较大：{len(body)} 字符 / {byte_len} 字节 / {line_len} 行，未直接全部输出以免挤占上下文]"
                )
                if headings:
                    print("目录（最多显示前 30 条）：")
                    for _, level, title in headings[:30]:
                        print("  " * (level - 1) + f"- {title}")
                print(
                    f"按需读取：SD read {args.skill} --section <标题关键词> | "
                    f"SD read {args.skill} --offset 0 --limit 8000 | "
                    f"SD read {args.skill} --full | SD path {args.skill}"
                )
        return
    if op == "audit":
        return audit.check(args)
    if op == "relink":
        return audit.relink(args)
    if op == "hook":
        return audit.hook(args.install)
    if op == "next":
        current_session()
    if op == "next" and not args.change:
        active_list = [r["name"] for r in check.openspec("list")["changes"]]
        archiving_list = unfinished_transactions()
        candidates = sorted(set(active_list) | set(archiving_list))
        if len(candidates) != 1:
            if archiving_list:
                owners = {}
                for cid in archiving_list:
                    inst = lookup(cid)
                    if inst:
                        owners[cid] = dict(owner=owner_display(inst), owned=is_owner(inst))
                if len(archiving_list) == 1:
                    only = archiving_list[0]
                    hint = (
                        f"SD archive {only}"
                        if owners.get(only, {}).get("owned")
                        else f"SD next {only}"
                    )
                else:
                    hint = "SD next ID"
                return dict(
                    active=active_list,
                    archiving=archiving_list,
                    archivingOwners=owners,
                    next=hint,
                )
            return dict(active=active_list, next="SD next ID" if active_list else "SD new ID")
        args.change = candidates[0]
    if op == "new":
        need(branch() not in {"", "main", "master"}, "业务实施请先使用专用分支")
        change_id(args.change)
        config = next(
            (
                clean_path("openspec/config." + ext)
                for ext in ("yaml", "yml")
                if clean_path("openspec/config." + ext).is_file()
            ),
            None,
        )
        need(
            config
            and re.search(
                r"(?m)^schema:[ \t]*spec-driven[ \t]*(?:#.*)?$", config.read_text(encoding="utf-8")
            ),
            "请先核实本地 spec-driven 项目配置",
        )
        project = ensure_repository_for_new()
        with lock(worktree_lock(project), shared=False):
            return new(args, project=project)
    s = lookup(args.change)
    if not s and op == "next":
        linked = audit.lookup_linked_archived(args.change)
        if linked is not None:
            return linked
    need(s, "未登记此工作区、分支和变更实例。禁止补造历史")
    check_branch(s)
    if op == "inspect":
        need(s["tools"]["controller"] == native.controller(), "关键校验器指纹变化")
        return inspect(s, args.uid)
    if op == "next":
        try:
            need(s["tools"]["controller"] == native.controller(), "关键校验器指纹变化")
            result = guide(s, details=args.details, offset=args.offset, limit=args.limit)
        except ValueError as e:
            who = current_session()
            result = dict(
                blocked=True,
                reason=str(e),
                approvalMode=s.get("approvalMode", "strict"),
                stage=s["stage"],
                owner=owner_display(s),
                owned=bool(who and is_owner(s, who)),
                next="核对质量快照、差异和执行环境",
            )
            if s["stage"] == "ARCHIVING":
                if archive.is_untouched_transaction(s):
                    result.update(
                        untouchedTransaction=True,
                        next=f"SD revise {s['id']} B",
                    )
                else:
                    result.update(
                        untouchedTransaction=False,
                        next=f"保持现场禁止重置，核对后执行 SD archive {s['id']}",
                    )
            elif s["stage"] not in ("ARCHIVING", "ARCHIVED"):
                refresh_info = archive.can_refresh_protected_baseline(s)
                if refresh_info is not None:
                    paths = refresh_info["paths"]
                    result.update(
                        refreshable=True,
                        approvedSources=refresh_info["sources"],
                        changedProtectedCount=len(paths),
                        changedProtected=paths[args.offset : args.offset + args.limit]
                        if args.details
                        else paths[:10],
                        next=f"SD revise {s['id']} A --refresh-baseline",
                    )
                elif "A" in s["requests"]:
                    try:
                        approval.require(s, "A", a_body(s))
                    except ValueError:
                        result.update(
                            stage="DRAFT", next=f"核对规划和范围，需要修订时执行 SD revise {s['id']} A"
                        )
                    else:
                        if "B" in s["requests"]:
                            result.update(
                                stage="VERIFYING", next=f"核对候选，需要复验时执行 SD revise {s['id']} B"
                            )
            return result
        if s["stage"] != "ARCHIVED" and (not s["owner"] or not is_owner(s, current_session())):
            result.update(next="SD claim " + s["id"])
            if s["owner"]:
                result["conflict"] = (
                    "请原会话 release，失联时可执行 SD claim " + s["id"] + " --request-takeover"
                )
                if "takeover" in s["requests"]:
                    result["takeover"] = s["requests"]["takeover"]["request"]
        return result
    with lock(worktree_lock(s["project"]), shared=(op != "archive")):
        refresh_identity_location(s["project"])
        with lock(instance_dir(s)):
            need(lookup(args.change) == s, "并发状态变化，请重新查询")
            if op != "claim":
                owner(s)
            tools = native.fingerprint()
            if tools != s.get("tools"):
                need(s["tools"]["controller"] == tools["controller"], "关键校验器指纹变化，暂停核查安装包")
                native.doctor()
                old = s.get("tools")
                s["tools"] = tools
                write(s, "工具探测", before=old, after=tools)
            if op != "claim":
                # 只有受控写操作记录新观察到的决定。查询不写状态，决策始终回查原件。
                for gate, req in s["requests"].items():
                    if gate == "takeover" or approval.automatic(s, gate):
                        continue
                    status, _ = approval.record(s, gate)
                    observed = s.setdefault("observed", {})
                    if status != "pending" and observed.get(req["request"]) != status:
                        observed[req["request"]] = status
                        write(s, "复核决定", request=req["request"], decision=status)
            return dispatch(s, args, argv)


if __name__ == "__main__":
    platform_compat.configure_utf8_stdio()
    try:
        result = main()
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        subprocess.SubprocessError,
        ElementTree.ParseError,
        RuntimeError,
    ) as exc:
        sys.exit("交付停止 — " + str(exc))
