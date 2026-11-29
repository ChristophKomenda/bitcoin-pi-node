# Optional Home Assistant lifecycle control

Manual ON/OFF control uses the existing UUID-guarded systemd service. The switch reports actual Docker state, with availability separate from RPC telemetry. No WAN automation is included.

## Requirements and installation

Use the installed Bitcoin checkout, existing guarded systemd unit, Docker restart policy `no`, Python with `paho-mqtt>=2,<3`, existing MQTT environment file and an MQTT 5 broker. Review broker ACLs first. Run as the trusted Bitcoin host service account:

```bash
bash scripts/install-ha-control.sh
sudo systemctl enable --now bitcoin-ha-control.service
```

The installer does not start Bitcoin or restart an already running controller. For upgrades explicitly restart the controller after review. Optional overrides: `BITCOIN_HA_PYTHON`, `BITCOIN_HA_ENV`. Home Assistant discovers Node Control on the existing device.

## MQTT security

Example ACL fragment (merge with existing ACLs; do not replace them):

```text
user bitcoin_controller
topic read bitcoin_pi_node/control/set
topic write bitcoin_pi_node/control/state
topic write bitcoin_pi_node/control/availability
topic write homeassistant/switch/bitcoin_pi_node/node_control/config

user homeassistant
topic write bitcoin_pi_node/control/set
topic read bitcoin_pi_node/control/#
topic read homeassistant/#
```

Use authenticated clients, TLS on untrusted networks and no anonymous or broad command writes. Adjust topics to configured prefixes and IDs. If sharing telemetry credentials preserve telemetry permissions. Only exact ON/OFF commands are accepted. MQTT 5 suppresses stored retained commands and preserves the retain flag for live messages. Commands are serialized; one pending command is allowed, further commands are rejected. Pending commands from old connections are discarded. The controller does not expose RPC or Docker sockets to HA. Docker access on the host is root-equivalent; restricted sudo commands are not a complete privilege boundary. Protect the host checkout and credentials.

## Shutdown and boot behavior

Compose and systemd allow 120 seconds for graceful shutdown; systemd timeout is 180 seconds. This is not a guarantee under all storage loads. The storage guard remains intact. The controller never starts Bitcoin automatically, but an enabled Bitcoin systemd service can start it at reboot. To prevent that, run `sudo systemctl disable bitcoin-pi-node.service` (manual starts remain possible).

## Verification

```bash
sudo journalctl -fu bitcoin-ha-control.service
# After switching OFF in Home Assistant:
docker inspect bitcoin --format 'Running={{.State.Running}} ExitCode={{.State.ExitCode}}'
docker logs --tail 30 bitcoin
```

Expect Running=false, ExitCode=0 and Shutdown done. Disable control with `sudo systemctl disable --now bitcoin-ha-control.service`; remove its sudoers rule and clear its retained discovery topic using an authorized MQTT client. The installer prints a backup directory for restoring prior files. Stopping the controller does not stop Bitcoin.

## Hardware validation

On 2026-11-29 the initial controller was tested on Raspberry Pi 5, Debian 13, Bitcoin Core 31.1, Docker, Mosquitto and Home Assistant. Discovery, ON/OFF and stale oneshot reconciliation succeeded. Initial stop returned 137; after extending the timeout, a repeat returned 0, OOMKilled=false and Shutdown done during initial synchronization. The revised MQTT 5 controller, broker ACL behavior and portable installer still require live regression tests.
