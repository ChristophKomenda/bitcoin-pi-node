# Bitcoin Pi Node Companion

Experimental native Home Assistant integration for the
existing Bitcoin Pi Node MQTT publisher.

## Requirements

- Home Assistant 2026.6 or newer
- Configured MQTT integration
- Updated Bitcoin Pi Node MQTT publisher
- Working publisher timer
- MQTT ACL allowing the companion heartbeat topic

## Installation

The Bitcoin Pi Node companion is available in the
HACS default catalog.

1. Open HACS in Home Assistant.
2. Search for **Bitcoin Pi Node**.
3. Download the integration and restart Home Assistant.
4. Update the external MQTT publisher.
5. Open **Settings > Devices & services**.
6. Confirm the discovered Bitcoin Pi Node integration.

If the integration is not yet visible, refresh HACS
and check again after catalog synchronization.
Adding this GitHub repository manually as a custom
integration remains an optional fallback.

Manual setup uses BITCOIN_HA_DEVICE_ID from the publisher
configuration. The default is bitcoin_pi_node.

Use a unique device ID and MQTT prefix for each node.

## Additional diagnostics

- Publisher heartbeat connectivity
- Publisher protocol version
- Published telemetry count
- Last heartbeat
- Node operating status

The publisher can remain online while Bitcoin Core is stopped.

Node status values:

- running: a complete telemetry snapshot succeeded
- stopped: the container exited cleanly
- starting: Bitcoin Core RPC reports warmup (-28)
- error: a monitored Docker or RPC operation failed

The heartbeat count is the number of fields in the
published snapshot, not a count of available HA entities.

## MQTT protocol

Topic:

    bitcoin_pi_node/DEVICE_ID/companion/heartbeat

QoS 1, non-retained.

The heartbeat topic uses a dedicated namespace independent
of the legacy BITCOIN_HA_PREFIX setting.

Set BITCOIN_HA_COMPANION_INTERVAL to match the publisher
timer interval if customized. Default: 60 seconds.

Freshness expires after max(180, interval * 4 + 120) seconds.

Retained heartbeat messages are ignored for live freshness.

## Existing entities and controls

The original 21 MQTT monitoring entities remain unchanged.

The optional MQTT lifecycle switch remains the only
Home Assistant control path. The companion is read-only
and never publishes start or stop commands.

No direct RPC exposure, Docker socket access, additional
sudo permissions or systemd changes are required.

## Privacy and security

Use unique MQTT credentials and restricted topic ACLs.
Do not expose MQTT or Bitcoin Core RPC to the internet.

The companion does not collect wallet data or credentials.

## Validation

Experimental integration. Unit and static validation are
provided. HACS installation, runtime discovery, reload,
multiple nodes and offline transitions require live testing.


## Real-world startup validation

December 1, 2026 — Raspberry Pi 5, Bitcoin Core Docker,
Home Assistant Container and Mosquitto.

Observed startup sequence:

- Cleanly stopped node: publisher successful.
- Native companion: all five diagnostic entities working.
- Bitcoin Core startup: RPC error -28 (loading block index).
- Block index and chainstate successfully loaded.
- Bitcoin Core resumed block processing.
- Periodic telemetry publisher recovered successfully.

The starting state handles this expected RPC warmup
without reporting a failed publisher service.

Legacy telemetry remains unavailable until a complete
snapshot succeeds. Real RPC and Docker errors continue
to be reported as failures.

The new starting-state implementation requires
additional runtime validation.
