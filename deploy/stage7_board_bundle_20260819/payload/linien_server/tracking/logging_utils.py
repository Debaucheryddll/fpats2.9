"""Small logging helpers for high-rate tracking loops."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class _RepeatedEventState:
    last_emitted_monotonic: float
    suppressed_since_emit: int = 0
    total_suppressed: int = 0


class RepeatedEventLogger:
    """Rate-limit repeated faults while preserving first and recovery logs."""

    def __init__(
        self,
        logger: logging.Logger,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._logger = logger
        self._clock = clock or time.monotonic
        self._states: dict[str, _RepeatedEventState] = {}

    def report(
        self,
        key: str,
        message: str,
        *,
        level: int = logging.WARNING,
        interval_s: float = 5.0,
        exc_info: bool = False,
    ) -> bool:
        """Log the first event immediately and summarize later repetitions."""

        if interval_s <= 0:
            raise ValueError("interval_s must be positive")

        now = self._clock()
        state = self._states.get(key)
        if state is None:
            self._logger.log(level, message, exc_info=exc_info)
            self._states[key] = _RepeatedEventState(
                last_emitted_monotonic=now
            )
            return True

        state.suppressed_since_emit += 1
        state.total_suppressed += 1
        if now - state.last_emitted_monotonic < interval_s:
            return False

        self._logger.log(
            level,
            "%s（距上次日志重复发生 %d 次）",
            message,
            state.suppressed_since_emit,
        )
        state.last_emitted_monotonic = now
        state.suppressed_since_emit = 0
        return True

    def recover(
        self,
        key: str,
        message: str,
        *,
        level: int = logging.INFO,
    ) -> bool:
        """Log one recovery message if the corresponding event was active."""

        state = self._states.pop(key, None)
        if state is None:
            return False

        self._logger.log(
            level,
            "%s（故障期间共抑制 %d 条重复日志）",
            message,
            state.total_suppressed,
        )
        return True

