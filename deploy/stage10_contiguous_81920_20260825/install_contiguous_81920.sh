#!/usr/bin/env bash

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run this installer as root." >&2
    exit 1
fi

BUNDLE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PAYLOAD_DIR="$BUNDLE_DIR/payload"
COMMON_DIR=/usr/local/lib/python3.10/dist-packages/linien_common
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
BACKUP_DIR="/root/FPATS_before_contiguous_81920_$(date +%Y%m%d_%H%M%S)"

verify_file() {
    expected=$1
    path=$2
    actual=$(sha256sum "$path" | awk '{print $1}')
    if [ "$actual" != "$expected" ]; then
        echo "ERROR: hash mismatch for $path" >&2
        exit 1
    fi
}

verify_file 33a192532c13c2340f8136d0f6b1efa3ffbd8bcccb66148fcae4ee9a025cbaf4 \
    "$PAYLOAD_DIR/linien_common/common.py"
verify_file 7ea8d6d2648241bd86fcaab9485f5637be5e0d9c28e4d7bfc37103a07d8bc6d4 \
    "$PAYLOAD_DIR/linien_common/communication.py"
verify_file 60c66c1e8ef8f5ef80682e9342594a719485d4e29ddc5c4730b1ad807b576eb9 \
    "$PAYLOAD_DIR/linien_server/acquisition.py"
verify_file f3b74a6375a36b6738f2dd22cbd93602cfb24ae6e23082fc335c74e3542c9ef6 \
    "$PAYLOAD_DIR/linien_server/csrmap.py"
verify_file c4d9706614abf90df2488b4a292b07efac2bb2f9184dc549d18cb2431f1e6c35 \
    "$PAYLOAD_DIR/linien_server/gateware.bin"
verify_file 0cf0587ef3f6c45078c8b25df1bab8e0f8c464f06fe4043942beb77eee9da8da \
    "$PAYLOAD_DIR/linien_server/server.py"

mkdir -p "$BACKUP_DIR/linien_common" "$BACKUP_DIR/linien_server"
cp -a "$COMMON_DIR/common.py" "$COMMON_DIR/communication.py" \
    "$BACKUP_DIR/linien_common/"
cp -a "$SERVER_DIR/acquisition.py" "$SERVER_DIR/csrmap.py" \
    "$SERVER_DIR/gateware.bin" "$SERVER_DIR/server.py" \
    "$BACKUP_DIR/linien_server/"

rollback() {
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "Install failed; restoring $BACKUP_DIR" >&2
        cp -a "$BACKUP_DIR/linien_common/." "$COMMON_DIR/"
        cp -a "$BACKUP_DIR/linien_server/." "$SERVER_DIR/"
        systemctl start linien-server.service || true
    fi
    exit "$status"
}
trap rollback EXIT

systemctl stop linien-server.service
install -m 0644 "$PAYLOAD_DIR/linien_common/common.py" "$COMMON_DIR/common.py"
install -m 0644 "$PAYLOAD_DIR/linien_common/communication.py" \
    "$COMMON_DIR/communication.py"
install -m 0644 "$PAYLOAD_DIR/linien_server/acquisition.py" \
    "$SERVER_DIR/acquisition.py"
install -m 0644 "$PAYLOAD_DIR/linien_server/csrmap.py" "$SERVER_DIR/csrmap.py"
install -m 0644 "$PAYLOAD_DIR/linien_server/gateware.bin" \
    "$SERVER_DIR/gateware.bin"
install -m 0644 "$PAYLOAD_DIR/linien_server/server.py" "$SERVER_DIR/server.py"

python3 -m compileall -f -q "$COMMON_DIR" "$SERVER_DIR"
sync
systemctl start linien-server.service

for _attempt in $(seq 1 20); do
    if systemctl is-active --quiet linien-server.service; then
        break
    fi
    sleep 1
done
systemctl is-active --quiet linien-server.service

trap - EXIT
echo "Installed contiguous 81920-point capture support."
echo "Rollback backup: $BACKUP_DIR"
sha256sum "$SERVER_DIR/gateware.bin" "$SERVER_DIR/csrmap.py"

