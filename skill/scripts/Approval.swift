// 由用户主动打开的审批队列。没有接受命令行批准、导入决定或自动重试的入口。
import AppKit
import LocalAuthentication

let environment = ProcessInfo.processInfo.environment
let base = URL(fileURLWithPath: environment["HOME"]!).appendingPathComponent(
  ".local/state/spec-delivery")
let script = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent(
  "sd.py")
let files = FileManager.default
typealias Object = [String: Any]

struct Problem: LocalizedError {
  let text: String
  var errorDescription: String? { text }
}

func read(_ url: URL) throws -> Object {
  guard url.resolvingSymlinksInPath().path == url.standardizedFileURL.path,
    let obj = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? Object
  else {
    throw Problem(text: "记录路径或内容异常")
  }
  return obj
}

func notify(_ text: String) {
  let box = NSAlert()
  box.messageText = text
  box.runModal()
}

final class Buffer: @unchecked Sendable { var data = Data() }

func isArchived(_ request: Object) -> Bool {
  guard let project = request["project"] as? String,
    let instance = request["instance"] as? String,
    project.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil,
    instance.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil
  else { return false }
  let dir =
    base
    .appendingPathComponent("approvals", isDirectory: true)
    .appendingPathComponent(project, isDirectory: true)
    .appendingPathComponent(instance, isDirectory: true)
  if files.fileExists(atPath: dir.appendingPathComponent("completed.json").path) {
    return true
  }
  if let state = try? read(dir.appendingPathComponent("state.json")),
    state["stage"] as? String == "ARCHIVED"
  {
    return true
  }
  return false
}

final class PythonCache: @unchecked Sendable { var name: String? }
let cachedPython = PythonCache()

func findPython() throws -> String {
  if let existing = cachedPython.name { return existing }
  for candidate in ["python3", "python"] {
    let probe = Process()
    probe.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    probe.arguments = [
      candidate, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)",
    ]
    probe.standardOutput = Pipe()
    probe.standardError = Pipe()
    do {
      try probe.run()
      probe.waitUntilExit()
      if probe.terminationStatus == 0 {
        cachedPython.name = candidate
        return candidate
      }
    } catch {
      continue
    }
  }
  throw Problem(text: "未找到可用的 Python 3.9+（已探测 python3 与 python）")
}

func inspect(_ request: Object) throws -> Object {
  guard let root = request["root"] as? String,
    let change = request["change"] as? String,
    let id = request["request"] as? String
  else { throw Problem(text: "请求不完整") }
  guard files.fileExists(atPath: root) else {
    throw Problem(text: "项目目录不存在：\(root)")
  }
  let pythonBin = try findPython()
  let proc = Process()
  proc.executableURL = URL(fileURLWithPath: "/usr/bin/env")
  proc.arguments = [pythonBin, "-I", "-B", script.path, "inspect", change, id]
  proc.currentDirectoryURL = URL(fileURLWithPath: root)
  let outPipe = Pipe()
  let errPipe = Pipe()
  proc.standardOutput = outPipe
  proc.standardError = errPipe
  try proc.run()
  let outBox = Buffer()
  let errBox = Buffer()
  let group = DispatchGroup()
  group.enter()
  DispatchQueue.global().async {
    outBox.data = outPipe.fileHandleForReading.readDataToEndOfFile()
    group.leave()
  }
  group.enter()
  DispatchQueue.global().async {
    errBox.data = errPipe.fileHandleForReading.readDataToEndOfFile()
    group.leave()
  }
  group.wait()
  proc.waitUntilExit()
  let errText =
    String(data: errBox.data, encoding: .utf8)?
    .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
  guard proc.terminationStatus == 0 else {
    let reason = errText.isEmpty ? "退出码 \(proc.terminationStatus)" : errText
    throw Problem(text: "无法核对原请求：\(reason)\n请运行 SD next \(change) 检查工作区、版本和请求状态。")
  }
  guard let result = (try? JSONSerialization.jsonObject(with: outBox.data)) as? Object,
    let observed = result["request"] as? NSDictionary, observed.isEqual(to: request)
  else {
    let extra = errText.isEmpty ? "" : "\n\(errText)"
    throw Problem(text: "无法解析审阅内容或请求引用不匹配。\(extra)")
  }
  return result
}

func authenticate(_ reason: String) throws {
  let context = LAContext()
  context.touchIDAuthenticationAllowableReuseDuration = 0
  var error: NSError?
  guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
    throw Problem(text: "系统认证不可用，保留原请求")
  }
  // 使用新的认证上下文。等待期间仍处理系统对话框的窗口事件。
  let signal = DispatchSemaphore(value: 0)
  let answer = Answer()
  context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { ok, _ in
    answer.granted = ok
    signal.signal()
  }
  while signal.wait(timeout: .now()) != .success {
    RunLoop.current.run(until: Date().addingTimeInterval(0.05))
  }
  context.invalidate()
  guard answer.granted else { throw Problem(text: "认证未完成，未写决定") }
}
final class Answer: @unchecked Sendable { var granted = false }

func review(_ entry: URL) throws {
  let request = try read(entry)
  let id = entry.deletingPathExtension().lastPathComponent
  guard id == request["request"] as? String, let gate = request["gate"] as? String,
    let change = request["change"] as? String
  else { throw Problem(text: "请求编号异常") }
  let folder = base.appendingPathComponent("authority", isDirectory: true)
  let output = folder.appendingPathComponent(entry.lastPathComponent)
  let previous = files.fileExists(atPath: output.path) ? try read(output) : nil
  let revoking = previous != nil
  let alert = NSAlert()
  alert.messageText = "\(gate) · \(change)"
  alert.informativeText = "请求 \(id)　取消保留待审，拒绝关闭请求。"
  let note = NSTextField(frame: NSRect(x: 0, y: 0, width: 780, height: 26))
  note.placeholderString = "待核实项的人工确认依据（有待核实项时必填）"
  var first: Object = [:]
  var action = "revoked"
  if let prior = previous {
    guard prior["decision"] as? String == "approved",
      let original = prior["request"] as? NSDictionary, original.isEqual(to: request)
    else { throw Problem(text: "此决定已关闭或引用不符") }
    if gate != "takeover" && isArchived(request) {
      throw Problem(text: "变更 \(change) 已完成归档，已消费的历史授权不可撤回。")
    }
    alert.informativeText = "撤回请求 \(id) 的授权。已完成的操作不会自动回滚。"
    alert.addButton(withTitle: "取消")
    alert.addButton(withTitle: "撤回授权")
    guard alert.runModal() == .alertSecondButtonReturn else { return }
  } else {
    first = try inspect(request)
    let pending = !(first["manual"] as? [Object] ?? []).isEmpty
    if pending { alert.informativeText = "⚠ 请逐项核对测试记录并填写依据。请求 \(id)" }
    let panel = NSView(frame: NSRect(x: 0, y: 0, width: 780, height: 470))
    let scroll = NSScrollView(frame: NSRect(x: 0, y: 32, width: 780, height: 438))
    scroll.hasVerticalScroller = true
    let text = NSTextView(frame: NSRect(origin: .zero, size: scroll.contentSize))
    text.isEditable = false
    text.isRichText = false
    text.isVerticallyResizable = true
    text.textContainer?.widthTracksTextView = true
    text.string = first["text"] as? String ?? ""
    guard !text.string.isEmpty else { throw Problem(text: "审阅内容为空") }
    scroll.documentView = text
    panel.addSubview(scroll)
    panel.addSubview(note)
    alert.accessoryView = panel
    alert.addButton(withTitle: "稍后处理")
    alert.addButton(withTitle: "拒绝")
    alert.addButton(withTitle: gate == "A" ? "批准实施" : gate == "B" ? "验收并授权同步归档" : "确认接管")
    let excluded = first["exclusions"] as? [String] ?? []
    if !excluded.isEmpty {
      alert.addButton(withTitle: "要求纳入排除项")
      note.placeholderString = "复核依据，或填入要纳入范围的一条完整排除路径"
    }
    let choice = alert.runModal()
    if choice == .alertThirdButtonReturn {
      guard !pending || !note.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      else { throw Problem(text: "缺少复核依据，保留待审") }
      action = "approved"
    } else if choice == .alertSecondButtonReturn {
      action = "rejected"
    } else if choice.rawValue == 1003 {
      guard excluded.contains(note.stringValue) else { throw Problem(text: "请填写一条完整排除路径") }
      action = "rescope"
    } else {
      return
    }
  }
  try authenticate("确认 \(change) · \(gate) · \(action) · \(id.prefix(8))")
  try files.createDirectory(
    at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  guard folder.resolvingSymlinksInPath().path == folder.standardizedFileURL.path else {
    throw Problem(text: "拒绝链接目录")
  }
  if !revoking {
    let after = try inspect(request)
    guard (first as NSDictionary).isEqual(to: after) else { throw Problem(text: "审阅期间内容变化") }
  }
  let data = try JSONSerialization.data(
    withJSONObject: [
      "request": request, "decision": action,
      "time": ISO8601DateFormatter().string(from: Date()), "note": note.stringValue,
    ], options: [.sortedKeys])
  try data.write(to: output, options: revoking ? .atomic : .withoutOverwriting)
  notify("已记录 \(gate) · \(action)，请运行 SD next \(change)")
}

struct QueueEntry {
  let url: URL
  let id: String
  let time: String
  let isPending: Bool
  let label: String
}

func loadEntries(_ dir: URL) throws -> (pending: [QueueEntry], decided: [QueueEntry]) {
  let all = try files.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil).filter {
    $0.pathExtension == "json"
  }
  var pending: [QueueEntry] = []
  var decided: [QueueEntry] = []
  for file in all {
    guard let item = try? read(file) else { continue }
    let id = file.deletingPathExtension().lastPathComponent
    let time = item["time"] as? String ?? ""
    let shortTime = String(time.prefix(19)).replacingOccurrences(of: "T", with: " ")
    let repo = (item["root"] as? String ?? "").components(separatedBy: "/").last ?? ""
    let change = item["change"] as? String ?? ""
    let gate = item["gate"] as? String ?? ""
    let authPath = base.appendingPathComponent("authority").appendingPathComponent(
      file.lastPathComponent)
    let hasDecision = files.fileExists(atPath: authPath.path)
    var status = "pending"
    if hasDecision {
      let raw = (try? read(authPath))?["decision"] as? String ?? "异常"
      status = (raw == "approved" && gate != "takeover" && isArchived(item)) ? "approved(已归档)" : raw
    }
    let parts = [status, repo, change, gate, shortTime, String(id.prefix(8))].filter { !$0.isEmpty }
    let entry = QueueEntry(
      url: file, id: id, time: time, isPending: !hasDecision,
      label: parts.joined(separator: " · "))
    if entry.isPending {
      pending.append(entry)
    } else {
      decided.append(entry)
    }
  }
  let byTimeDesc: (QueueEntry, QueueEntry) -> Bool = { a, b in
    a.time != b.time ? a.time > b.time : a.id > b.id
  }
  return (pending.sorted(by: byTimeDesc), decided.sorted(by: byTimeDesc))
}

func main() throws {
  let dir = base.appendingPathComponent("queue")
  guard files.fileExists(atPath: dir.path) else {
    notify("尚无审批请求")
    return
  }
  while true {
    let (pending, decided) = try loadEntries(dir)
    guard !pending.isEmpty || !decided.isEmpty else {
      notify("尚无审批请求")
      return
    }
    let popup = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 740, height: 30))
    let popupMenu = NSMenu()
    popupMenu.autoenablesItems = false
    var firstSelectable: NSMenuItem?
    if !pending.isEmpty {
      let header = NSMenuItem(
        title: "── 待审请求（\(pending.count)）──", action: nil, keyEquivalent: "")
      header.isEnabled = false
      popupMenu.addItem(header)
      for entry in pending {
        let item = NSMenuItem(title: entry.label, action: nil, keyEquivalent: "")
        item.representedObject = entry.url
        popupMenu.addItem(item)
        if firstSelectable == nil { firstSelectable = item }
      }
    }
    if !decided.isEmpty {
      if !pending.isEmpty { popupMenu.addItem(NSMenuItem.separator()) }
      let header = NSMenuItem(
        title: pending.isEmpty
          ? "── 当前无待审 · 已决定历史（\(decided.count)）──"
          : "── 已决定历史（\(decided.count)）──",
        action: nil, keyEquivalent: "")
      header.isEnabled = false
      popupMenu.addItem(header)
      for entry in decided {
        let item = NSMenuItem(title: entry.label, action: nil, keyEquivalent: "")
        item.representedObject = entry.url
        popupMenu.addItem(item)
        if firstSelectable == nil { firstSelectable = item }
      }
    }
    popup.menu = popupMenu
    if let initial = firstSelectable { popup.select(initial) }
    let box = NSAlert()
    box.messageText = "OpenSpec · 待审（\(pending.count)）与已决定（\(decided.count)）"
    box.accessoryView = popup
    box.addButton(withTitle: "查看")
    box.addButton(withTitle: "关闭")
    guard box.runModal() == .alertFirstButtonReturn else { break }
    if let target = popup.selectedItem?.representedObject as? URL {
      do {
        try review(target)
      } catch {
        notify(error.localizedDescription)
      }
    }
  }
}

// 维护检查仅读取样例请求和系统能力，不调用认证、不创建决定。
if CommandLine.arguments.count > 1 {
  guard CommandLine.arguments.count == 3, CommandLine.arguments[1] == "--check",
    CommandLine.arguments[2].range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil
  else {
    exit(2)
  }
  do {
    let uid = CommandLine.arguments[2]
    let request = try read(
      base.appendingPathComponent("queue").appendingPathComponent(uid + ".json"))
    let first = try inspect(request)
    let second = try inspect(request)
    guard (first as NSDictionary).isEqual(to: second), request["request"] as? String == uid else {
      throw Problem(text: "审阅内容发生变化")
    }
    let available = LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
    print("已核对待审请求和两次审阅结果。系统认证能力可用", available, "尚未执行认证。")
    exit(available ? 0 : 1)
  } catch {
    print(error.localizedDescription)
    exit(1)
  }
}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
app.activate(ignoringOtherApps: true)
do { try main() } catch { notify(error.localizedDescription) }
