import csv
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Callable

logger = logging.getLogger(__name__)

DEFAULT_PERFORMANCE_STATS_PATH = Path("/data/testdata/server_performance_stats.csv")
PERFORMANCE_STATS_ENABLED = False

DEFAULT_PERFORMANCE_FIELDS = [
    "timestamp_utc",
    "component",
    "interval_s",
    "loop_iterations",
    "return_data_calls",
    "return_data_new",
    "return_data_seconds",
    "return_latest_state_calls",
    "return_latest_state_new",
    "return_latest_state_seconds",
    "read_data_calls",
    "read_data_seconds",
    "pickle_dumps_calls",
    "pickle_dumps_seconds",
    "pickle_loads_calls",
    "pickle_loads_seconds",
    "to_plot_updates",
    "raw_data_updates",
    "signal_stats_updates",
    "published_data_updates",
    "csr_set_calls",
    "csr_iir_set_calls",
]


class PerformanceStatsLogger:
    """Aggregate low-overhead performance counters and append them to CSV."""

    def __init__(
        self,
        component: str,
        output_path: Path | str = DEFAULT_PERFORMANCE_STATS_PATH,
        flush_interval_s: float = 1.0,
        now_fn: Callable[[], float] = monotonic,
        fields: list[str] | None = None,
        enabled: bool = True,
    ) -> None:
        self.component = component
        self.output_path = Path(output_path)
        self.flush_interval_s = flush_interval_s
        self.now_fn = now_fn
        self.fields = list(fields or DEFAULT_PERFORMANCE_FIELDS)
        self._last_flush = self.now_fn()
        self._counters: dict[str, int] = defaultdict(int)
        self._durations: dict[str, float] = defaultdict(float)
        self._enabled = enabled

    def count(self, name: str, amount: int = 1) -> None:
        if self._enabled:
            self._counters[name] += amount

    def duration(self, name: str, seconds: float) -> None:
        if not self._enabled:
            return
        self._counters[f"{name}_calls"] += 1
        self._durations[f"{name}_seconds"] += max(0.0, seconds)

    def flush_if_due(self, force: bool = False) -> bool:
        if not self._enabled:
            return False

        now = self.now_fn()
        interval_s = now - self._last_flush
        if not force and interval_s < self.flush_interval_s:
            return False

        if not self._counters and not self._durations:
            self._last_flush = now
            return False

        row = self._build_row(interval_s)
        try:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            write_header = (
                not self.output_path.exists()
                or self.output_path.stat().st_size == 0
            )
            with self.output_path.open("a", newline="") as stats_file:
                writer = csv.DictWriter(stats_file, fieldnames=self.fields)
                if write_header:
                    writer.writeheader()
                writer.writerow(row)
        except OSError:
            self._enabled = False
            logger.exception(
                "Disabling performance stats after write failure: %s",
                self.output_path,
            )
            return False

        self._counters.clear()
        self._durations.clear()
        self._last_flush = now
        return True

    def _build_row(self, interval_s: float) -> dict[str, str | int]:
        row: dict[str, str | int] = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            ),
            "component": self.component,
            "interval_s": f"{max(0.0, interval_s):.6f}",
        }
        for field in self.fields:
            if field in row:
                continue
            if field in self._durations:
                row[field] = f"{self._durations[field]:.9f}"
            else:
                row[field] = self._counters.get(field, 0)
        return row
