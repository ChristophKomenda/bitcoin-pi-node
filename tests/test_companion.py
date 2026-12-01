"""Companion protocol and backward compatibility tests."""

import ast
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/bitcoin_pi_node"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


protocol = load("companion_protocol", COMPONENT / "protocol.py")
bridge = load("bitcoin_bridge", ROOT / "scripts/bitcoin-ha-mqtt.py")

TOPIC = "bitcoin_pi_node/bitcoin_pi_node/companion/heartbeat"

DATA = {
    "protocol": 1,
    "device_id": "bitcoin_pi_node",
    "node_status": "running",
    "sensor_count": 21,
    "interval": 60,
}


class CompanionTests(unittest.TestCase):

    def test_running(self):
        result = protocol.parse_heartbeat(TOPIC, json.dumps(DATA))
        self.assertEqual(result["node_status"], "running")
        self.assertEqual(result["sensor_count"], 21)

    def test_stopped(self):
        payload = {**DATA, "node_status": "stopped", "sensor_count": 0}
        result = protocol.parse_heartbeat(TOPIC, json.dumps(payload))
        self.assertEqual(result["node_status"], "stopped")

    def test_error(self):
        payload = {**DATA, "node_status": "error", "sensor_count": 0}
        result = protocol.parse_heartbeat(TOPIC, json.dumps(payload))
        self.assertEqual(result["node_status"], "error")

    def test_invalid_payloads(self):
        for changes in [
            {"protocol": 2},
            {"protocol": True},
            {"device_id": "different"},
            {"node_status": "unknown"},
            {"node_status": "stopped"},
            {"sensor_count": -1},
            {"sensor_count": True},
            {"interval": 0},
        ]:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    protocol.parse_heartbeat(
                        TOPIC, json.dumps({**DATA, **changes})
                    )

    def test_invalid_topic(self):
        with self.assertRaises(ValueError):
            protocol.parse_heartbeat("other/topic", json.dumps(DATA))

    def test_non_retained_heartbeat(self):
        client = Mock()

        with patch.object(bridge, "DEVICE_ID", "bitcoin_pi_node"):
            bridge.companion_heartbeat(client, "running", 21)

        args, kwargs = client.publish.call_args
        self.assertEqual(args[0], TOPIC)
        self.assertFalse(kwargs["retain"])
        self.assertEqual(kwargs["qos"], 1)
        self.assertEqual(json.loads(args[1])["sensor_count"], 21)

    def test_heartbeat_failure_is_isolated(self):
        client = Mock()
        client.publish.side_effect = RuntimeError("MQTT unavailable")
        bridge.companion_heartbeat(client, "error", 0)

    def test_legacy_discovery_unchanged(self):
        self.assertEqual(len(list(bridge.configs())), 21)

    def test_event_loop_callbacks(self):
        tree = ast.parse((COMPONENT / "__init__.py").read_text())

        required = {
            "notify", "expire", "cancel_timer", "receive_heartbeat"
        }

        found = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in required:
                self.assertTrue(any(
                    isinstance(d, ast.Name) and d.id == "callback"
                    for d in node.decorator_list
                ))
                found.add(node.name)

        self.assertEqual(found, required)


if __name__ == "__main__":
    unittest.main()
