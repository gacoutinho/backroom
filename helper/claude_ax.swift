// Tiny Accessibility helper for the Claude desktop app (read the UI, press a named button).
// It never types arbitrary keys and never clicks anything except the buttons named on the command line.
//
//   claude_ax trusted              -> "yes"/"no" (prompts for Accessibility permission if missing)
//   claude_ax dump                 -> whole AX tree: depth \t role \t label \t value
//   claude_ax main                 -> only the main panel (the conversation)
//   claude_ax press <label>...     -> AXPress the first button whose label equals one of <label>
//   claude_ax setinput <text>       -> replace the prompt box text
//   claude_ax has <label>...       -> exit 0 if a button with one of these labels exists, else 1
import Cocoa
import ApplicationServices

func attr(_ e: AXUIElement, _ a: String) -> AnyObject? {
    var v: AnyObject?
    return AXUIElementCopyAttributeValue(e, a as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ a: String) -> String { (attr(e, a) as? String) ?? "" }
func label(_ e: AXUIElement) -> String {
    let t = str(e, kAXTitleAttribute); return t.isEmpty ? str(e, kAXDescriptionAttribute) : t
}
func kids(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }

// When launched through `open` (as "Backroom Helper.app", so macOS asks for Accessibility for this
// app instead of for Python), output goes to the file given with --out <path>, and the exit
// code to <path>.rc.
var argv = Array(CommandLine.arguments.dropFirst())
var outPath: String? = nil
if let i = argv.firstIndex(of: "--out"), i + 1 < argv.count {
    outPath = argv[i + 1]; argv.removeSubrange(i...(i + 1))
    freopen(outPath!, "w", stdout); freopen(outPath! + ".err", "w", stderr)
}
func finish(_ code: Int32) -> Never {
    fflush(stdout); fflush(stderr)
    if let p = outPath { try? "\(code)".write(toFile: p + ".rc", atomically: true, encoding: .utf8) }
    exit(code)
}
let args = argv
let mode = args.first ?? "dump"
let labels = Set(args.dropFirst())

if mode == "trusted" {
    let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
    print(AXIsProcessTrustedWithOptions(opts) ? "yes" : "no"); finish(0)
}
guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: "com.anthropic.claudefordesktop").first else {
    FileHandle.standardError.write("not running\n".data(using: .utf8)!); finish(2)
}
let ax = AXUIElementCreateApplication(app.processIdentifier)
AXUIElementSetAttributeValue(ax, "AXManualAccessibility" as CFString, kCFBooleanTrue)
guard let windows = attr(ax, kAXWindowsAttribute) as? [AXUIElement], !windows.isEmpty else {
    FileHandle.standardError.write((AXIsProcessTrusted() ? "no windows\n" : "not trusted\n").data(using: .utf8)!); finish(3)
}

var visited = 0
func find(_ e: AXUIElement, _ pred: (AXUIElement) -> Bool, _ depth: Int = 0) -> AXUIElement? {
    visited += 1
    if visited > 50000 || depth > 100 { return nil }
    if pred(e) { return e }
    for k in kids(e) { if let r = find(k, pred, depth + 1) { return r } }
    return nil
}
func walk(_ e: AXUIElement, _ depth: Int) {
    visited += 1
    if visited > 50000 || depth > 100 { return }
    let role = str(e, kAXRoleAttribute), l = label(e)
    let v = str(e, kAXValueAttribute).replacingOccurrences(of: "\n", with: "\\n")
    if !(l.isEmpty && v.isEmpty) { print("\(depth)\t\(role)\t\(l)\t\(v)") }
    for k in kids(e) { walk(k, depth + 1) }
}
func isButton(_ e: AXUIElement) -> Bool {
    let r = str(e, kAXRoleAttribute); return r == "AXButton" || r == "AXPopUpButton"
}

switch mode {
case "dump":
    for w in windows { walk(w, 0) }
case "main":
    let names: Set<String> = ["Painel principal", "Main panel", "Main content"]
    for w in windows {
        if let m = find(w, { str($0, kAXRoleAttribute) == "AXGroup" && names.contains(label($0)) }) { walk(m, 0) }
    }
case "press":
    for w in windows {
        if let b = find(w, { isButton($0) && labels.contains(label($0)) }) {
            let enabled = (attr(b, kAXEnabledAttribute) as? Bool) ?? true
            if !enabled { print("disabled"); finish(4) }
            finish(AXUIElementPerformAction(b, kAXPressAction as CFString) == .success ? 0 : 5)
        }
    }
    finish(1)
case "setinput":
    // Replace the prompt box text (used to clear a leftover draft).
    let text = args.count > 1 ? args[1] : ""
    for w in windows {
        if let t = find(w, { str($0, kAXRoleAttribute) == "AXTextArea" }) {
            AXUIElementSetAttributeValue(t, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            finish(AXUIElementSetAttributeValue(t, kAXValueAttribute as CFString, text as CFString) == .success ? 0 : 5)
        }
    }
    finish(1)
case "has":
    for w in windows { if find(w, { isButton($0) && labels.contains(label($0)) }) != nil { finish(0) } }
    finish(1)
default:
    finish(64)
}
finish(0)
