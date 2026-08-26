#!/usr/bin/env bash

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: run this installer as root." >&2
    exit 1
fi

BUNDLE=/tmp/fpats_stage7_board_payload.tar.gz
EXPECTED_BUNDLE=8b6648d2a94ad53b3fca2cfb6b5aad8bab8e261824721b3aeb475dda672d5df0
EXPECTED_GATEWARE=16d206b1636bb00e6c9d54870b9995debeaefc566223109446838cbc1a5d0df5
EXPECTED_CSRMAP=5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43

COMMON_DIR=/usr/local/lib/python3.10/dist-packages/linien_common
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
SERVICE_FILE=/etc/systemd/system/linien-server.service

test -f "$BUNDLE"
ACTUAL_BUNDLE=$(sha256sum "$BUNDLE" | awk '{print $1}')
if [ "$ACTUAL_BUNDLE" != "$EXPECTED_BUNDLE" ]; then
    echo "ERROR: Stage 7 bundle hash mismatch: $ACTUAL_BUNDLE" >&2
    exit 1
fi

STAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="/root/FPATS818_before_stage7_restore_$STAMP"
STAGE_DIR="/tmp/fpats_stage7_restore_$STAMP"
NEW_COMMON="/usr/local/lib/python3.10/dist-packages/linien_common.stage7_new_$STAMP"
NEW_SERVER="/usr/local/lib/python3.10/dist-packages/linien_server.stage7_new_$STAMP"
OLD_COMMON="/usr/local/lib/python3.10/dist-packages/linien_common.before_stage7_$STAMP"
OLD_SERVER="/usr/local/lib/python3.10/dist-packages/linien_server.before_stage7_$STAMP"

echo "===== Stopping FPGA-related services ====="
systemctl stop linien-server.service 2>/dev/null || true
systemctl stop redpitaya_scpi.service 2>/dev/null || true

echo "===== Backing up current deployment ====="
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

echo "===== Preparing Stage 7 directories ====="
mkdir -p "$STAGE_DIR"
tar -xzf "$BUNDLE" -C "$STAGE_DIR"
test -d "$STAGE_DIR/linien_common"
test -d "$STAGE_DIR/linien_server"
test -f "$STAGE_DIR/linien_server/linien-server.service"

ACTUAL_GATEWARE=$(sha256sum "$STAGE_DIR/linien_server/gateware.bin" | awk '{print $1}')
ACTUAL_CSRMAP=$(sha256sum "$STAGE_DIR/linien_server/csrmap.py" | awk '{print $1}')
if [ "$ACTUAL_GATEWARE" != "${EXPECTED_GATEWARE,,}" ]; then
    echo "ERROR: Stage 7 gateware hash mismatch: $ACTUAL_GATEWARE" >&2
    exit 1
fi
if [ "$ACTUAL_CSRMAP" != "$EXPECTED_CSRMAP" ]; then
    echo "ERROR: Stage 7 csrmap hash mismatch: $ACTUAL_CSRMAP" >&2
    exit 1
fi

mkdir -p "$NEW_COMMON" "$NEW_SERVER"
cp -a "$STAGE_DIR/linien_common/." "$NEW_COMMON/"
cp -a "$STAGE_DIR/linien_server/." "$NEW_SERVER/"
# The historical Stage 7 bundle contains every file modified by the project,
# but the original deployment overlaid those files on Linien 2.1.0.  Preserve
# unchanged runtime modules such as mdio_tool, autolock, and optimization while
# never overwriting a Stage 7 payload file.
if [ -d "$COMMON_DIR" ]; then
    cp -an "$COMMON_DIR/." "$NEW_COMMON/"
fi
if [ -d "$SERVER_DIR" ]; then
    cp -an "$SERVER_DIR/." "$NEW_SERVER/"
fi
find "$NEW_COMMON" "$NEW_SERVER" -type d -exec chmod 0755 {} +
find "$NEW_COMMON" "$NEW_SERVER" -type f -name '*.py' -exec chmod 0644 {} +
chmod 0644 "$NEW_SERVER/gateware.bin" "$NEW_SERVER/csrmap.py"
python3 -m compileall -q "$NEW_COMMON" "$NEW_SERVER"

common_swapped=0
server_swapped=0
rollback_swap() {
    rc=$?
    echo "ERROR: installation failed; restoring previous directories." >&2
    if [ "$server_swapped" -eq 1 ]; then
        mv "$SERVER_DIR" "${SERVER_DIR}.failed_$STAMP" 2>/dev/null || true
        mv "$OLD_SERVER" "$SERVER_DIR" 2>/dev/null || true
    fi
    if [ "$common_swapped" -eq 1 ]; then
        mv "$COMMON_DIR" "${COMMON_DIR}.failed_$STAMP" 2>/dev/null || true
        mv "$OLD_COMMON" "$COMMON_DIR" 2>/dev/null || true
    fi
    exit "$rc"
}
trap rollback_swap ERR

echo "===== Activating Stage 7 directories ====="
mv "$COMMON_DIR" "$OLD_COMMON"
mv "$NEW_COMMON" "$COMMON_DIR"
common_swapped=1
mv "$SERVER_DIR" "$OLD_SERVER"
mv "$NEW_SERVER" "$SERVER_DIR"
server_swapped=1

install -o root -g root -m 0644 \
    "$SERVER_DIR/linien-server.service" "$SERVICE_FILE"
systemctl daemon-reload

ACTUAL_GATEWARE=$(sha256sum "$SERVER_DIR/gateware.bin" | awk '{print $1}')
ACTUAL_CSRMAP=$(sha256sum "$SERVER_DIR/csrmap.py" | awk '{print $1}')
test "$ACTUAL_GATEWARE" = "${EXPECTED_GATEWARE,,}"
test "$ACTUAL_CSRMAP" = "$EXPECTED_CSRMAP"
trap - ERR

sync
echo "===== Starting Stage 7 service ====="
systemctl start linien-server.service || true
sleep 10

echo "Installed gateware: $ACTUAL_GATEWARE"
echo "Installed csrmap:    $ACTUAL_CSRMAP"
echo "Rollback backup:    $BACKUP_DIR"
echo "Previous live dirs: $OLD_COMMON"
echo "                    $OLD_SERVER"
echo "Service enabled:    $(systemctl is-enabled linien-server.service 2>/dev/null || true)"
echo "Service active:     $(systemctl is-active linien-server.service 2>/dev/null || true)"
systemctl --no-pager --full status linien-server.service || true
