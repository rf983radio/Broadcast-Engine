"""Bounded restart policy and failure classification for RF983 playout."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RestartPolicy:
    """Exponential restart delay with a hard ceiling and explicit reset."""

    initial_seconds: float = 2.0
    maximum_seconds: float = 60.0
    multiplier: float = 2.0
    failures: int = 0

    def __post_init__(self) -> None:
        if self.initial_seconds < 0.1:
            raise ValueError("initial_seconds must be at least 0.1")
        if self.maximum_seconds < self.initial_seconds:
            raise ValueError("maximum_seconds cannot be below initial_seconds")
        if self.multiplier < 1:
            raise ValueError("multiplier must be at least one")
        if self.failures < 0:
            raise ValueError("failures cannot be negative")

    def next_delay(self) -> float:
        delay = min(
            self.maximum_seconds,
            self.initial_seconds * self.multiplier ** self.failures,
        )
        self.failures += 1
        return delay

    def reset(self) -> None:
        self.failures = 0


def classify_failure(stage: str, exception: BaseException | None = None) -> str:
    """Return a stable, credential-free reason code for operator status."""
    if stage not in {"publisher_start", "publisher_runtime", "media_decode"}:
        return "unknown_failure"
    if stage == "media_decode":
        return "media_decode_failed"
    if exception is None:
        return "publisher_start_failed" if stage == "publisher_start" else "publisher_runtime_failed"
    return f"{stage}_{type(exception).__name__.lower()}"
