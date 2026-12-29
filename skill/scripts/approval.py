"""共用不可变快照。自动检查只产生质量结果，严格请求由独立审批端决定。"""

import json
import re
import uuid

from native import need, signature
from state import BASE, instance_dir, load, now, save, secure, write

QUEUE = BASE / "queue"
DECISIONS = BASE / "authority"


def valid_id(value):
    need(isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value), "请求编号异常")
    return value


def file_for(uid):
    return QUEUE / (valid_id(uid) + ".json")


def automatic(s, gate):
    mode = s.get("approvalMode", "strict")
    need(mode in ("auto", "strict"), "不兼容的实例模式，请使用原控制器")
    return mode == "auto" and gate in ("A", "B")


def submit(s, gate, body):
    digest = signature(body)
    prev = s["requests"].get(gate)
    if prev and prev["digest"] == digest:
        return prev
    uid = uuid.uuid4().hex
    request = dict(
        request=uid,
        gate=gate,
        digest=digest,
        instance=s["instance"],
        project=s["project"],
        change=s["id"],
        root=s["root"],
        revision=s["revision"],
        time=now(),
    )
    path = instance_dir(s)
    save(path / "snapshots" / (uid + ".json"), body)
    if automatic(s, gate):
        need(body.get("approvalMode") == "auto" and not body.get("manual"), "仍有未解决的验证项")
        request["status"] = "passed"
        s["requests"][gate] = request
        s["stage"] = "IMPLEMENTING" if gate == "A" else "READY_TO_ARCHIVE"
        write(s, "质量检查通过", request=uid, gate=gate)
        return request
    secure(QUEUE)
    save(file_for(uid), request)
    save(path / "approvals" / (uid + ".json"), request)
    s["requests"][gate] = request
    if gate in ("A", "B"):
        s["stage"] = "AWAITING_" + gate
    write(s, "提交审批", request=uid, gate=gate)
    return request


def record(s, gate):
    req = s["requests"].get(gate)
    need(req, f"缺少 {gate} 请求")
    uid = valid_id(req["request"])
    path = instance_dir(s)
    need(
        req["gate"] == gate
        and req["instance"] == s["instance"]
        and req["project"] == s["project"]
        and req["root"] == s["root"]
        and req["change"] == s["id"]
        and req["revision"] == s["revision"],
        "审批实例或版本不匹配",
    )
    data = load(path / "snapshots" / (uid + ".json"))
    need(signature(data) == req["digest"], "请求快照异常")
    if automatic(s, gate):
        need(req.get("status") == "passed" and data.get("approvalMode") == "auto"
             and not data.get("manual"), "质量快照与实例不匹配")
        if gate == "B":
            need(data["a"] == s["requests"]["A"], "候选引用的计划变化")
        return "passed", data
    need("status" not in req and (gate == "takeover" or "approvalMode" not in data), "严格审批与质量快照不可混用")
    need(load(file_for(uid)) == req == load(path / "approvals" / (uid + ".json")), "请求引用不一致")
    decision = DECISIONS / (uid + ".json")
    if not decision.exists():
        return "pending", data
    value = load(decision)
    need(
        value["request"] == req and value["decision"] in ("approved", "rejected", "revoked", "rescope"),
        "审批端记录不匹配",
    )
    if value["decision"] == "approved" and data.get("manual"):
        need(value.get("note", "").strip(), "缺少人工核对依据")
    return value["decision"], data


def require(s, gate, body=None):
    status, data = record(s, gate)
    need(status == ("passed" if automatic(s, gate) else "approved"), f"{gate} 未获批准或已撤回：{status}")
    need(body is None or body == data, f"{gate} 输入变化，请重新审阅")
    return data


def display(s, uid, body, details):
    req = load(file_for(uid))
    gate = req["gate"]
    status, snapshot = record(s, gate)
    need(
        req == s["requests"][gate] and status == "pending" and snapshot == body,
        "所选请求已过期、内容变化或已决定",
    )
    return dict(
        request=req,
        exclusions=sorted(s["exclude"]) if gate in ("A", "B") else [],
        manual=body.get("manual", []),
        text=details + "\n\n核对清单\n" + json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True),
    )
