"""LLM client wrapper with retries, structured JSON parsing, and token/cost logging."""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from google import genai
from google.genai import types as genai_types
from groq import BadRequestError, Groq

from relay.config import RelayConfig

# Reference list rates (USD per 1M tokens) used solely for local cost estimation.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "qwen/qwen3.8-27b": (0.15, 0.45),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "mixtral-8x7b-32768": (0.24, 0.24),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.0-flash": (0.10, 0.40),
}

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_RETRY_IN_RE = re.compile(r"retry\s+in\s+([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)
_RETRY_DELAY_RE = re.compile(r"retryDelay['\"]?\s*:\s*['\"]([0-9]+(?:\.[0-9]+)?)s['\"]", re.IGNORECASE)


@dataclass(slots=True)
class LLMResponse:
    """Normalized LLM generation result with usage and timing metrics."""

    content: str
    parsed_json: dict[str, Any] | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: float
    model: str
    provider: str
    retry_count: int = 0
    backoff_ms: float = 0.0
    wall_latency_ms: float | None = None


class BaseLLMClient(Protocol):
    """Protocol implemented by live and test LLM clients."""

    provider: str
    model: str

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 400,
        temperature: float = 0.0,
    ) -> LLMResponse:
        """Execute a completion call and return normalized text + usage metrics."""
        ...


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """Estimate USD token cost from documented reference per-1M token rates."""
    input_rate, output_rate = MODEL_PRICING_PER_1M.get(model, (0.20, 0.60))
    cost = (prompt_tokens / 1_000_000.0) * input_rate + (
        completion_tokens / 1_000_000.0
    ) * output_rate
    return round(cost, 6)


def parse_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output or fenced code blocks."""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError("Empty model output; expected JSON object.")

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = _FENCE_RE.search(cleaned)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"Could not parse JSON object from output: {cleaned[:200]}")


def _try_parse_json(raw_text: str) -> dict[str, Any] | None:
    try:
        return parse_json_object(raw_text)
    except ValueError:
        return None


def _is_retryable_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status_code, int) and (status_code == 429 or 500 <= status_code < 600):
        return True
    msg = str(exc).lower()
    retry_markers = (
        "429",
        "rate limit",
        "resource_exhausted",
        "quota",
        "timeout",
        "timed out",
        "temporarily unavailable",
        "503",
        "502",
        "500",
        "connection",
    )
    return any(marker in msg for marker in retry_markers)


def _extract_retry_delay_seconds(exc: Exception) -> float | None:
    msg = str(exc)
    for pattern in (_RETRY_IN_RE, _RETRY_DELAY_RE):
        match = pattern.search(msg)
        if match:
            return float(match.group(1))
    return None


class LiveLLMClient:
    """Unified Groq and Gemini client with exponential-backoff retries."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        model: str,
        max_retries: int = 6,
        base_backoff_s: float = 4.0,
    ) -> None:
        self.provider = provider
        self.model = model
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s

        if provider == "groq":
            self._groq = Groq(api_key=api_key)
            self._gemini = None
        elif provider == "gemini":
            self._gemini = genai.Client(api_key=api_key)
            self._groq = None
        else:
            raise ValueError(f"Unsupported LLM provider: {provider}")

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        max_tokens: int = 400,
        temperature: float = 0.0,
    ) -> LLMResponse:
        """Call the configured LLM provider with bounded retries on transient faults."""
        last_error: Exception | None = None
        wall_t0 = time.perf_counter()
        retry_count = 0
        backoff_ms = 0.0
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                if self.provider == "groq":
                    resp = self._call_groq(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        json_mode=json_mode,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    )
                else:
                    resp = self._call_gemini(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        json_mode=json_mode,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    )
                resp.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                resp.retry_count = retry_count
                resp.backoff_ms = round(backoff_ms, 2)
                resp.wall_latency_ms = round((time.perf_counter() - wall_t0) * 1000.0, 2)
                return resp
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt >= self.max_retries or not _is_retryable_error(exc):
                    raise
                retry_count += 1
                server_delay = _extract_retry_delay_seconds(exc)
                exp_delay = min(45.0, self.base_backoff_s * (2**attempt))
                delay = max(exp_delay, (server_delay + 1.0) if server_delay is not None else 0.0)
                delay += random.uniform(0.2, 0.9)
                backoff_ms += delay * 1000.0
                time.sleep(delay)

        raise RuntimeError(f"LLM completion failed after retries: {last_error}") from last_error

    def _call_groq(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        assert self._groq is not None
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            completion = self._groq.chat.completions.create(**kwargs)
        except BadRequestError as exc:
            if json_mode and "json_validate_failed" in str(exc):
                kwargs.pop("response_format", None)
                completion = self._groq.chat.completions.create(**kwargs)
            else:
                raise
        content = (completion.choices[0].message.content or "").strip()
        usage = getattr(completion, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(
            getattr(usage, "total_tokens", prompt_tokens + completion_tokens)
            or (prompt_tokens + completion_tokens)
        )

        parsed = _try_parse_json(content) if json_mode else None
        return LLMResponse(
            content=content,
            parsed_json=parsed,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=estimate_cost_usd(self.model, prompt_tokens, completion_tokens),
            latency_ms=0.0,
            model=self.model,
            provider="groq",
        )

    def _call_gemini(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        assert self._gemini is not None
        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
            max_output_tokens=max_tokens,
            response_mime_type="application/json" if json_mode else "text/plain",
        )
        response = self._gemini.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=cfg,
        )
        content = (getattr(response, "text", None) or "").strip()
        usage = getattr(response, "usage_metadata", None)
        prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        total_tokens = int(
            getattr(usage, "total_token_count", prompt_tokens + completion_tokens)
            or (prompt_tokens + completion_tokens)
        )

        parsed = _try_parse_json(content) if json_mode else None
        return LLMResponse(
            content=content,
            parsed_json=parsed,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=estimate_cost_usd(self.model, prompt_tokens, completion_tokens),
            latency_ms=0.0,
            model=self.model,
            provider="gemini",
        )


def build_llm_client(config: RelayConfig) -> LiveLLMClient:
    """Create a LiveLLMClient from RelayConfig."""
    provider = config.resolve_provider()
    if provider == "groq":
        assert config.groq_api_key is not None
        return LiveLLMClient(
            provider="groq",
            api_key=config.groq_api_key.strip(),
            model=config.groq_model,
        )
    assert config.gemini_api_key is not None
    return LiveLLMClient(
        provider="gemini",
        api_key=config.gemini_api_key.strip(),
        model=config.gemini_model,
    )
