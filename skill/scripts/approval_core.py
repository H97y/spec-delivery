"""独立审批队列共享核心（供 Linux polkit / Windows Hello 桌面审批端复用，无命令行批准入口）。"""

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from platform_compat import atomic_write_bytes, is_link_or_junction, secure_private_dir


def _read_json(path):
    p = Path(path)
    if is_link_or_junction(p) or p.resolve() != p or not p.is_file():
        raise ValueError("记录路径或内容异常")
    try:
        data = json.loads(p.read_bytes())
    except (ValueError, TypeError) as exc:
        raise ValueError("记录内容格式异常") from exc
    if not isinstance(data, dict):
        raise ValueError("记录内容格式异常")
    return data


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_archived(base_dir, request):
    project = request.get("project")
    instance = request.get("instance")
    if not (
        isinstance(project, str)
        and re.fullmatch(r"[a-f0-9]{64}", project)
        and isinstance(instance, str)
        and re.fullmatch(r"[a-f0-9]{32}", instance)
    ):
        return False
    target = Path(base_dir) / "approvals" / project / instance
    if (target / "completed.json").is_file():
        return True
    try:
        return _read_json(target / "state.json").get("stage") == "ARCHIVED"
    except (ValueError, TypeError, OSError):
        return False


def inspect_request(request, sd_script):
    root = request.get("root")
    change = request.get("change")
    req_id = request.get("request")
    if not (isinstance(root, str) and isinstance(change, str) and isinstance(req_id, str)):
        raise ValueError("请求不完整")
    if not Path(root).is_dir():
        raise ValueError(f"项目目录不存在：{root}")
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(sd_script), "inspect", change, req_id],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        timeout=90,
    )
    if proc.returncode != 0:
        reason = (proc.stderr or "").strip() or f"退出码 {proc.returncode}"
        raise ValueError(f"无法核对原请求：{reason}\n请运行 SD next {change} 检查工作区、版本和请求状态。")
    try:
        result = json.loads(proc.stdout)
    except (ValueError, TypeError) as exc:
        raise ValueError("无法解析审阅内容") from exc
    if not isinstance(result, dict) or result.get("request") != request:
        raise ValueError("无法解析审阅内容或请求引用不匹配")
    return result


def load_entries(base_dir):
    queue_dir = Path(base_dir) / "queue"
    if not queue_dir.is_dir():
        return [], []
    pending = []
    decided = []
    auth_dir = Path(base_dir) / "authority"
    for file in queue_dir.glob("*.json"):
        try:
            item = _read_json(file)
        except (ValueError, TypeError, OSError):
            continue
        uid = file.stem
        ts = item.get("time", "") if isinstance(item.get("time"), str) else ""
        short_time = ts[:19].replace("T", " ")
        repo = Path(item.get("root", "")).name if isinstance(item.get("root"), str) else ""
        change = item.get("change", "") if isinstance(item.get("change"), str) else ""
        gate = item.get("gate", "") if isinstance(item.get("gate"), str) else ""
        auth_path = auth_dir / file.name
        has_decision = auth_path.exists()
        status = "pending"
        if has_decision:
            try:
                raw = _read_json(auth_path).get("decision", "异常")
            except (ValueError, TypeError, OSError):
                raw = "异常"
            if raw == "approved" and gate != "takeover" and is_archived(base_dir, item):
                status = "approved(已归档)"
            else:
                status = str(raw)
        label = " · ".join(p for p in (status, repo, change, gate, short_time, uid[:8]) if p)
        entry = dict(url=file, id=uid, time=ts, isPending=not has_decision, label=label, request=item)
        (pending if not has_decision else decided).append(entry)
    key_fn = lambda e: (e["time"], e["id"])
    return sorted(pending, key=key_fn, reverse=True), sorted(decided, key=key_fn, reverse=True)


def validate_and_write_decision(
    base_dir,
    entry_path,
    action,
    note,
    first_inspect,
    sd_script,
    authenticate_fn,
    revoking=False,
):
    entry = Path(entry_path)
    request = _read_json(entry)
    uid = entry.stem
    gate = request.get("gate")
    change = request.get("change")
    if uid != request.get("request") or not isinstance(gate, str) or not isinstance(change, str):
        raise ValueError("请求编号异常")
    if not re.fullmatch(r"[a-f0-9]{32}", uid):
        raise ValueError("请求编号格式异常")
    auth_dir = Path(base_dir) / "authority"
    output = auth_dir / entry.name
    note_text = note if isinstance(note, str) else ""

    if revoking:
        if action != "revoked":
            raise ValueError("撤回操作类型错误")
        prior = _read_json(output)
        if prior.get("decision") != "approved" or prior.get("request") != request:
            raise ValueError("此决定已关闭或引用不符")
        if gate != "takeover" and is_archived(base_dir, request):
            raise ValueError(f"变更 {change} 已完成归档，已消费的历史授权不可撤回。")
    else:
        if action not in ("approved", "rejected", "rescope"):
            raise ValueError("未知决定类型")
        if output.exists():
            raise ValueError("此请求已有决定记录，禁止覆盖")
        if not isinstance(first_inspect, dict) or first_inspect.get("request") != request:
            raise ValueError("审阅内容与请求不匹配")
        if action == "approved":
            manual = first_inspect.get("manual") or []
            if manual and not note_text.strip():
                raise ValueError("缺少复核依据，保留待审")
        elif action == "rescope":
            excluded = first_inspect.get("exclusions") or []
            if note_text not in excluded:
                raise ValueError("请填写一条完整排除路径")

    authenticate_fn(f"确认 {change} · {gate} · {action} · {uid[:8]}")
    secure_private_dir(auth_dir, Path(base_dir))
    if not revoking:
        after = inspect_request(request, sd_script)
        if after != first_inspect:
            raise ValueError("审阅期间内容变化")
    payload = json.dumps(
        dict(request=request, decision=action, time=_now_iso(), note=note_text),
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    atomic_write_bytes(output, payload, create_only=not revoking, mode=0o600)
    return dict(gate=gate, decision=action, request=uid, change=change)


def run_check_mode(base_dir, uid, sd_script, can_auth_fn):
    if not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9]{32}", uid):
        print("请求编号格式异常", file=sys.stderr)
        return 2
    entry = Path(base_dir) / "queue" / f"{uid}.json"
    request = _read_json(entry)
    first = inspect_request(request, sd_script)
    second = inspect_request(request, sd_script)
    if first != second or request.get("request") != uid:
        raise ValueError("审阅内容发生变化")
    available = bool(can_auth_fn())
    print(f"已核对待审请求和两次审阅结果。系统认证能力可用 {available} 尚未执行认证。")
    return 0 if available else 1


def run_tk_queue(base_dir, sd_script, authenticate_fn, title="OpenSpec 独立审批队列"):
    import tkinter as tk
    from tkinter import messagebox, scrolledtext

    root = tk.Tk()
    root.title(title)
    root.geometry("860x620")
    entries_map = {}

    listbox = tk.Listbox(root, width=105, height=18)
    listbox.pack(padx=12, pady=10, fill=tk.BOTH, expand=True)

    def refresh():
        entries_map.clear()
        listbox.delete(0, tk.END)
        pending, decided = load_entries(base_dir)
        idx = 0
        if pending:
            listbox.insert(tk.END, f"── 待审请求（{len(pending)}）──")
            idx += 1
            for e in pending:
                listbox.insert(tk.END, e["label"])
                entries_map[idx] = e
                idx += 1
        if decided:
            header = (
                f"── 当前无待审 · 已决定历史（{len(decided)}）──"
                if not pending
                else f"── 已决定历史（{len(decided)}）──"
            )
            listbox.insert(tk.END, header)
            idx += 1
            for e in decided:
                listbox.insert(tk.END, e["label"])
                entries_map[idx] = e
                idx += 1
        if not pending and not decided:
            listbox.insert(tk.END, "尚无审批请求")

    def open_selected():
        sel = listbox.curselection()
        if not sel or sel[0] not in entries_map:
            return
        entry = entries_map[sel[0]]
        request = entry["request"]
        gate = request.get("gate", "")
        change = request.get("change", "")
        uid = entry["id"]
        output = Path(base_dir) / "authority" / entry["url"].name
        if output.exists():
            try:
                prior = _read_json(output)
                if prior.get("decision") != "approved" or prior.get("request") != request:
                    raise ValueError("此决定已关闭或引用不符")
                if gate != "takeover" and is_archived(base_dir, request):
                    raise ValueError(f"变更 {change} 已完成归档，已消费的历史授权不可撤回。")
            except (ValueError, TypeError, OSError) as exc:
                messagebox.showerror(title, str(exc), parent=root)
                return
            if not messagebox.askyesno(
                f"{gate} · {change}",
                f"撤回请求 {uid} 的授权。已完成的操作不会自动回滚。",
                parent=root,
            ):
                return
            try:
                validate_and_write_decision(
                    base_dir, entry["url"], "revoked", "", None, sd_script, authenticate_fn, revoking=True
                )
                messagebox.showinfo(title, f"已记录 {gate} · revoked，请运行 SD next {change}", parent=root)
                refresh()
            except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                messagebox.showerror(title, str(exc), parent=root)
            return

        try:
            first = inspect_request(request, sd_script)
        except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror(title, str(exc), parent=root)
            return

        win = tk.Toplevel(root)
        win.title(f"{gate} · {change} · {uid[:8]}")
        win.geometry("820x640")
        has_manual = bool(first.get("manual"))
        banner = f"⚠ 请逐项核对测试记录并填写依据。请求 {uid}" if has_manual else f"请求 {uid} · 取消保留待审，拒绝关闭请求。"
        tk.Label(win, text=banner, anchor="w").pack(padx=10, pady=(10, 4), fill=tk.X)
        viewer = scrolledtext.ScrolledText(win, wrap=tk.WORD, height=28)
        viewer.insert("1.0", first.get("text", ""))
        viewer.configure(state=tk.DISABLED)
        viewer.pack(padx=10, pady=4, fill=tk.BOTH, expand=True)
        excluded = first.get("exclusions") or []
        hint = "复核依据，或填入要纳入范围的一条完整排除路径" if excluded else "待核实项的人工确认依据（有待核实项时必填）"
        tk.Label(win, text=hint, anchor="w").pack(padx=10, pady=(4, 0), fill=tk.X)
        note_var = tk.StringVar()
        tk.Entry(win, textvariable=note_var).pack(padx=10, pady=(2, 8), fill=tk.X)

        def decide(action):
            try:
                validate_and_write_decision(
                    base_dir,
                    entry["url"],
                    action,
                    note_var.get(),
                    first,
                    sd_script,
                    authenticate_fn,
                    revoking=False,
                )
                messagebox.showinfo(title, f"已记录 {gate} · {action}，请运行 SD next {change}", parent=win)
                win.destroy()
                refresh()
            except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                messagebox.showerror(title, str(exc), parent=win)

        btns = tk.Frame(win)
        btns.pack(pady=(0, 10))
        tk.Button(btns, text="稍后处理", command=win.destroy).pack(side=tk.LEFT, padx=6)
        tk.Button(btns, text="拒绝", command=lambda: decide("rejected")).pack(side=tk.LEFT, padx=6)
        approve_label = "批准实施" if gate == "A" else "验收并授权同步归档" if gate == "B" else "确认接管"
        tk.Button(btns, text=approve_label, command=lambda: decide("approved")).pack(side=tk.LEFT, padx=6)
        if excluded:
            tk.Button(btns, text="要求纳入排除项", command=lambda: decide("rescope")).pack(side=tk.LEFT, padx=6)

    bar = tk.Frame(root)
    bar.pack(pady=(0, 10))
    tk.Button(bar, text="查看", command=open_selected).pack(side=tk.LEFT, padx=8)
    tk.Button(bar, text="刷新", command=refresh).pack(side=tk.LEFT, padx=8)
    tk.Button(bar, text="关闭", command=root.destroy).pack(side=tk.LEFT, padx=8)
    refresh()
    root.mainloop()
