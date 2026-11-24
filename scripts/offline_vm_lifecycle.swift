import Foundation

/// Synthetic-input lifecycle reducer. It does not connect to or control a VM.
struct Lifecycle {
    enum StopResult { case pending, succeeded, failed }
    var startPending = true
    var startFailed = false
    var deadlineExpired = false
    var stopRequested = false
    var stopGeneration = 0
    var stopResult: StopResult = .pending
    var stoppedGeneration: Int?

    mutating func apply(_ event: String) -> [String] {
        let parts = event.split(separator: ":", omittingEmptySubsequences: false)
        switch parts.first.map(String.init) ?? event {
        case "deadline": deadlineExpired = true
        case "start-success", "running":
            // A fresh running observation invalidates every earlier stop result and
            // stopped observation; require a new stop request generation.
            if stopRequested || stoppedGeneration != nil {
                stoppedGeneration = nil
                stopRequested = false
                stopResult = .pending
            }
            startPending = false
            requestStop()
        case "start-error":
            startPending = false
            startFailed = true
        case "stop-success", "stop-error":
            guard parts.count == 2, let generation = Int(parts[1]), generation == stopGeneration,
                  stopRequested, stopResult == .pending else { return snapshot() }
            stopResult = parts[0] == "stop-success" ? .succeeded : .failed
        case "stopped":
            guard parts.count == 2, let generation = Int(parts[1]), generation == stopGeneration else { return snapshot() }
            stoppedGeneration = generation
            startPending = false
            if deadlineExpired || startFailed { requestStop() }
        default: return ["error=unknown-event"]
        }
        return snapshot()
    }

    mutating private func requestStop() {
        guard !startPending, stoppedGeneration == nil, !stopRequested else { return }
        stopGeneration += 1
        stopRequested = true
        stopResult = .pending
    }

    fileprivate func snapshot() -> [String] {
        let outcome: String
        if stopResult == .succeeded && stoppedGeneration == stopGeneration { outcome = "stopped-confirmed" }
        else if stopResult == .failed { outcome = "stop-failed-unconfirmed" }
        else if deadlineExpired && !stopRequested { outcome = "start-timeout-unconfirmed-supervising" }
        else if startFailed { outcome = "start-failed-unconfirmed-supervising" }
        else { outcome = "unconfirmed-supervising" }
        let stopped = stoppedGeneration.map { String($0) } ?? "none"
        return ["outcome=\(outcome)", "stopRequested=\(stopRequested)", "generation=\(stopGeneration)", "stoppedGeneration=\(stopped)"]
    }
}

@main struct OfflineVMLifecycle {
    static func main() {
        var machine = Lifecycle()
        print(machine.snapshot().joined(separator: " "))
        for event in CommandLine.arguments.dropFirst() {
            print(machine.apply(event).joined(separator: " "))
        }
    }
}
