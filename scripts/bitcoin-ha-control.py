#!/usr/bin/env python3
"""Optional Home Assistant MQTT lifecycle control for Bitcoin Pi Node."""

import json
import logging
import os
import queue
import signal
import threading
import subprocess
from pathlib import Path

PREFIX = os.environ.get(
    "BITCOIN_HA_PREFIX", "bitcoin_pi_node"
).strip("/")

DEVICE_ID = os.environ.get(
    "BITCOIN_HA_DEVICE_ID", "bitcoin_pi_node"
)

CONTAINER = os.environ.get("BITCOIN_CONTAINER", "bitcoin")

SERVICE = "bitcoin-pi-node.service"
STATE = f"{PREFIX}/control/state"
COMMAND = f"{PREFIX}/control/set"
AVAILABILITY = f"{PREFIX}/control/availability"

LOG = logging.getLogger("bitcoin-ha-control")


def running():
    result = subprocess.run(
        [
            "docker", "inspect",
            "--format", "{{.State.Running}}",
            CONTAINER,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    value = result.stdout.strip()
    if value not in {"true", "false"}:
        raise RuntimeError("Unknown Docker container state")
    return value == "true"


def parse_command(payload, retained=False):
    if retained:
        return None
    if payload == b"ON":
        return "ON"
    if payload == b"OFF":
        return "OFF"
    return None


def service_action(action):
    if action not in {"start", "stop"}:
        raise ValueError("Invalid service action")

    subprocess.run(
        [
            "sudo", "-n", "/usr/bin/systemctl",
            action, SERVICE,
        ],
        check=True,
        timeout=240,
    )


def apply_command(command):
    if command == "ON":
        if not running():
            # Reconcile a stale oneshot systemd state.
            service_action("stop")
            service_action("start")

    elif command == "OFF":
        # Stop through systemd to preserve lifecycle ownership.
        service_action("stop")

        # Handle a container started outside systemd.
        if running():
            subprocess.run(
                ["docker", "stop", "-t", "120", CONTAINER],
                check=True,
                timeout=150,
            )
    else:
        raise ValueError("Invalid command")

    return running()


def discovery():
    prefix = os.environ.get(
        "MQTT_DISCOVERY_PREFIX", "homeassistant"
    ).strip("/")

    topic = f"{prefix}/switch/{DEVICE_ID}/node_control/config"

    config = {
        "name": "Node Control",
        "unique_id": f"{DEVICE_ID}_node_control",
        "command_topic": COMMAND,
        "state_topic": STATE,
        "availability_topic": AVAILABILITY,
        "payload_on": "ON",
        "payload_off": "OFF",
        "state_on": "ON",
        "state_off": "OFF",
        "optimistic": False,
        "retain": False,
        "qos": 1,
        "icon": "mdi:bitcoin",
        "device": {
            "identifiers": [DEVICE_ID],
            "name": "Bitcoin Pi Node",
            "manufacturer": "Community",
            "model": "Bitcoin Core (Docker)",
        },
    }

    return topic, config


def load_password():
    filename = os.environ.get("MQTT_PASSWORD_FILE", "").strip()
    if not filename:
        return None

    path = Path(filename)

    if path.stat().st_mode & 0o077:
        raise ValueError("MQTT password file must be private")

    return path.read_text(encoding="utf-8").strip()


def publish(client, topic, payload):
    info = client.publish(topic, payload, qos=1, retain=True)
    info.wait_for_publish(timeout=10)

    if not info.is_published():
        raise RuntimeError(f"MQTT publication failed: {topic}")


def main():
    import paho.mqtt.client as mqtt
    logging.basicConfig(level=logging.INFO)
    commands = queue.Queue(maxsize=1)
    stopping = threading.Event()
    ready = threading.Event()
    generation = 0
    def shutdown(signum, frame):
        stopping.set()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"{DEVICE_ID}_controller", protocol=mqtt.MQTTv5)
    if os.environ.get("MQTT_USERNAME"):
        client.username_pw_set(os.environ["MQTT_USERNAME"], load_password())
    if os.environ.get("MQTT_TLS", "false").lower() == "true":
        client.tls_set()
    client.reconnect_delay_set(1, 30)
    client.will_set(AVAILABILITY, "offline", qos=1, retain=True)
    def on_connect(client, userdata, flags, reason, properties):
        nonlocal generation
        generation += 1
        ready.clear()
        if reason.is_failure:
            return
        client.publish(AVAILABILITY, "offline", qos=1, retain=True)
        topic, config = discovery()
        client.publish(topic, json.dumps(config), qos=1, retain=True)
        client.subscribe(COMMAND, options=mqtt.SubscribeOptions(
            qos=1, retainAsPublished=True, retainHandling=2))
    def on_subscribe(client, userdata, mid, reasons, properties):
        if reasons and not any(r.is_failure for r in reasons):
            ready.set()
            LOG.info("MQTT controller connected")
        else:
            LOG.error("Command subscription rejected")
    def on_disconnect(client, userdata, flags, reason, properties):
        nonlocal generation
        ready.clear()
        generation += 1
    def on_message(client, userdata, message):
        command = parse_command(message.payload, message.retain)
        if command is None or not ready.is_set() or message.topic != COMMAND:
            return
        try:
            commands.put_nowait((generation, command))
        except queue.Full:
            LOG.warning("Controller busy; command ignored")
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.connect_async(os.environ["MQTT_HOST"], int(os.environ.get("MQTT_PORT", "1883")),
                         keepalive=30, clean_start=True)
    client.loop_start()
    try:
        while not stopping.is_set():
            try:
                pending = commands.get(timeout=5)
            except queue.Empty:
                pending = None
            if stopping.is_set():
                break
            if not ready.is_set() or not client.is_connected():
                continue
            try:
                if pending and pending[0] == generation:
                    LOG.info("Requested node state: %s", pending[1])
                    apply_command(pending[1])
            except Exception:
                LOG.exception("Lifecycle operation failed")
            try:
                publish(client, STATE, "ON" if running() else "OFF")
                publish(client, AVAILABILITY, "online")
            except Exception:
                LOG.exception("State publication failed")
                try:
                    if client.is_connected():
                        publish(client, AVAILABILITY, "offline")
                except Exception:
                    LOG.exception("Availability publication failed")
    finally:
        try:
            if client.is_connected():
                publish(client, AVAILABILITY, "offline")
        finally:
            client.disconnect()
            client.loop_stop()


if __name__ == "__main__":
    main()
