"""Bounded, per-entry WebSocket diagnostics without device payloads."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
import re
from typing import Any


def count_tag(counts: Counter[str], tag: object) -> str:
    """Keep only short protocol tags and cap the number of distinct keys."""
    if not isinstance(tag, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]{0,3}", tag):
        tag = "other"
    if tag not in counts and len(counts) >= 64:
        tag = "other"
    counts[tag] += 1
    return tag


@dataclass
class WebSocketDiagnostics:
    """Keep counters across reconnects until the entry is reloaded."""

    discovery_attempts: int = 0
    discovery_timeouts: int = 0
    last_discovery_ms: int | None = None
    last_upd_at: datetime | None = None
    messages: Counter[str] = field(default_factory=Counter)
    updates: Counter[str] = field(default_factory=Counter)
    nacks: Counter[str] = field(default_factory=Counter)
    unknown: Counter[str] = field(default_factory=Counter)

    def record_update(self, subtype: str) -> None:
        """Record an UPD after dispatch returns normally."""
        count_tag(self.updates, subtype)
        self.last_upd_at = datetime.now(UTC)

    def snapshot(self) -> dict[str, Any]:
        """Return JSON-compatible copies of the observations."""
        return {
            "discovery_attempts": self.discovery_attempts,
            "discovery_timeouts": self.discovery_timeouts,
            "last_discovery_ms": self.last_discovery_ms,
            "last_upd_at": self.last_upd_at.isoformat() if self.last_upd_at else None,
            "messages": dict(self.messages),
            "updates": dict(self.updates),
            "nacks": dict(self.nacks),
            "unknown": dict(self.unknown),
        }
