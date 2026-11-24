import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offline_vm_boot.swift"


class OfflineVMBootSafetyTests(unittest.TestCase):
    def test_boot_only_accepts_verified_dedicated_completed_bundle(self):
        source = SCRIPT.read_text()
        self.assertIn('args[0] == "--boot"', source)
        self.assertIn('bundle.deletingLastPathComponent().standardizedFileURL.path == root.standardizedFileURL.path', source)
        self.assertIn('uuid.uuidString.lowercased() == id', source)
        self.assertIn('names == expectedNames', source)
        self.assertIn('completionRecord(manifest: manifest, model: modelData, machine: machineData)', source)
        self.assertIn('expectedMarker.count', source)
        self.assertIn('Data(contentsOf: markerURL) == expectedMarker', source)
        self.assertIn('VZMacHardwareModel(dataRepresentation: saved.hardwareModelData)', source)
        self.assertIn('VZMacMachineIdentifier(dataRepresentation: saved.machineIdentifierData)', source)
        self.assertIn('VZMacAuxiliaryStorage(url: saved.auxiliaryURL)', source)
        self.assertIn('diskBytes: Int64', source)
        self.assertIn('config.cpuCount = saved.cpuCount', source)
        self.assertIn('config.memorySize = saved.memorySize', source)
        self.assertNotIn('copyItem', source)
        self.assertNotIn('FileManager.default.removeItem', source[source.index('static func boot'):source.index('static func privateRoot')])

    def test_actual_config_has_no_host_or_guest_interaction_devices(self):
        source = SCRIPT.read_text()
        for assignment in (
            'config.networkDevices = []',
            'config.directorySharingDevices = []',
            'config.socketDevices = []',
            'config.usbControllers = []',
            'config.serialPorts = []',
            'config.consoleDevices = []',
            'config.audioDevices = []',
            'config.graphicsDevices = []',
            'config.keyboards = []',
            'config.pointingDevices = []',
        ):
            self.assertIn(assignment, source)
        boot = source[source.index('static func boot'):source.index('static func privateRoot')]
        self.assertLess(boot.index('validateBundle(at: bundle'), boot.index('config.validate()'))
        self.assertLess(boot.index('validateNoHostDevices(config)'), boot.index('throw BootError.lifecycleControlUnavailable'))
        self.assertLess(boot.index('config.validate()'), boot.index('throw BootError.lifecycleControlUnavailable'))
        self.assertNotIn('VZVirtualMachine(configuration:', boot)
        self.assertNotIn('try await vm.start()', boot)
        self.assertIn('VM startup refused:', source)
        self.assertIn('testLifecycleTimeouts()', source)
        self.assertNotIn('while vm.state', boot)

    def test_real_boot_fails_closed_before_vm_creation_or_start(self):
        source = SCRIPT.read_text()
        boot = source[source.index('static func boot'):source.index('static func privateRoot')]
        refusal = boot.index('throw BootError.lifecycleControlUnavailable')
        self.assertLess(boot.index('try config.validate()'), refusal)
        self.assertNotIn('VZVirtualMachine(configuration:', boot)
        self.assertNotIn('vm.start()', boot)
        self.assertIn('case lifecycleControlUnavailable', source)

    def test_timeouts_and_stop_failures_are_injectable_and_fail_closed(self):
        source = SCRIPT.read_text()
        self.assertIn('runHeadlessLifecycle(', source)
        self.assertIn('startTimedOutUnconfirmed', source)
        self.assertIn('stopTimedOutUnconfirmed', source)
        self.assertIn('stopFailedUnconfirmed', source)
        self.assertIn('testLifecycleTimeouts()', source)
        self.assertIn('normal start-stop was not confirmed', source)
        self.assertIn('start timeout did not fail closed and request stop', source)
        self.assertIn('stop failure was not reported unconfirmed', source)
        self.assertIn('stop timeout was not reported unconfirmed', source)

    def test_synthetic_cases_are_private_and_no_guest_input_path_exists(self):
        source = SCRIPT.read_text()
        self.assertIn('offline-boot-test-', source)
        self.assertIn('0o700', source)
        self.assertIn('0o600', source)
        for case in (
            'missing completion marker',
            'partial completion marker',
            'altered completion marker',
            'unexpected bundle entry',
            'unexpected symlink entry',
            'validation changed bundle contents',
            'validator copied or removed bundle',
        ):
            self.assertIn(case, source)
        self.assertNotIn('CommandLine.arguments[3]', source)
        self.assertNotIn('VZVirtioFileSystemDeviceConfiguration', source)
        self.assertNotIn('VZVirtioSocketDeviceConfiguration', source)
        self.assertNotIn('VZMacOSInstaller', source)


if __name__ == "__main__":
    unittest.main()
