// Backroom Helper: a tiny macOS Accessibility tool to drive chat apps (Claude, ChatGPT) in the
// BACKGROUND. It reads the UI, fills the prompt box and presses buttons named on the command line.
// It never activates the target app, never types keys, and never clicks anything it was not
// explicitly told to press.
//
//   ax_helper [--app <bundle id>] [--out <file>] <mode> ...
//
//   check                          yes/no: is Accessibility granted? (silent)
//   trusted                        yes/no (shows the macOS permission prompt if not granted)
//   state                          one line: running, frontmost bundle id, windows, minimized, hidden
//   front                          bundle id of the frontmost app
//   dump [--root <label>[|<label>]] AX tree: depth \t role \t label \t value (optionally only the
//                                  subtree under the first element labelled <label>)
//   press <label>...               AXPress the first pressable element whose label matches.
//                                  A label starting with "~" matches by prefix, "^" by substring.
//   has <label>...                 exit 0 if such a pressable element exists
//   setinput <text>                set the value of the first text area / text field / combo box
//   getinput                       print the value of that prompt box
//   winframe                       x y w h of the first window
//   movewin <x> <y>                move the first window (e.g. off-screen); never activates the app
//   unhide                         un-hide the app (Cmd-H) without activating it
//   unminimize                     restore a minimized first window
//
// Default app: com.anthropic.claudefordesktop. With --out the output goes to <file> and the exit
// code to <file>.rc (needed because the helper is started through `open` so the permission is
// granted to "Backroom Helper" and not to the caller).
import Cocoa
import ApplicationServices

func attr(_ e: AXUIElement, _ a: String) -> AnyObject? {
    var v: AnyObject?
    return AXUIElementCopyAttributeValue(e, a as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ a: String) -> String { (attr(e, a) as? String) ?? "" }
func label(_ e: AXUIElement) -> String {
    let t = str(e, kAXTitleAttribute)
    if !t.isEmpty { return t }
    let d = str(e, kAXDescriptionAttribute)
    return d.isEmpty ? str(e, "AXLabel") : d
}
func kids(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }

var argv = Array(CommandLine.arguments.dropFirst())
var outPath: String? = nil
var bundleID = "com.anthropic.claudefordesktop"
var rootLabel: String? = nil
func takeOpt(_ name: String) -> String? {
    if let i = argv.firstIndex(of: name), i + 1 < argv.count {
        let v = argv[i + 1]; argv.removeSubrange(i...(i + 1)); return v
    }
    return nil
}
outPath = takeOpt("--out")
if let b = takeOpt("--app") { bundleID = b }
rootLabel = takeOpt("--root")
if let p = outPath { freopen(p, "w", stdout); freopen(p + ".err", "w", stderr) }
func finish(_ code: Int32) -> Never {
    fflush(stdout); fflush(stderr)
    if let p = outPath { try? "\(code)".write(toFile: p + ".rc", atomically: true, encoding: .utf8) }
    exit(code)
}
func fail(_ msg: String, _ code: Int32) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!); finish(code)
}

let mode = argv.first ?? "dump"
let rest = Array(argv.dropFirst())

if mode == "check" {
    print(AXIsProcessTrusted() ? "yes" : "no"); finish(0)
}
if mode == "trusted" {
    let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
    print(AXIsProcessTrustedWithOptions(opts) ? "yes" : "no"); finish(0)
}
if mode == "front" {
    print(NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "?"); finish(0)
}

guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first else {
    fail("not running", 2)
}
let ax = AXUIElementCreateApplication(app.processIdentifier)
// Electron/Chromium only builds the web accessibility tree when asked to (and keeps it while hidden).
AXUIElementSetAttributeValue(ax, "AXManualAccessibility" as CFString, kCFBooleanTrue)
AXUIElementSetAttributeValue(ax, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)

// Windows that live on another Space may be missing from AXWindows but still reachable as
// AXMainWindow / AXFocusedWindow, so look at all three.
func collectWindows() -> [AXUIElement] {
    var out = (attr(ax, kAXWindowsAttribute) as? [AXUIElement]) ?? []
    for a in [kAXMainWindowAttribute, kAXFocusedWindowAttribute] {
        if let w = attr(ax, a), CFGetTypeID(w) == AXUIElementGetTypeID() {
            let el = w as! AXUIElement
            if !out.contains(where: { CFEqual($0, el) }) { out.append(el) }
        }
    }
    return out
}
if mode == "unhide" {   // un-hide (Cmd-H) without activating the app
    app.unhide(); finish(0)
}
if mode == "state" {
    let wins = collectWindows()
    let mini = wins.filter { (attr($0, kAXMinimizedAttribute) as? Bool) == true }.count
    print("running=1 front=\(NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "?") active=\(app.isActive ? 1 : 0) hidden=\(app.isHidden ? 1 : 0) windows=\(wins.count) minimized=\(mini) trusted=\(AXIsProcessTrusted() ? 1 : 0)")
    finish(0)
}

let windows = collectWindows()
if windows.isEmpty { fail(AXIsProcessTrusted() ? "no windows" : "not trusted", 3) }

var visited = 0
func find(_ e: AXUIElement, _ pred: (AXUIElement) -> Bool, _ depth: Int = 0) -> AXUIElement? {
    visited += 1
    if visited > 60000 || depth > 120 { return nil }
    if pred(e) { return e }
    for k in kids(e) { if let r = find(k, pred, depth + 1) { return r } }
    return nil
}
func walk(_ e: AXUIElement, _ depth: Int) {
    visited += 1
    if visited > 60000 || depth > 120 { return }
    let role = str(e, kAXRoleAttribute), l = label(e)
    var v = ""
    if let raw = attr(e, kAXValueAttribute) { v = (raw as? String) ?? "" }
    v = v.replacingOccurrences(of: "\n", with: "\\n")
    if !(l.isEmpty && v.isEmpty) { print("\(depth)\t\(role)\t\(l)\t\(v)") }
    for k in kids(e) { walk(k, depth + 1) }
}
let pressable: Set<String> = ["AXButton", "AXPopUpButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton"]
func matches(_ l: String, _ pats: [String]) -> Bool {
    for p in pats {
        if p.hasPrefix("~") { if l.hasPrefix(String(p.dropFirst())) { return true } }
        else if p.hasPrefix("^") { if l.contains(String(p.dropFirst())) { return true } }
        else if l == p { return true }
    }
    return false
}
func findPressable(_ pats: [String]) -> AXUIElement? {
    for w in windows {
        if let b = find(w, { pressable.contains(str($0, kAXRoleAttribute)) && matches(label($0), pats) }) { return b }
    }
    return nil
}
let inputRoles: Set<String> = ["AXTextArea", "AXTextField", "AXComboBox"]
func findInput() -> AXUIElement? {
    for w in windows {
        if let t = find(w, { inputRoles.contains(str($0, kAXRoleAttribute)) }) { return t }
    }
    return nil
}

switch mode {
case "dump":
    for w in windows {
        if let r = rootLabel {
            let names = r.split(separator: "|").map(String.init)   // "a|b" = first element labelled a or b
            if let m = find(w, { names.contains(label($0)) }) { walk(m, 0) }
        } else { walk(w, 0) }
    }
case "press":
    guard let b = findPressable(rest) else { finish(1) }
    if (attr(b, kAXEnabledAttribute) as? Bool) == false { print("disabled"); finish(4) }
    finish(AXUIElementPerformAction(b, kAXPressAction as CFString) == .success ? 0 : 5)
case "has":
    finish(findPressable(rest) != nil ? 0 : 1)
case "setinput":
    guard let t = findInput() else { finish(1) }
    let text = rest.first ?? ""
    finish(AXUIElementSetAttributeValue(t, kAXValueAttribute as CFString, text as CFString) == .success ? 0 : 5)
case "getinput":
    guard let t = findInput() else { finish(1) }
    print((attr(t, kAXValueAttribute) as? String) ?? "")
case "winframe":
    var p = CGPoint.zero, z = CGSize.zero
    if let v = attr(windows[0], kAXPositionAttribute) { AXValueGetValue(v as! AXValue, .cgPoint, &p) }
    if let v = attr(windows[0], kAXSizeAttribute) { AXValueGetValue(v as! AXValue, .cgSize, &z) }
    print("\(Int(p.x)) \(Int(p.y)) \(Int(z.width)) \(Int(z.height))")
case "movewin":
    guard rest.count >= 2, let x = Double(rest[0]), let y = Double(rest[1]) else { finish(64) }
    var p = CGPoint(x: x, y: y)
    guard let v = AXValueCreate(.cgPoint, &p) else { finish(5) }
    finish(AXUIElementSetAttributeValue(windows[0], kAXPositionAttribute as CFString, v) == .success ? 0 : 5)
case "unminimize":
    finish(AXUIElementSetAttributeValue(windows[0], kAXMinimizedAttribute as CFString, kCFBooleanFalse) == .success ? 0 : 5)
default:
    finish(64)
}
finish(0)
