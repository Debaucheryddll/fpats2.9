"""Asynchronous CSV recording for synchronized Kalman runtime samples."""

from __future__ import annotations

import csv
import logging
import queue
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, monotonic_ns
from typing import Any


logger = logging.getLogger(__name__)

KALMAN_RUNTIME_RECORD_FIELDS = (
    "timestamp_utc",
    "elapsed_s",
    "sample_index",
    "error_e",
    "amplitude_ab_counts",
    "kalman_input_dt_fs",
    "kalman_estimated_dt_fs",
    "kalman_uncertainty_fs",
    "measurement_mode",
    "observation_valid",
    "observation_reason",
)
KALMAN_RUNTIME_RECORD_QUEUE_SIZE = 20_000
KALMAN_RUNTIME_RECORD_FLUSH_INTERVAL_S = 1.0

_STOP = object()


class KalmanRuntimeCSVRecorder:
    """Write Kalman samples on a background thread without blocking tracking."""

    def __init__(
        self,
        output_dir: str | Path,
        *,
        queue_size: int = KALMAN_RUNTIME_RECORD_QUEUE_SIZE,
        flush_interval_s: float = KALMAN_RUNTIME_RECORD_FLUSH_INTERVAL_S,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.flush_interval_s = max(float(flush_interval_s), 0.01)
        self._queue: queue.Queue[dict[str, Any] | object] = queue.Queue(
            maxsize=max(int(queue_size), 1)
        )
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._active = False
        self._path: Path | None = None
        self._enqueued_rows = 0
        self._written_rows = 0
        self._dropped_rows = 0
        self._last_error: str | None = None
        self._start_monotonic_ns: int | None = None
        self._next_sample_index = 0

    def _make_output_path(self) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        return self.output_dir / f"kalman_runtime_{timestamp}.csv"

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return self.status()
            try:
                self.output_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.exception(
                    "无法创建Kalman运行数据记录目录: %s",
                    self.output_dir,
                )
                return self.status()
            self._path = self._make_output_path()
            self._start_monotonic_ns = monotonic_ns()
            self._next_sample_index = 0
            self._active = True
            self._last_error = None
            self._thread = threading.Thread(
                target=self._writer_loop,
                name="kalman-runtime-csv-writer",
                daemon=True,
            )
            thread = self._thread

        thread.start()
        logger.info("Kalman运行数据记录已启动: %s", self._path)
        return self.status()

    def record(self, row: dict[str, Any]) -> bool:
        sample_monotonic_ns = monotonic_ns()
        with self._lock:
            if not self._active or self._start_monotonic_ns is None:
                return False
            elapsed_s = (sample_monotonic_ns - self._start_monotonic_ns) / 1_000_000_000
            sample_index = self._next_sample_index
            self._next_sample_index += 1

        normalized_row = {
            field: row.get(field, "") for field in KALMAN_RUNTIME_RECORD_FIELDS
        }
        normalized_row["elapsed_s"] = elapsed_s
        normalized_row["sample_index"] = sample_index
        try:
            self._queue.put_nowait(normalized_row)
        except queue.Full:
            with self._lock:
                self._dropped_rows += 1
            return False

        with self._lock:
            self._enqueued_rows += 1
        return True

    def stop(self) -> dict[str, Any]:
        with self._lock:
            thread = self._thread
            was_active = self._active
            self._active = False

        if was_active and thread is not None:
            while thread.is_alive():
                try:
                    self._queue.put(_STOP, timeout=0.1)
                    break
                except queue.Full:
                    continue
            thread.join()

        status = self.status()
        if was_active:
            logger.info(
                "Kalman运行数据记录已停止: path=%s rows=%s dropped=%s error=%s",
                status["path"],
                status["written_rows"],
                status["dropped_rows"],
                status["last_error"],
            )
        return status

    def status(self) -> dict[str, Any]:
        with self._lock:
            thread = self._thread
            return {
                "active": bool(
                    self._active and thread is not None and thread.is_alive()
                ),
                "path": str(self._path) if self._path is not None else None,
                "enqueued_rows": self._enqueued_rows,
                "written_rows": self._written_rows,
                "dropped_rows": self._dropped_rows,
                "queued_rows": self._queue.qsize(),
                "last_error": self._last_error,
            }

    def _writer_loop(self) -> None:
        path = self._path
        if path is None:
            with self._lock:
                self._active = False
                self._last_error = "recording path was not initialized"
            return

        try:
            with path.open("x", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(
                    output,
                    fieldnames=KALMAN_RUNTIME_RECORD_FIELDS,
                )
                writer.writeheader()
                output.flush()
                last_flush_monotonic = monotonic()

                while True:
                    try:
                        item = self._queue.get(timeout=self.flush_interval_s)
                    except queue.Empty:
                        output.flush()
                        continue

                    if item is _STOP:
                        self._queue.task_done()
                        break

                    writer.writerow(item)
                    with self._lock:
                        self._written_rows += 1
                    self._queue.task_done()
                    now = monotonic()
                    if now - last_flush_monotonic >= self.flush_interval_s:
                        output.flush()
                        last_flush_monotonic = now

                output.flush()
        except Exception as exc:
            with self._lock:
                self._last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("Kalman运行数据CSV写入失败: %s", path)
        finally:
            with self._lock:
                self._active = False
