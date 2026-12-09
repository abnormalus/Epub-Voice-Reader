import AppKit
import SwiftUI

private let defaultOutput = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Music/EPUB Audiobooks").path

private struct ExportEvent: Decodable {
    let event: String
    let title: String?
    let completed: Int?
    let total: Int?
    let failed: Int?
}

private enum Performance: String, CaseIterable, Identifiable {
    case standard = "default"
    case accelerated
    case maximum

    var id: String { rawValue }

    var title: String {
        switch self {
        case .standard: return "Default"
        case .accelerated: return "Accelerated"
        case .maximum: return "Maximum"
        }
    }

    var detail: String {
        switch self {
        case .standard: return "Prepares and narrates one passage at a time."
        case .accelerated: return "Prepares upcoming text while the GPU narrates."
        case .maximum: return "Prepares text ahead and allows two GPU tasks in flight. Uses more memory."
        }
    }
}

private let voices = """
af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky
am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa
bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis
ef_dora em_alex em_santa ff_siwis hf_alpha hf_beta hm_omega hm_psi if_sara im_nicola
jf_alpha jf_gongitsune jf_nezumi jf_tebukuro jm_kumo
pf_dora pm_alex pm_santa zf_xiaobei zf_xiaoni zf_xiaoxiao zf_xiaoyi zm_yunjian zm_yunxi zm_yunxia zm_yunyang
""".split(whereSeparator: \.isWhitespace).map(String.init)

private func voiceLabel(_ voice: String) -> String {
    let accents: [Character: String] = [
        "a": "American", "b": "British", "e": "Spanish", "f": "French", "h": "Hindi",
        "i": "Italian", "j": "Japanese", "p": "Brazilian Portuguese", "z": "Mandarin Chinese",
    ]
    let name = String(voice.dropFirst(3)).capitalized
    let accent = voice.first.flatMap { accents[$0] } ?? ""
    let gender = voice.dropFirst().first == "f" ? "Female" : "Male"
    return "\(name) - \(accent) \(gender)"
}

private func selectFolders(multiple: Bool, prompt: String) -> [URL] {
    let picker = NSOpenPanel()
    picker.canChooseFiles = false
    picker.canChooseDirectories = true
    picker.canCreateDirectories = !multiple
    picker.allowsMultipleSelection = multiple
    picker.prompt = prompt
    return picker.runModal() == .OK ? picker.urls : []
}

@MainActor
private final class ExportQueue: ObservableObject {
    @Published var folders: [URL] = []
    @Published var selection = Set<URL>()
    @Published private(set) var running = false
    @Published private(set) var status = "Ready"
    @Published private(set) var book = ""
    @Published private(set) var complete = 0
    @Published private(set) var total = 0
    @Published private(set) var passages = 0
    @Published private(set) var passageTotal = 0
    @Published private(set) var log: [String] = []

    private var failures = 0

    func addFolders() {
        for url in selectFolders(multiple: true, prompt: "Add Folders") {
            let folder = url.standardizedFileURL
            if !folders.contains(folder) { folders.append(folder) }
        }
    }

    func removeSelection() {
        folders.removeAll { selection.contains($0) }
        selection.removeAll()
    }

    func start(output: String, voice: String, performance: Performance) {
        guard !running, !folders.isEmpty else { return }
        guard let python = Bundle.main.object(forInfoDictionaryKey: "BatchPythonPath") as? String,
              FileManager.default.isExecutableFile(atPath: python),
              let script = Bundle.main.url(forResource: "audiobook_batch", withExtension: "py") else {
            status = "Exporter setup required"
            appendLog("The Python environment is missing. Run scripts/build_mac_batch.sh from the project folder again.")
            return
        }

        let process = Process()
        let pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [script.path, "--progress", "--voice", voice,
                             "--performance", performance.rawValue, "--"] + folders.map(\.path) + [output]
        process.standardOutput = pipe
        process.standardError = pipe
        var environment = ProcessInfo.processInfo.environment
        environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (environment["PATH"] ?? "/usr/bin:/bin")
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = environment

        running = true
        status = "Scanning folders…"
        book = ""
        complete = 0
        total = 0
        passages = 0
        passageTotal = 0
        failures = 0
        log = []
        appendLog("Output: \(output)")
        appendLog("Voice: \(voiceLabel(voice))")
        appendLog("Performance: \(performance.title)")
        do {
            try process.run()
        } catch {
            running = false
            status = "Could not start exporter"
            appendLog(error.localizedDescription)
            return
        }
        pipe.fileHandleForWriting.closeFile()

        // A single reader delivers all lines before the exit status. Reading
        // off the main queue keeps the window interactive while MLX is running.
        DispatchQueue.global(qos: .utility).async {
            let handle = pipe.fileHandleForReading
            var buffer = Data()
            while true {
                let data = handle.availableData
                if data.isEmpty { break }
                buffer.append(data)
                while let newline = buffer.firstIndex(of: 10) {
                    let line = String(decoding: buffer[..<newline], as: UTF8.self)
                    buffer.removeSubrange(...newline)
                    DispatchQueue.main.async { self.receive(line) }
                }
            }
            if !buffer.isEmpty {
                let tail = String(decoding: buffer, as: UTF8.self)
                DispatchQueue.main.async { self.receive(tail) }
            }
            process.waitUntilExit()
            let code = process.terminationStatus
            DispatchQueue.main.async { self.finish(code) }
        }
    }

    private func receive(_ line: String) {
        let prefix = "@progress "
        if line.hasPrefix(prefix),
           let event = try? JSONDecoder().decode(ExportEvent.self, from: Data(line.dropFirst(prefix.count).utf8)) {
            switch event.event {
            case "batch":
                total = event.total ?? 0
                status = "Preparing narrator…"
            case "book":
                book = event.title ?? ""
                complete = event.completed ?? complete
                passages = 0
                passageTotal = 0
            case "passage":
                passages = event.completed ?? 0
                passageTotal = event.total ?? 0
                status = passages == passageTotal ? "Writing audiobook…" : "Generating audio…"
            case "finish":
                complete = event.completed ?? complete
                failures = event.failed ?? 0
            default: break
            }
        } else {
            appendLog(line)
        }
    }

    private func finish(_ code: Int32) {
        running = false
        if code == 0 {
            status = "Batch complete"
        } else if failures > 0 {
            status = "Batch finished with \(failures) failed"
        } else {
            status = "Export failed. See log."
        }
        appendLog(status)
    }

    private func appendLog(_ line: String) {
        log.append(line.replacingOccurrences(of: "\r", with: " "))
        // Bound the display for very large batches.
        if log.count > 2000 { log.removeFirst(log.count - 2000) }
    }

    func saveLog() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "epub-audiobook-export.log"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            try (log.joined(separator: "\n") + "\n").write(to: url, atomically: true, encoding: .utf8)
        } catch {
            appendLog("Could not save log: \(error.localizedDescription)")
        }
    }
}

private struct BatchWindow: View {
    @StateObject private var queue = ExportQueue()
    @AppStorage("batchOutput") private var output = defaultOutput
    @AppStorage("batchVoice") private var voice = "am_michael"
    @AppStorage("batchPerformance") private var performance = Performance.standard

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("EPUB folders").font(.headline)
                Spacer()
                Button("Remove", action: queue.removeSelection)
                    .disabled(queue.selection.isEmpty || queue.running)
                Button("Add Folders…", action: queue.addFolders).disabled(queue.running)
            }
            List(queue.folders, id: \.self, selection: $queue.selection) { folder in
                Label(folder.path, systemImage: "folder")
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(folder.path)
                    .tag(folder)
            }
            .frame(minHeight: 75, idealHeight: 110, maxHeight: 160)
            .border(.quaternary)

            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Output: \(output)").lineLimit(1).truncationMode(.middle).help(output)
                    Text("\(voiceLabel(voice)) · \(performance.title)").foregroundStyle(.secondary)
                }
                Spacer()
                Button("Preferences…") {
                    PreferencesWindow.shared.show()
                }
                Button("Go") { queue.start(output: output, voice: voice, performance: performance) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
                    .disabled(queue.running || queue.folders.isEmpty)
            }

            VStack(alignment: .leading, spacing: 8) {
                Text(queue.status).font(.headline)
                if queue.running && queue.total == 0 {
                    ProgressView("Scanning for EPUBs")
                } else {
                    ProgressView(
                        "Batch · \(queue.complete) of \(queue.total) books processed",
                        value: Double(queue.complete), total: Double(max(queue.total, 1))
                    )
                }
                if queue.running && !queue.book.isEmpty && queue.passageTotal == 0 {
                    ProgressView(queue.book)
                } else {
                    ProgressView(queue.book.isEmpty ? "Current book" : queue.book,
                                 value: Double(queue.passages), total: Double(max(queue.passageTotal, 1)))
                }
            }

            HStack {
                Text("Log").font(.headline)
                Spacer()
                Button("Save Log…", action: queue.saveLog).disabled(queue.log.isEmpty)
            }
            ScrollViewReader { scroll in
                ScrollView {
                    VStack(alignment: .leading) {
                        Text(queue.log.joined(separator: "\n"))
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Color.clear.frame(height: 1).id("logEnd")
                    }
                    .padding(8)
                }
                .background(.background)
                .border(.quaternary)
                .onChange(of: queue.log.last) { _ in scroll.scrollTo("logEnd", anchor: .bottom) }
            }
            .frame(minHeight: 110)
        }
        .padding(18)
        .frame(minWidth: 550, idealWidth: 680, minHeight: 430, idealHeight: 560)
    }
}

private struct PreferencesView: View {
    @AppStorage("batchOutput") private var output = defaultOutput
    @AppStorage("batchVoice") private var voice = "am_michael"
    @AppStorage("batchPerformance") private var performance = Performance.standard

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Output folder").font(.headline)
            HStack {
                Text(output).lineLimit(1).truncationMode(.middle).help(output)
                Spacer()
                Button("Choose…") {
                    if let folder = selectFolders(multiple: false, prompt: "Choose Output Folder").first {
                        output = folder.path
                    }
                }
            }
            Picker("Voice", selection: $voice) {
                ForEach(voices, id: \.self) { id in Text(voiceLabel(id)).tag(id) }
            }
            Picker("Performance", selection: $performance) {
                ForEach(Performance.allCases) { mode in Text(mode.title).tag(mode) }
            }
            Text(performance.detail).foregroundStyle(.secondary)
            Text("Changes apply to the next batch.").foregroundStyle(.secondary)
        }
        .padding(20)
        .frame(width: 480)
    }
}

@MainActor
private final class PreferencesWindow {
    static let shared = PreferencesWindow()
    private var window: NSWindow?

    func show() {
        if window == nil {
            let panel = NSWindow(contentViewController: NSHostingController(rootView: PreferencesView()))
            panel.title = "Batch Export Preferences"
            panel.styleMask.remove(.resizable)
            panel.center()
            window = panel
        }
        window?.makeKeyAndOrderFront(nil)
    }
}

@main
struct BatchApp: App {
    var body: some Scene {
        Window("EPUB Audiobook Exporter", id: "exporter") {
            BatchWindow()
        }
        .commands {
            CommandGroup(replacing: .appSettings) {
                Button("Preferences…") { PreferencesWindow.shared.show() }
                    .keyboardShortcut(",", modifiers: .command)
            }
        }
    }
}
