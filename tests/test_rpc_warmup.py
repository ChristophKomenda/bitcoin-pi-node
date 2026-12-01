"""Regression tests for expected Bitcoin Core startup."""

import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = load(
    "warmup_bridge",
    ROOT / "scripts/bitcoin-ha-mqtt.py",
)

protocol = load(
    "warmup_protocol",
    ROOT / "custom_components/bitcoin_pi_node/protocol.py",
)


class WarmupTests(unittest.TestCase):

    def test_explicit_warmup_code(self):
        exc = subprocess.CalledProcessError(
            28, ["bitcoin-cli"],
            stderr="error code: -28\nerror message:\nLoading block index",
        )

        self.assertTrue(bridge.is_rpc_warmup(exc))

    def test_unrelated_exit_code_28(self):
        exc = subprocess.CalledProcessError(
            28, ["docker"],
            stderr="Unrelated Docker failure",
        )

        self.assertFalse(bridge.is_rpc_warmup(exc))

    def test_other_rpc_error(self):
        exc = subprocess.CalledProcessError(
            1, ["bitcoin-cli"],
            stderr="error code: -1\nerror message:\nRPC failure",
        )

        self.assertFalse(bridge.is_rpc_warmup(exc))

    def test_rpc_raises_starting(self):
        exc = subprocess.CalledProcessError(
            28, ["bitcoin-cli"],
            stderr="error code: -28\nerror message:\nLoading block index",
        )

        with patch.object(
            bridge.subprocess, "run", side_effect=exc
        ):
            with self.assertRaises(bridge.BitcoinRPCStarting):
                bridge.rpc("getblockchaininfo")

    def test_starting_protocol(self):
        payload = {
            "protocol": 1,
            "device_id": "bitcoin_pi_node",
            "node_status": "starting",
            "sensor_count": 0,
            "interval": 60,
        }

        result = protocol.parse_heartbeat(
            "bitcoin_pi_node/bitcoin_pi_node/companion/heartbeat",
            json.dumps(payload),
        )

        self.assertEqual(result["node_status"], "starting")
        self.assertEqual(result["sensor_count"], 0)


if __name__ == "__main__":
    unittest.main()
