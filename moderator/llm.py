"""The LLM call: an async OpenAI-compatible client, a JSON-schema answer and strict validation."""
import asyncio
import json
import logging
import re
import time
import weakref
from dataclasses import dataclass
from typing import Literal

from openai import AsyncOpenAI
from pydantic import BaseModel, Field, ValidationError

from . import config
from .prompts import CATEGORIES, DECISIONS, SYSTEM_PROMPT, VERDICT_SCHEMA, build_user_message

log = logging.getLogger("moderator.llm")


class Verdict(BaseModel):
    decision: Literal[DECISIONS]
    category: Literal[CATEGORIES]
    toxicity_score: int = Field(ge=0, le=100)
    reason: str = Field(max_length=500)


@dataclass
class LLMResult:
    verdict: Verdict
    raw: str
    latency_ms: int
    reasoning_tokens: int | None


class LLMError(Exception):
    """The model could not be reached or did not return a valid verdict."""


# One client per event loop: an httpx connection pool must not be shared across loops
# (tests and the eval runner start new loops).
_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, AsyncOpenAI]" = weakref.WeakKeyDictionary()


def _client() -> AsyncOpenAI:
    loop = asyncio.get_running_loop()
    if loop not in _clients:
        _clients[loop] = AsyncOpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY,
                                     timeout=config.LLM_TIMEOUT_S, max_retries=1)
    return _clients[loop]


# Qwen 3.8 27B UD-Q3_K_XL sometimes writes a draft and a second "</think>" although the prompt already closed the think
# block (reasoning off); LM Studio leaves both in the content. Only the text after the last closing tag is the answer.
THINK_TAG = re.compile(r"</?think>")
JSON_AFTER_TAG = re.compile(r"</think>\s*(?=\{)")


def strip_reasoning(text: str) -> str:
    if not text or "think>" not in text:
        return text
    before, closing, after = text.rpartition("</think>")
    if closing and not after.strip():
        return strip_reasoning(before)   # a tag at the very end: the answer is before it
    return THINK_TAG.sub("", after).strip()


def _after_draft(text: str) -> str | None:
    """The JSON after a draft (prose or JSON) and its closing tag, or None when there is no such tag."""
    found = list(JSON_AFTER_TAG.finditer(text))
    return text[found[-1].end():] if found else None


def _loads(text: str):
    """json.loads, or on failure the JSON after a draft and its closing tag (a JSON draft too)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        after = _after_draft(text)
        if after is None:
            raise
        return json.loads(after)


def parse_verdict(raw: str) -> Verdict:
    text = raw.strip()
    if text.startswith("```"):  # tolerate a markdown fence if a model adds one anyway
        text = text.strip("`").removeprefix("json").strip()
    try:
        data = _loads(text)
        if isinstance(data, dict) and isinstance(data.get("reason"), str):
            data["reason"] = strip_reasoning(data["reason"])
        return Verdict.model_validate(data)
    except (json.JSONDecodeError, ValidationError) as e:
        raise LLMError(f"invalid verdict: {e}") from e


async def classify(author: str, content: str) -> LLMResult:
    kwargs = {}
    if config.REASONING_EFFORT:
        kwargs["reasoning_effort"] = config.REASONING_EFFORT
    start = time.perf_counter()
    try:
        response = await _client().chat.completions.create(
            model=config.MODEL_NAME,
            messages=[{"role": "system", "content": SYSTEM_PROMPT},
                      {"role": "user", "content": build_user_message(author, content)}],
            temperature=0.1,
            response_format={"type": "json_schema",
                             "json_schema": {"name": "moderation_verdict", "strict": True, "schema": VERDICT_SCHEMA}},
            **kwargs,
        )
    except Exception as e:
        raise LLMError(f"request failed: {type(e).__name__}") from e
    latency_ms = int((time.perf_counter() - start) * 1000)
    raw = response.choices[0].message.content or ""
    details = response.usage.completion_tokens_details if response.usage else None
    return LLMResult(verdict=parse_verdict(raw), raw=raw, latency_ms=latency_ms,
                     reasoning_tokens=getattr(details, "reasoning_tokens", None) if details else None)
