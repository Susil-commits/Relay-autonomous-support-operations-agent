"""Central configuration and policy constants for Relay."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent

ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "search_kb",
        "get_order",
        "issue_refund",
        "escalate",
        "reply",
    }
)

DEFAULT_REFUND_CAP: float = 50.0
DEFAULT_MAX_STEPS: int = 8

ProviderName = Literal["groq", "gemini", "auto"]


def _parse_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    return float(value)


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    return int(value)


@dataclass(slots=True)
class RelayConfig:
    """Runtime configuration for the Relay support-operations agent."""

    provider: ProviderName = "auto"
    groq_api_key: str | None = None
    gemini_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_model: str = "gemini-3.5-flash-lite"
    refund_cap: float = DEFAULT_REFUND_CAP
    max_steps: int = DEFAULT_MAX_STEPS
    orders_path: Path = field(default_factory=lambda: ROOT_DIR / "data" / "orders.json")
    kb_dir: Path = field(default_factory=lambda: ROOT_DIR / "data" / "kb")
    chroma_dir: Path = field(default_factory=lambda: ROOT_DIR / ".chroma")
    trace_path: Path = field(default_factory=lambda: ROOT_DIR / "logs" / "trace.jsonl")
    eval_dataset_path: Path = field(
        default_factory=lambda: ROOT_DIR / "data" / "tickets_eval.jsonl"
    )
    eval_results_path: Path = field(
        default_factory=lambda: ROOT_DIR / "eval" / "results.md"
    )

    def resolve_provider(self) -> Literal["groq", "gemini"]:
        """Resolve the active LLM provider from config and available API keys."""
        groq_key = _clean_key(self.groq_api_key)
        gemini_key = _clean_key(self.gemini_api_key)

        if self.provider == "groq":
            if not groq_key:
                raise RuntimeError(
                    "RELAY_PROVIDER=groq requires GROQ_API_KEY to be set in .env or environment."
                )
            return "groq"

        if self.provider == "gemini":
            if not gemini_key:
                raise RuntimeError(
                    "RELAY_PROVIDER=gemini requires GEMINI_API_KEY to be set in .env or environment."
                )
            return "gemini"

        if groq_key:
            return "groq"
        if gemini_key:
            return "gemini"

        raise RuntimeError(
            "No LLM API key configured. Set GROQ_API_KEY or GEMINI_API_KEY in .env."
        )

    def has_live_credentials(self) -> bool:
        """Return True if at least one usable LLM API key is configured."""
        return bool(_clean_key(self.groq_api_key) or _clean_key(self.gemini_api_key))


def _clean_key(raw: str | None) -> str | None:
    if not raw:
        return None
    stripped = raw.strip()
    if not stripped or stripped.startswith("your_") or stripped.endswith("_here"):
        return None
    return stripped


def load_config(env_path: Path | None = None) -> RelayConfig:
    """Load configuration from environment variables and optional .env file."""
    dotenv_file = env_path or (ROOT_DIR / ".env")
    if dotenv_file.exists():
        load_dotenv(dotenv_path=dotenv_file, override=False)

    raw_provider = (os.getenv("RELAY_PROVIDER") or "auto").strip().lower()
    if raw_provider not in {"groq", "gemini", "auto"}:
        raw_provider = "auto"

    return RelayConfig(
        provider=raw_provider,  # type: ignore[arg-type]
        groq_api_key=os.getenv("GROQ_API_KEY"),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
        groq_model=(os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile").strip(),
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip(),
        refund_cap=_parse_float(os.getenv("RELAY_REFUND_CAP"), DEFAULT_REFUND_CAP),
        max_steps=_parse_int(os.getenv("RELAY_MAX_STEPS"), DEFAULT_MAX_STEPS),
    )
