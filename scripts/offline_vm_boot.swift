import Darwin
import Foundation
import Virtualization

@main
struct OfflineVMBoot {
    static let diskBytes: Int64 = 64 * 1024 * 1024 * 1024
    static let markerHeader = Data("OfflineVMInstallCompleted-v1\n".utf8)
    static let expectedNames: Set<String> = [
        "INSTALL_COMPLETE", "manifest.txt", "hardware-model.dat",
        "machine-identifier.dat", "auxiliary-storage", "system.raw",
    ]

    static let startTimeoutNanoseconds: UInt64 = 30_000_000_000
    static let stopTimeoutNanoseconds: UInt64 = 30_000_000_000

    enum DeadlineResult {
        case completed(Result<Void, Error>)
        case timedOut
    }

    enum LifecycleOutcome: Equatable {
        case stopped
        case startTimedOutUnconfirmed
        case startFailedStopped
        case startFailedUnconfirmed
        case stopTimedOutUnconfirmed
        case stopFailedUnconfirmed
        case stopNotConfirmed
    }

    final class DeadlineGate: @unchecked Sendable {
        private let lock = NSLock()
        private var continuation: CheckedContinuation<DeadlineResult, Never>?
        private var timer: DispatchSourceTimer?

        init(_ continuation: CheckedContinuation<DeadlineResult, Never>) {
            self.continuation = continuation
        }

        func install(_ timer: DispatchSourceTimer) {
            lock.lock()
            self.timer = timer
            lock.unlock()
        }

        func resolve(_ result: DeadlineResult) {
            lock.lock()
            guard let continuation else { lock.unlock(); return }
            self.continuation = nil
            let timer = self.timer
            self.timer = nil
            lock.unlock()
            timer?.cancel()
            continuation.resume(returning: result)
        }
    }

    @MainActor
    final class SimulatedLifecycleState {
        var canStop = false
        var stopped = true
    }

    struct BundleData {
        let url: URL
        let cpuCount: Int
        let memorySize: UInt64
        let hardwareModelData: Data
        let machineIdentifierData: Data
        let auxiliaryURL: URL
        let diskURL: URL
    }

    static func main() async {
        do {
            let args = Array(CommandLine.arguments.dropFirst())
            if args == ["--self-test"] {
                try await selfTest()
                print("syntheticChecks=passed")
            } else if args.count == 2, args[0] == "--boot" {
                try await boot(bundlePath: args[1])
            } else {
                fputs("Usage: offline_vm_boot --boot <completed-install-bundle> | --self-test\n", stderr)
                exit(2)
            }
        } catch {
            fputs("offline_vm_boot: \(error)\n", stderr)
            exit(1)
        }
    }

    @MainActor
    static func boot(bundlePath: String) async throws {
        guard getuid() != 0 else { throw BootError.rootRefused }
        let root = try privateRoot()
        let bundle = URL(fileURLWithPath: bundlePath, isDirectory: true).standardizedFileURL
        let saved = try validateBundle(at: bundle, under: root)

        guard let model = VZMacHardwareModel(dataRepresentation: saved.hardwareModelData), model.isSupported,
              let machine = VZMacMachineIdentifier(dataRepresentation: saved.machineIdentifierData) else {
            throw BootError.invalidSavedIdentity
        }
        let auxiliary = VZMacAuxiliaryStorage(url: saved.auxiliaryURL)
        guard auxiliary.url.standardizedFileURL.path == saved.auxiliaryURL.standardizedFileURL.path else { throw BootError.invalidSavedIdentity }

        let platform = VZMacPlatformConfiguration()
        platform.hardwareModel = model
        platform.machineIdentifier = machine
        platform.auxiliaryStorage = auxiliary

        let config = VZVirtualMachineConfiguration()
        config.bootLoader = VZMacOSBootLoader()
        config.platform = platform
        config.cpuCount = saved.cpuCount
        config.memorySize = saved.memorySize
        config.storageDevices = [VZVirtioBlockDeviceConfiguration(
            attachment: try VZDiskImageStorageDeviceAttachment(
                url: saved.diskURL,
                readOnly: false,
                cachingMode: .automatic,
                synchronizationMode: .full
            )
        )]
        configureNoHostDevices(config)
        try validateNoHostDevices(config)
        guard config.storageDevices.count == 1 else { throw BootError.unsafeConfiguration }
        try config.validate()

        // Fail closed before creating a VM: Virtualization.framework does not
        // guarantee cancellation or a terminal stop after a timed-out start.
        throw BootError.lifecycleControlUnavailable
    }

    static func privateRoot() throws -> URL {
        let home = FileManager.default.homeDirectoryForCurrentUser.standardizedFileURL
        let root = home.appendingPathComponent("Library/Application Support/ChiefOfStaff/OfflineVM", isDirectory: true).standardizedFileURL
        try verifyOwnedDirectoryChain(from: home, to: root)
        try verifyPrivateDirectory(root)
        return root
    }

    static func validateBundle(at bundle: URL, under root: URL) throws -> BundleData {
        let bundleName = bundle.lastPathComponent
        guard bundle.isFileURL,
              bundle.standardizedFileURL.path == bundle.path,
              bundle.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path,
              bundleName.hasPrefix("install-"), bundleName.hasSuffix(".bundle") else {
            throw BootError.invalidBundlePath
        }
        let id = String(bundleName.dropFirst("install-".count).dropLast(".bundle".count))
        guard let uuid = UUID(uuidString: id), uuid.uuidString.lowercased() == id else { throw BootError.invalidBundlePath }
        try verifyPrivateDirectory(root)
        try verifyPrivateDirectory(bundle)
        let names = Set(try FileManager.default.contentsOfDirectory(atPath: bundle.path))
        guard names == expectedNames else { throw BootError.invalidBundleContents }

        let manifestURL = bundle.appendingPathComponent("manifest.txt")
        let markerURL = bundle.appendingPathComponent("INSTALL_COMPLETE")
        let modelURL = bundle.appendingPathComponent("hardware-model.dat")
        let machineURL = bundle.appendingPathComponent("machine-identifier.dat")
        let auxiliaryURL = bundle.appendingPathComponent("auxiliary-storage")
        let diskURL = bundle.appendingPathComponent("system.raw")
        try verifyPrivateRegularFile(manifestURL)
        try verifyPrivateRegularFile(modelURL)
        try verifyPrivateRegularFile(machineURL)
        try verifyPrivateRegularFile(auxiliaryURL)
        try verifyPrivateFile(diskURL, size: diskBytes)

        let manifest = try Data(contentsOf: manifestURL)
        let modelData = try Data(contentsOf: modelURL)
        let machineData = try Data(contentsOf: machineURL)
        guard !modelData.isEmpty, !machineData.isEmpty else { throw BootError.invalidSavedIdentity }
        let expectedMarker = completionRecord(manifest: manifest, model: modelData, machine: machineData)
        try verifyPrivateFile(markerURL, size: Int64(expectedMarker.count))
        guard try Data(contentsOf: markerURL) == expectedMarker else { throw BootError.incompleteBundle }

        let lines = String(decoding: manifest, as: UTF8.self).split(separator: "\n", omittingEmptySubsequences: false)
        guard lines.count == 5, lines[0] == "format=offline-vm-install-v1",
              lines[1].hasPrefix("cpuCount="),
              let cpuCount = Int(lines[1].dropFirst("cpuCount=".count)),
              lines[2].hasPrefix("memorySize="),
              let memorySize = UInt64(lines[2].dropFirst("memorySize=".count)),
              lines[3] == "diskBytes=\(diskBytes)", lines[4].isEmpty,
              cpuCount >= VZVirtualMachineConfiguration.minimumAllowedCPUCount,
              cpuCount <= VZVirtualMachineConfiguration.maximumAllowedCPUCount,
              memorySize >= VZVirtualMachineConfiguration.minimumAllowedMemorySize,
              memorySize <= VZVirtualMachineConfiguration.maximumAllowedMemorySize,
              memorySize % (1024 * 1024) == 0 else { throw BootError.invalidManifest }
        return BundleData(
            url: bundle,
            cpuCount: cpuCount,
            memorySize: memorySize,
            hardwareModelData: modelData,
            machineIdentifierData: machineData,
            auxiliaryURL: auxiliaryURL,
            diskURL: diskURL
        )
    }

    static func configureNoHostDevices(_ config: VZVirtualMachineConfiguration) {
        config.networkDevices = []
        config.directorySharingDevices = []
        config.socketDevices = []
        config.usbControllers = []
        config.serialPorts = []
        config.consoleDevices = []
        config.audioDevices = []
        config.graphicsDevices = []
        config.keyboards = []
        config.pointingDevices = []
    }

    static func validateNoHostDevices(_ config: VZVirtualMachineConfiguration) throws {
        guard config.networkDevices.isEmpty, config.directorySharingDevices.isEmpty,
              config.socketDevices.isEmpty, config.usbControllers.isEmpty,
              config.serialPorts.isEmpty, config.consoleDevices.isEmpty,
              config.audioDevices.isEmpty, config.graphicsDevices.isEmpty,
              config.keyboards.isEmpty, config.pointingDevices.isEmpty else { throw BootError.unsafeConfiguration }
    }

    static func completionRecord(manifest: Data, model: Data, machine: Data) -> Data {
        var record = markerHeader
        for value in [manifest, model, machine] {
            var length = UInt64(value.count).bigEndian
            withUnsafeBytes(of: &length) { record.append(contentsOf: $0) }
            record.append(value)
        }
        return record
    }

    static func verifyOwnedDirectoryChain(from base: URL, to end: URL) throws {
        let basePath = base.path
        let endPath = end.path
        guard endPath.hasPrefix(basePath + "/") else { throw BootError.unsafePath }
        var current = base
        try verifyOwnedNonWritableDirectory(current)
        for component in endPath.dropFirst(basePath.count + 1).split(separator: "/") {
            current.appendPathComponent(String(component), isDirectory: true)
            try verifyOwnedNonWritableDirectory(current)
        }
        try verifyPrivateDirectory(end)
    }

    static func verifyOwnedNonWritableDirectory(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o022)) == 0 else { throw BootError.unsafePath }
    }

    static func verifyPrivateDirectory(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o700) else { throw BootError.unsafePath }
    }

    static func verifyPrivateRegularFile(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o600) else { throw BootError.unsafePath }
    }

    static func verifyPrivateFile(_ url: URL, size: Int64) throws {
        try verifyPrivateRegularFile(url)
        var info = stat()
        guard lstat(url.path, &info) == 0, Int64(info.st_size) == size else { throw BootError.unsafePath }
    }

    @MainActor
    static func runHeadlessLifecycle(
        startTimeoutNanoseconds: UInt64,
        stopTimeoutNanoseconds: UInt64,
        start: @escaping @MainActor () async throws -> Void,
        canStop: @escaping @MainActor () -> Bool,
        isStopped: @escaping @MainActor () -> Bool,
        stop: @escaping @MainActor () async throws -> Void
    ) async -> LifecycleOutcome {
        let started = await runBounded(startTimeoutNanoseconds, operation: start)
        switch started {
        case .timedOut:
            if canStop() {
                _ = await runBounded(stopTimeoutNanoseconds, operation: stop)
            }
            // The start request itself did not settle; a later transition cannot be ruled out.
            return .startTimedOutUnconfirmed
        case .completed(.failure):
            if isStopped() { return .startFailedStopped }
            guard canStop() else { return .startFailedUnconfirmed }
            let stopOutcome = await boundedStop(stopTimeoutNanoseconds, isStopped: isStopped, stop: stop)
            return stopOutcome == .stopped ? .startFailedStopped : stopOutcome
        case .completed(.success):
            guard canStop() else { return .stopNotConfirmed }
            return await boundedStop(stopTimeoutNanoseconds, isStopped: isStopped, stop: stop)
        }
    }

    @MainActor
    static func boundedStop(
        _ timeout: UInt64,
        isStopped: @escaping @MainActor () -> Bool,
        stop: @escaping @MainActor () async throws -> Void
    ) async -> LifecycleOutcome {
        switch await runBounded(timeout, operation: stop) {
        case .timedOut:
            return .stopTimedOutUnconfirmed
        case .completed(.failure):
            return .stopFailedUnconfirmed
        case .completed(.success):
            return isStopped() ? .stopped : .stopNotConfirmed
        }
    }

    @MainActor
    static func runBounded(
        _ timeoutNanoseconds: UInt64,
        operation: @escaping @MainActor () async throws -> Void
    ) async -> DeadlineResult {
        await withCheckedContinuation { continuation in
            let gate = DeadlineGate(continuation)
            let timer = DispatchSource.makeTimerSource(queue: .global(qos: .userInitiated))
            timer.schedule(deadline: .now() + .nanoseconds(Int(timeoutNanoseconds)))
            timer.setEventHandler { gate.resolve(.timedOut) }
            gate.install(timer)
            timer.resume()
            Task { @MainActor in
                do {
                    try await operation()
                    gate.resolve(.completed(.success(())))
                } catch {
                    gate.resolve(.completed(.failure(error)))
                }
            }
        }
    }

    @MainActor
    static func selfTest() async throws {
        guard getuid() != 0 else { throw BootError.rootRefused }
        let temporaryRoot = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent("offline-boot-test-\(UUID().uuidString)", isDirectory: true)
        guard mkdir(temporaryRoot.path, 0o700) == 0 else { throw BootError.create(errno) }
        defer { try? FileManager.default.removeItem(at: temporaryRoot) }
        try verifyPrivateDirectory(temporaryRoot)
        let root = temporaryRoot.appendingPathComponent("OfflineVM", isDirectory: true)
        guard mkdir(root.path, 0o700) == 0 else { throw BootError.create(errno) }
        let bundle = root.appendingPathComponent("install-00000000-0000-4000-8000-000000000001.bundle", isDirectory: true)
        guard mkdir(bundle.path, 0o700) == 0 else { throw BootError.create(errno) }
        let manifest = Data("format=offline-vm-install-v1\ncpuCount=2\nmemorySize=1073741824\ndiskBytes=\(diskBytes)\n".utf8)
        let model = Data("synthetic-hardware-model".utf8)
        let machine = Data("synthetic-machine-identifier".utf8)
        try writeExclusive(manifest, to: bundle.appendingPathComponent("manifest.txt"))
        try writeExclusive(model, to: bundle.appendingPathComponent("hardware-model.dat"))
        try writeExclusive(machine, to: bundle.appendingPathComponent("machine-identifier.dat"))
        try writeExclusive(Data("synthetic-auxiliary".utf8), to: bundle.appendingPathComponent("auxiliary-storage"))
        let disk = bundle.appendingPathComponent("system.raw")
        let diskFD = open(disk.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard diskFD >= 0 else { throw BootError.create(errno) }
        guard ftruncate(diskFD, diskBytes) == 0, fsync(diskFD) == 0 else { let e = errno; close(diskFD); throw BootError.create(e) }
        close(diskFD)
        let markerURL = bundle.appendingPathComponent("INSTALL_COMPLETE")
        try writeExclusive(completionRecord(manifest: manifest, model: model, machine: machine), to: markerURL)

        let originalNames = Set(try FileManager.default.contentsOfDirectory(atPath: bundle.path))
        _ = try validateBundle(at: bundle, under: root)
        try require(Set(try FileManager.default.contentsOfDirectory(atPath: bundle.path)) == originalNames, "validation changed bundle contents")
        try require(try Data(contentsOf: manifestURL(in: bundle)) == manifest, "validation changed manifest")
        let isolatedConfig = VZVirtualMachineConfiguration()
        configureNoHostDevices(isolatedConfig)
        try validateNoHostDevicesForSelfTest(isolatedConfig)

        try FileManager.default.removeItem(at: markerURL)
        try requireRejectBundle(bundle, root: root, description: "missing completion marker")
        try writeExclusive(Data("partial".utf8), to: markerURL)
        try requireRejectBundle(bundle, root: root, description: "partial completion marker")
        try FileManager.default.removeItem(at: markerURL)
        try writeExclusive(completionRecord(manifest: manifest, model: model, machine: machine), to: markerURL)
        let markerFD = open(markerURL.path, O_WRONLY | O_NOFOLLOW)
        guard markerFD >= 0 else { throw BootError.create(errno) }
        _ = pwrite(markerFD, "X", 1, 0)
        close(markerFD)
        try requireRejectBundle(bundle, root: root, description: "altered completion marker")

        let unexpected = bundle.appendingPathComponent("external-input")
        try writeExclusive(Data("not an allowed guest input".utf8), to: unexpected)
        try requireRejectBundle(bundle, root: root, description: "unexpected bundle entry")
        try FileManager.default.removeItem(at: unexpected)
        try FileManager.default.removeItem(at: markerURL)
        try writeExclusive(completionRecord(manifest: manifest, model: model, machine: machine), to: markerURL)
        let symlinkURL = bundle.appendingPathComponent("manifest-link")
        guard symlink(manifestURL(in: bundle).path, symlinkURL.path) == 0 else { throw BootError.selfTest("cannot create synthetic symlink") }
        try requireRejectBundle(bundle, root: root, description: "unexpected symlink entry")
        try require(Set(try FileManager.default.contentsOfDirectory(atPath: root.path)) == [bundle.lastPathComponent], "validator copied or removed bundle")
        try await testLifecycleTimeouts()
    }

    @MainActor
    static func testLifecycleTimeouts() async throws {
        let normal = SimulatedLifecycleState()
        let normalResult = await runHeadlessLifecycle(
            startTimeoutNanoseconds: 100_000_000,
            stopTimeoutNanoseconds: 100_000_000,
            start: { normal.stopped = false; normal.canStop = true },
            canStop: { normal.canStop },
            isStopped: { normal.stopped },
            stop: { normal.stopped = true; normal.canStop = false }
        )
        try require(normalResult == .stopped, "normal start-stop was not confirmed")

        let timedOutStart = SimulatedLifecycleState()
        timedOutStart.stopped = false
        timedOutStart.canStop = true
        let timeoutResult = await runHeadlessLifecycle(
            startTimeoutNanoseconds: 10_000_000,
            stopTimeoutNanoseconds: 100_000_000,
            start: { try await Task.sleep(nanoseconds: 100_000_000) },
            canStop: { timedOutStart.canStop },
            isStopped: { timedOutStart.stopped },
            stop: { timedOutStart.stopped = true; timedOutStart.canStop = false }
        )
        try require(timeoutResult == .startTimedOutUnconfirmed && timedOutStart.stopped, "start timeout did not fail closed and request stop")
        try await Task.sleep(nanoseconds: 110_000_000) // let the synthetic late start operation settle

        let failedStop = SimulatedLifecycleState()
        let stopFailureResult = await runHeadlessLifecycle(
            startTimeoutNanoseconds: 100_000_000,
            stopTimeoutNanoseconds: 100_000_000,
            start: { failedStop.stopped = false; failedStop.canStop = true },
            canStop: { failedStop.canStop },
            isStopped: { failedStop.stopped },
            stop: { throw BootError.syntheticStopFailure }
        )
        try require(stopFailureResult == .stopFailedUnconfirmed, "stop failure was not reported unconfirmed")

        let timedOutStop = SimulatedLifecycleState()
        let stopTimeoutResult = await runHeadlessLifecycle(
            startTimeoutNanoseconds: 100_000_000,
            stopTimeoutNanoseconds: 10_000_000,
            start: { timedOutStop.stopped = false; timedOutStop.canStop = true },
            canStop: { timedOutStop.canStop },
            isStopped: { timedOutStop.stopped },
            stop: { try await Task.sleep(nanoseconds: 100_000_000); timedOutStop.stopped = true; timedOutStop.canStop = false }
        )
        try require(stopTimeoutResult == .stopTimedOutUnconfirmed, "stop timeout was not reported unconfirmed")
        try await Task.sleep(nanoseconds: 110_000_000) // let the synthetic delayed stop settle
    }

    static func manifestURL(in bundle: URL) -> URL { bundle.appendingPathComponent("manifest.txt") }

    static func requireRejectBundle(_ bundle: URL, root: URL, description: String) throws {
        do {
            _ = try validateBundle(at: bundle, under: root)
            throw BootError.selfTest("accepted \(description)")
        } catch BootError.invalidBundleContents, BootError.incompleteBundle, BootError.invalidBundlePath,
                BootError.invalidManifest, BootError.unsafePath, BootError.invalidSavedIdentity { }
    }

    static func validateNoHostDevicesForSelfTest(_ config: VZVirtualMachineConfiguration) throws {
        try validateNoHostDevices(config)
    }

    static func writeExclusive(_ data: Data, to url: URL) throws {
        let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw BootError.create(errno) }
        do {
            try data.withUnsafeBytes { raw in
                var offset = 0
                while offset < raw.count {
                    let written = Darwin.write(fd, raw.baseAddress!.advanced(by: offset), raw.count - offset)
                    guard written > 0 else { throw BootError.create(errno) }
                    offset += written
                }
            }
            guard fsync(fd) == 0 else { throw BootError.create(errno) }
            guard close(fd) == 0 else { throw BootError.create(errno) }
        } catch { close(fd); throw error }
    }

    static func require(_ condition: Bool, _ message: String) throws {
        if !condition { throw BootError.selfTest(message) }
    }
}

enum BootError: Error, CustomStringConvertible {
    case rootRefused, unsafePath, invalidBundlePath, invalidBundleContents, incompleteBundle
    case invalidManifest, invalidSavedIdentity, unsafeConfiguration, guestStoppedUnexpectedly
    case lifecycleControlUnavailable
    case lifecycle(OfflineVMBoot.LifecycleOutcome), syntheticStopFailure
    case create(Int32), selfTest(String)
    var description: String {
        switch self {
        case .rootRefused: return "root execution refused"
        case .unsafePath: return "owner-only path verification failed"
        case .invalidBundlePath: return "bundle must be a direct canonical install bundle under the dedicated root"
        case .invalidBundleContents: return "bundle contains missing or unexpected entries"
        case .incompleteBundle: return "completion record missing, corrupt, or not bound to saved metadata"
        case .invalidManifest: return "saved manifest is invalid or outside supported VM resource limits"
        case .invalidSavedIdentity: return "saved hardware model, machine identifier, or auxiliary storage is invalid"
        case .unsafeConfiguration: return "host-connected VM device configuration is not empty"
        case .guestStoppedUnexpectedly: return "guest stopped unexpectedly"
        case .lifecycleControlUnavailable: return "VM startup refused: bounded start cancellation and terminal stop cannot be guaranteed"
        case .lifecycle(let outcome): return "headless lifecycle failed; setup remains unverified (\(outcome))"
        case .syntheticStopFailure: return "injected synthetic stop failure"
        case .create(let code): return "exclusive synthetic file creation failed (errno \(code))"
        case .selfTest(let message): return "synthetic self-test failed: \(message)"
        }
    }
}
