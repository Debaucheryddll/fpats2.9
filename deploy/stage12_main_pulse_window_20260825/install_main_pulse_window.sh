#!/usr/bin/env bash

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run this installer as root." >&2
    exit 1
fi

BUNDLE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PAYLOAD_DIR="$BUNDLE_DIR/payload/linien_server"
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
BACKUP_DIR="/root/FPATS_before_main_pulse_window_$(date +%Y%m%d_%H%M%S)"

verify_file() {
    expected=$1
    path=$2
    actual=$(sha256sum "$path" | awk '{print $1}')
    if [ "$actual" != "$expected" ]; then
        echo "ERROR: hash mismatch for $path" >&2
        exit 1
    fi
}

verify_file ec70722a8115506e63c13ce32ab5c2b84b79e251ff19a63590ffad715b1c7fdd \
    "$PAYLOAD_DIR/csrmap.py"
verify_file da8d50b2cf0220564d83d0a3ee9e7232499afcda82ac226303a26b7f968f1e45 \
    "$PAYLOAD_DIR/gateware.bin"
verify_file cdc83f4b90e655d4e11d431af4f4937e6729dfda7c13d734b2a45c6a3b451d8f \
    "$PAYLOAD_DIR/parameters.py"
verify_file 3714bfbe9a2feb197a74e3ff63439e0b199e6924aa02cbb6de3be1162bfcb05b \
    "$PAYLOAD_DIR/registers.py"

mkdir -p "$BACKUP_DIR"
cp -a "$SERVER_DIR/csrmap.py" "$SERVER_DIR/gateware.bin" \
    "$SERVER_DIR/parameters.py" "$SERVER_DIR/registers.py" "$BACKUP_DIR/"

rollback() {
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "Install failed; restoring $BACKUP_DIR" >&2
        cp -a "$BACKUP_DIR/." "$SERVER_DIR/"
        python3 -m compileall -f -q "$SERVER_DIR" || true
        systemctl daemon-reload || true
        systemctl start linien-server.service || true
    fi
    exit "$status"
}
trap rollback EXIT

systemctl stop linien-server.service
install -m 0644 "$PAYLOAD_DIR/csrmap.py" "$SERVER_DIR/csrmap.py"
install -m 0644 "$PAYLOAD_DIR/gateware.bin" "$SERVER_DIR/gateware.bin"
install -m 0644 "$PAYLOAD_DIR/parameters.py" "$SERVER_DIR/parameters.py"
install -m 0644 "$PAYLOAD_DIR/registers.py" "$SERVER_DIR/registers.py"

python3 -m compileall -f -q "$SERVER_DIR"
sync
systemctl daemon-reload
systemctl start linien-server.service

for _attempt in $(seq 1 30); do
    if systemctl is-active --quiet linien-server.service; then
        break
    fi
    sleep 1
done
systemctl is-active --quiet linien-server.service

verify_file ec70722a8115506e63c13ce32ab5c2b84b79e251ff19a63590ffad715b1c7fdd \
    "$SERVER_DIR/csrmap.py"
verify_file da8d50b2cf0220564d83d0a3ee9e7232499afcda82ac226303a26b7f968f1e45 \
    "$SERVER_DIR/gateware.bin"
verify_file cdc83f4b90e655d4e11d431af4f4937e6729dfda7c13d734b2a45c6a3b451d8f \
    "$SERVER_DIR/parameters.py"
verify_file 3714bfbe9a2feb197a74e3ff63439e0b199e6924aa02cbb6de3be1162bfcb05b \
    "$SERVER_DIR/registers.py"

trap - EXIT
echo "Installed main-pulse threshold/window FPGA and server support."
echo "Rollback backup: $BACKUP_DIR"
sha256sum "$SERVER_DIR/gateware.bin" "$SERVER_DIR/csrmap.py" \
    "$SERVER_DIR/parameters.py" "$SERVER_DIR/registers.py"

