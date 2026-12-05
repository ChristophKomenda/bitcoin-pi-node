#!/usr/bin/env python3
"""Read-only Bitcoin Core telemetry for Home Assistant MQTT Discovery.

Optional host-side publisher; does not publish RPC or manage Bitcoin Core lifecycle.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PREFIX = os.environ.get('BITCOIN_HA_PREFIX', 'bitcoin_pi_node').strip('/')
DEVICE_ID = os.environ.get('BITCOIN_HA_DEVICE_ID', 'bitcoin_pi_node')
CONTAINER = os.environ.get('BITCOIN_CONTAINER', 'bitcoin')
STATE_TOPIC = f'{PREFIX}/state'
AVAILABILITY_TOPIC = f'{PREFIX}/availability'

# Original names and identifiers deliberately preserved for existing HA entities.
SENSORS = {
    'blocks': ('Block Height', 'blocks', None, None),
    'headers': ('Header Height', 'headers', None, None),
    'verification_progress': ('Verification Progress', 'verification_progress', '%', 'measurement'),
    'peers': ('Connected Peers', 'peers', None, 'measurement'),
    'inbound': ('Inbound Peers', 'inbound', None, 'measurement'),
    'outbound': ('Outbound Peers', 'outbound', None, 'measurement'),
    'disk_gib': ('Blockchain Data Size', 'disk_gib', 'GiB', 'measurement'),
    'prune_height': ('Prune Height', 'prune_height', None, None),
    'chain': ('Chain', 'chain', None, None),
    'version': ('Bitcoin Core Version', 'version', None, None),
    'uptime_seconds': ('Node Uptime', 'uptime_seconds', 's', 'measurement'),
    'bytes_received_gib': ('Network Received', 'bytes_received_gib', 'GiB', 'total_increasing'),
    'bytes_sent_gib': ('Network Sent', 'bytes_sent_gib', 'GiB', 'total_increasing'),
    'storage_free_gib': ('Storage Free', 'storage_free_gib', 'GiB', 'measurement'),
    'sync_stalled_minutes': ('Sync Stall Duration', 'sync_stalled_minutes', 'min', 'measurement'),
}
BINARY_SENSORS = {
    'initial_download': ('Initial Block Download', 'initial_download'),
    'pruned': ('Pruning Enabled', 'pruned'),
    'synchronized': ('Synchronized', 'synchronized'),
    'low_storage': ('Low Storage', 'low_storage'),
    'no_peers': ('No Peers', 'no_peers'),
    'sync_stalled': ('Sync Stalled', 'sync_stalled'),
}



INTELLIGENCE_SENSORS = {
    "intelligence_health": "Node Health",
    "intelligence_sync": "Synchronization Status",
    "intelligence_backlog": "Block Backlog",
    "intelligence_peers": "Peer Health",
    "intelligence_evidence": "Diagnostic Evidence",
    "intelligence_action": "Recommended Action",
}



SYNC_INTELLIGENCE_SENSORS = {
    "intelligence_block_rate": "Observed Block Rate",
    "intelligence_observation_minutes": "Sync Observation Duration",
    "intelligence_backlog_trend": "Observed Backlog Trend",
    "intelligence_progress_trend": "Sync Progress Trend",
    "intelligence_adaptive_stall": "Adaptive Stall Assessment",
    "intelligence_observation_quality": "Sync Observation Quality",
}

INTELLIGENCE_SENSORS.update(SYNC_INTELLIGENCE_SENSORS)



def observation_continuous(previous, state, now, max_gap):
    """Require consecutive compatible node observations."""
    import math

    if not isinstance(previous, dict):
        return False

    before = previous.get("observed_at")
    uptime_before = previous.get("uptime")
    uptime_now = state.get("uptime_seconds")

    if not (
        type(before) in (float, int)
        and abs(before) <= 1e15
        and math.isfinite(before)
        and type(now) in (float, int)
        and abs(now) <= 1e15
        and math.isfinite(now)
        and type(uptime_before) is int
        and type(uptime_now) is int
        and uptime_before >= 0
        and uptime_now >= 0
        and previous.get("chain") == state.get("chain")
        and previous.get("ibd")
            is state.get("initial_download")
    ):
        return False

    elapsed = now - before
    uptime_delta = uptime_now - uptime_before

    if not 0 < elapsed <= max_gap:
        return False

    if uptime_delta < 0:
        return False

    # Permit measurement jitter but reject substantial
    # disagreement between elapsed time and node uptime.
    tolerance = max(10, elapsed * 0.25)

    return abs(uptime_delta - elapsed) <= tolerance


def evaluate_sync_intelligence(
    state,
    previous,
    now,
    max_gap=300,
):
    """Assess synchronization using consecutive observations."""
    import math

    def valid_number(value):
        return (
            type(value) in (int, float)
            and abs(value) <= 1e15
            and math.isfinite(value)
        )

    def valid_count(value):
        return (
            type(value) is int
            and 0 <= value <= 10**12
        )

    result = {
        "intelligence_block_rate": None,
        "intelligence_observation_minutes": None,
        "intelligence_backlog_trend": "unknown",
        "intelligence_progress_trend": "unknown",
        "intelligence_adaptive_stall": "unknown",
        "intelligence_observation_quality": "unknown",
    }

    blocks = state.get("blocks")
    headers = state.get("headers")
    uptime = state.get("uptime_seconds")
    chain = state.get("chain")
    ibd = state.get("initial_download")

    if not (
        valid_count(blocks)
        and valid_count(headers)
        and headers >= blocks
        and valid_count(uptime)
        and isinstance(chain, str)
        and bool(chain)
        and type(ibd) is bool
        and valid_number(now)
        and valid_number(max_gap)
        and max_gap > 0
    ):
        return result, {}

    current = {
        "blocks": blocks,
        "headers": headers,
        "uptime": uptime,
        "chain": chain,
        "ibd": ibd,
        "observed_at": now,
        "started_at": now,
        "started_blocks": blocks,
        "last_advance": now,
        "advance_interval": None,
        "advance_samples": 0,
    }

    result["intelligence_observation_quality"] = "learning"
    result["intelligence_observation_minutes"] = 0

    if not ibd:
        result["intelligence_adaptive_stall"] = "not_applicable"

    if not isinstance(previous, dict):
        return result, current

    old_time = previous.get("observed_at")
    old_blocks = previous.get("blocks")
    old_headers = previous.get("headers")
    old_uptime = previous.get("uptime")
    started_at = previous.get("started_at")
    started_blocks = previous.get("started_blocks")
    last_advance = previous.get("last_advance")
    old_interval = previous.get("advance_interval")
    old_samples = previous.get("advance_samples", 0)

    valid_previous = (
        valid_number(old_time)
        and valid_count(old_blocks)
        and valid_count(old_headers)
        and old_headers >= old_blocks
        and valid_count(old_uptime)
        and valid_number(started_at)
        and valid_count(started_blocks)
        and valid_number(last_advance)
        and valid_count(old_samples)
        and started_blocks <= old_blocks
        and started_at <= last_advance <= old_time
        and (
            old_interval is None
            or (
                valid_number(old_interval)
                and old_interval > 0
            )
        )
    )

    if not valid_previous:
        return result, current

    elapsed = now - old_time

    if (
        not observation_continuous(
            previous, state, now, max_gap
        )
    ):
        return result, current

    # Height regression may reflect a reorganization.
    # It is not proof of corruption or a node failure.
    if blocks < old_blocks or headers < old_headers:
        result["intelligence_progress_trend"] = "height_regression"
        return result, current

    current["started_at"] = started_at
    current["started_blocks"] = started_blocks
    current["last_advance"] = last_advance
    current["advance_interval"] = old_interval
    current["advance_samples"] = old_samples

    duration = now - started_at
    result["intelligence_observation_minutes"] = round(
        duration / 60, 2
    )

    if duration >= 300:
        result["intelligence_block_rate"] = round(
            (blocks - started_blocks) * 3600 / duration,
            2,
        )
        result["intelligence_observation_quality"] = "observed"

    old_backlog = old_headers - old_blocks
    backlog = headers - blocks

    if backlog < old_backlog:
        result["intelligence_backlog_trend"] = "decreasing"
    elif backlog > old_backlog:
        result["intelligence_backlog_trend"] = "increasing"
    else:
        result["intelligence_backlog_trend"] = "stable"

    if blocks > old_blocks:
        result["intelligence_progress_trend"] = "progressing"

        observed_interval = now - last_advance

        # A long observed stall must not become
        # the new normal block advancement interval.
        existing_threshold = (
            max(
                900,
                min(7200, old_interval * 4),
                max_gap * 2,
            )
            if old_interval is not None
            else 900
        )

        if observed_interval < existing_threshold:
            if old_interval is None:
                current["advance_interval"] = observed_interval
            else:
                current["advance_interval"] = (
                    0.75 * old_interval
                    + 0.25 * observed_interval
                )

            current["advance_samples"] += 1
        current["last_advance"] = now

    else:
        result["intelligence_progress_trend"] = (
            "no_advance_observed"
        )

    if not ibd:
        result["intelligence_adaptive_stall"] = "not_applicable"

    elif (
        current["advance_samples"] < 3
        or current["advance_interval"] is None
    ):
        result["intelligence_adaptive_stall"] = "learning"

    else:
        # Advisory heuristic, not a diagnosis of a fault.
        threshold = max(
            900,
            min(7200, current["advance_interval"] * 4),
            max_gap * 2,
        )

        stalled = (
            now - current["last_advance"]
            >= threshold
        )

        result["intelligence_adaptive_stall"] = (
            "unusual_stall_observed"
            if stalled
            else "no_unusual_stall_observed"
        )

    return result, current



HISTORY_SENSORS = {
    "intelligence_history_quality": "Historical Observation Quality",
    "intelligence_history_samples": "Historical Observation Count",
    "intelligence_rpc_collection_ms": "RPC Collection Duration",
    "intelligence_rpc_baseline_ms": "RPC Collection Baseline",
    "intelligence_rpc_assessment": "RPC Performance Assessment",
    "intelligence_peer_connected_pct": "Observed Peer Connectivity",
    "intelligence_recoveries": "Observed Health Recoveries",
}

INTELLIGENCE_SENSORS.update(HISTORY_SENSORS)


def history_defaults(quality="disabled"):
    return {
        "intelligence_history_quality": quality,
        "intelligence_history_samples": None,
        "intelligence_rpc_collection_ms": None,
        "intelligence_rpc_baseline_ms": None,
        "intelligence_rpc_assessment": "unknown",
        "intelligence_peer_connected_pct": None,
        "intelligence_recoveries": None,
    }



def prepare_history_file(path):
    """Prepare a private regular database in a trusted directory."""
    import os
    import stat

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )

    directory = path.parent.stat()

    if (
        directory.st_uid != os.geteuid()
        or directory.st_mode & 0o022
    ):
        raise OSError("Untrusted history directory")

    # Reject unexpected SQLite sidecar file types.
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(path) + suffix)

        try:
            info = sidecar.lstat()
        except FileNotFoundError:
            continue

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise OSError("Unsafe SQLite sidecar")

    fd = os.open(
        path,
        os.O_CREAT
        | os.O_RDWR
        | os.O_NOFOLLOW
        | os.O_NONBLOCK,
        0o600,
    )

    try:
        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise OSError("Unsafe history database")

        os.fchmod(fd, 0o600)

    finally:
        os.close(fd)


def record_history(
    path,
    identity,
    state,
    now,
    collection_ms,
    retention_days=7,
    max_samples=50000,
):
    """Persist bounded observations and derive advisory metrics."""
    import math
    import sqlite3
    import statistics

    result = history_defaults("unknown")

    def valid_number(value):
        return (
            type(value) in (int, float)
            and abs(value) <= 1e15
            and math.isfinite(value)
        )

    def valid_count(value):
        return (
            type(value) is int
            and 0 <= value <= 10**12
        )

    if not (
        isinstance(identity, str)
        and 1 <= len(identity) <= 128
        and valid_number(now)
        and now >= 0
        and valid_number(collection_ms)
        and collection_ms >= 0
        and type(retention_days) is int
        and 1 <= retention_days <= 30
        and type(max_samples) is int
        and 60 <= max_samples <= 50000
    ):
        return result

    chain = state.get("chain")
    blocks = state.get("blocks")
    peers = state.get("peers")
    health = state.get("intelligence_health")
    ibd = state.get("initial_download")

    if not (
        isinstance(chain, str)
        and 1 <= len(chain) <= 32
        and valid_count(blocks)
        and valid_count(peers)
        and type(ibd) is bool
        and health in (
            "attention",
            "syncing",
            "unknown",
            "no_issue_observed",
        )
    ):
        return result

    storage = state.get("storage_free_gib")

    if not valid_number(storage) or storage < 0:
        storage = None

    path = Path(path)
    connection = None

    try:
        path.parent.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )

        prepare_history_file(path)

        connection = sqlite3.connect(
            path,
            timeout=2,
        )

        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS node_observations_v1 (
                    identity TEXT NOT NULL,
                    chain TEXT NOT NULL,
                    observed_at REAL NOT NULL,
                    blocks INTEGER NOT NULL,
                    peers INTEGER NOT NULL,
                    health TEXT NOT NULL,
                    ibd INTEGER NOT NULL,
                    collection_ms REAL NOT NULL,
                    storage_free_gib REAL,
                    recovery INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (
                        identity, chain, observed_at
                    )
                )
            """)

            connection.execute("""
                DELETE FROM node_observations_v1
                WHERE observed_at < ?
            """, (now - retention_days * 86400,))

            previous = connection.execute("""
                SELECT observed_at, health
                FROM node_observations_v1
                WHERE identity = ?
                  AND chain = ?
                ORDER BY observed_at DESC
                LIMIT 1
            """, (identity, chain)).fetchone()

            if previous is not None and now < previous[0]:
                return history_defaults("unknown")

            # Do not infer recovery after a long gap,
            # clock regression or duplicate observation.
            recovery = int(
                previous is not None
                and 0 < now - previous[0] <= 300
                and previous[1] == "attention"
                and health in (
                    "syncing",
                    "no_issue_observed",
                )
            )

            # The baseline excludes the current sample.
            baseline_values = connection.execute("""
                SELECT collection_ms
                FROM node_observations_v1
                WHERE identity = ?
                  AND chain = ?
                  AND ibd = ?
                  AND observed_at >= ?
                  AND observed_at < ?
                ORDER BY observed_at DESC
                LIMIT 120
            """, (
                identity,
                chain,
                int(ibd),
                now - 86400,
                now,
            )).fetchall()

            connection.execute("""
                INSERT OR IGNORE INTO node_observations_v1 (
                    identity,
                    chain,
                    observed_at,
                    blocks,
                    peers,
                    health,
                    ibd,
                    collection_ms,
                    storage_free_gib,
                    recovery
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                identity,
                chain,
                now,
                blocks,
                peers,
                health,
                int(ibd),
                collection_ms,
                storage,
                recovery,
            ))

            # Bound total database rows.
            connection.execute("""
                DELETE FROM node_observations_v1
                WHERE rowid IN (
                    SELECT rowid
                    FROM node_observations_v1
                    ORDER BY observed_at DESC, rowid DESC
                    LIMIT -1 OFFSET ?
                )
            """, (max_samples,))

            aggregate = connection.execute("""
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN peers > 0 THEN 1 ELSE 0 END),
                    SUM(recovery)
                FROM node_observations_v1
                WHERE identity = ?
                  AND chain = ?
                  AND observed_at >= ?
                  AND observed_at <= ?
            """, (
                identity,
                chain,
                now - 86400,
                now,
            )).fetchone()

        samples, connected, recoveries = aggregate

        result.update({
            "intelligence_history_quality": "learning",
            "intelligence_history_samples": samples,
            "intelligence_rpc_collection_ms": round(
                collection_ms, 2
            ),
            "intelligence_rpc_assessment": "learning",
            "intelligence_peer_connected_pct": (
                round(connected * 100 / samples, 2)
                if samples else None
            ),
            "intelligence_recoveries": recoveries or 0,
        })

        if len(baseline_values) >= 20:
            baseline = statistics.median(
                item[0] for item in baseline_values
            )

            result["intelligence_history_quality"] = (
                "baseline_ready"
            )

            result["intelligence_rpc_baseline_ms"] = round(
                baseline, 2
            )

            threshold = max(
                baseline * 3,
                baseline + 250,
            )

            result["intelligence_rpc_assessment"] = (
                "elevated_duration"
                if collection_ms > threshold
                else "within_baseline"
            )

        return result

    except (sqlite3.Error, OSError):
        # Optional history must not interrupt telemetry.
        return history_defaults("unavailable")

    finally:
        if connection is not None:
            connection.close()


def evaluate_intelligence(state, *, local_storage=False):
    """Evaluate observed telemetry without inferring root causes."""
    blocks = state.get("blocks")
    headers = state.get("headers")
    peers = state.get("peers")
    ibd = state.get("initial_download")

    def valid_count(value):
        return type(value) is int and value >= 0

    backlog = None
    if valid_count(blocks) and valid_count(headers):
        if headers >= blocks:
            backlog = headers - blocks

    if backlog is None or type(ibd) is not bool:
        sync = "unknown"
    elif ibd and state.get("sync_stalled") is True:
        sync = "observed_stall"
    elif ibd:
        sync = "initial_sync"
    elif state.get("synchronized") is True:
        sync = "synchronized"
    else:
        sync = "catching_up"

    if not valid_count(peers):
        peer_health = "unknown"
    elif peers == 0:
        peer_health = "disconnected"
    else:
        peer_health = "connected"

    evidence = [
        f"sync={sync}",
        f"peers={peer_health}",
    ]

    storage_low = False
    storage_unknown = False

    if local_storage:
        storage = state.get("low_storage")

        if storage is True:
            storage_low = True
            evidence.append("storage=low")
        elif storage is False:
            evidence.append("storage=within_threshold")
        else:
            storage_unknown = True
            evidence.append("storage=unknown")

    if storage_low:
        health = "attention"
        action = "Review available node storage."

    elif peer_health == "disconnected":
        health = "attention"
        action = "Review node connectivity and peer settings."

    elif sync == "observed_stall":
        health = "attention"
        action = "Review sync progress, resources and connectivity."

    elif (
        sync == "unknown"
        or peer_health == "unknown"
        or storage_unknown
    ):
        health = "unknown"
        action = "Verify missing or inconsistent telemetry."

    elif sync in ("initial_sync", "catching_up"):
        health = "syncing"
        action = "Observe synchronization progress."

    else:
        health = "no_issue_observed"
        action = "No immediate action indicated by current telemetry."

    return {
        "intelligence_health": health,
        "intelligence_sync": sync,
        "intelligence_backlog": backlog,
        "intelligence_peers": peer_health,
        "intelligence_evidence": "; ".join(evidence),
        "intelligence_action": action,
    }


def intelligence_configs(
    discovery_prefix,
    device_id,
    device,
    state_topic,
    availability_topic,
    expiry,
):
    """Create additive MQTT Discovery entities."""
    for key, name in INTELLIGENCE_SENSORS.items():
        template = (
            "{{ value_json."
            + key
            + " if value_json."
            + key
            + " is defined and value_json."
            + key
            + " is not none else 'unknown' }}"
        )

        config = {
            "name": name,
            "unique_id": f"{device_id}_{key}",
            "state_topic": state_topic,
            "availability_topic": availability_topic,
            "value_template": template,
            "expire_after": expiry,
            "device": device,
            "entity_category": "diagnostic",
        }

        topic = (
            f"{discovery_prefix}/sensor/"
            f"{device_id}/{key}/config"
        )

        if key == "intelligence_block_rate":
            config["unit_of_measurement"] = "blocks/h"
            config["state_class"] = "measurement"

        if key == "intelligence_observation_minutes":
            config["unit_of_measurement"] = "min"
            config["state_class"] = "measurement"

        history_units = {
            "intelligence_rpc_collection_ms": "ms",
            "intelligence_rpc_baseline_ms": "ms",
            "intelligence_peer_connected_pct": "%",
        }

        if key in history_units:
            config["unit_of_measurement"] = history_units[key]
            config["state_class"] = "measurement"

        yield topic, config


def container_stopped_cleanly():
    """Recognize a cleanly exited container without masking Docker errors."""
    result = subprocess.run(
        ['docker', 'inspect', '--type', 'container',
         '--format', '{{json .State}}', CONTAINER],
        capture_output=True, text=True, check=True, timeout=20,
    )
    state = json.loads(result.stdout)
    return (
        state['Status'] == 'exited'
        and state['ExitCode'] == 0
        and not state.get('OOMKilled', False)
        and not state.get('Error')
    )



class BitcoinRPCStarting(RuntimeError):
    """Bitcoin Core RPC is warming up."""


def is_rpc_warmup(exc):
    """Recognize the explicit Bitcoin Core RPC warmup code."""
    import re

    return (
        isinstance(exc, subprocess.CalledProcessError)
        and exc.returncode == 28
        and isinstance(exc.stderr, str)
        and bool(re.search(
            r"(?m)^error code:\s*-28\s*$",
            exc.stderr,
        ))
    )


def rpc(method):
    try:
        result = subprocess.run(
            ['docker', 'exec', CONTAINER, 'bitcoin-cli', '-datadir=/home/bitcoin/.bitcoin', method],
            capture_output=True, text=True, check=True, timeout=20,
        )
    except subprocess.CalledProcessError as exc:
        if is_rpc_warmup(exc):
            raise BitcoinRPCStarting(
                'Bitcoin Core RPC warming up'
            ) from exc
        raise

    return json.loads(result.stdout)


def positive_int_env(name, default):
    value = int(os.environ.get(name, str(default)))
    if value <= 0:
        raise ValueError(f'{name} must be a positive integer')
    return value


def state_path():
    return Path(os.environ.get('BITCOIN_HA_CACHE_FILE', str(Path.home() / '.cache/bitcoin-pi-node/ha-telemetry.json')))


def read_cache(path):
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            return {}
        return raw
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def write_cache(path, data):
    """Atomically replace cache using a private unique file."""
    import tempfile

    path.parent.mkdir(
        mode=0o700,
        parents=True,
        exist_ok=True,
    )

    fd, filename = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=path.parent,
    )

    temp = Path(filename)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temp, path)

    finally:
        temp.unlink(missing_ok=True)


def invalidate_observation_cache():
    """Reset continuity without disrupting failure reporting."""
    try:
        write_cache(state_path(), {})
    except OSError:
        print(
            "Observation cache reset unavailable",
            file=sys.stderr,
        )


def storage_free_gib():
    """Monitor actual configured Bitcoin storage, not an absent mount/fallback root disk."""
    location = Path(os.environ.get('BITCOIN_DATA_DIR', '/srv/bitcoin'))
    if not location.is_mount():
        return None
    stat = os.statvfs(location)
    return round(stat.f_bavail * stat.f_frsize / (1024 ** 3), 3)


def build_snapshot(chain, net, totals, uptime, free_gib, old_cache, now):
    blocks, headers = int(chain['blocks']), int(chain['headers'])
    ibd = bool(chain['initialblockdownload'])
    synchronized = not ibd and blocks > 0 and 0 <= headers - blocks <= 1
    state = {
        'blocks': blocks, 'headers': headers,
        'verification_progress': round(float(chain['verificationprogress']) * 100, 4),
        'peers': int(net.get('connections', 0)),
        'inbound': int(net.get('connections_in', 0)),
        'outbound': int(net.get('connections_out', 0)),
        'disk_gib': round(int(chain.get('size_on_disk', 0)) / 1024 ** 3, 3),
        'prune_height': int(chain.get('pruneheight', 0)),
        'chain': str(chain['chain']),
        'version': str(net.get('subversion', 'unknown')),
        'initial_download': ibd,
        'pruned': bool(chain.get('pruned', False)),
        'synchronized': synchronized,
        'uptime_seconds': int(uptime),
        'bytes_received_gib': round(int(totals['totalbytesrecv']) / 1024 ** 3, 4),
        'bytes_sent_gib': round(int(totals['totalbytessent']) / 1024 ** 3, 4),
        'no_peers': int(net.get('connections', 0)) == 0,
    }
    state['storage_free_gib'] = free_gib
    state['low_storage'] = (free_gib < positive_int_env('BITCOIN_HA_STORAGE_WARN_GIB', 5)
                            if free_gib is not None else None)

    # Stall alarms only apply during initial sync. Progress means validated block
    # height increased; known headers may keep advancing while validation is stuck.
    previous_height = old_cache.get('blocks')
    last_advance = old_cache.get('last_advance', now)
    try:
        last_advance = float(last_advance)
    except (TypeError, ValueError):
        last_advance = now
    interval = positive_int_env(
        "BITCOIN_HA_COMPANION_INTERVAL", 60
    )

    if (
        previous_height != blocks
        or not ibd
        or not observation_continuous(
            old_cache.get("sync_intelligence", {}),
            state,
            now,
            max(300, interval * 3),
        )
        or not (
            __import__("math").isfinite(last_advance)
            and last_advance <= now
        )
    ):
        last_advance = now
    duration = max(0, (now - last_advance) / 60) if ibd else 0
    state['sync_stalled_minutes'] = round(duration, 1)
    state['sync_stalled'] = ibd and duration >= positive_int_env('BITCOIN_HA_STALL_WARN_MINUTES', 30)
    cache = {'blocks': blocks, 'last_advance': last_advance}
    state.update(evaluate_intelligence(state, local_storage=True))
    interval = positive_int_env(
        "BITCOIN_HA_COMPANION_INTERVAL", 60
    )

    sync_state, sync_cache = evaluate_sync_intelligence(
        state,
        old_cache.get("sync_intelligence", {}),
        now,
        max_gap=max(300, interval * 3),
    )

    state.update(sync_state)
    cache["sync_intelligence"] = sync_cache

    return state, cache


def snapshot():
    collection_started = time.monotonic()
    chain = rpc('getblockchaininfo')
    net = rpc('getnetworkinfo')
    totals = rpc('getnettotals')
    uptime = rpc('uptime')
    collection_ms = (
        time.monotonic() - collection_started
    ) * 1000

    free = storage_free_gib()
    path = state_path()
    state, cache = build_snapshot(chain, net, totals, uptime, free, read_cache(path), time.time())
    write_cache(path, cache)

    history = history_defaults()

    if os.environ.get(
        "BITCOIN_HA_HISTORY_ENABLED", "false"
    ).lower() == "true":
        history_path = path.with_name(
            "node-intelligence-history.sqlite3"
        )

        history = record_history(
            history_path,
            DEVICE_ID,
            state,
            time.time(),
            collection_ms,
        )

    state.update(history)
    return state


def configs(*, intelligence=False):
    discovery_prefix = os.environ.get('MQTT_DISCOVERY_PREFIX', 'homeassistant').strip('/')
    device = {'identifiers': [DEVICE_ID], 'name': 'Bitcoin Pi Node',
              'manufacturer': 'Community', 'model': 'Bitcoin Core (Docker)'}
    # Missing periodic publications make sensors unavailable even if broker
    # retains the previous online status. Timer period default is ~60 seconds.
    expiry = positive_int_env('BITCOIN_HA_EXPIRE_AFTER', 300)
    for key, (name, field, unit, state_class) in SENSORS.items():
        config = {'name': name, 'unique_id': f'{DEVICE_ID}_{key}',
                  'state_topic': STATE_TOPIC,
                  'value_template': '{{ value_json.' + field + ' }}',
                  'availability_topic': AVAILABILITY_TOPIC,
                  'expire_after': expiry,
                  'device': device}
        if unit:
            config['unit_of_measurement'] = unit
        if state_class:
            config['state_class'] = state_class
        if key == 'uptime_seconds':
            config['device_class'] = 'duration'
        yield f'{discovery_prefix}/sensor/{DEVICE_ID}/{key}/config', config
    for key, (name, field) in BINARY_SENSORS.items():
        template = ("{{ 'ON' if value_json.low_storage == true else 'OFF' if value_json.low_storage == false else 'unknown' }}"
                    if key == 'low_storage' else
                    "{{ 'ON' if value_json." + field + " else 'OFF' }}")
        config = {'name': name, 'unique_id': f'{DEVICE_ID}_{key}',
                  'state_topic': STATE_TOPIC,
                  'value_template': template,
                  'payload_on': 'ON', 'payload_off': 'OFF',
                  'availability_topic': AVAILABILITY_TOPIC,
                  'expire_after': expiry,
                  'device': device}
        if key in {'low_storage', 'no_peers', 'sync_stalled'}:
            config['device_class'] = 'problem'
        yield f'{discovery_prefix}/binary_sensor/{DEVICE_ID}/{key}/config', config


    if intelligence:
        yield from intelligence_configs(
            discovery_prefix,
            DEVICE_ID,
            device,
            STATE_TOPIC,
            AVAILABILITY_TOPIC,
            expiry,
        )


def load_password():
    filename = os.environ.get('MQTT_PASSWORD_FILE', '').strip()
    if filename:
        path = Path(filename)
        if path.stat().st_mode & 0o077:
            raise ValueError('MQTT_PASSWORD_FILE must not be accessible by group/others (chmod 600)')
        return path.read_text(encoding='utf-8').strip()
    return None


def send(client, topic, payload):
    info = client.publish(topic, payload, qos=1, retain=True)
    info.wait_for_publish(timeout=10)
    if not info.is_published():
        raise RuntimeError(f'MQTT publication failed: {topic}')



def companion_heartbeat(client, status, count):
    """Publish optional non-retained publisher diagnostics."""
    try:
        import re

        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", DEVICE_ID):
            raise ValueError("Invalid companion device ID")

        interval = positive_int_env(
            "BITCOIN_HA_COMPANION_INTERVAL", 60
        )

        if not 15 <= interval <= 86400:
            raise ValueError("Invalid companion interval")

        payload = {
            "protocol": 1,
            "device_id": DEVICE_ID,
            "node_status": status,
            "sensor_count": count,
            "interval": interval,
        }

        topic = (
            f"bitcoin_pi_node/{DEVICE_ID}"
            "/companion/heartbeat"
        )

        info = client.publish(
            topic,
            json.dumps(payload, separators=(",", ":")),
            qos=1,
            retain=False,
        )

        info.wait_for_publish(timeout=5)

        if not info.is_published():
            raise RuntimeError("Heartbeat not acknowledged")

    except Exception as exc:
        # Companion failure must not break legacy telemetry.
        print(
            f"Companion heartbeat failed: {exc}",
            file=sys.stderr,
        )


def main():
    import paho.mqtt.client as mqtt
    if not PREFIX or not DEVICE_ID:
        raise ValueError('BITCOIN_HA_PREFIX and BITCOIN_HA_DEVICE_ID cannot be blank')
    host = os.environ.get('MQTT_HOST')
    if not host:
        raise ValueError('MQTT_HOST is required')
    port = int(os.environ.get('MQTT_PORT', '1883'))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'{DEVICE_ID}_publisher')
    username = os.environ.get('MQTT_USERNAME', '')
    password = load_password()
    if username:
        client.username_pw_set(username, password)
    if os.environ.get('MQTT_TLS', 'false').lower() == 'true':
        client.tls_set()
    client.connect(host, port, keepalive=30)
    client.loop_start()
    try:
        for topic, config in configs(intelligence=True):
            send(client, topic, json.dumps(config, separators=(',', ':')))
        try:
            if container_stopped_cleanly():
                invalidate_observation_cache()
                send(client, AVAILABILITY_TOPIC, 'offline')
                companion_heartbeat(client, 'stopped', 0)
                print('Bitcoin Core is cleanly stopped')
                return 0
            state = snapshot()
            payload = json.dumps(
                state,
                separators=(",", ":"),
                allow_nan=False,
            )
        except BitcoinRPCStarting:
            invalidate_observation_cache()
            send(client, AVAILABILITY_TOPIC, 'offline')
            companion_heartbeat(client, 'starting', 0)
            print('Bitcoin Core RPC is warming up')
            return 0
        except (subprocess.SubprocessError, ValueError, KeyError, OSError, TypeError) as exc:
            invalidate_observation_cache()
            send(client, AVAILABILITY_TOPIC, 'offline')
            companion_heartbeat(client, 'error', 0)
            print(f'Bitcoin Core unavailable: {exc}', file=sys.stderr)
            return 1
        send(client, STATE_TOPIC, payload)
        send(client, AVAILABILITY_TOPIC, 'online')
        companion_heartbeat(client, 'running', len(state))
        return 0
    finally:
        client.disconnect()
        client.loop_stop()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print(f'MQTT monitoring failed: {exc}', file=sys.stderr)
        sys.exit(1)
