import SwiftUI
import AppKit
import UniformTypeIdentifiers

final class Runner: ObservableObject {
    @Published var log: String = ""
    @Published var running = false
    @Published var status = "Drop a session to begin."

    func append(_ line: String) {
        DispatchQueue.main.async { self.log += line + "\n" }
    }

    func run(input: String, config: Config) {
        guard !running else { return }
        running = true
        status = "Working…"
        log = ""
        DispatchQueue.global(qos: .userInitiated).async {
            let ok = runPipeline(input: input, config: config) { [weak self] in self?.append($0) }
            DispatchQueue.main.async {
                self.running = false
                self.status = ok ? "✅ Done — Telegram launched in the Simulator." : "❌ Failed — see log."
            }
        }
    }
}

struct ContentView: View {
    @StateObject private var runner = Runner()
    @State private var input: String? = nil
    @State private var dropTargeted = false
    @State private var showSettings = false

    @AppStorage("converterDir") private var converterDir = Config.defaults.converterDir
    @AppStorage("telegramApp") private var telegramApp = Config.defaults.telegramApp
    @AppStorage("bundleId") private var bundleId = Config.defaults.bundleId
    @AppStorage("python") private var python = Config.defaults.python
    @AppStorage("cleanReinstall") private var cleanReinstall = Config.defaults.cleanReinstall

    private var config: Config {
        Config(converterDir: converterDir, telegramApp: telegramApp,
               bundleId: bundleId, python: python, cleanReinstall: cleanReinstall)
    }

    var body: some View {
        VStack(spacing: 14) {
            Text("Telegram Session → iOS Simulator")
                .font(.title2).bold()

            dropZone

            HStack {
                Button("Choose file/folder…") { chooseInput() }
                Toggle("Clean reinstall", isOn: $cleanReinstall)
                    .toggleStyle(.checkbox)
                    .help("Uninstall & reinstall Telegram first (slower, avoids any leftover state).")
                Spacer()
                Button { showSettings.toggle() } label: {
                    Label("Settings", systemImage: "gearshape")
                }.buttonStyle(.borderless)
            }

            Button(action: convertAndLaunch) {
                HStack {
                    if runner.running { ProgressView().controlSize(.small).padding(.trailing, 4) }
                    Text(runner.running ? "Working…" : "Convert & Launch in Simulator")
                        .bold()
                }.frame(maxWidth: .infinity)
            }
            .controlSize(.large)
            .buttonStyle(.borderedProminent)
            .disabled(input == nil || runner.running)

            Text(runner.status).font(.callout).foregroundStyle(.secondary)

            if showSettings { settingsPanel }

            GroupBox("Log") {
                ScrollView {
                    Text(runner.log.isEmpty ? "—" : runner.log)
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minHeight: 150)
            }
        }
        .padding(18)
        .frame(minWidth: 560, minHeight: 560)
    }

    private var dropZone: some View {
        RoundedRectangle(cornerRadius: 14)
            .strokeBorder(style: StrokeStyle(lineWidth: 2, dash: [8]))
            .foregroundStyle(dropTargeted ? Color.accentColor : Color.secondary.opacity(0.5))
            .background(
                RoundedRectangle(cornerRadius: 14)
                    .fill(dropTargeted ? Color.accentColor.opacity(0.08) : Color.gray.opacity(0.05))
            )
            .frame(height: 120)
            .overlay(
                VStack(spacing: 6) {
                    Image(systemName: "tray.and.arrow.down.fill").font(.system(size: 26))
                    if let input = input {
                        Text((input as NSString).lastPathComponent).bold().lineLimit(1)
                        Text(input).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                    } else {
                        Text("Drop a session here").bold()
                        Text(".session · string · tdata · telegram-data · .zip")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }.padding()
            )
            .onDrop(of: [UTType.fileURL], isTargeted: $dropTargeted) { providers in
                guard let p = providers.first else { return false }
                _ = p.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                    var url: URL? = nil
                    if let data = item as? Data { url = URL(dataRepresentation: data, relativeTo: nil) }
                    else if let u = item as? URL { url = u }
                    if let path = url?.path {
                        DispatchQueue.main.async { self.input = path }
                    }
                }
                return true
            }
    }

    private var settingsPanel: some View {
        GroupBox("Settings") {
            VStack(alignment: .leading, spacing: 6) {
                field("Simulator Telegram.app", $telegramApp)
                field("Bundle id", $bundleId)
                field("Converter dir (tgsessionconv)", $converterDir)
                field("python3", $python)
            }.padding(6)
        }
    }

    private func field(_ label: String, _ binding: Binding<String>) -> some View {
        HStack {
            Text(label).frame(width: 200, alignment: .leading).font(.caption)
            TextField("", text: binding).textFieldStyle(.roundedBorder).font(.caption)
        }
    }

    private func convertAndLaunch() {
        guard let input = input else { return }
        runner.run(input: input, config: config)
    }

    private func chooseInput() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            input = url.path
        }
    }
}

struct SessionConverterApp: App {
    var body: some Scene {
        WindowGroup("Session → iOS Simulator") {
            ContentView()
        }
        .windowResizability(.contentSize)
    }
}
