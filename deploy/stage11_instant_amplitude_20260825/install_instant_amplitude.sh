#!/usr/bin/env bash

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run this installer as root." >&2
    exit 1
fi

BUNDLE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PAYLOAD="$BUNDLE_DIR/payload/linien_server/gateware.bin"
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
TARGET="$SERVER_DIR/gateware.bin"
EXPECTED=fc0d7e4959425f13a074a0f6ec55c60a75d38ecb1be51a40d1fe4a70524dbb7f
BACKUP_DIR="/root/FPATS_before_instant_amplitude_$(date +%Y%m%d_%H%M%S)"

actual=$(sha256sum "$PAYLOAD" | awk '{print $1}')
if [ "$actual" != "$EXPECTED" ]; then
    echo "ERROR: payload hash mismatch." >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"
cp -a "$TARGET" "$BACKUP_DIR/gateware.bin"

rollback() {
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "Install failed; restoring $BACKUP_DIR/gateware.bin" >&2
        cp -a "$BACKUP_DIR/gateware.bin" "$TARGET"
        systemctl start linien-server.service || true
    fi
    exit "$status"
}
trap rollback EXIT

systemctl stop linien-server.service
install -m 0644 "$PAYLOAD" "$TARGET"
sync
systemctl start linien-server.service

for _attempt in $(seq 1 20); do
    if systemctl is-active --quiet linien-server.service; then
        break
    fi
    sleep 1
done
systemctl is-active --quiet linien-server.service

installed=$(sha256sum "$TARGET" | awk '{print $1}')
if [ "$installed" != "$EXPECTED" ]; then
    echo "ERROR: installed gateware hash mismatch." >&2
    exit 1
fi

trap - EXIT
echo "Installed instantaneous-amplitude FPGA gateware."
echo "Rollback backup: $BACKUP_DIR"
sha256sum "$TARGET"
