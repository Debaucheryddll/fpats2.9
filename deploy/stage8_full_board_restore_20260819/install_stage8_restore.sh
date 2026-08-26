#!/usr/bin/env bash

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run this installer as root." >&2
    exit 1
fi

BUNDLE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PAYLOAD_DIR="$BUNDLE_DIR/payload"
COMMON_SRC="$PAYLOAD_DIR/linien_common"
SERVER_SRC="$PAYLOAD_DIR/linien_server"
SERVICE_SRC="$PAYLOAD_DIR/systemd/linien-server.service"

COMMON_DIR=/usr/local/lib/python3.10/dist-packages/linien_common
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
SERVICE_FILE=/etc/systemd/system/linien-server.service
BACKUP_DIR="/root/FPATS818_before_stage8_full_restore_$(date +%Y%m%d_%H%M%S)"

test -d "$COMMON_SRC"
test -d "$SERVER_SRC"
test -f "$SERVICE_SRC"

echo "===== Verifying restore bundle ====="
(
    cd "$BUNDLE_DIR"
    sha256sum -c SHA256SUMS.txt
)

echo "===== Stopping FPGA-related services ====="
systemctl stop linien-server.service 2>/dev/null || true
systemctl stop redpitaya_scpi.service 2>/dev/null || true

echo "===== Backing up current board files ====="
mkdir -p "$BACKUP_DIR"

if [ -d "$COMMON_DIR" ]; then
    cp -a "$COMMON_DIR" "$BACKUP_DIR/linien_common"
fi

if [ -d "$SERVER_DIR" ]; then
    cp -a "$SERVER_DIR" "$BACKUP_DIR/linien_server"
fi

if [ -f "$SERVICE_FILE" ]; then
    cp -a "$SERVICE_FILE" "$BACKUP_DIR/linien-server.service"
fi

if [ -f /root/.local/share/linien/parameters.json ]; then
    mkdir -p "$BACKUP_DIR/runtime_state"
    cp -a /root/.local/share/linien/parameters.json \
        "$BACKUP_DIR/runtime_state/parameters.json"
fi

echo "Backup completed: $BACKUP_DIR"

echo "===== Installing Stage 7 server/common files ====="
install -d -o root -g root -m 0755 "$COMMON_DIR" "$SERVER_DIR"
cp -a "$COMMON_SRC/." "$COMMON_DIR/"
cp -a "$SERVER_SRC/." "$SERVER_DIR/"

find "$COMMON_DIR" -type d -exec chmod 0755 {} +
find "$SERVER_DIR" -type d -exec chmod 0755 {} +
find "$COMMON_DIR" -type f -name '*.py' -exec chmod 0644 {} +
find "$SERVER_DIR" -type f -name '*.py' -exec chmod 0644 {} +
chmod 0644 "$SERVER_DIR/gateware.bin"

echo "===== Installing Stage 7 systemd service ====="
install -o root -g root -m 0644 "$SERVICE_SRC" "$SERVICE_FILE"
systemctl daemon-reload

echo "===== Checking installed Python sources ====="
python3 -m compileall -q "$COMMON_DIR" "$SERVER_DIR"

echo "===== Verifying installed Stage 8 FPGA pair ====="
sha256sum "$SERVER_DIR/gateware.bin" "$SERVER_DIR/csrmap.py"

EXPECTED_GATEWARE=e56902217d9da0a0c370c01f75cc697d928f56769d105ec2c6a5f7cbb20655fd
EXPECTED_CSRMAP=5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43
ACTUAL_GATEWARE=$(sha256sum "$SERVER_DIR/gateware.bin" | awk '{print $1}')
ACTUAL_CSRMAP=$(sha256sum "$SERVER_DIR/csrmap.py" | awk '{print $1}')

if [ "$ACTUAL_GATEWARE" != "$EXPECTED_GATEWARE" ]; then
    echo "ERROR: installed gateware.bin hash mismatch." >&2
    exit 1
fi

if [ "$ACTUAL_CSRMAP" != "$EXPECTED_CSRMAP" ]; then
    echo "ERROR: installed csrmap.py hash mismatch." >&2
    exit 1
fi

sync

echo "===== Starting Linien Stage 8 ====="
systemctl start linien-server.service
sleep 8

systemctl --no-pager --full status linien-server.service || true
echo "Service state: $(systemctl is-active linien-server.service || true)"
echo "Rollback backup: $BACKUP_DIR"

