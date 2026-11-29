import importlib.util
import pathlib
import unittest
from unittest.mock import patch, call

SCRIPT = (
    pathlib.Path(__file__).resolve().parents[1]
    / "scripts" / "bitcoin-ha-control.py"
)

spec = importlib.util.spec_from_file_location(
    "bitcoin_ha_control", SCRIPT
)

control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class ControlTests(unittest.TestCase):

    def test_valid_commands(self):
        self.assertEqual(control.parse_command(b"ON"), "ON")
        self.assertEqual(control.parse_command(b"OFF"), "OFF")

    def test_invalid_commands(self):
        self.assertIsNone(control.parse_command(b"restart"))
        self.assertIsNone(control.parse_command(b""))

    def test_retained_command(self):
        self.assertIsNone(control.parse_command(b"ON", True))
        self.assertIsNone(control.parse_command(b"OFF", True))

    def test_discovery(self):
        topic, config = control.discovery()
        self.assertIn("/switch/", topic)
        self.assertFalse(config["optimistic"])
        self.assertFalse(config["retain"])
        self.assertEqual(
            config["device"]["identifiers"],
            [control.DEVICE_ID],
        )

    @patch.object(control, "service_action")
    @patch.object(control, "running", side_effect=[False, True])
    def test_start_reconciles_systemd(self, running, action):
        self.assertTrue(control.apply_command("ON"))
        self.assertEqual(
            action.call_args_list,
            [call("stop"), call("start")],
        )

    @patch.object(control, "service_action")
    @patch.object(control, "running", return_value=True)
    def test_already_running(self, running, action):
        self.assertTrue(control.apply_command("ON"))
        action.assert_not_called()

    @patch.object(control, "service_action")
    @patch.object(control, "running", return_value=False)
    def test_stop(self, running, action):
        self.assertFalse(control.apply_command("OFF"))
        action.assert_called_once_with("stop")


    def test_command_is_case_sensitive(self):
        for payload in (b"on", b"off", b"ON ", b" ON"):
            self.assertIsNone(control.parse_command(payload))

    def test_separate_control_availability(self):
        _, config = control.discovery()
        self.assertTrue(config["availability_topic"].endswith("/control/availability"))

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            control.service_action("restart")

    def test_unknown_command_is_rejected(self):
        with self.assertRaises(ValueError):
            control.apply_command("restart")

    @patch.object(control.subprocess, "run")
    def test_inspect_running(self, run):
        run.return_value.stdout = "true\n"
        self.assertTrue(control.running())

    @patch.object(control.subprocess, "run")
    def test_inspect_stopped(self, run):
        run.return_value.stdout = "false\n"
        self.assertFalse(control.running())

    @patch.object(control.subprocess, "run")
    def test_invalid_inspect_output(self, run):
        run.return_value.stdout = "unknown"
        with self.assertRaises(RuntimeError):
            control.running()

    @patch.object(control.subprocess, "run")
    def test_service_command_is_fixed(self, run):
        control.service_action("start")
        self.assertEqual(run.call_args.args[0], ["sudo", "-n", "/usr/bin/systemctl", "start", "bitcoin-pi-node.service"])

    @patch.object(control.subprocess, "run")
    @patch.object(control, "service_action")
    @patch.object(control, "running", side_effect=[True, False])
    def test_stop_external_container(self, running, action, run):
        self.assertFalse(control.apply_command("OFF"))
        action.assert_called_once_with("stop")
        self.assertEqual(run.call_args.args[0], ["docker", "stop", "-t", "120", control.CONTAINER])


if __name__ == "__main__":
    unittest.main()
