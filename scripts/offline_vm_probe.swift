import Darwin
import Foundation
import Virtualization

@main
struct OfflineVMProbe {
    static let approvedMaximumBytes: Int64 = 25_595_954_706

    static func main() async {
        let args = Array(CommandLine.arguments.dropFirst())
        do {
            switch args {
            case ["--image-metadata"]:
                let image = try await fetchRestoreImage()
                try await reportMetadata(image)
            case ["--download"]:
                let image = try await fetchRestoreImage()
                try await downloadRestoreImage(image)
            case ["--self-test"]:
                try runSyntheticChecks()
                print("syntheticChecks=passed")
            default:
                fputs("Usage: offline_vm_probe --image-metadata|--download|--self-test\n", stderr)
                exit(2)
            }
        } catch {
            fputs("offline_vm_probe: \(error)\n", stderr)
            exit(1)
        }
    }

    static func fetchRestoreImage() async throws -> VZMacOSRestoreImage {
        let image = try await VZMacOSRestoreImage.latestSupported
        guard image.isSupported else { throw ProbeError.unsupportedImage }
        try validateOfficialURL(image.url, buildVersion: image.buildVersion)
        return image
    }

    static func reportMetadata(_ image: VZMacOSRestoreImage) async throws {
        let http = try await headResponse(for: image.url, buildVersion: image.buildVersion)
        guard http.statusCode == 200, http.expectedContentLength > 0 else {
            throw ProbeError.invalidResponse
        }
        print("buildVersion=\(image.buildVersion)")
        print("supportedByHost=\(image.isSupported)")
        print("restoreURLScheme=\(image.url.scheme ?? "unknown")")
        print("restoreURLHost=\(image.url.host ?? "unknown")")
        print("httpStatus=\(http.statusCode)")
        print("contentLengthBytes=\(http.expectedContentLength)")
        print("downloadedBytes=0")
    }

    static func downloadRestoreImage(_ image: VZMacOSRestoreImage) async throws {
        let expectedBytes = try await headContentLength(for: image.url, buildVersion: image.buildVersion)
        let root = try ensurePrivateRoot()
        let runID = UUID().uuidString.lowercased()
        let runDirectory = root.appendingPathComponent(runID, isDirectory: true)
        try createExclusiveDirectory(at: runDirectory)
        try verifyPrivateDirectory(runDirectory)
        let destinationAvailableBytes = try verifyDestinationCapacity(at: runDirectory, requiredBytes: expectedBytes)
        print("runID=\(runID)")
        print("workspace=\(runDirectory.path)")
        print("expectedBytes=\(expectedBytes)")
        print("approvedMaximumBytes=\(Self.approvedMaximumBytes)")
        print("destinationAvailableBytes=\(destinationAvailableBytes)")

        let partialURL = runDirectory.appendingPathComponent("restore.ipsw.partial")
        let finalURL = runDirectory.appendingPathComponent("restore.ipsw")
        let handle = try createExclusiveFile(at: partialURL)
        var preservedArtifact = partialURL

        do {
            try await streamDownload(from: image.url, buildVersion: image.buildVersion, to: handle, expectedBytes: expectedBytes)
            try handle.synchronize()
            try handle.close()
            try verifyPrivateFile(partialURL, expectedBytes: expectedBytes)
            guard !FileManager.default.fileExists(atPath: finalURL.path) else {
                throw ProbeError.destinationAlreadyExists
            }
            try FileManager.default.moveItem(at: partialURL, to: finalURL)
            preservedArtifact = finalURL
            try verifyPrivateFile(finalURL, expectedBytes: expectedBytes)
            print("downloadedBytes=\(expectedBytes)")
            print("image=\(finalURL.path)")
        } catch {
            try? handle.close()
            print("artifactPreserved=\(preservedArtifact.path)")
            throw error
        }
    }

    static func headContentLength(for url: URL, buildVersion: String) async throws -> Int64 {
        try validateOfficialURL(url, buildVersion: buildVersion)
        let http = try await headResponse(for: url, buildVersion: buildVersion)
        guard http.statusCode == 200, http.expectedContentLength > 0 else {
            throw ProbeError.invalidResponse
        }
        try validateApprovedDownloadSize(http.expectedContentLength)
        return http.expectedContentLength
    }

    static func validateApprovedDownloadSize(_ requestedBytes: Int64) throws {
        guard requestedBytes > 0, requestedBytes <= approvedMaximumBytes else {
            throw ProbeError.unapprovedDownloadSize(requestedBytes)
        }
    }

    static func verifyDestinationCapacity(at directory: URL, requiredBytes: Int64) throws -> Int64 {
        try validateApprovedDownloadSize(requiredBytes)
        guard directory.isFileURL else { throw ProbeError.invalidCapacityLocation }
        try verifyPrivateDirectory(directory)
        let values = try directory.resourceValues(forKeys: [.volumeAvailableCapacityKey])
        guard let availableBytes = values.volumeAvailableCapacity else {
            throw ProbeError.capacityUnavailable
        }
        try validateSufficientCapacity(availableBytes: Int64(availableBytes), requiredBytes: requiredBytes)
        return Int64(availableBytes)
    }

    static func validateSufficientCapacity(availableBytes: Int64, requiredBytes: Int64) throws {
        try validateApprovedDownloadSize(requiredBytes)
        guard availableBytes >= requiredBytes else {
            throw ProbeError.insufficientSpace(required: requiredBytes, available: availableBytes)
        }
    }

    static func headResponse(for url: URL, buildVersion: String) async throws -> HTTPURLResponse {
        try validateOfficialURL(url, buildVersion: buildVersion)
        let redirectDelegate = RejectHTTPRedirects()
        let session = URLSession(configuration: .ephemeral, delegate: redirectDelegate, delegateQueue: nil)
        var request = URLRequest(url: url)
        request.httpMethod = "HEAD"
        request.timeoutInterval = 30
        defer { session.finishTasksAndInvalidate() }
        let (_, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw ProbeError.invalidResponse }
        try validateOfficialURL(http.url ?? url, buildVersion: buildVersion)
        return http
    }

    static func streamDownload(from url: URL, buildVersion: String, to handle: FileHandle, expectedBytes: Int64) async throws {
        try validateOfficialURL(url, buildVersion: buildVersion)
        let delegate = RestoreDownloadDelegate(
            handle: handle,
            expectedBytes: expectedBytes,
            sourceURL: url,
            buildVersion: buildVersion
        )
        try await delegate.download(from: url)
    }

    static func ensurePrivateRoot() throws -> URL {
        guard getuid() != 0 else { throw ProbeError.rootExecutionRefused }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let root = home
            .appendingPathComponent("Library", isDirectory: true)
            .appendingPathComponent("Application Support", isDirectory: true)
            .appendingPathComponent("ChiefOfStaff", isDirectory: true)
            .appendingPathComponent("OfflineVM", isDirectory: true)
        let components = ["Library", "Application Support", "ChiefOfStaff", "OfflineVM"]
        return try ensurePrivateDirectoryTree(base: home, components: components, expectedRoot: root)
    }

    static func ensurePrivateDirectoryTree(base: URL, components: [String], expectedRoot: URL) throws -> URL {
        var current = base
        for component in components {
            current.appendPathComponent(component, isDirectory: true)
            var info = stat()
            if lstat(current.path, &info) != 0 {
                guard errno == ENOENT, mkdir(current.path, mode_t(0o700)) == 0 else {
                    throw ProbeError.unsafeDirectory(current.path)
                }
            }
            try verifyDirectoryNoSymlink(current)
        }
        guard current.standardizedFileURL == expectedRoot.standardizedFileURL else {
            throw ProbeError.unsafeDirectory(current.path)
        }
        try verifyPrivateDirectory(expectedRoot)
        return expectedRoot
    }

    static func createExclusiveDirectory(at url: URL) throws {
        guard mkdir(url.path, mode_t(0o700)) == 0 else {
            throw ProbeError.cannotCreateExclusiveDirectory(errno)
        }
    }

    static func createExclusiveFile(at url: URL) throws -> FileHandle {
        let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode_t(0o600))
        guard fd >= 0 else { throw ProbeError.cannotCreateExclusiveFile(errno) }
        return FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    }

    static func verifyDirectoryNoSymlink(_ url: URL) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0,
              (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == getuid() else {
            throw ProbeError.unsafeDirectory(url.path)
        }
    }

    static func verifyPrivateDirectory(_ url: URL) throws {
        try verifyDirectoryNoSymlink(url)
        var info = stat()
        guard lstat(url.path, &info) == 0,
              (info.st_mode & mode_t(0o777)) == mode_t(0o700) else {
            throw ProbeError.unsafeDirectory(url.path)
        }
    }

    static func verifyPrivateFile(_ url: URL, expectedBytes: Int64) throws {
        var info = stat()
        guard lstat(url.path, &info) == 0,
              (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(),
              (info.st_mode & mode_t(0o777)) == mode_t(0o600),
              Int64(info.st_size) == expectedBytes else {
            throw ProbeError.unsafeFile(url.path)
        }
    }

    static func validateOfficialURL(_ url: URL, buildVersion: String) throws {
        guard url.scheme == "https",
              let host = url.host?.lowercased(),
              host == "apple.com" || host.hasSuffix(".apple.com") ||
                host == "cdn-apple.com" || host.hasSuffix(".cdn-apple.com"),
              url.port == nil || url.port == 443,
              url.user == nil, url.password == nil,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            throw ProbeError.untrustedRestoreURL
        }
        let encodedPath = components.percentEncodedPath
        guard !encodedPath.contains("%"),
              !encodedPath.contains("\\"),
              !encodedPath.contains("//"),
              encodedPath.hasPrefix("/"),
              !encodedPath.hasSuffix("/"),
              !encodedPath.contains("/./"),
              !encodedPath.contains("/../") else {
            throw ProbeError.untrustedRestoreURL
        }
        let segments = encodedPath.split(separator: "/", omittingEmptySubsequences: false)
        guard segments.count == 4,
              segments[0].isEmpty,
              segments[1] == "2026FallFCS",
              matches(String(segments[2]), pattern: "^([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})$"),
              matches(String(segments[3]), pattern: "^UniversalMac_[0-9]+(?:\\.[0-9]+){1,3}_([A-Z0-9]+)_Restore\\.ipsw$") else {
            throw ProbeError.untrustedRestoreURL
        }
        guard let filenameMatch = firstMatch(
            String(segments[3]),
            pattern: "^UniversalMac_[0-9]+(?:\\.[0-9]+){1,3}_([A-Z0-9]+)_Restore\\.ipsw$"
        ),
        filenameMatch == buildVersion,
        matches(buildVersion, pattern: "^([A-Z0-9]+)$") else {
            throw ProbeError.untrustedRestoreURL
        }
    }

    static func matches(_ value: String, pattern: String) -> Bool {
        firstMatch(value, pattern: pattern) != nil
    }

    static func firstMatch(_ value: String, pattern: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: pattern),
              let match = regex.firstMatch(in: value, range: NSRange(value.startIndex..., in: value)),
              match.range.location == 0,
              match.range.length == (value as NSString).length,
              match.numberOfRanges > 1,
              let captureRange = Range(match.range(at: 1), in: value) else {
            return nil
        }
        return String(value[captureRange])
    }

    static func makeOfflineConfiguration() -> VZVirtualMachineConfiguration {
        let configuration = VZVirtualMachineConfiguration()
        configuration.networkDevices = []
        configuration.directorySharingDevices = []
        return configuration
    }

    static func runSyntheticChecks() throws {
        let supportedBuild = "26B131"
        let syntheticUUID = "00000000-0000-4000-8000-000000000001"
        try validateOfficialURL(
            URL(string: "https://updates.cdn-apple.com/2026FallFCS/\(syntheticUUID)/UniversalMac_27.2.1_26B131_Restore.ipsw")!,
            buildVersion: supportedBuild
        )
        let base = "https://updates.cdn-apple.com/2026FallFCS/\(syntheticUUID)/"
        let invalidURLs = [
            "http://updates.cdn-apple.com/2026FallFCS/\(syntheticUUID)/UniversalMac_27.2.1_26B131_Restore.ipsw",
            "https://apple.com.attacker.invalid/2026FallFCS/\(syntheticUUID)/UniversalMac_27.2.1_26B131_Restore.ipsw",
            "https://updates.cdn-apple.com@attacker.invalid/2026FallFCS/\(syntheticUUID)/UniversalMac_27.2.1_26B131_Restore.ipsw",
            "https://attacker.invalid/2026FallFCS/\(syntheticUUID)/UniversalMac_27.2.1_26B131_Restore.ipsw",
            "https://updates.cdn-apple.com/2026FallFCS/not-a-uuid/UniversalMac_27.2.1_26B131_Restore.ipsw",
            base + "Installer.pkg",
            base + "UniversalMac_27.2.1_26B132_Restore.ipsw",
            base + "%2e%2e/UniversalMac_27.2.1_26B131_Restore.ipsw",
            base + "UniversalMac_27.2.1_26B131_%52estore.ipsw",
            base + "UniversalMac_27.2.1_26B131_Restore.ipsw/extra",
        ]
        for invalid in invalidURLs {
            do {
                try validateOfficialURL(URL(string: invalid)!, buildVersion: supportedBuild)
                throw ProbeError.syntheticCheckFailed(invalid)
            } catch ProbeError.untrustedRestoreURL { }
        }
        let configuration = makeOfflineConfiguration()
        guard configuration.networkDevices.isEmpty,
              configuration.directorySharingDevices.isEmpty else {
            throw ProbeError.networkIsolationConfigurationFailed
        }

        let syntheticRoot = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent("offline-vm-synthetic-\(UUID().uuidString)", isDirectory: true)
        try createExclusiveDirectory(at: syntheticRoot)
        defer { try? FileManager.default.removeItem(at: syntheticRoot) }
        try verifyPrivateDirectory(syntheticRoot)
        let availableBytes = try syntheticRoot.resourceValues(forKeys: [.volumeAvailableCapacityKey]).volumeAvailableCapacity
        guard let availableBytes, availableBytes > 0 else {
            throw ProbeError.syntheticCheckFailed("local destination volume capacity unavailable")
        }
        _ = try verifyDestinationCapacity(at: syntheticRoot, requiredBytes: 1)
        do {
            _ = try verifyDestinationCapacity(at: URL(string: "https://example.invalid/synthetic.ipsw")!, requiredBytes: 1)
            throw ProbeError.syntheticCheckFailed("remote URL was accepted as a destination volume")
        } catch ProbeError.invalidCapacityLocation { }
        do {
            try validateSufficientCapacity(availableBytes: 1, requiredBytes: 2)
            throw ProbeError.syntheticCheckFailed("insufficient local capacity was accepted")
        } catch ProbeError.insufficientSpace { }
        try validateApprovedDownloadSize(approvedMaximumBytes)
        do {
            try validateApprovedDownloadSize(approvedMaximumBytes + 1)
            throw ProbeError.syntheticCheckFailed("size above approved maximum was accepted")
        } catch ProbeError.unapprovedDownloadSize { }
        do {
            try createExclusiveDirectory(at: syntheticRoot)
            throw ProbeError.syntheticCheckFailed("existing directory was overwritten")
        } catch ProbeError.cannotCreateExclusiveDirectory { }

        let protectedFile = syntheticRoot.appendingPathComponent("existing.data")
        let first = try createExclusiveFile(at: protectedFile)
        try first.write(contentsOf: Data("preserve".utf8))
        try first.close()
        do {
            _ = try createExclusiveFile(at: protectedFile)
            throw ProbeError.syntheticCheckFailed("existing file was overwritten")
        } catch ProbeError.cannotCreateExclusiveFile { }
        guard try Data(contentsOf: protectedFile) == Data("preserve".utf8) else {
            throw ProbeError.syntheticCheckFailed("existing file content changed")
        }

        let tree = try ensurePrivateDirectoryTree(
            base: syntheticRoot,
            components: ["parent", "private"],
            expectedRoot: syntheticRoot.appendingPathComponent("parent/private", isDirectory: true)
        )
        try verifyPrivateDirectory(tree)

        let symlinkURL = syntheticRoot.appendingPathComponent("symlink")
        guard symlink(syntheticRoot.path, symlinkURL.path) == 0 else {
            throw ProbeError.syntheticCheckFailed("could not create synthetic symlink")
        }
        do {
            try verifyDirectoryNoSymlink(symlinkURL)
            throw ProbeError.syntheticCheckFailed("symlink directory was accepted")
        } catch ProbeError.unsafeDirectory { }
        do {
            _ = try ensurePrivateDirectoryTree(
                base: syntheticRoot,
                components: ["symlink", "child"],
                expectedRoot: symlinkURL.appendingPathComponent("child", isDirectory: true)
            )
            throw ProbeError.syntheticCheckFailed("symlink path was accepted")
        } catch ProbeError.unsafeDirectory { }
    }
}

final class RejectHTTPRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

final class RestoreDownloadDelegate: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let handle: FileHandle
    private let expectedBytes: Int64
    private let sourceURL: URL
    private let buildVersion: String
    private var receivedBytes: Int64 = 0
    private var continuation: CheckedContinuation<Void, Error>?
    private var session: URLSession?
    private let delegateQueue: OperationQueue = {
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        return queue
    }()

    init(handle: FileHandle, expectedBytes: Int64, sourceURL: URL, buildVersion: String) {
        self.handle = handle
        self.expectedBytes = expectedBytes
        self.sourceURL = sourceURL
        self.buildVersion = buildVersion
    }

    func download(from url: URL) async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            self.continuation = continuation
            let configuration = URLSessionConfiguration.ephemeral
            configuration.urlCache = nil
            configuration.httpCookieStorage = nil
            let session = URLSession(configuration: configuration, delegate: self, delegateQueue: delegateQueue)
            self.session = session
            var request = URLRequest(url: url)
            request.httpMethod = "GET"
            request.timeoutInterval = 120
            session.dataTask(with: request).resume()
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let http = response as? HTTPURLResponse,
              http.statusCode == 200,
              http.expectedContentLength == expectedBytes else {
            completionHandler(.cancel)
            finish(throwing: ProbeError.invalidResponse)
            return
        }
        do {
            try OfflineVMProbe.validateOfficialURL(http.url ?? sourceURL, buildVersion: buildVersion)
        } catch {
            completionHandler(.cancel)
            finish(throwing: error)
            return
        }
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        let nextSize = receivedBytes + Int64(data.count)
        guard nextSize <= expectedBytes else {
            dataTask.cancel()
            finish(throwing: ProbeError.responseTooLarge)
            return
        }
        do {
            try handle.write(contentsOf: data)
            receivedBytes = nextSize
        } catch {
            dataTask.cancel()
            finish(throwing: error)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
        finish(throwing: ProbeError.redirectRefused)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error {
            finish(throwing: error)
        } else if receivedBytes != expectedBytes {
            finish(throwing: ProbeError.incompleteDownload(expected: expectedBytes, received: receivedBytes))
        } else {
            finish(throwing: nil)
        }
    }

    private func finish(throwing error: Error?) {
        guard let continuation else { return }
        self.continuation = nil
        session?.finishTasksAndInvalidate()
        if let error {
            continuation.resume(throwing: error)
        } else {
            continuation.resume()
        }
    }
}

enum ProbeError: Error, CustomStringConvertible {
    case unsupportedImage
    case invalidResponse
    case redirectRefused
    case untrustedRestoreURL
    case cannotCreateExclusiveDirectory(Int32)
    case cannotCreateExclusiveFile(Int32)
    case destinationAlreadyExists
    case insufficientSpace(required: Int64, available: Int64)
    case unapprovedDownloadSize(Int64)
    case invalidCapacityLocation
    case capacityUnavailable
    case responseTooLarge
    case incompleteDownload(expected: Int64, received: Int64)
    case rootExecutionRefused
    case unsafeDirectory(String)
    case unsafeFile(String)
    case networkIsolationConfigurationFailed
    case syntheticCheckFailed(String)

    var description: String {
        switch self {
        case .unsupportedImage: return "restore image is not supported by this host"
        case .invalidResponse: return "restore server did not return a valid 200 response and size"
        case .redirectRefused: return "refusing restore URL redirect"
        case .untrustedRestoreURL: return "restore URL is not an HTTPS Apple-owned host"
        case .cannotCreateExclusiveDirectory(let code): return "cannot create exclusive workspace (errno \(code))"
        case .cannotCreateExclusiveFile(let code): return "cannot create exclusive image file (errno \(code))"
        case .destinationAlreadyExists: return "destination already exists; refusing to overwrite"
        case .insufficientSpace(let required, let available): return "insufficient free space (required \(required), available \(available))"
        case .unapprovedDownloadSize(let size): return "download size exceeds approved maximum (requested \(size), maximum \(OfflineVMProbe.approvedMaximumBytes))"
        case .invalidCapacityLocation: return "capacity must be checked on a verified local destination directory"
        case .capacityUnavailable: return "local destination volume capacity is unavailable"
        case .responseTooLarge: return "download exceeded the preflight size"
        case .incompleteDownload(let expected, let received): return "incomplete download (expected \(expected), received \(received))"
        case .rootExecutionRefused: return "refusing to run as root"
        case .unsafeDirectory(let path): return "unsafe directory (symlink, wrong owner, or non-directory): \(path)"
        case .unsafeFile(let path): return "unsafe file (symlink, wrong owner, permissions, or size): \(path)"
        case .networkIsolationConfigurationFailed: return "offline configuration must have no network or directory-sharing devices"
        case .syntheticCheckFailed(let value): return "synthetic check unexpectedly accepted \(value)"
        }
    }
}
