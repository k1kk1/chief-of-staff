import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offline_vm_probe.swift"


class OfflineVMProbeSafetyTests(unittest.TestCase):
    def test_launcher_download_is_guarded_and_does_not_install_or_start_vm(self):
        source = SCRIPT.read_text()
        self.assertIn('case ["--image-metadata"]:', source)
        self.assertIn("httpMethod = \"HEAD\"", source)
        self.assertIn('url.scheme == "https"', source)
        self.assertIn('host.hasSuffix(".apple.com")', source)
        self.assertIn('host.hasSuffix(".cdn-apple.com")', source)
        self.assertIn('components.percentEncodedPath', source)
        self.assertIn('segments[1] == "2026FallFCS"', source)
        self.assertIn('^UniversalMac_', source)
        self.assertIn('_Restore\\\\.ipsw$', source)
        self.assertIn('filenameMatch == buildVersion', source)
        self.assertIn('print("downloadedBytes=0")', source)
        self.assertNotIn("VZVirtualMachine(", source)
        self.assertNotIn("VZMacOSInstaller(", source)
        self.assertNotIn("createFile", source)
        self.assertNotIn("FileManager.default.create", source)
        self.assertIn('case ["--download"]:', source)
        self.assertIn('case ["--image-metadata"]:', source)
        self.assertIn('case ["--self-test"]:', source)
        self.assertIn('CommandLine.arguments.dropFirst()', source)
        self.assertNotIn('CommandLine.arguments[2]', source)
        self.assertIn('UniversalMac_27.2.1_26B131_Restore.ipsw', source)
        self.assertIn('%2e%2e', source)
        self.assertIn('Installer.pkg', source)
        self.assertIn('"Library"', source)
        self.assertIn('"Application Support"', source)
        self.assertIn('"ChiefOfStaff"', source)
        self.assertIn('"OfflineVM"', source)
        self.assertIn('mode_t(0o700)', source)
        self.assertIn('mode_t(0o600)', source)
        self.assertIn('O_EXCL | O_NOFOLLOW', source)
        self.assertIn('cannotCreateExclusiveDirectory', source)
        self.assertIn('artifactPreserved=', source)
        self.assertIn('getuid() != 0', source)
        self.assertIn('createExclusiveDirectory(at:', source)
        self.assertIn('createExclusiveFile(at:', source)
        self.assertIn('verifyDirectoryNoSymlink', source)
        self.assertIn('insufficientSpace', source)
        self.assertIn('redirectRefused', source)
        self.assertIn('approvedMaximumBytes: Int64 = 25_595_954_706', source)
        self.assertIn('validateApprovedDownloadSize(http.expectedContentLength)', source)
        self.assertIn('verifyDestinationCapacity(at: runDirectory, requiredBytes: expectedBytes)', source)
        self.assertIn('print("approvedMaximumBytes=', source)
        self.assertIn('print("destinationAvailableBytes=', source)
        self.assertIn('volumeAvailableCapacityKey', source)
        self.assertIn('directory.isFileURL', source)
        self.assertIn('validateSufficientCapacity', source)
        self.assertIn('invalidCapacityLocation', source)
        download = source[source.index('static func downloadRestoreImage'):source.index('static func headContentLength')]
        self.assertLess(download.index('headContentLength('), download.index('verifyDestinationCapacity('))
        self.assertLess(download.index('verifyDestinationCapacity('), download.index('createExclusiveFile('))
        self.assertLess(download.index('verifyDestinationCapacity('), download.index('streamDownload('))
        self.assertIn('validateSufficientCapacity(availableBytes: 1, requiredBytes: 2)', source)
        self.assertIn('approvedMaximumBytes + 1', source)
        self.assertIn('https://example.invalid/synthetic.ipsw', source)

    def test_no_guest_network_or_shared_devices_are_configured(self):
        source = SCRIPT.read_text()
        self.assertNotIn("VZVirtioFileSystemDeviceConfiguration", source)
        self.assertIn("configuration.networkDevices = []", source)
        self.assertIn("configuration.directorySharingDevices = []", source)
        self.assertIn("configuration.networkDevices.isEmpty", source)
        self.assertIn("configuration.directorySharingDevices.isEmpty", source)
        self.assertNotIn("VZMacOSInstaller(", source)


if __name__ == "__main__":
    unittest.main()
