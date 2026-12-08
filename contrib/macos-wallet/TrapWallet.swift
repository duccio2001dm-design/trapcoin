// TrapWallet - lightweight wallet for TrapCoin (TRAP)
// Talks to the local trapcoind node over RPC.

import SwiftUI
import AppKit
import CoreImage
import CoreImage.CIFilterBuiltins

// MARK: - Percorsi e configurazione

enum Paths {
    static let fm = FileManager.default
    static let resources = Bundle.main.resourceURL ?? Bundle.main.bundleURL
    /// Developer layout: bin/trapcoind next to the app (data/ in the same folder).
    static let besideApp = Bundle.main.bundleURL.deletingLastPathComponent()
    static let portable = fm.fileExists(atPath: besideApp.appendingPathComponent("bin/trapcoind").path)
    /// Release layout: node inside the app, data in ~/Library/Application Support/TrapCoin
    /// (works wherever the app is, even when macOS translocates a downloaded app).
    static var root: URL {
        portable ? besideApp
                 : fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/TrapCoin")
    }
    static var data: URL { portable ? root.appendingPathComponent("data") : root }
    static var daemon: URL {
        portable ? besideApp.appendingPathComponent("bin/trapcoind") : resources.appendingPathComponent("bin/trapcoind")
    }
    static var bundledConf: URL {
        portable ? besideApp.appendingPathComponent("trapcoin.conf") : resources.appendingPathComponent("trapcoin.conf")
    }
    static var conf: URL { data.appendingPathComponent("trapcoin.conf") }
    static var cookie: URL { data.appendingPathComponent(".cookie") }
    static var addressFile: URL { data.appendingPathComponent("mining-address.txt") }

    static var rpcPort: Int {
        guard let text = try? String(contentsOf: conf, encoding: .utf8) else { return 41340 }
        for line in text.split(separator: "\n") {
            let l = line.trimmingCharacters(in: .whitespaces)
            if l.hasPrefix("rpcport="), let p = Int(l.dropFirst("rpcport=".count)) { return p }
        }
        return 41340
    }
}

// MARK: - RPC

struct RPCError: Error, LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

struct RPC {
    static let walletName = "main"

    static func call(_ method: String, _ params: [Any] = [], wallet: Bool = false, timeout: TimeInterval = 15) async throws -> Any {
        guard let cookie = try? String(contentsOf: Paths.cookie, encoding: .utf8) else {
            throw RPCError(message: "Node offline")
        }
        let path = wallet ? "/wallet/\(walletName)" : "/"
        guard let url = URL(string: "http://127.0.0.1:\(Paths.rpcPort)\(path)") else {
            throw RPCError(message: "Invalid RPC address")
        }
        var req = URLRequest(url: url, timeoutInterval: timeout)
        req.httpMethod = "POST"
        let auth = Data(cookie.trimmingCharacters(in: .whitespacesAndNewlines).utf8).base64EncodedString()
        req.setValue("Basic \(auth)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["jsonrpc": "1.0", "id": "trapwallet", "method": method, "params": params]
        req.httpBody = try JSONSerialization.data(withJSONObject: body)

        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout
        let session = URLSession(configuration: config)
        let (data, _) = try await session.data(for: req)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw RPCError(message: "Invalid response from the node")
        }
        if let err = obj["error"] as? [String: Any], let msg = err["message"] as? String {
            throw RPCError(message: msg)
        }
        return obj["result"] ?? NSNull()
    }
}

// MARK: - Modello

struct Movimento: Identifiable {
    let id: String
    let categoria: String
    let importo: Double
    let conferme: Int
    let data: Date
    let indirizzo: String
}

@MainActor
final class Wallet: ObservableObject {
    @Published var online = false
    @Published var altezza = 0
    @Published var disponibili = 0.0
    @Published var inMaturazione = 0.0
    @Published var difficolta = 0.0
    @Published var potenzaRete = 0.0
    @Published var hashLocale = 0.0
    @Published var indirizzo = ""
    @Published var movimenti: [Movimento] = []
    @Published var mining = false
    @Published var blocchiSessione = 0
    @Published var avviso: String?
    @Published var avvioInCorso = false

    private var miningTask: Task<Void, Never>?
    private var refreshTask: Task<Void, Never>?

    init() {
        refreshTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.aggiorna()
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
        }
    }

    func aggiorna() async {
        do {
            let info = try await RPC.call("getblockchaininfo") as? [String: Any] ?? [:]
            altezza = info["blocks"] as? Int ?? altezza
            difficolta = info["difficulty"] as? Double ?? difficolta
            online = true
            avvioInCorso = false
        } catch {
            online = false
            if mining { fermaMining() }
            return
        }
        if let mi = try? await RPC.call("getmininginfo") as? [String: Any] {
            potenzaRete = mi["networkhashps"] as? Double ?? 0
            hashLocale = mi["localhashps"] as? Double ?? 0
        }
        do {
            let bal = try await RPC.call("getbalances", wallet: true) as? [String: Any] ?? [:]
            let mine = bal["mine"] as? [String: Any] ?? [:]
            disponibili = mine["trusted"] as? Double ?? 0
            inMaturazione = mine["immature"] as? Double ?? 0
        } catch {
            // Il wallet potrebbe non essere ancora caricato
            // Wallet not loaded yet: load it, or create it on the very first run
            if (try? await RPC.call("loadwallet", [RPC.walletName, true])) == nil {
                _ = try? await RPC.call("createwallet", [RPC.walletName, false, false, "", false, true, true])
            }
        }
        if indirizzo.isEmpty { await caricaIndirizzo() }
        if let list = try? await RPC.call("listtransactions", ["*", 50], wallet: true) as? [[String: Any]] {
            movimenti = list.reversed().map { t in
                Movimento(
                    id: (t["txid"] as? String ?? UUID().uuidString) + (t["category"] as? String ?? "") + "\(t["vout"] as? Int ?? 0)",
                    categoria: t["category"] as? String ?? "",
                    importo: t["amount"] as? Double ?? 0,
                    conferme: t["confirmations"] as? Int ?? 0,
                    data: Date(timeIntervalSince1970: TimeInterval(t["time"] as? Int ?? 0)),
                    indirizzo: t["address"] as? String ?? "")
            }
        }
    }

    func caricaIndirizzo() async {
        if let saved = try? String(contentsOf: Paths.addressFile, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines), !saved.isEmpty {
            indirizzo = saved
            return
        }
        await nuovoIndirizzo()
    }

    func nuovoIndirizzo() async {
        if let a = try? await RPC.call("getnewaddress", ["ricevi"], wallet: true) as? String {
            indirizzo = a
        }
    }

    func avviaNodo() {
        avvioInCorso = true
        let p = Process()
        p.executableURL = Paths.daemon
        // First run from a fresh download: create data/ and copy the public-network config
        let fm = FileManager.default
        try? fm.createDirectory(at: Paths.data, withIntermediateDirectories: true)
        let bundled = Paths.bundledConf
        if !fm.fileExists(atPath: Paths.conf.path) && fm.fileExists(atPath: bundled.path) {
            try? fm.copyItem(at: bundled, to: Paths.conf)
        }
        p.arguments = ["-datadir=\(Paths.data.path)", "-daemon"]
        do { try p.run() } catch {
            avviso = "Cannot start the node: \(error.localizedDescription)"
            avvioInCorso = false
        }
    }

    func fermaNodo() async {
        fermaMining()
        _ = try? await RPC.call("stop")
        online = false
    }

    func toggleMining() {
        mining ? fermaMining() : avviaMining()
    }

    private func avviaMining() {
        guard online, !indirizzo.isEmpty else { return }
        mining = true
        let addr = indirizzo
        miningTask = Task { [weak self] in
            while !Task.isCancelled {
                // Tentativi brevi: cosi' il pulsante Ferma risponde in pochi secondi
                let r = try? await RPC.call("generatetoaddress", [1, addr, 20000], wallet: true, timeout: 600)
                if let hashes = r as? [Any], !hashes.isEmpty {
                    await MainActor.run { self?.blocchiSessione += 1 }
                    await self?.aggiorna()
                }
                if r == nil { try? await Task.sleep(nanoseconds: 2_000_000_000) }
            }
        }
    }

    func fermaMining() {
        miningTask?.cancel()
        miningTask = nil
        mining = false
    }

    func invia(a destinatario: String, importo: Double) async -> String {
        do {
            let txid = try await RPC.call("sendtoaddress", [destinatario, importo], wallet: true) as? String ?? ""
            await aggiorna()
            return "Sent \(formatta(importo)) TRAP.\nTransaction: \(txid.prefix(16))…"
        } catch {
            return "Send failed: \(error.localizedDescription)"
        }
    }
}

func formatta(_ v: Double, decimali: Int = 2) -> String {
    let f = NumberFormatter()
    f.locale = Locale(identifier: "en_US")
    f.numberStyle = .decimal
    f.minimumFractionDigits = decimali
    f.maximumFractionDigits = decimali
    return f.string(from: NSNumber(value: v)) ?? String(format: "%.2f", v)
}

// MARK: - Colori

extension Color {
    static let fondo = Color(red: 0.07, green: 0.07, blue: 0.09)
    static let pannello = Color(red: 0.12, green: 0.12, blue: 0.15)
    static let trap = Color(red: 0.62, green: 0.35, blue: 1.0)      // viola TrapCoin
    static let trap2 = Color(red: 0.25, green: 0.85, blue: 0.75)    // accento menta
    static let testo2 = Color.white.opacity(0.55)
}

// MARK: - Viste

struct ContentView: View {
    @StateObject private var w = Wallet()
    @State private var scheda = 0

    var body: some View {
        VStack(spacing: 0) {
            Intestazione(w: w)
            Picker("", selection: $scheda) {
                Text("Receive").tag(0)
                Text("Send").tag(1)
                Text("History").tag(2)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .padding(.horizontal, 20)
            .padding(.vertical, 14)

            Group {
                switch scheda {
                case 0: RiceviView(w: w)
                case 1: InviaView(w: w)
                default: MovimentiView(w: w)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(minWidth: 460, minHeight: 640)
        .background(Color.fondo)
        .preferredColorScheme(.dark)
        .alert(w.avviso ?? "", isPresented: Binding(get: { w.avviso != nil }, set: { if !$0 { w.avviso = nil } })) {
            Button("OK", role: .cancel) {}
        }
    }
}

struct Intestazione: View {
    @ObservedObject var w: Wallet

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                HStack(spacing: 8) {
                    Circle().fill(LinearGradient(colors: [.trap, .trap2], startPoint: .topLeading, endPoint: .bottomTrailing))
                        .frame(width: 22, height: 22)
                        .overlay(Text("T").font(.system(size: 13, weight: .heavy)).foregroundColor(.black))
                    Text("TrapWallet").font(.system(size: 15, weight: .semibold))
                }
                Spacer()
                StatoNodo(w: w)
            }

            VStack(alignment: .leading, spacing: 2) {
                Text("Available").font(.system(size: 12)).foregroundColor(.testo2)
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(formatta(w.disponibili))
                        .font(.system(size: 44, weight: .bold, design: .rounded))
                        .monospacedDigit()
                    Text("TRAP").font(.system(size: 18, weight: .semibold)).foregroundColor(.trap)
                }
                Text("+ \(formatta(w.inMaturazione)) maturing (spendable after 100 blocks)")
                    .font(.system(size: 12)).foregroundColor(.testo2)
            }

            HStack(spacing: 10) {
                Dato(titolo: "Block", valore: "#\(w.altezza)")
                Dato(titolo: "Difficulty", valore: String(format: "%.2e", w.difficolta))
                Dato(titolo: "Network hashrate", valore: potenza(w.potenzaRete))
            }

            HStack(spacing: 10) {
                if w.online {
                    Button { w.toggleMining() } label: {
                        Label(w.mining ? "Stop mining" : "Mine", systemImage: w.mining ? "stop.fill" : "hammer.fill")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(Pulsante(colore: w.mining ? .orange : .trap))
                    Button { Task { await w.fermaNodo() } } label: {
                        Label("Stop node", systemImage: "power").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(Pulsante(colore: .pannello))
                } else {
                    Button { w.avviaNodo() } label: {
                        Label(w.avvioInCorso ? "Starting…" : "Start node", systemImage: "power")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(Pulsante(colore: .trap))
                    .disabled(w.avvioInCorso)
                }
            }
            if w.mining {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text("Your hashrate: \(w.hashLocale > 0 ? potenza(w.hashLocale) : "measuring…")  ·  blocks found: \(w.blocchiSessione)")
                        .font(.system(size: 12)).foregroundColor(.testo2)
                }
            }
        }
        .padding(20)
        .background(
            LinearGradient(colors: [Color.trap.opacity(0.28), Color.fondo], startPoint: .top, endPoint: .bottom)
        )
    }

    func potenza(_ h: Double) -> String {
        if h >= 1_000_000 { return String(format: "%.1f MH/s", h / 1_000_000) }
        if h >= 1_000 { return String(format: "%.1f kH/s", h / 1_000) }
        return String(format: "%.0f H/s", h)
    }
}

struct StatoNodo: View {
    @ObservedObject var w: Wallet
    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(w.online ? Color.green : Color.red).frame(width: 8, height: 8)
            Text(w.online ? "Node online" : "Node offline").font(.system(size: 12))
        }
        .padding(.horizontal, 10).padding(.vertical, 5)
        .background(Capsule().fill(Color.black.opacity(0.35)))
    }
}

struct Dato: View {
    let titolo: String
    let valore: String
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(titolo).font(.system(size: 11)).foregroundColor(.testo2)
            Text(valore).font(.system(size: 14, weight: .semibold)).monospacedDigit().lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.pannello))
    }
}

struct Pulsante: ButtonStyle {
    let colore: Color
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 10).fill(colore.opacity(configuration.isPressed ? 0.7 : 1)))
            .foregroundColor(.white)
    }
}

struct RiceviView: View {
    @ObservedObject var w: Wallet
    @State private var copiato = false

    var body: some View {
        VStack(spacing: 16) {
            if w.indirizzo.isEmpty {
                Text(w.online ? "Loading address…" : "Start the node to see your address")
                    .foregroundColor(.testo2)
            } else {
                if let qr = qrImage(w.indirizzo) {
                    Image(nsImage: qr)
                        .interpolation(.none)
                        .resizable()
                        .frame(width: 190, height: 190)
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 14).fill(Color.white))
                }
                Text(w.indirizzo)
                    .font(.system(size: 13, design: .monospaced))
                    .textSelection(.enabled)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 20)
                HStack(spacing: 10) {
                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(w.indirizzo, forType: .string)
                        copiato = true
                        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copiato = false }
                    } label: {
                        Label(copiato ? "Copied!" : "Copy address", systemImage: "doc.on.doc").frame(width: 150)
                    }
                    .buttonStyle(Pulsante(colore: .trap))
                    Button { Task { await w.nuovoIndirizzo() } } label: {
                        Label("New address", systemImage: "plus").frame(width: 150)
                    }
                    .buttonStyle(Pulsante(colore: .pannello))
                    .disabled(!w.online)
                }
            }
            Spacer()
        }
        .padding(.top, 6)
    }

    func qrImage(_ text: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let out = filter.outputImage else { return nil }
        let scaled = out.transformed(by: CGAffineTransform(scaleX: 8, y: 8))
        let rep = NSCIImageRep(ciImage: scaled)
        let img = NSImage(size: rep.size)
        img.addRepresentation(rep)
        return img
    }
}

struct InviaView: View {
    @ObservedObject var w: Wallet
    @State private var destinatario = ""
    @State private var importo = ""
    @State private var conferma = false
    @State private var esito: String?
    @State private var invioInCorso = false

    var valore: Double? { Double(importo.replacingOccurrences(of: ",", with: ".")) }
    var valido: Bool {
        destinatario.hasPrefix("trap1") && destinatario.count > 20 && (valore ?? 0) > 0 && (valore ?? 0) <= w.disponibili
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Recipient").font(.system(size: 12)).foregroundColor(.testo2)
            TextField("trap1…", text: $destinatario)
                .textFieldStyle(.plain)
                .font(.system(size: 13, design: .monospaced))
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 10).fill(Color.pannello))

            Text("Amount (TRAP)").font(.system(size: 12)).foregroundColor(.testo2)
            HStack {
                TextField("0,00", text: $importo)
                    .textFieldStyle(.plain)
                    .font(.system(size: 20, weight: .semibold, design: .rounded))
                    .padding(10)
                    .background(RoundedRectangle(cornerRadius: 10).fill(Color.pannello))
                Button("Max") { importo = formatta(max(0, w.disponibili - 0.001), decimali: 3).replacingOccurrences(of: ".", with: "") }
                    .buttonStyle(Pulsante(colore: .pannello))
                    .frame(width: 70)
            }
            Text("Available: \(formatta(w.disponibili)) TRAP · minimum fee applied automatically")
                .font(.system(size: 11)).foregroundColor(.testo2)

            Button {
                conferma = true
            } label: {
                Label(invioInCorso ? "Sending…" : "Send", systemImage: "paperplane.fill").frame(maxWidth: .infinity)
            }
            .buttonStyle(Pulsante(colore: valido ? .trap : .pannello))
            .disabled(!valido || invioInCorso || !w.online)

            if let esito {
                Text(esito).font(.system(size: 12)).foregroundColor(.trap2).textSelection(.enabled)
            }
            Spacer()
        }
        .padding(.horizontal, 20)
        .confirmationDialog("Confirm send?", isPresented: $conferma) {
            Button("Send \(importo) TRAP") {
                guard let v = valore else { return }
                invioInCorso = true
                Task {
                    esito = await w.invia(a: destinatario.trimmingCharacters(in: .whitespaces), importo: v)
                    invioInCorso = false
                    importo = ""
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("\(importo) TRAP to \(destinatario)\nA sent transaction cannot be undone.")
        }
    }
}

struct MovimentiView: View {
    @ObservedObject var w: Wallet

    var body: some View {
        if w.movimenti.isEmpty {
            VStack { Text("No transactions yet").foregroundColor(.testo2); Spacer() }.padding(.top, 20)
        } else {
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(w.movimenti) { m in
                        RigaMovimento(m: m)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 20)
            }
        }
    }
}

struct RigaMovimento: View {
    let m: Movimento

    var titolo: String {
        switch m.categoria {
        case "generate": return "Mined block"
        case "immature": return "Mined block (maturing)"
        case "orphan": return "Orphaned block"
        case "receive": return "Received"
        case "send": return "Sent"
        default: return m.categoria
        }
    }
    var icona: String {
        switch m.categoria {
        case "generate", "immature": return "hammer.fill"
        case "send": return "arrow.up.right"
        default: return "arrow.down.left"
        }
    }

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icona)
                .frame(width: 32, height: 32)
                .background(Circle().fill(Color.trap.opacity(0.25)))
                .foregroundColor(.trap)
            VStack(alignment: .leading, spacing: 2) {
                Text(titolo).font(.system(size: 13, weight: .medium))
                Text("\(m.data.formatted(date: .abbreviated, time: .shortened)) · \(m.conferme) confirmations")
                    .font(.system(size: 11)).foregroundColor(.testo2)
            }
            Spacer()
            Text((m.importo >= 0 ? "+" : "") + formatta(m.importo))
                .font(.system(size: 14, weight: .semibold)).monospacedDigit()
                .foregroundColor(m.importo >= 0 ? .trap2 : .orange)
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.pannello))
    }
}

// MARK: - App

@main
struct TrapWalletApp: App {
    var body: some Scene {
        WindowGroup("TrapWallet") {
            ContentView()
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 480, height: 700)
    }
}
