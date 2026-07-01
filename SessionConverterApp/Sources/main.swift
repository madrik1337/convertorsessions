import Foundation

// Headless mode for testing / scripting:  SessionConverter --cli <session-path>
let args = CommandLine.arguments
if let i = args.firstIndex(of: "--cli"), i + 1 < args.count {
    let ok = runPipeline(input: args[i + 1], config: Config.load()) { print($0) }
    exit(ok ? 0 : 1)
}

SessionConverterApp.main()
