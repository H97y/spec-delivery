"""提交只读审阅请求。决定只能通过独立审批程序写入。"""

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
    secure(QUEUE)
    path = instance_dir(s)
    save(path / "snapshots" / (uid + ".json"), body)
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
    need(load(file_for(uid)) == req == load(path / "approvals" / (uid + ".json")), "请求引用不一致")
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
    need(status == "approved", f"{gate} 未获批准或已撤回：{status}")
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
