// Backroom menu-bar app: ask your bots from the menu bar. Type a question, pick a bot (or all of them), read the
// answers, and forward any answer to another bot. It only talks to the LOCAL hub (127.0.0.1) with the token from
// .secrets, so the Accessibility helper does all the app driving and this app needs no permission of its own.
//
//   Backroom                       the menu-bar app
//   Backroom --set-login on|off    register / remove "launch at login", then exit
//   Backroom --selftest "q" [bot]  ask through the same code path from the command line, print, exit
import SwiftUI
import ServiceManagement

struct BotInfo: Decodable, Identifiable, Hashable {
    let name: String
    let label: String
    let active: Bool
    let reason: String?
    var id: String { name }
}
struct BotAnswer: Decodable { let bot: String; let answer: String?; let error: String?; let latency_ms: Int? }
struct AskResponse: Decodable { let results: [BotAnswer] }

struct Card: Identifiable {
    let id = UUID()
    let bot: String
    let question: String
    let text: String
    let isError: Bool
    let latency: Int?
    let via: String?          // set when this card is a forwarded answer: "claude-app" etc.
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
    @Published var selection = "*"            // "*" = every active bot
    @Published var cards: [Card] = []
    @Published var busy = false
    @Published var status = ""

    var active: [BotInfo] { bots.filter { $0.active } }

    func refresh() async {
        do {
            bots = try await Hub.bots()
            if selection != "*" && !active.contains(where: { $0.name == selection }) { selection = "*" }
            if !busy { status = active.isEmpty ? "No bot is active" : "" }
        } catch { status = error.localizedDescription }
    }

    func label(_ name: String) -> String { bots.first { $0.name == name }?.label ?? name }

    func ask(_ query: String, to targets: [String]?, via: String? = nil, shown: String? = nil) async {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty, !busy else { return }
        busy = true
        status = "Asking \(targets.map { $0.joined(separator: ", ") } ?? "all active bots")…"
        defer { busy = false }
        do {
            let results = try await Hub.ask(q, bots: targets)
            for r in results {
                cards.append(Card(bot: r.bot, question: shown ?? q, text: r.answer ?? r.error ?? "(empty)",
                                  isError: r.answer == nil, latency: r.latency_ms, via: via))
            }
            status = ""
        } catch { status = error.localizedDescription }
    }

    func forward(_ card: Card, to bot: String) async {
        let prompt = "Another assistant (\(label(card.bot))) was asked: \"\(card.question)\"\nIt answered:\n\n\(card.text)\n\nWhat is your take? Correct or add anything that is missing."
        await ask(prompt, to: [bot], via: card.bot, shown: "Forwarded from \(label(card.bot)): \(card.question)")
    }
}

struct CardView: View {
    @ObservedObject var model: Model
    let card: Card
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(model.label(card.bot)).font(.headline)
                if let v = card.via { Text("← \(model.label(v))").font(.caption).foregroundStyle(.secondary) }
                Spacer()
                if let l = card.latency { Text(String(format: "%.1f s", Double(l) / 1000)).font(.caption).foregroundStyle(.secondary) }
            }
            Text(card.text).textSelection(.enabled).foregroundStyle(card.isError ? Color.red : Color.primary)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack {
                Button("Copy") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(card.text, forType: .string) }
                if !card.isError {
                    Menu("Forward to…") {
                        ForEach(model.active.filter { $0.name != card.bot }) { b in
                            Button(b.label) { Task { await model.forward(card, to: b.name) } }
                        }
                    }.disabled(model.busy).fixedSize()
                }
            }.controlSize(.small)
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.06)))
    }
}

struct Panel: View {
    @ObservedObject var model: Model
    @State private var login = SMAppService.mainApp.status == .enabled
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Backroom").font(.title3.bold())
                Spacer()
                Button { Task { await model.refresh() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.borderless)
                Button { NSApplication.shared.terminate(nil) } label: { Image(systemName: "power") }.buttonStyle(.borderless).help("Quit")
            }
            TextEditor(text: $model.question)
                .font(.body).frame(height: 70)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.4)))
            HStack {
                Picker("", selection: $model.selection) {
                    Text("All active bots").tag("*")
                    ForEach(model.active) { Text($0.label).tag($0.name) }
                }.labelsHidden().frame(maxWidth: 230)
                Spacer()
                if model.busy { ProgressView().controlSize(.small) }
                Button("Ask") {
                    let q = model.question
                    Task { await model.ask(q, to: model.selection == "*" ? nil : [model.selection]) }
                }.keyboardShortcut(.return, modifiers: .command).disabled(model.busy || model.question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            if !model.status.isEmpty { Text(model.status).font(.caption).foregroundStyle(.secondary) }
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(spacing: 8) {
                        ForEach(model.cards) { CardView(model: model, card: $0).id($0.id) }
                    }
                }
                .onChange(of: model.cards.count) { _ in if let l = model.cards.last { withAnimation { proxy.scrollTo(l.id, anchor: .bottom) } } }
            }.frame(minHeight: 120, maxHeight: 360)
            HStack {
                Toggle("Launch at login", isOn: Binding(get: { login }, set: { setLogin($0); login = SMAppService.mainApp.status == .enabled }))
                    .toggleStyle(.checkbox).controlSize(.small)
                Spacer()
                if !model.cards.isEmpty { Button("Clear") { model.cards.removeAll() }.controlSize(.small) }
            }
        }
        .padding(14).frame(width: 440)
        .task { await model.refresh() }
    }
}

func setLogin(_ on: Bool) {
    do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } } catch {
        FileHandle.standardError.write("login item: \(error.localizedDescription)\n".data(using: .utf8)!)
    }
}

@main
struct BackroomBarApp: App {
    @StateObject private var model = Model()
    init() {
        let a = CommandLine.arguments
        if let i = a.firstIndex(of: "--set-login"), i + 1 < a.count {
            setLogin(a[i + 1] == "on")
            print(SMAppService.mainApp.status == .enabled ? "launch at login: on" : "launch at login: off")
            exit(0)
        }
        if let i = a.firstIndex(of: "--selftest"), i + 1 < a.count {
            let q = a[i + 1], bot = i + 2 < a.count ? a[i + 2] : nil
            Task {
                do {
                    let bots = try await Hub.bots()
                    print("bots:", bots.map { ($0.active ? "+" : "-") + $0.name }.joined(separator: " "))
                    for r in try await Hub.ask(q, bots: bot.map { [$0] }) { print("\(r.bot) (\(r.latency_ms ?? 0) ms): \(r.answer ?? r.error ?? "")") }
                    exit(0)
                } catch { print("selftest failed:", error.localizedDescription); exit(1) }
            }
            RunLoop.main.run()
        }
    }
    var body: some Scene {
        MenuBarExtra("Backroom", systemImage: "bubble.left.and.bubble.right") { Panel(model: model) }
            .menuBarExtraStyle(.window)
    }
}
