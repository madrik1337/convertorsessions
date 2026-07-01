import Foundation

// Configuration (persisted in UserDefaults by the UI; defaults below).
struct Config {
    var converterDir: String
    var telegramApp: String
    var bundleId: String
    var python: String
    var cleanReinstall: Bool

    static let defaults = Config(
        converterDir: "/Users/testpc/ultraconvertorsessions",
        telegramApp: "/Users/testpc/tg-ios-sim/sim-app/Payload/Telegram.app",
        bundleId: "org.edf590f23f2b.Telegram",
        python: "/opt/homebrew/bin/python3",
        cleanReinstall: false
    )

    static func load() -> Config {
        let d = UserDefaults.standard
        return Config(
            converterDir: d.string(forKey: "converterDir") ?? defaults.converterDir,
            telegramApp: d.string(forKey: "telegramApp") ?? defaults.telegramApp,
            bundleId: d.string(forKey: "bundleId") ?? defaults.bundleId,
            python: d.string(forKey: "python") ?? defaults.python,
            cleanReinstall: d.object(forKey: "cleanReinstall") as? Bool ?? defaults.cleanReinstall
        )
    }
}

struct ShellResult { let status: Int32; let output: String }

@discardableResult
func shell(_ args: [String], cwd: String? = nil, env extra: [String: String] = [:]) -> ShellResult {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: args[0])
    p.arguments = Array(args.dropFirst())
    if let cwd = cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd) }
    var e = ProcessInfo.processInfo.environment
    // Make sure developer tools + homebrew are reachable regardless of launch env.
    let path = (e["PATH"] ?? "") + ":/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/Applications/Xcode.app/Contents/Developer/usr/bin"
    e["PATH"] = path
    for (k, v) in extra { e[k] = v }
    p.environment = e
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = pipe
    do { try p.run() } catch {
        return ShellResult(status: -1, output: "failed to launch \(args[0]): \(error.localizedDescription)")
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return ShellResult(status: p.terminationStatus, output: String(data: data, encoding: .utf8) ?? "")
}

private let fm = FileManager.default

private func isDir(_ path: String) -> Bool {
    var d: ObjCBool = false
    return fm.fileExists(atPath: path, isDirectory: &d) && d.boolValue
}

// Find a session inside an extracted archive / dropped folder.
// Priority: a *.session file, a tdata folder, an iOS telegram-data folder, else the dir itself.
func findSession(in root: String) -> String {
    if !isDir(root) { return root }

    var sessionFile: String? = nil
    var tdataDir: String? = nil
    var iosDir: String? = nil

    if let en = fm.enumerator(atPath: root) {
        for case let rel as String in en {
            let full = (root as NSString).appendingPathComponent(rel)
            let name = (rel as NSString).lastPathComponent
            if name.hasSuffix(".session") && !isDir(full) {
                sessionFile = full
                break // best match, stop
            }
            if name.hasPrefix("key_data") && !isDir(full) {
                tdataDir = (full as NSString).deletingLastPathComponent
            }
            if name == "telegram-data" && isDir(full) {
                iosDir = full
            }
            if name == "atomic-state" {
                // .../accounts-metadata/atomic-state -> telegram-data is two levels up
                let am = (full as NSString).deletingLastPathComponent
                iosDir = (am as NSString).deletingLastPathComponent
            }
        }
    }
    if let s = sessionFile { return s }
    if let t = tdataDir { return t }
    if let i = iosDir { return i }
    return root
}

// Unpack a dropped archive to a temp dir; pass through files/folders unchanged.
func resolveInput(_ input: String, log: (String) -> Void) -> String? {
    let ext = (input as NSString).pathExtension.lowercased()
    let archiveExts: Set<String> = ["zip", "ipa"]
    if archiveExts.contains(ext) {
        let out = (NSTemporaryDirectory() as NSString)
            .appendingPathComponent("tgsc-unzip-\(UUID().uuidString)")
        try? fm.createDirectory(atPath: out, withIntermediateDirectories: true)
        log("Unzipping archive…")
        let r = shell(["/usr/bin/unzip", "-q", input, "-d", out])
        if r.status != 0 { log("unzip failed: \(r.output)"); return nil }
        let found = findSession(in: out)
        log("Found session inside archive: \(found)")
        return found
    }
    // A folder that itself contains a session (tdata/ios) — hand to findSession to normalize.
    if isDir(input) { return findSession(in: input) }
    return input
}

// The full pipeline: convert → load into the simulator → launch.
func runPipeline(input rawInput: String, config c: Config, log: @escaping (String) -> Void) -> Bool {
    let xcrun = "/usr/bin/xcrun"

    guard let sessionPath = resolveInput(rawInput, log: log) else { return false }
    log("Session: \(sessionPath)")

    // 1) Convert to a Telegram-iOS container.
    let outDir = (NSTemporaryDirectory() as NSString)
        .appendingPathComponent("tgsc-ios-\(UUID().uuidString)")
    log("Converting → Telegram-iOS…")
    let conv = shell(
        [c.python, "-m", "tgsessionconv", "convert", sessionPath, outDir, "--to", "ios"],
        cwd: c.converterDir,
        env: ["PYTHONPATH": c.converterDir]
    )
    log(conv.output.trimmingCharacters(in: .whitespacesAndNewlines))
    if conv.status != 0 { log("❌ conversion failed"); return false }

    // 2) Ensure a booted simulator.
    var udid = bootedSimulator()
    if udid == nil {
        log("No booted simulator — booting one…")
        udid = bootSimulator(log: log)
    }
    guard let dev = udid else { log("❌ could not boot a simulator"); return false }
    log("Simulator: \(dev)")
    shell(["/usr/bin/open", "-a", "Simulator"])

    // 3) Ensure Telegram is installed (and optionally clean-reinstall).
    let installed = shell([xcrun, "simctl", "get_app_container", dev, c.bundleId, "app"]).status == 0
    if c.cleanReinstall || !installed {
        if installed && c.cleanReinstall {
            log("Clean reinstall: removing existing app…")
            shell([xcrun, "simctl", "terminate", dev, c.bundleId])
            shell([xcrun, "simctl", "uninstall", dev, c.bundleId])
        }
        log("Installing Telegram.app…")
        let inst = shell([xcrun, "simctl", "install", dev, c.telegramApp])
        if inst.status != 0 { log("❌ install failed: \(inst.output)"); return false }
        shell([xcrun, "simctl", "privacy", dev, "grant", "contacts", c.bundleId])
        // launch once so the app-group container exists, then quit
        shell([xcrun, "simctl", "launch", dev, c.bundleId])
        Thread.sleep(forTimeInterval: 6)
        shell([xcrun, "simctl", "terminate", dev, c.bundleId])
        Thread.sleep(forTimeInterval: 1)
    } else {
        // Already installed & running? Close it before swapping.
        log("Closing running Telegram (if any)…")
        shell([xcrun, "simctl", "terminate", dev, c.bundleId])
        Thread.sleep(forTimeInterval: 1)
    }

    // 4) Locate the app-group container.
    let groups = shell([xcrun, "simctl", "get_app_container", dev, c.bundleId, "groups"]).output
    guard let container = firstMatch(groups, pattern: "/Users/[^\\s]+AppGroup/[A-F0-9-]+") else {
        log("❌ could not find app-group container"); return false
    }
    log("Container: \(container)")

    // 5) Swap in the converted session.
    let dest = (container as NSString).appendingPathComponent("telegram-data")
    shell(["/bin/rm", "-rf", dest])
    let cp = shell(["/bin/cp", "-R", outDir, dest])
    if cp.status != 0 { log("❌ copy failed: \(cp.output)"); return false }
    log("Loaded session into container.")

    // 6) Launch.
    let launch = shell([xcrun, "simctl", "launch", dev, c.bundleId])
    if launch.status != 0 { log("❌ launch failed: \(launch.output)"); return false }
    log("✅ Telegram launched with the new session — check the Simulator.")
    return true
}

func bootedSimulator() -> String? {
    let out = shell(["/usr/bin/xcrun", "simctl", "list", "devices", "booted"]).output
    return firstMatch(out, pattern: "[0-9A-F]{8}-[0-9A-F-]{27}")
}

func bootSimulator(log: (String) -> Void) -> String? {
    // Prefer an available iPhone.
    let out = shell(["/usr/bin/xcrun", "simctl", "list", "devices", "available"]).output
    var chosen: String? = nil
    for line in out.split(separator: "\n") {
        if line.contains("iPhone"), let id = firstMatch(String(line), pattern: "[0-9A-F]{8}-[0-9A-F-]{27}") {
            chosen = id; break
        }
    }
    guard let dev = chosen else { return nil }
    shell(["/usr/bin/xcrun", "simctl", "boot", dev])
    Thread.sleep(forTimeInterval: 4)
    return dev
}

func firstMatch(_ s: String, pattern: String) -> String? {
    guard let re = try? NSRegularExpression(pattern: pattern) else { return nil }
    let r = NSRange(s.startIndex..., in: s)
    guard let m = re.firstMatch(in: s, range: r), let rr = Range(m.range, in: s) else { return nil }
    return String(s[rr])
}
