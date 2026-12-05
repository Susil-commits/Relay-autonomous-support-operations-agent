"""JSONL execution step tracer for Relay agent runs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from relay.config import ROOT_DIR


@dataclass(slots=True)
class TraceStep:
    """Single step record emitted to logs/trace.jsonl."""

    run_id: str
    step: int
    plan: str
    tool: str
    args: dict[str, Any]
    result: Any
    guardrail_status: str
    tokens: dict[str, int]
    latency_ms: float
    cost_usd: float = 0.0
    retry_count: int = 0
    backoff_ms: float = 0.0
    wall_latency_ms: float | None = None
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    )

    def to_dict(self) -> dict[str, Any]:
        """Serialize step record into a JSON-compatible dictionary."""
        return asdict(self)


class TraceLogger:
    """Append-only JSONL step logger."""

    def __init__(self, trace_path: Path | None = None) -> None:
        self.trace_path = trace_path or (ROOT_DIR / "logs" / "trace.jsonl")

    def log_step(self, record: TraceStep) -> None:
        """Append a single TraceStep record as one JSON line."""
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(record.to_dict(), ensure_ascii=False, default=str)
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(payload + "\n")

    def read_run(self, run_id: str) -> list[dict[str, Any]]:
        """Read all logged steps belonging to a specific run_id."""
        if not self.trace_path.exists():
            return []
        steps: list[dict[str, Any]] = []
        with self.trace_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                item = json.loads(stripped)
                if item.get("run_id") == run_id:
                    steps.append(item)
        return steps

    def read_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return up to the most recent `limit` trace records."""
        if not self.trace_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        with self.trace_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    rows.append(json.loads(stripped))
        return rows[-limit:]
