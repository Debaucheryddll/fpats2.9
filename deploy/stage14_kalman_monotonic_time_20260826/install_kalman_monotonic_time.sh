#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
STAGING_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
SOURCE_FILE="$STAGING_ROOT/linien-server/linien_server/tracking/kalman_runtime_recorder.py"
TARGET_DIR=/usr/local/lib/python3.10/dist-packages/linien_server/tracking
TARGET_FILE="$TARGET_DIR/kalman_runtime_recorder.py"
BACKUP_DIR=$(mktemp -d /root/FPATS_before_kalman_monotonic_time_XXXXXX)

RECORDER_SHA=38ded0d463b7f0bb2ccb613c2d6e809fcb66d193d132b8f9d25dd1d85abf378b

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

verify_file "$RECORDER_SHA" "$SOURCE_FILE"
cp -a "$TARGET_FILE" "$BACKUP_DIR/kalman_runtime_recorder.py"
sha256sum \
    "$TARGET_FILE" \
    /usr/local/lib/python3.10/dist-packages/linien_server/gateware.bin \
    /usr/local/lib/python3.10/dist-packages/linien_server/csrmap.py \
    > "$BACKUP_DIR/pre_install_sha256.txt"

INSTALL_COMPLETE=0
rollback() {
    status=$?
    trap - EXIT HUP INT TERM
    set +e
    echo "Install failed; restoring $BACKUP_DIR" >&2
    install -m 0644 "$BACKUP_DIR/kalman_runtime_recorder.py" "$TARGET_FILE"
    systemctl start linien-server
    if [ "$status" -eq 0 ]; then
        status=1
    fi
    exit "$status"
}
trap rollback EXIT HUP INT TERM

systemctl stop linien-server
install -m 0644 "$SOURCE_FILE" "$TARGET_FILE"
python3 -m py_compile "$TARGET_FILE"
verify_file "$RECORDER_SHA" "$TARGET_FILE"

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

INSTALL_COMPLETE=1
trap - EXIT HUP INT TERM
echo "INSTALL_OK"
echo "BACKUP_DIR=$BACKUP_DIR"
systemctl is-active linien-server
sha256sum \
    "$TARGET_FILE" \
    /usr/local/lib/python3.10/dist-packages/linien_server/gateware.bin \
    /usr/local/lib/python3.10/dist-packages/linien_server/csrmap.py
