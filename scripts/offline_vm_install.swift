import Darwin
import Foundation
import Virtualization

@main
struct OfflineVMInstall {
    static let restoreBytes: Int64 = 25_595_954_706
    static let diskBytes: Int64 = 64 * 1024 * 1024 * 1024
    static let slackBytes: Int64 = 2 * 1024 * 1024 * 1024
    static let completionMarkerHeader = Data("OfflineVMInstallCompleted-v1\n".utf8)

    static func main() async {
        do {
            let args = Array(CommandLine.arguments.dropFirst())
            if args == ["--self-test"] {
                try selfTest()
                print("syntheticChecks=passed")
            } else if args.count == 2, args[0] == "--install" {
                try await install(imagePath: args[1])
            } else {
                fputs("Usage: offline_vm_install --install <downloaded-restore.ipsw> | --self-test\n", stderr)
                exit(2)
            }
        } catch {
            fputs("offline_vm_install: \(error)\n", stderr)
            exit(1)
        }
    }

    @MainActor
    static func install(imagePath: String) async throws {
        guard getuid() != 0 else { throw InstallError.rootRefused }
        let root = try privateRoot()
        let image = URL(fileURLWithPath: imagePath).standardizedFileURL
        try validateInput(image, under: root)
        // Apple loads and validates the local IPSW through its public API before any output is created.
        let restore = try await VZMacOSRestoreImage.image(from: image)
        guard restore.isSupported, let requirements = restore.mostFeaturefulSupportedConfiguration else {
            throw InstallError.unsupportedRestore
        }
        try validateInput(image, under: root) // recheck immediately before consuming the image
        let available = try capacity(root)
        guard available >= diskBytes + slackBytes else {
            throw InstallError.insufficientCapacity(required: diskBytes + slackBytes, available: available)
        }

        let id = UUID().uuidString.lowercased()
        let bundle = root.appendingPathComponent("install-\(id).bundle", isDirectory: true)
        guard mkdir(bundle.path, 0o700) == 0 else { throw InstallError.create(errno) }
        try verifyPrivateDirectory(bundle)
        print("bundle=\(bundle.path)")
        let manifest = bundle.appendingPathComponent("manifest.txt")
        try writeExclusive(Data("format=offline-vm-install-v1\ncpuCount=\(requirements.minimumSupportedCPUCount)\nmemorySize=\(requirements.minimumSupportedMemorySize)\ndiskBytes=\(diskBytes)\n".utf8), to: manifest)
        do {
            let diskURL = bundle.appendingPathComponent("system.raw")
            let diskFD = open(diskURL.path, O_CREAT | O_EXCL | O_RDWR | O_NOFOLLOW, 0o600)
            guard diskFD >= 0 else { throw InstallError.create(errno) }
            guard ftruncate(diskFD, diskBytes) == 0 else { let e = errno; close(diskFD); throw InstallError.create(e) }
            guard fsync(diskFD) == 0 else { let e = errno; close(diskFD); throw InstallError.create(e) }
            close(diskFD)
            try verifyPrivateFile(diskURL, size: diskBytes)

            let platform = VZMacPlatformConfiguration()
            platform.hardwareModel = requirements.hardwareModel
            let machineIdentifier = VZMacMachineIdentifier()
            platform.machineIdentifier = machineIdentifier
            try writeExclusive(Data(requirements.hardwareModel.dataRepresentation), to: bundle.appendingPathComponent("hardware-model.dat"))
            try writeExclusive(Data(machineIdentifier.dataRepresentation), to: bundle.appendingPathComponent("machine-identifier.dat"))
            let auxURL = bundle.appendingPathComponent("auxiliary-storage")
            let auxiliary = try VZMacAuxiliaryStorage(creatingStorageAt: auxURL, hardwareModel: requirements.hardwareModel, options: [])
            try verifyPrivateRegularFile(auxURL)
            platform.auxiliaryStorage = auxiliary
            let config = VZVirtualMachineConfiguration()
            config.bootLoader = VZMacOSBootLoader()
            config.platform = platform
            config.cpuCount = requirements.minimumSupportedCPUCount
            config.memorySize = requirements.minimumSupportedMemorySize
            config.networkDevices = []
            config.directorySharingDevices = []
            config.socketDevices = []
            config.usbControllers = []
            let attachment = try VZDiskImageStorageDeviceAttachment(url: diskURL, readOnly: false, cachingMode: .automatic, synchronizationMode: .full)
            config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]

            // Fail closed on the precise configuration passed to both VM and installer.
            guard config.networkDevices.isEmpty, config.directorySharingDevices.isEmpty,
                  config.socketDevices.isEmpty, config.usbControllers.isEmpty,
                  config.storageDevices.count == 1 else { throw InstallError.unsafeConfiguration }
            try config.validate()
            dispatchPrecondition(condition: .onQueue(.main))
            let vm = VZVirtualMachine(configuration: config)
            dispatchPrecondition(condition: .onQueue(.main))
            let installer = VZMacOSInstaller(virtualMachine: vm, restoringFromImageAt: image)
            guard installer.restoreImageURL == image, installer.virtualMachine === vm,
                  config.networkDevices.isEmpty, config.directorySharingDevices.isEmpty,
                  config.socketDevices.isEmpty, config.usbControllers.isEmpty else {
                throw InstallError.unsafeConfiguration
            }
            print("installation=started (no normal guest boot command is provided)")
            try await installer.install()
            let manifestData = try Data(contentsOf: bundle.appendingPathComponent("manifest.txt"))
            let modelData = try Data(contentsOf: bundle.appendingPathComponent("hardware-model.dat"))
            let machineData = try Data(contentsOf: bundle.appendingPathComponent("machine-identifier.dat"))
            try writeExclusive(completionRecord(manifest: manifestData, model: modelData, machine: machineData), to: bundle.appendingPathComponent("INSTALL_COMPLETE"))
            print("installation=completed; bundle preserved at \(bundle.path)")
        } catch {
            print("failedArtifactsPreserved=\(bundle.path)")
            throw error
        }
    }

    static func privateRoot() throws -> URL {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let root = home.appendingPathComponent("Library/Application Support/ChiefOfStaff/OfflineVM", isDirectory: true).standardizedFileURL
        try verifyOwnedDirectoryChain(from: home.standardizedFileURL, to: root)
        try verifyPrivateDirectory(root)
        return root
    }

    static func validateInput(_ image: URL, under root: URL, expectedBytes: Int64 = restoreBytes) throws {
        let workspace = image.deletingLastPathComponent()
        guard root.isFileURL, image.isFileURL,
              root.standardizedFileURL.path == root.path,
              image.standardizedFileURL.path == image.path,
              workspace.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path,
              image.lastPathComponent == "restore.ipsw" else { throw InstallError.invalidInput }
        try verifyPrivateDirectory(root)
        var info = stat()
        guard lstat(image.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o600),
              Int64(info.st_size) == expectedBytes else { throw InstallError.invalidInput }
        try verifyPrivateDirectory(workspace)
        let name = workspace.lastPathComponent
        guard let uuid = UUID(uuidString: name), uuid.uuidString.lowercased() == name else { throw InstallError.invalidInput }
    }

    static func verifyOwnedDirectoryChain(from base: URL, to end: URL) throws {
        let basePath = base.standardizedFileURL.path
        let endPath = end.standardizedFileURL.path
        guard endPath.hasPrefix(basePath + "/") else { throw InstallError.unsafePath }
        var current = base.standardizedFileURL
        try verifyOwnedDirectory(current)
        for component in endPath.dropFirst(basePath.count + 1).split(separator: "/") {
            current.appendPathComponent(String(component), isDirectory: true)
            try verifyOwnedDirectory(current)
        }
        try verifyPrivateDirectory(end)
    }

    static func verifyOwnedDirectory(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o022)) == 0 else { throw InstallError.unsafePath }
    }

    static func writeExclusive(_ data: Data, to url: URL) throws {
        let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw InstallError.create(errno) }
        do {
            try data.withUnsafeBytes { raw in
                var offset = 0
                while offset < raw.count {
                    let n = Darwin.write(fd, raw.baseAddress!.advanced(by: offset), raw.count - offset)
                    guard n > 0 else { throw InstallError.create(errno) }
                    offset += n
                }
            }
            guard fsync(fd) == 0 else { throw InstallError.create(errno) }
            guard close(fd) == 0 else { throw InstallError.create(errno) }
        } catch { close(fd); throw error }
    }

    static func completionRecord(manifest: Data, model: Data, machine: Data) -> Data {
        var record = completionMarkerHeader
        for value in [manifest, model, machine] {
            var length = UInt64(value.count).bigEndian
            withUnsafeBytes(of: &length) { record.append(contentsOf: $0) }
            record.append(value)
        }
        return record
    }

    static func isInstalledBundle(at bundle: URL) -> Bool {
        do {
            try verifyPrivateDirectory(bundle)
            let manifest = bundle.appendingPathComponent("manifest.txt")
            let model = bundle.appendingPathComponent("hardware-model.dat")
            let machine = bundle.appendingPathComponent("machine-identifier.dat")
            let auxiliary = bundle.appendingPathComponent("auxiliary-storage")
            let disk = bundle.appendingPathComponent("system.raw")
            let marker = bundle.appendingPathComponent("INSTALL_COMPLETE")
            try verifyPrivateRegularFile(manifest)
            try verifyPrivateRegularFile(model)
            try verifyPrivateRegularFile(machine)
            try verifyPrivateRegularFile(auxiliary)
            try verifyPrivateFile(disk, size: diskBytes)
            let manifestData = try Data(contentsOf: manifest)
            let modelData = try Data(contentsOf: model)
            let machineData = try Data(contentsOf: machine)
            guard !modelData.isEmpty, !machineData.isEmpty else { return false }
            let expectedMarker = completionRecord(manifest: manifestData, model: modelData, machine: machineData)
            try verifyPrivateFile(marker, size: Int64(expectedMarker.count))
            let lines = String(decoding: manifestData, as: UTF8.self).split(separator: "\n", omittingEmptySubsequences: false)
            guard lines.count == 5, lines[0] == "format=offline-vm-install-v1",
                  lines[1].hasPrefix("cpuCount="), (Int(lines[1].dropFirst("cpuCount=".count)) ?? 0) > 0,
                  lines[2].hasPrefix("memorySize="), (Int64(lines[2].dropFirst("memorySize=".count)) ?? 0) > 0,
                  lines[3] == "diskBytes=\(diskBytes)", lines[4].isEmpty,
                  try Data(contentsOf: marker) == expectedMarker else { return false }
            return true
        } catch { return false }
    }

    static func verifyPrivateDirectory(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o700) else { throw InstallError.unsafePath }
    }

    static func verifyPrivateRegularFile(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o600) else { throw InstallError.unsafePath }
    }

    static func verifyPrivateFile(_ url: URL, size: Int64) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(), (info.st_mode & mode_t(0o777)) == mode_t(0o600), Int64(info.st_size) == size else { throw InstallError.unsafePath }
    }

    static func capacity(_ url: URL) throws -> Int64 {
        let values = try url.resourceValues(forKeys: [.volumeAvailableCapacityKey])
        guard let n = values.volumeAvailableCapacity, n > 0 else { throw InstallError.capacityUnknown }
        return Int64(n)
    }

    static func selfTest() throws {
        guard getuid() != 0 else { throw InstallError.rootRefused }
        try require(64 * 1024 * 1024 * 1024 == diskBytes, "disk cap")
        try require(diskBytes > 0 && diskBytes % 512 == 0, "disk alignment")
        let config = VZVirtualMachineConfiguration()
        config.networkDevices = []
        config.directorySharingDevices = []
        config.socketDevices = []
        config.usbControllers = []
        try require(config.networkDevices.isEmpty && config.directorySharingDevices.isEmpty && config.socketDevices.isEmpty && config.usbControllers.isEmpty, "host-connected devices")
        let base = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true).appendingPathComponent("offline-install-test-\(UUID().uuidString)", isDirectory: true)
        guard mkdir(base.path, 0o700) == 0 else { throw InstallError.create(errno) }
        defer { try? FileManager.default.removeItem(at: base) }
        try verifyPrivateDirectory(base)
        let root = base.appendingPathComponent("OfflineVM", isDirectory: true)
        guard mkdir(root.path, 0o700) == 0 else { throw InstallError.create(errno) }
        let goodID = "00000000-0000-4000-8000-000000000001"
        let goodDir = root.appendingPathComponent(goodID, isDirectory: true)
        guard mkdir(goodDir.path, 0o700) == 0 else { throw InstallError.create(errno) }
        let file = goodDir.appendingPathComponent("restore.ipsw")
        let fd = open(file.path, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw InstallError.create(errno) }
        _ = Darwin.write(fd, "safe", 4); close(fd)
        try validateInput(file, under: root, expectedBytes: 4)
        do { try validateInput(file, under: root, expectedBytes: 99); throw InstallError.selfTest("size mismatch accepted") } catch InstallError.invalidInput { }
        try require(String(data: try Data(contentsOf: file), encoding: .utf8) == "safe", "failure modified original")
        let nested = root.appendingPathComponent("nested/\(goodID)/restore.ipsw")
        do { try validateInput(nested, under: root, expectedBytes: 4); throw InstallError.selfTest("nested input accepted") } catch InstallError.invalidInput { }
        let upperID = root.appendingPathComponent("00000000-0000-4000-8000-00000000000A", isDirectory: true)
        do { try validateInput(upperID.appendingPathComponent("restore.ipsw"), under: root, expectedBytes: 4); throw InstallError.selfTest("noncanonical UUID accepted") } catch InstallError.invalidInput { }
        let link = base.appendingPathComponent("linked-root", isDirectory: true)
        guard symlink(root.path, link.path) == 0 else { throw InstallError.selfTest("could not make symlink") }
        do { try verifyOwnedDirectoryChain(from: base, to: link); throw InstallError.selfTest("symlink ancestor accepted") } catch InstallError.unsafePath { }
        let fileLink = goodDir.appendingPathComponent("linked.ipsw")
        guard symlink(file.path, fileLink.path) == 0 else { throw InstallError.selfTest("could not make file symlink") }
        do { try validateInput(fileLink, under: root, expectedBytes: 4); throw InstallError.selfTest("file symlink accepted") } catch InstallError.invalidInput { }
        try testCompletionMarker(inside: base)
    }

    static func testCompletionMarker(inside base: URL) throws {
        let bundle = base.appendingPathComponent("completion-case.bundle", isDirectory: true)
        guard mkdir(bundle.path, 0o700) == 0 else { throw InstallError.create(errno) }
        let manifest = Data("format=offline-vm-install-v1\ncpuCount=2\nmemorySize=1073741824\ndiskBytes=\(diskBytes)\n".utf8)
        try writeExclusive(manifest, to: bundle.appendingPathComponent("manifest.txt"))
        try writeExclusive(Data("model".utf8), to: bundle.appendingPathComponent("hardware-model.dat"))
        try writeExclusive(Data("identifier".utf8), to: bundle.appendingPathComponent("machine-identifier.dat"))
        try writeExclusive(Data("aux".utf8), to: bundle.appendingPathComponent("auxiliary-storage"))
        let disk = bundle.appendingPathComponent("system.raw")
        let fd = open(disk.path, O_CREAT | O_EXCL | O_RDWR | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw InstallError.create(errno) }
        guard ftruncate(fd, diskBytes) == 0, fsync(fd) == 0 else { let e = errno; close(fd); throw InstallError.create(e) }
        close(fd)
        try require(!isInstalledBundle(at: bundle), "missing marker accepted as installed")
        let marker = bundle.appendingPathComponent("INSTALL_COMPLETE")
        try writeExclusive(Data("partial".utf8), to: marker)
        try require(!isInstalledBundle(at: bundle), "partial marker accepted as installed")
        try FileManager.default.removeItem(at: marker)
        let manifestBefore = try Data(contentsOf: bundle.appendingPathComponent("manifest.txt"))
        try writeExclusive(completionRecord(manifest: manifest, model: Data("model".utf8), machine: Data("identifier".utf8)), to: marker)
        try require(isInstalledBundle(at: bundle), "complete marker rejected")
        try require(try Data(contentsOf: bundle.appendingPathComponent("manifest.txt")) == manifestBefore, "completion changed manifest")
        let modelFile = bundle.appendingPathComponent("hardware-model.dat")
        let modelFD = open(modelFile.path, O_WRONLY | O_NOFOLLOW)
        guard modelFD >= 0 else { throw InstallError.create(errno) }
        _ = pwrite(modelFD, "X", 1, 0)
        close(modelFD)
        try require(!isInstalledBundle(at: bundle), "altered hardware model accepted as installed")
        try FileManager.default.removeItem(at: modelFile)
        try writeExclusive(Data("model".utf8), to: modelFile)
        let markerFD = open(marker.path, O_WRONLY | O_NOFOLLOW)
        guard markerFD >= 0 else { throw InstallError.create(errno) }
        _ = pwrite(markerFD, "X", 1, 0)
        close(markerFD)
        try require(!isInstalledBundle(at: bundle), "tampered marker accepted as installed")
        try FileManager.default.removeItem(at: marker)
        try writeExclusive(completionRecord(manifest: manifest, model: Data("model".utf8), machine: Data("identifier".utf8)), to: marker)
        let manifestFD = open(bundle.appendingPathComponent("manifest.txt").path, O_WRONLY | O_TRUNC | O_NOFOLLOW)
        guard manifestFD >= 0 else { throw InstallError.create(errno) }
        _ = Darwin.write(manifestFD, "broken", 6)
        close(manifestFD)
        try require(!isInstalledBundle(at: bundle), "corrupt manifest accepted as installed")
    }

    static func require(_ condition: Bool, _ name: String) throws { if !condition { throw InstallError.selfTest(name) } }
}

enum InstallError: Error, CustomStringConvertible {
    case rootRefused, unsupportedRestore, invalidInput, unsafePath, capacityUnknown
    case insufficientCapacity(required: Int64, available: Int64), create(Int32), auxiliaryStorage, unsafeConfiguration, selfTest(String)
    var description: String {
        switch self {
        case .rootRefused: return "root execution refused"
        case .unsupportedRestore: return "Apple API reports unsupported or unsuitable restore image"
        case .invalidInput: return "input must be the exact owner-only downloaded restore.ipsw of the launcher"
        case .unsafePath: return "owner-only regular path verification failed"
        case .capacityUnknown: return "cannot establish free space"
        case .insufficientCapacity(let r, let a): return "insufficient capacity (required \(r), available \(a))"
        case .create(let e): return "exclusive creation failed (errno \(e))"
        case .auxiliaryStorage: return "could not create auxiliary storage"
        case .unsafeConfiguration: return "offline configuration validation failed"
        case .selfTest(let s): return "synthetic test failed: \(s)"
        }
    }
}
