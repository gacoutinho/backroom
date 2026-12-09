// Backroom menu-bar app. The menu-bar icon opens a real, resizable window: type a question, pick a bot (or all of
// them), read the answers, and forward any answer to another bot. Every target gets its own card immediately
// (loading state) and the card is filled as that bot replies; errors and timeouts stay visible in the card.
// It only talks to the LOCAL hub (127.0.0.1) with the token from .secrets, so the Accessibility helper does all the
// app driving and this app needs no permission of its own.
//
//   Backroom                       the menu-bar app
//   Backroom --set-login on|off    register / remove "launch at login", then exit
//   Backroom --selftest "q" [bot]  ask through the same code path from the command line, print, exit
import SwiftUI

struct BotInfo: Decodable, Identifiable, Hashable {
    let name: String
    let label: String
    let active: Bool
    let reason: String?
    var id: String { name }
}
struct BotAnswer: Decodable { let bot: String; let answer: String?; let error: String?; let latency_ms: Int? }
struct AskResponse: Decodable { let results: [BotAnswer] }
struct Delivery: Decodable { let from: String; let to: String; let delivered: Bool; let error: String? }
struct RelayResponse: Decodable { let results: [BotAnswer]; let deliveries: [Delivery]?; let error: String? }

enum CardState { case loading, done, error }

struct Card: Identifiable {
    let id = UUID()
    let bot: String
    let question: String
    var text: String
    var state: CardState
    var latency: Int?
    let via: String?          // set when this card is a forwarded answer: "claude-app" etc.
    let started = Date()
    var delivery: String?     // "Delivered to X" / "Delivery to X failed: ..."
    var deliveryOK = false
}

enum HubError: Error, LocalizedError {
    case noToken, http(Int), down(String)
    var errorDescription: String? {
        switch self {
        case .noToken: return "Token not found in .secrets/hub_token"
        case .http(let c): return "Hub answered HTTP \(c)"
        case .down(let m): return "Hub not reachable: \(m)"
        }
    }
}

struct Config {
    static var root: String { (Bundle.main.object(forInfoDictionaryKey: "BackroomRoot") as? String) ?? FileManager.default.currentDirectoryPath }
    static var port: String { (Bundle.main.object(forInfoDictionaryKey: "BackroomPort") as? String) ?? "8810" }
    static var base: URL { URL(string: "http://127.0.0.1:\(port)")! }
    static func token() throws -> String {
        let p = URL(fileURLWithPath: root).appendingPathComponent(".secrets/hub_token")
        guard let t = try? String(contentsOf: p, encoding: .utf8) else { throw HubError.noToken }
        return t.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

enum Hub {
    static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 600
        c.timeoutIntervalForResource = 600
        return URLSession(configuration: c)
    }()

    static func request(_ path: String, body: [String: Any]? = nil) async throws -> Data {
        var r = URLRequest(url: Config.base.appendingPathComponent(path))
        r.setValue("Bearer \(try Config.token())", forHTTPHeaderField: "Authorization")
        r.setValue("menubar", forHTTPHeaderField: "X-Backroom-Caller")
        if let body = body {
            r.httpMethod = "POST"
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        do {
            let (d, resp) = try await session.data(for: r)
            if let h = resp as? HTTPURLResponse, h.statusCode != 200 { throw HubError.http(h.statusCode) }
            return d
        } catch let e as HubError { throw e } catch { throw HubError.down(error.localizedDescription) }
    }

    static func bots() async throws -> [BotInfo] {
        try JSONDecoder().decode([BotInfo].self, from: try await request("api/bots"))
    }
    static func relay(_ question: String, bot: String, deliverTo: String?) async throws -> RelayResponse {
        var body: [String: Any] = ["question": question, "to": [bot]]
        if let d = deliverTo { body["deliver_to"] = d }
        return try JSONDecoder().decode(RelayResponse.self, from: try await request("api/relay", body: body))
    }
    static func ask(_ query: String, bots: [String]?) async throws -> [BotAnswer] {
        var body: [String: Any] = ["query": query]
        if let b = bots { body["bots"] = b }
        return try JSONDecoder().decode(AskResponse.self, from: try await request("api/ask", body: body)).results
    }
}

@MainActor
final class Model: ObservableObject {
    @Published var bots: [BotInfo] = []
    @Published var question = ""
    @Published var askTargets: Set<String> = []   // empty = all active bots ("Perguntar para")
    @Published var deliverTo = ""                  // "" = do not deliver ("Enviar resposta para")
    @Published var cards: [Card] = []
    @Published var status = ""
    @Published var fontSize: Double = UserDefaults.standard.object(forKey: "fontSize") as? Double ?? 16 {
        didSet { UserDefaults.standard.set(fontSize, forKey: "fontSize") }
    }

    var active: [BotInfo] { bots.filter { $0.active } }
    var pending: Int { cards.filter { $0.state == .loading }.count }

    func refresh() async {
        do {
            bots = try await Hub.bots()
            askTargets = askTargets.filter { n in active.contains { $0.name == n } }
            if !deliverTo.isEmpty && !active.contains(where: { $0.name == deliverTo }) { deliverTo = "" }
            if pending == 0 { status = active.isEmpty ? "No bot is active" : "" }
        } catch { status = error.localizedDescription }
    }

    func label(_ name: String) -> String { bots.first { $0.name == name }?.label ?? name }

    var targetsForAsk: [String] {
        let all = active.map { $0.name }
        return askTargets.isEmpty ? all : all.filter { askTargets.contains($0) }
    }

    /// Creates one "loading" card per target right away and asks each bot with its own request, so every answer
    /// (or error / timeout) lands in its own card as soon as that bot replies. Nothing is hidden.
    /// If "Enviar resposta para" names a bot, each answer is posted into that bot's chat by the hub (relay).
    func ask(_ query: String, to targets: [String]?, via: String? = nil, shown: String? = nil) async {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        if bots.isEmpty { await refresh() }
        let names = targets ?? targetsForAsk
        guard !names.isEmpty else { status = "No bot is active"; return }
        let dest = deliverTo.isEmpty ? nil : deliverTo
        status = ""
        var ids: [String: UUID] = [:]
        for n in names {
            let c = Card(bot: n, question: shown ?? q, text: "", state: .loading, latency: nil, via: via)
            ids[n] = c.id
            cards.append(c)
        }
        await withTaskGroup(of: (String, Result<RelayResponse, Error>).self) { group in
            for n in names {
                group.addTask {
                    do { return (n, .success(try await Hub.relay(q, bot: n, deliverTo: dest))) }
                    catch { return (n, .failure(error)) }
                }
            }
            for await (n, result) in group {
                guard let id = ids[n], let i = cards.firstIndex(where: { $0.id == id }) else { continue }
                switch result {
                case .success(let rr):
                    if let r = rr.results.first(where: { $0.bot == n }) ?? rr.results.first {
                        cards[i].latency = r.latency_ms
                        if let a = r.answer, !a.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            cards[i].text = a; cards[i].state = .done
                        } else {
                            cards[i].text = r.error ?? "(empty answer)"; cards[i].state = .error
                        }
                    } else {
                        cards[i].text = rr.error ?? "The hub returned no result for this bot."; cards[i].state = .error
                    }
                    if let d = rr.deliveries?.first(where: { $0.from == n }) {
                        cards[i].deliveryOK = d.delivered
                        cards[i].delivery = d.delivered ? "Delivered to \(label(d.to))"
                            : "Not delivered to \(label(d.to)): \(d.error ?? "unknown error")"
                    }
                case .failure(let e):
                    cards[i].text = e.localizedDescription; cards[i].state = .error
                }
            }
        }
    }

    func forward(_ card: Card, to bot: String) async {
        let prompt = "Another assistant (\(label(card.bot))) was asked: \"\(card.question)\"\nIt answered:\n\n\(card.text)\n\nWhat is your take? Correct or add anything that is missing."
        await ask(prompt, to: [bot], via: card.bot, shown: "Forwarded from \(label(card.bot)): \(card.question)")
    }
}

struct ElapsedText: View {
    let since: Date
    var body: some View {
        TimelineView(.periodic(from: since, by: 1)) { ctx in
            Text(String(format: "%.0f s", max(0, ctx.date.timeIntervalSince(since)))).monospacedDigit()
        }
    }
}

struct CardView: View {
    @ObservedObject var model: Model
    let card: Card
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(model.label(card.bot)).font(.title3.bold())
                if let v = card.via { Text("← \(model.label(v))").font(.callout).foregroundStyle(.secondary) }
                Spacer()
                switch card.state {
                case .loading:
                    ProgressView().controlSize(.small)
                    ElapsedText(since: card.started).font(.callout).foregroundStyle(.secondary)
                case .done:
                    if let l = card.latency { Text(String(format: "%.1f s", Double(l) / 1000)).font(.callout).foregroundStyle(.secondary) }
                case .error:
                    Label("error", systemImage: "exclamationmark.triangle.fill").font(.callout).foregroundStyle(.red)
                }
            }
            switch card.state {
            case .loading:
                Text("Waiting for the answer…").font(.system(size: model.fontSize)).foregroundStyle(.secondary).italic()
            case .done, .error:
                Text(card.text).font(.system(size: model.fontSize)).textSelection(.enabled)
                    .foregroundStyle(card.state == .error ? Color.red : Color.primary)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let d = card.delivery {
                Label(d, systemImage: card.deliveryOK ? "paperplane.fill" : "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(card.deliveryOK ? Color.secondary : Color.orange)
            }
            if card.state != .loading {
                HStack {
                    Button("Copy") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(card.text, forType: .string) }
                    if card.state == .done {
                        Menu("Forward to…") {
                            ForEach(model.active.filter { $0.name != card.bot }) { b in
                                Button(b.label) { Task { await model.forward(card, to: b.name) } }
                            }
                        }.fixedSize()
                    }
                }
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.06)))
    }
}

/// The Backroom logo: an 8-bit pixel-art face with hair and beard, drawn as a grid (same map as menubar/pixel_face.py).
struct PixelFace: View {
    var pixel: CGFloat = 3
    static let rows = [
        "................",
        "...HHHHHHHHHH...",
        "..HHHHHHHHHHHH..",
        "..HHHHHHHHHHHH..",
        "..HHSSSSSSSSHH..",
        "..HSSSSSSSSSSH..",
        "..HSESSSSSESSH..",
        "..HSSSSSSSSSSH..",
        "..HSSSSSSSSSSH..",
        "..BBSSSSSSSSBB..",
        "..BBBBBBBBBBBB..",
        "..BBBBBMMBBBBB..",
        "..BBBBBBBBBBBB..",
        "..BBBBBBBBBBBB..",
        "...BBBBBBBBBB...",
        "................",
    ]
    static func color(_ c: Character) -> Color? {
        switch c {
        case "H": return Color(red: 18 / 255, green: 18 / 255, blue: 22 / 255)
        case "S": return Color(red: 236 / 255, green: 190 / 255, blue: 150 / 255)
        case "E": return Color(red: 28 / 255, green: 28 / 255, blue: 40 / 255)
        case "B": return Color(red: 24 / 255, green: 24 / 255, blue: 28 / 255)
        case "M": return Color(red: 150 / 255, green: 70 / 255, blue: 70 / 255)
        default: return nil
        }
    }
    var body: some View {
        Canvas { ctx, _ in
            for (y, row) in Self.rows.enumerated() {
                for (x, c) in row.enumerated() {
                    if let col = Self.color(c) {
                        ctx.fill(Path(CGRect(x: CGFloat(x) * pixel, y: CGFloat(y) * pixel, width: pixel, height: pixel)), with: .color(col))
                    }
                }
            }
        }
        .frame(width: pixel * 16, height: pixel * 16)
        .accessibilityLabel("Backroom")
    }
}

struct Panel: View {
    @ObservedObject var model: Model
    var askTitle: String {
        if model.askTargets.isEmpty { return "All installed bots" }
        return model.active.filter { model.askTargets.contains($0.name) }.map { $0.label }.joined(separator: ", ")
    }
    @State private var login = loginEnabled()
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Backroom").font(.title.bold())
                Spacer()
                Button { model.fontSize = max(11, model.fontSize - 1) } label: { Image(systemName: "textformat.size.smaller") }
                    .help("Smaller text").keyboardShortcut("-", modifiers: .command)
                Button { model.fontSize = min(30, model.fontSize + 1) } label: { Image(systemName: "textformat.size.larger") }
                    .help("Larger text").keyboardShortcut("+", modifiers: .command)
                Button { Task { await model.refresh() } } label: { Image(systemName: "arrow.clockwise") }.help("Refresh bot list")
            }.buttonStyle(.borderless)
            TextEditor(text: $model.question)
                .font(.system(size: model.fontSize + 1)).frame(minHeight: 80, idealHeight: 100, maxHeight: 160)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.4)))
            HStack(spacing: 14) {
                HStack(spacing: 6) {
                    Text("Perguntar para").foregroundStyle(.secondary)
                    Menu(askTitle) {
                        Button(model.askTargets.isEmpty ? "✓ All installed bots" : "All installed bots") { model.askTargets = [] }
                        Divider()
                        ForEach(model.active) { b in
                            Button((model.askTargets.contains(b.name) ? "✓ " : "") + b.label) {
                                if model.askTargets.contains(b.name) { model.askTargets.remove(b.name) } else { model.askTargets.insert(b.name) }
                            }
                        }
                    }.frame(maxWidth: 260)
                }
                HStack(spacing: 6) {
                    Text("Enviar resposta para").foregroundStyle(.secondary)
                    Picker("", selection: $model.deliverTo) {
                        Text("Nobody (just show here)").tag("")
                        ForEach(model.active) { Text($0.label).tag($0.name) }
                    }.labelsHidden().frame(maxWidth: 240)
                }
                Spacer()
                if model.pending > 0 { ProgressView().controlSize(.small); Text("\(model.pending) waiting").foregroundStyle(.secondary) }
                Button("Ask") {
                    let q = model.question
                    Task { await model.ask(q, to: nil) }
                }.keyboardShortcut(.return, modifiers: .command)
                    .disabled(model.question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }.controlSize(.large)
            if !model.status.isEmpty { Text(model.status).foregroundStyle(.secondary) }
            ScrollView {
                LazyVStack(spacing: 12) {
                    ForEach(model.cards) { CardView(model: model, card: $0) }
                }.padding(.vertical, 2)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
            ZStack {
                PixelFace(pixel: 3)
                    .padding(6)
                    .background(RoundedRectangle(cornerRadius: 10).fill(LinearGradient(
                        colors: [Color(red: 214 / 255, green: 220 / 255, blue: 236 / 255), Color(red: 150 / 255, green: 160 / 255, blue: 196 / 255)],
                        startPoint: .top, endPoint: .bottom)))
                HStack {
                    Toggle("Launch at login", isOn: Binding(get: { login }, set: { setLogin($0); login = loginEnabled() }))
                        .toggleStyle(.checkbox)
                    Spacer()
                    if !model.cards.isEmpty { Button("Clear") { model.cards.removeAll() } }
                }
            }
        }
        .padding(18)
        .frame(minWidth: 720, minHeight: 640)
        .task { await model.refresh() }
    }
}

/// Dock app behaviour: show the window on launch, and bring it back on a Dock click when it was closed.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // single instance: if another copy is already running (e.g. launchd + a Dock click), show that one and leave
        let me = NSRunningApplication.current
        if let other = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .first(where: { $0.processIdentifier != me.processIdentifier && !$0.isTerminated }) {
            other.activate(options: [.activateAllWindows])
            exit(0)
        }
        NSApplication.shared.setActivationPolicy(.regular)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { Self.showMainWindow() }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        Self.showMainWindow()
        return true
    }
    static func showMainWindow() {
        let app = NSApplication.shared
        if let w = app.windows.first(where: { $0.title == "Backroom" && $0.canBecomeMain }) {
            if w.isMiniaturized { w.deminiaturize(nil) }
            w.makeKeyAndOrderFront(nil)
        }
        app.activate(ignoringOtherApps: true)
    }
}

/// "Launch at login" is the launchd agent ai.backroom.app (starts the app at login and relaunches it if it crashes).
/// Toggling uses `launchctl enable/disable`, which never kills the running app.
let APP_AGENT = "ai.backroom.app"

func launchctl(_ args: [String]) -> (Int32, String) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
    p.arguments = args
    let out = Pipe()
    p.standardOutput = out
    p.standardError = Pipe()
    do { try p.run() } catch { return (1, "") }
    p.waitUntilExit()
    return (p.terminationStatus, String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "")
}

func loginEnabled() -> Bool {
    let (_, out) = launchctl(["print-disabled", "gui/\(getuid())"])
    return !out.contains("\"\(APP_AGENT)\" => disabled")
}

func setLogin(_ on: Bool) {
    _ = launchctl([on ? "enable" : "disable", "gui/\(getuid())/\(APP_AGENT)"])
}

@main
struct BackroomBarApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = Model()
    init() {
        let a = CommandLine.arguments
        if let i = a.firstIndex(of: "--set-login"), i + 1 < a.count {
            setLogin(a[i + 1] == "on")
            print(loginEnabled() ? "launch at login: on" : "launch at login: off")
            exit(0)
        }
        if let i = a.firstIndex(of: "--selftest"), i + 1 < a.count {
            let q = a[i + 1]
            let bots = i + 2 < a.count ? a[i + 2].split(separator: ",").map(String.init) : nil
            Task {
                do {
                    let all = try await Hub.bots()
                    print("bots:", all.map { ($0.active ? "+" : "-") + $0.name }.joined(separator: " "))
                    let targets = bots ?? all.filter { $0.active }.map { $0.name }
                    // same strategy as the window: one request per bot, reported as each finishes
                    await withTaskGroup(of: String.self) { g in
                        for n in targets {
                            g.addTask {
                                let t0 = Date()
                                do {
                                    let r = try await Hub.ask(q, bots: [n]).first
                                    return "\(n) (\(Int(Date().timeIntervalSince(t0) * 1000)) ms) [\(r?.answer != nil ? "ok" : "error")]: \(r?.answer ?? r?.error ?? "(no result)")"
                                } catch { return "\(n) [error]: \(error.localizedDescription)" }
                            }
                        }
                        for await line in g { print(line) }
                    }
                    exit(0)
                } catch { print("selftest failed:", error.localizedDescription); exit(1) }
            }
            RunLoop.main.run()
        }
    }
    var body: some Scene {
        Window("Backroom", id: "main") { Panel(model: model) }
            .defaultSize(width: 980, height: 820)
            .windowResizability(.contentMinSize)
    }
}
