#!/usr/bin/env bash
set -euo pipefail
[[ $EUID != 0 ]] || { echo 'Run as the Bitcoin service account'; exit 1; }
repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
service_user=$(id -un)
python_bin=${BITCOIN_HA_PYTHON:-$repo_dir/.venv/bin/python}
mqtt_env=${BITCOIN_HA_ENV:-/etc/bitcoin-pi-node/ha-mqtt.env}
for path in "$repo_dir" "$python_bin" "$mqtt_env"; do
    [[ $path =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
done
[[ $service_user =~ ^[a-z_][a-z0-9_-]*$ ]] || exit 1
for cmd in sudo docker systemctl visudo install; do command -v "$cmd" >/dev/null; done
[[ -x $python_bin ]]
sudo test -f "$mqtt_env"
"$python_bin" -c 'import paho.mqtt.client as mqtt; assert hasattr(mqtt, "SubscribeOptions")'
[[ $(systemctl show bitcoin-pi-node.service -p LoadState --value) == loaded ]]
unit=$(systemctl cat bitcoin-pi-node.service)
[[ $unit == *ExecStartPre=*check-storage* ]] || { echo 'Storage guard missing'; exit 1; }
[[ $(docker inspect bitcoin --format '{{.HostConfig.RestartPolicy.Name}}') == no ]] || { echo 'Set Docker restart policy to no first'; exit 1; }
[[ $(systemctl show bitcoin-pi-node.service -p WorkingDirectory --value) == "$repo_dir" ]] || { echo 'Run from installed Bitcoin checkout'; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
sed -e "s|@SERVICE_USER@|$service_user|g" -e "s|@REPO_DIR@|$repo_dir|g" -e "s|@PYTHON@|$python_bin|g" -e "s|@MQTT_ENV@|$mqtt_env|g" "$repo_dir/systemd/bitcoin-ha-control.service.template" > "$tmp/bitcoin-ha-control.service"
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl start bitcoin-pi-node.service, /usr/bin/systemctl stop bitcoin-pi-node.service\n' "$service_user" > "$tmp/sudoers"
sudo visudo -cf "$tmp/sudoers"
backup=$(sudo mktemp -d /var/backups/bitcoin-ha-control.XXXXXX)
for path in /etc/sudoers.d/bitcoin-ha-control /etc/systemd/system/bitcoin-ha-control.service /etc/systemd/system/bitcoin-pi-node.service.d/shutdown.conf /usr/local/libexec/bitcoin-pi-node/bitcoin-ha-control.py; do
    if sudo test -e "$path"; then sudo cp -a --parents "$path" "$backup"; fi
done
sudo install -d -m 0755 /usr/local/libexec/bitcoin-pi-node /etc/systemd/system/bitcoin-pi-node.service.d
sudo install -o root -g root -m 0755 "$repo_dir/scripts/bitcoin-ha-control.py" /usr/local/libexec/bitcoin-pi-node/bitcoin-ha-control.py
sudo install -o root -g root -m 0440 "$tmp/sudoers" /etc/sudoers.d/bitcoin-ha-control
sudo install -o root -g root -m 0644 "$tmp/bitcoin-ha-control.service" /etc/systemd/system/bitcoin-ha-control.service
printf '[Service]\nExecStop=\nExecStop=/usr/bin/docker compose stop -t 120\nTimeoutStopSec=180\n' > "$tmp/shutdown.conf"
sudo install -m 0644 "$tmp/shutdown.conf" /etc/systemd/system/bitcoin-pi-node.service.d/shutdown.conf
sudo systemctl daemon-reload
sudo systemd-analyze verify /etc/systemd/system/bitcoin-ha-control.service
echo "Backup: $backup"
echo 'Review MQTT ACLs, then enable or restart bitcoin-ha-control.service explicitly.'
