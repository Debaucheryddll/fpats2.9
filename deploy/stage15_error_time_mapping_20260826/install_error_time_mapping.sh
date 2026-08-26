#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SOURCE_FILE="$SCRIPT_DIR/timing_calibration.py"
TARGET_DIR=/usr/local/lib/python3.10/dist-packages/linien_server/tracking
TARGET_FILE="$TARGET_DIR/timing_calibration.py"
BACKUP_DIR=$(mktemp -d /root/FPATS_before_error_time_mapping_XXXXXX)

CALIBRATION_SHA=35fda77d1f83938e8db19d85b33244b47897e4c89a27465bb21b0e9ce3e7a1da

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

verify_file "$CALIBRATION_SHA" "$SOURCE_FILE"
test -f "$TARGET_FILE"
cp -a "$TARGET_FILE" "$BACKUP_DIR/timing_calibration.py"
sha256sum \
    "$TARGET_FILE" \
    /usr/local/lib/python3.10/dist-packages/linien_server/gateware.bin \
    /usr/local/lib/python3.10/dist-packages/linien_server/csrmap.py \
    /usr/local/lib/python3.10/dist-packages/linien_server/tracking/tpfc_tracker.py \
    > "$BACKUP_DIR/pre_install_sha256.txt"

rollback() {
    status=$?
    trap - EXIT HUP INT TERM
    set +e
    echo "Install failed; restoring $BACKUP_DIR" >&2
    install -m 0644 "$BACKUP_DIR/timing_calibration.py" "$TARGET_FILE"
    systemctl daemon-reload
    systemctl start linien-server.service
    if [ "$status" -eq 0 ]; then
        status=1
    fi
    exit "$status"
}
trap rollback EXIT HUP INT TERM

systemctl stop linien-server.service
install -m 0644 "$SOURCE_FILE" "$TARGET_FILE"
python3 -m py_compile "$TARGET_FILE"
verify_file "$CALIBRATION_SHA" "$TARGET_FILE"

python3 -c "from linien_server.tracking.timing_calibration import TimingCalibration; c=TimingCalibration(); limit=c.profile.time_limit_fs; assert c.profile.calibration_id == 'scope_20260826_linear_v1'; assert abs(c.zero_slope_per_ps - 1.5069) < 1e-12; assert abs(c.calibrate(-1.0).time_offset_fs + limit) < 1e-6; assert abs(c.calibrate(1.0).time_offset_fs - limit) < 1e-6; assert abs(c.time_to_error(-limit) + 1.0) < 1e-12; assert abs(c.time_to_error(limit) - 1.0) < 1e-12; print('CALIBRATION_OK', c.profile.calibration_id, limit)"

systemctl daemon-reload
systemctl start linien-server.service
i=0
while [ "$i" -lt 20 ]; do
    if systemctl is-active --quiet linien-server.service; then
        break
    fi
    i=$((i + 1))
    sleep 0.5
done
systemctl is-active --quiet linien-server.service

trap - EXIT HUP INT TERM
echo "INSTALL_OK"
echo "BACKUP_DIR=$BACKUP_DIR"
systemctl is-active linien-server.service
sha256sum \
    "$TARGET_FILE" \
    /usr/local/lib/python3.10/dist-packages/linien_server/gateware.bin \
    /usr/local/lib/python3.10/dist-packages/linien_server/csrmap.py \
    /usr/local/lib/python3.10/dist-packages/linien_server/tracking/tpfc_tracker.py
