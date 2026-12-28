#!/usr/bin/env python3
"""OpenSpec 交付控制器。入口只接受请求，不接受审批值。"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import argparse
import json
import re
import subprocess
from types import SimpleNamespace
from xml.etree import ElementTree

import approval
import archive
import audit
import check
import evidence
import native
from native import need, run, signature
from state import (
    CHANGES,
    ROOT,
    atomic,
    change_id,
    check_branch,
    clean_path,
    client,
    create,
    current_session,
    diff_text,
    file_hash,
    git,
    instance_dir,
    load,
    lock,
    lookup,
    manifest,
    owner_display,
    register,
    root_lock,
    scope,
    scope_key,
    session,
    tree,
    validate_scope,
    workspace,
    write,
)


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
    return {
        k: s[k] for k in ("id", "root", "instance", "branch", "base", "protocol", "project", "revision")
    }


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


def new(args):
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
        config and re.search(r"(?m)^schema:[ \t]*spec-driven[ \t]*(?:#.*)?$", config.read_text()),
        "请先核实本地 spec-driven 项目配置",
    )
    s = create(name)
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
    s["requirements"] = evidence.requirements(folder(s) / "tasks.md", s["tasks"])
    evidence.begin_task(s)


def a_body(s):
    need(
        s["plan"] == plan_files(s) and s["config"] == manifest(s["config"]),
        "A 产物或配置变化，回到 DRAFT 重新审批",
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
    raw = (folder(s) / "tasks.md").read_text().splitlines()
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
            need(
                row["task"] == number
                and row["review"] in s["reviews"]
                and row["tests"]
                and all(
                    r in s["evidence"]
                    and r["task"] == number
                    and not r["red"]
                    and not r["issues"]
                    and file_hash(evidence.artifact(s, r["id"], ".log")) == r["digest"]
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
    need(s["owner"] == session(), "当前会话没有执行权，先 claim 或交接")


def claim(s, args):
    who = session()
    need(who not in s["retired"], "旧会话已失效，请使用新的会话 ID")
    if s["owner"] == who:
        return dict(owner=who, epoch=s["epoch"])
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
    write(s, "交接执行权", owner=who, epoch=s["epoch"])
    return dict(owner=who, epoch=s["epoch"])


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
                details += "\n审查记录\n" + evidence.artifact(s, row["id"], ".md").read_text()
        if s["exclude"]:
            details += "\n⚠ 排除项，逐一核对构建和测试依赖\n"
            for p, why in s["exclude"].items():
                delta = git("diff", "--numstat", s["base"], "--", ":(literal)" + p)
                current = file_hash(clean_path(p))
                details += f"{p} · {why} · {delta or '无已跟踪净差异'}\n登记时 {s['initial'][p]} · A 时 {s['excludedAtA'][p]} · 当前 {current}\n"
        for name in sorted(s["plan"]):
            details += "\n" + name + "\n" + (folder(s) / name).read_text()
        details += "\n工作区差异（含暂存区）\n" + diff_text(s)
    return approval.display(s, uid, body, details)


def guide(s):
    name = s["id"]
    stage = s["stage"]
    who = current_session()
    result = dict(
        change=name,
        instance=s["instance"],
        client=s["client"],
        stage=stage,
        owner=owner_display(s),
        owned=bool(who and s["owner"] == who),
        epoch=s["epoch"],
        last=s["last"],
        progress=len(s["completed"]),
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
                result["next"] = "请用户打开审批队列"
                result["queue"] = "swift " + str(Path(__file__).resolve().with_name("Approval.swift"))
                result["request"] = s["requests"][gate]["request"]
                return result
        if "B" in s["requests"]:
            result.update(stage="ACCEPTED", next=f"SD archive {name}")
        else:
            final = progress == "final"
            result.update(stage="VERIFYING" if final else "IMPLEMENTING", task=progress)
            result["required"] = s["requirements"] if final else s["requirements"][progress]
            current = workspace(s, True)
            if not any(
                r["task"] == progress
                and not r["red"]
                and not r["issues"]
                and not r["static"]
                and r["inputs"] == current
                for r in s["evidence"]
            ):
                result["next"] = f"SD test {name} {progress} -- <命令>"
            elif not any(r["task"] == progress and r["inputs"] == current for r in s["reviews"]):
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
                result["next"] = f"SD request {name} B"
    return result


def revise(s, args):
    need(s["stage"] not in ("ARCHIVING", "ARCHIVED"), "已开始的事务不能重置")
    gates = ("A", "B") if args.gate == "A" else ("B",)
    if args.gate == "B":
        need(execution(s) == "final", "不能跳过 A 或未完成任务")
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
    write(s, "重新送审", gate=args.gate)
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
        need(s["stage"] in ("AWAITING_B", "ARCHIVING"), "没有可归档候选")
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
        need(args.gate == "B", "审批阶段错误")
        body = b_body(s)
        archive.freeze(s, body["preview"])
        return approval.submit(s, "B", body)
    if op == "preview":
        need(current == "final", "任务未完成")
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
        elif op == "hook":
            cmd.add_argument("--install", action="store_true")
        elif op != "doctor":
            if op == "next":
                cmd.add_argument("change", nargs="?")
            else:
                cmd.add_argument("change")
        if op in ("new", "revise"):
            for key in ("target", "input", "generated", "exclude", "also"):
                cmd.add_argument("--" + key, action="append", default=[])
            cmd.add_argument("--mode", choices=["inline", "sdd"], default="inline" if op == "new" else None)
        if op == "revise":
            cmd.add_argument("--reset-scope", action="store_true")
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
            stage = context["stage"] if context else "只读"
            print(
                f"当前阶段 {stage}。仅采用本阶段方法，权限以项目及用户授权为准。\\n禁止擅自建 worktree、提交、删除执行证据或自动收尾。\\n合并规格只在隔离副本。完成后返回 SD next。".replace(
                    "\\n", "\n"
                )
            )
            print(body)
        return
    if op == "audit":
        return audit.check(args)
    if op == "hook":
        return audit.hook(args.install)
    if op == "next" and not args.change:
        candidates = [r["name"] for r in check.openspec("list")["changes"]]
        if len(candidates) != 1:
            return dict(active=candidates, next="SD next ID" if candidates else "SD new ID")
        args.change = candidates[0]
    if op == "new":
        with lock(root_lock() / "registration"):
            return new(args)
    s = lookup(args.change)
    need(s, "未登记此工作区、分支和变更实例。禁止补造历史")
    check_branch(s)
    if op == "inspect":
        need(s["tools"]["controller"] == native.controller(), "关键校验器指纹变化")
        return inspect(s, args.uid)
    if op == "next":
        try:
            need(s["tools"]["controller"] == native.controller(), "关键校验器指纹变化")
            result = guide(s)
        except ValueError as e:
            who = current_session()
            result = dict(
                blocked=True,
                reason=str(e),
                stage=s["stage"],
                owner=owner_display(s),
                owned=bool(who and s["owner"] == who),
                next="核对审批来源、差异和执行环境",
            )
            if s["stage"] not in ("ARCHIVING", "ARCHIVED") and "A" in s["requests"]:
                try:
                    approval.require(s, "A", a_body(s))
                except ValueError:
                    result.update(
                        stage="DRAFT", next=f"核对规划和审批，需要修订时执行 SD revise {s['id']} A"
                    )
                else:
                    if "B" in s["requests"]:
                        result.update(
                            stage="VERIFYING", next=f"核对候选，需要复验时执行 SD revise {s['id']} B"
                        )
            return result
        if s["stage"] != "ARCHIVED" and (not s["owner"] or s["owner"] != current_session()):
            result.update(next="SD claim " + s["id"])
            if s["owner"]:
                result["conflict"] = (
                    "请原会话 release，失联时可执行 SD claim " + s["id"] + " --request-takeover"
                )
                if "takeover" in s["requests"]:
                    result["takeover"] = s["requests"]["takeover"]["request"]
        return result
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
                if gate == "takeover":
                    continue
                status, _ = approval.record(s, gate)
                observed = s.setdefault("observed", {})
                if status != "pending" and observed.get(req["request"]) != status:
                    observed[req["request"]] = status
                    write(s, "复核决定", request=req["request"], decision=status)
        return dispatch(s, args, argv)


if __name__ == "__main__":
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
