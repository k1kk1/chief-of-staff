import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offline_vm_install.swift"


class OfflineVMInstallSafetyTests(unittest.TestCase):
    def test_install_requires_launcher_artifact_and_apple_validation(self):
        source = SCRIPT.read_text()
        self.assertIn('args[0] == "--install"', source)
        self.assertIn('workspace.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path', source)
        self.assertIn('uuid.uuidString.lowercased() == name', source)
        self.assertIn('lastPathComponent == "restore.ipsw"', source)
        self.assertIn('verifyOwnedDirectoryChain(from: home.standardizedFileURL, to: root)', source)
        self.assertIn('image.standardizedFileURL.path == image.path', source)
        self.assertIn('Int64(info.st_size) == expectedBytes', source)
        self.assertIn('expectedBytes: Int64 = restoreBytes', source)
        self.assertIn('VZMacOSRestoreImage.image(from: image)', source)
        self.assertIn('restore.isSupported', source)
        self.assertIn('mostFeaturefulSupportedConfiguration', source)
        self.assertIn('VZMacOSInstaller(virtualMachine: vm, restoringFromImageAt: image)', source)
        self.assertIn('installer.restoreImageURL == image', source)
        self.assertIn('config.networkDevices.isEmpty', source)
        self.assertIn('config.directorySharingDevices.isEmpty', source)
        self.assertIn('config.socketDevices.isEmpty', source)
        self.assertIn('config.usbControllers.isEmpty', source)
        self.assertIn('installer.install()', source)
        self.assertIn('@MainActor', source)
        self.assertIn('dispatchPrecondition(condition: .onQueue(.main))', source)
        self.assertIn('machineIdentifier = machineIdentifier', source)
        self.assertIn('machine-identifier.dat', source)
        self.assertIn('hardware-model.dat', source)
        self.assertIn('INSTALL_COMPLETE', source)
        self.assertIn('isInstalledBundle(at: bundle)', source)
        self.assertIn('manifestBefore', source)
        self.assertIn('complete marker rejected', source)
        self.assertIn('missing marker accepted as installed', source)
        self.assertIn('partial marker accepted as installed', source)
        self.assertIn('tampered marker accepted as installed', source)
        self.assertIn('corrupt manifest accepted as installed', source)
        self.assertNotIn('replaceState(', source)
        self.assertLess(source.index('try await installer.install()'), source.index('completionRecord(manifest: manifestData'))
        self.assertIn('completionRecord(manifest: manifestData, model: modelData, machine: machineData)', source)
        self.assertIn('Data(contentsOf: marker) == expectedMarker', source)
        self.assertIn('altered hardware model accepted as installed', source)
        self.assertNotIn('vm.start()', source)
        self.assertNotIn('VZMacOSInstaller', source[source.index('static func selfTest'):])

    def test_output_and_disk_are_new_private_bounded_artifacts(self):
        source = SCRIPT.read_text()
        self.assertIn('install-\\(id).bundle', source)
        self.assertIn('mkdir(bundle.path, 0o700)', source)
        self.assertIn('O_CREAT | O_EXCL | O_RDWR | O_NOFOLLOW', source)
        self.assertIn('mode_t(0o600)', source)
        self.assertIn('diskBytes: Int64 = 64 * 1024 * 1024 * 1024', source)
        self.assertIn('available >= diskBytes + slackBytes', source)
        self.assertIn('failedArtifactsPreserved=', source)
        self.assertIn('getuid() != 0', source)
        self.assertIn('networkDevices = []', source)
        self.assertIn('directorySharingDevices = []', source)
        self.assertIn('socketDevices = []', source)
        self.assertIn('usbControllers = []', source)
        self.assertIn('args == ["--self-test"]', source)
        self.assertIn('nested input accepted', source)
        self.assertIn('noncanonical UUID accepted', source)
        self.assertIn('symlink ancestor accepted', source)
        self.assertIn('file symlink accepted', source)


if __name__ == "__main__":
    unittest.main()
