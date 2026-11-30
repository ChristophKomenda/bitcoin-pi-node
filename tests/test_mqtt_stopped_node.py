import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "scripts/bitcoin-ha-mqtt.py"
spec = importlib.util.spec_from_file_location("bitcoin_ha_mqtt", path)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class ContainerStateTests(unittest.TestCase):
    def check_state(self, expected, **state):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps(state)
        )
        with patch.object(bridge.subprocess, "run", return_value=result):
            self.assertEqual(bridge.container_stopped_cleanly(), expected)

    def test_clean_stop(self):
        self.check_state(True, Status="exited", ExitCode=0)

    def test_running(self):
        self.check_state(False, Status="running", ExitCode=0)

    def test_crashed(self):
        self.check_state(False, Status="exited", ExitCode=1)

    def test_oom(self):
        self.check_state(
            False, Status="exited", ExitCode=0, OOMKilled=True
        )

    def test_docker_error(self):
        self.check_state(
            False, Status="exited", ExitCode=0, Error="error"
        )

    def test_restarting(self):
        self.check_state(False, Status="restarting", ExitCode=0)

    def test_inspect_failure(self):
        with patch.object(
            bridge.subprocess, "run",
            side_effect=subprocess.CalledProcessError(1, ["docker"])
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                bridge.container_stopped_cleanly()


if __name__ == "__main__":
    unittest.main()
