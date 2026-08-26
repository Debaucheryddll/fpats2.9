#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
STAGING_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
SOURCE_DIR="$STAGING_ROOT/linien-server/linien_server"
SERVER_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
TRACKING_DIR="$SERVER_DIR/tracking"
BACKUP_DIR=$(mktemp -d /root/FPATS_before_kalman_runtime_csv_XXXXXX)

SERVER_SHA=57441cb4b84f257f3f62113655d5637a448de1b44c1d144fadbff7b736fe1652
TRACKER_SHA=0a1e887a87be016431537c43b5660ca971b09c64b2af47fd4ba23b90d6b39420
RECORDER_SHA=9f49b69175772e9f55671de59f889be2c20f742b403619d3906bd3e48978b12e

verify_file() {
    expected=$1
    file=$2
    actual=$(sha256sum "$file" | awk '{print $1}')
    if [ "$actual" != "$expected" ]; then
        echo "SHA256 mismatch: $file" >&2
        echo "expected=$expected actual=$actual" >&2
        exit 1
    fi
}

verify_file "$SERVER_SHA" "$SOURCE_DIR/server.py"
verify_file "$TRACKER_SHA" "$SOURCE_DIR/tracking/tpfc_tracker.py"
verify_file "$RECORDER_SHA" "$SOURCE_DIR/tracking/kalman_runtime_recorder.py"

cp -a "$SERVER_DIR/server.py" "$BACKUP_DIR/server.py"
cp -a "$TRACKING_DIR/tpfc_tracker.py" "$BACKUP_DIR/tpfc_tracker.py"
if [ -e "$TRACKING_DIR/kalman_runtime_recorder.py" ]; then
    cp -a "$TRACKING_DIR/kalman_runtime_recorder.py" \
        "$BACKUP_DIR/kalman_runtime_recorder.py"
    touch "$BACKUP_DIR/recorder_existed"
fi
sha256sum \
    "$SERVER_DIR/server.py" \
    "$TRACKING_DIR/tpfc_tracker.py" \
    "$SERVER_DIR/acquisition.py" \
    "$SERVER_DIR/csrmap.py" \
    "$SERVER_DIR/gateware.bin" > "$BACKUP_DIR/pre_install_sha256.txt"

INSTALL_COMPLETE=0
rollback() {
    status=$?
    trap - EXIT HUP INT TERM
    set +e
    echo "Install failed; restoring $BACKUP_DIR" >&2
    install -m 0644 "$BACKUP_DIR/server.py" "$SERVER_DIR/server.py"
    install -m 0644 "$BACKUP_DIR/tpfc_tracker.py" \
        "$TRACKING_DIR/tpfc_tracker.py"
    if [ -e "$BACKUP_DIR/recorder_existed" ]; then
        install -m 0644 "$BACKUP_DIR/kalman_runtime_recorder.py" \
            "$TRACKING_DIR/kalman_runtime_recorder.py"
    else
        rm -f "$TRACKING_DIR/kalman_runtime_recorder.py"
    fi
    systemctl start linien-server
    if [ "$status" -eq 0 ]; then
        status=1
    fi
    exit "$status"
}
trap rollback EXIT HUP INT TERM

systemctl stop linien-server
install -d -m 0755 /data/testdata
install -m 0644 "$SOURCE_DIR/server.py" "$SERVER_DIR/server.py"
install -m 0644 "$SOURCE_DIR/tracking/tpfc_tracker.py" \
    "$TRACKING_DIR/tpfc_tracker.py"
install -m 0644 "$SOURCE_DIR/tracking/kalman_runtime_recorder.py" \
    "$TRACKING_DIR/kalman_runtime_recorder.py"

python3 -m py_compile \
    "$SERVER_DIR/server.py" \
    "$TRACKING_DIR/tpfc_tracker.py" \
    "$TRACKING_DIR/kalman_runtime_recorder.py"

verify_file "$SERVER_SHA" "$SERVER_DIR/server.py"
verify_file "$TRACKER_SHA" "$TRACKING_DIR/tpfc_tracker.py"
verify_file "$RECORDER_SHA" "$TRACKING_DIR/kalman_runtime_recorder.py"

systemctl start linien-server
i=0
while [ "$i" -lt 20 ]; do
    if systemctl is-active --quiet linien-server; then
        break
    fi
    i=$((i + 1))
    sleep 0.5
done
systemctl is-active --quiet linien-server
python3 -c "from linien_server.tracking.kalman_runtime_recorder import KalmanRuntimeCSVRecorder"

INSTALL_COMPLETE=1
trap - EXIT HUP INT TERM
echo "INSTALL_OK"
echo "BACKUP_DIR=$BACKUP_DIR"
systemctl is-active linien-server
sha256sum \
    "$SERVER_DIR/server.py" \
    "$TRACKING_DIR/tpfc_tracker.py" \
    "$TRACKING_DIR/kalman_runtime_recorder.py" \
    "$SERVER_DIR/acquisition.py" \
    "$SERVER_DIR/csrmap.py" \
    "$SERVER_DIR/gateware.bin"
