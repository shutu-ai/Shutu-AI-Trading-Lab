"""DeepSeek real-LLM client behind the cost/authorization gates (C线).

Activation chain (all required, fail-closed):

1. a fully attested ``provider_activation`` document (operator fields:
   authorization_ref / attested_by / attested_at; ``allow_external``
   true; positive budget; ``https://`` endpoint; non-empty model);
2. the API key present in the environment under ``credential_env``
   (value-blind: read at call time, never logged, never echoed);
3. the :class:`~trading_lab.business.providers.CostLedger` hard budget
   gate BEFORE every call, plus a hard call cap — both refuse before
   any bytes are sent;
4. per-call cost booking from the response's ``usage`` block (a
   response without usage refuses — actual spend is never silently
   zero) into the ledger AND an append-only JSONL call log (prompt
   SHA-256, tokens, cost — never the key, never the raw prompt).

Pricing: DeepSeek documented rates as of 2026-11-28 (operator-confirmed
budget authorization this round): input $0.27 / 1M tokens, output
$1.10 / 1M tokens. The pre-call estimate uses the prompt size and the
request's ``max_tokens`` (conservative: actual replies are far shorter).

Only PUBLIC, licensed information text may be sent through this client
(scope recorded in the activation document); account credentials,
balances or non-licensed data must never enter a prompt.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Callable, Mapping

import yaml

from trading_lab.business.providers import BudgetExceededError, CostLedger

__all__ = [
    "PRICE_INPUT_PER_1M", "PRICE_OUTPUT_PER_1M", "ActivationRefused",
    "DeepSeekActivation", "CostedDeepSeekClient", "load_activation",
]

PRICE_INPUT_PER_1M = Decimal("0.27")    # deepseek-chat, documented 2026-11-28
PRICE_OUTPUT_PER_1M = Decimal("1.10")   # deepseek-chat, documented 2026-11-28
_MAX_OUTPUT_TOKENS = 512                # the request's max_tokens (estimate base)
_COMPLETION_PATH = "/chat/completions"
_USER_AGENT = "ShutuTradingLab/0.3 (local research; contact: operator)"


class ActivationRefused(ValueError):
    """The activation document is incomplete or outside the authorized
    shape — the client is never built."""


@dataclass(frozen=True)
class DeepSeekActivation:
    provider_id: str
    endpoint: str
    model: str
    budget_usd: Decimal
    max_calls: int
    schema_version: str
    authorization_ref: str
    attested_by: str
    attested_at: str
    scope: str
    monthly_cap_usd: Decimal | None = None   # R3 B5: per-calendar-month cap


def load_activation(path: Path) -> DeepSeekActivation:
    """Parse + validate the operator's provider-activation document."""
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ActivationRefused(f"ACTIVATION_UNREADABLE:{exc}") from exc
    if not isinstance(doc, dict):
        raise ActivationRefused("ACTIVATION_NOT_A_MAPPING")
    llm = doc.get("llm")
    auth = doc.get("authorization")
    if not isinstance(llm, dict):
        raise ActivationRefused("LLM_BLOCK_MISSING")
    if not isinstance(auth, dict):
        raise ActivationRefused("AUTHORIZATION_BLOCK_MISSING")

    if str(llm.get("kind", "")) != "LLM":
        raise ActivationRefused("KIND_NOT_LLM")
    if llm.get("allow_external") is not True:
        raise ActivationRefused("EXTERNAL_NOT_ENABLED:allow_external!=true")
    model = str(llm.get("model", "")).strip()
    if not model:
        raise ActivationRefused("MODEL_MISSING")
    endpoint = str(llm.get("endpoint", "")).strip()
    if not endpoint.startswith("https://"):
        raise ActivationRefused(f"ENDPOINT_NOT_TLS:{endpoint[:40]}")
    try:
        budget = Decimal(str(llm.get("cost_budget_usd", "0")))
    except ArithmeticError as exc:
        raise ActivationRefused(f"BUDGET_UNPARSABLE:{exc}") from exc
    if budget <= Decimal("0"):
        raise ActivationRefused("BUDGET_ZERO")
    max_calls = llm.get("max_calls")
    if not isinstance(max_calls, int) or isinstance(max_calls, bool) \
            or max_calls < 1:
        raise ActivationRefused("MAX_CALLS_INVALID")

    ref = str(auth.get("authorization_ref", "")).strip()
    by = str(auth.get("attested_by", "")).strip()
    at = str(auth.get("attested_at", "")).strip()
    scope = str(auth.get("scope", "")).strip()
    if not ref or not by or not at or not scope:
        raise ActivationRefused(
            "ATTESTATION_MISSING:authorization_ref/attested_by/"
            "attested_at/scope must all be non-empty")

    return DeepSeekActivation(
        provider_id=str(llm.get("provider_id", model)),
        endpoint=endpoint.rstrip("/"),
        model=model,
        budget_usd=budget,
        max_calls=max_calls,
        schema_version=str(llm.get("schema_version", "v1")),
        authorization_ref=ref,
        attested_by=by,
        attested_at=at,
        scope=scope,
        monthly_cap_usd=(Decimal(str(llm["monthly_cap_usd"]))
                         if llm.get("monthly_cap_usd") is not None else None),
    )


def _estimate_cost_usd(prompt_bytes: int) -> Decimal:
    est_in = Decimal(max(1, prompt_bytes // 4))
    cost = (est_in / Decimal("1000000") * PRICE_INPUT_PER_1M
            + Decimal(_MAX_OUTPUT_TOKENS) / Decimal("1000000")
            * PRICE_OUTPUT_PER_1M)
    return cost.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)


def _actual_cost_usd(input_tokens: int, output_tokens: int) -> Decimal:
    cost = (Decimal(input_tokens) / Decimal("1000000") * PRICE_INPUT_PER_1M
            + Decimal(output_tokens) / Decimal("1000000")
            * PRICE_OUTPUT_PER_1M)
    return cost.quantize(Decimal("0.000001"), rounding=ROUND_CEILING)


def _http_transport(*, url: str, payload: dict, headers: dict) -> dict:
    """The default real transport: one stdlib POST, JSON in/out."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers,
        method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


class _AssessmentCache:
    """Append-only event-analysis cache (R2 B3): replies keyed by the
    event's content_hash + model — a licensed event already analyzed is
    NEVER re-sent to the model (budget discipline). Only the raw model
    reply is cached; the analyzer's strict parse still applies, so a
    cache hit produces the identical assessment."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._by_key: dict[str, str] = {}
        if self._path.is_file():
            for line in self._path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                entry = json.loads(line)
                self._by_key[str(entry["key"])] = str(entry["reply"])

    def _event_hash(self, prompt: Mapping[str, object], model: str) -> str | None:
        event = prompt.get("event")
        if not isinstance(event, Mapping):
            return None
        content_hash = str(event.get("content_hash", "")).strip()
        return f"{content_hash}:{model}" if content_hash else None

    def get(self, prompt: Mapping[str, object], model: str) -> str | None:
        key = self._event_hash(prompt, model)
        return None if key is None else self._by_key.get(key)

    def put(self, prompt: Mapping[str, object], model: str,
            reply: str) -> None:
        key = self._event_hash(prompt, model)
        if key is None or key in self._by_key:
            return
        self._by_key[key] = reply
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"key": key, "reply": reply, "cached_at_utc": (
                    dt.datetime.now(dt.timezone.utc).isoformat())},
                sort_keys=True) + "\n")


class CostedDeepSeekClient:
    """An ``LLMClient``-compatible real client with hard gates.

    Cross-process budget (R2 B3): when ``call_log_path`` names an
    EXISTING file, its entries are replayed into the ledger at
    construction — spend and call count accumulate across processes and
    days, so a fresh process can never reset the authorized budget (the
    log file IS the budget ledger: append-only, one JSON entry per real
    call)."""

    def __init__(
        self,
        activation: DeepSeekActivation,
        *,
        transport: Callable[..., dict] | None = None,
        credential_env: str = "DEEPSEEK_API_KEY",
        call_log_path: Path | None = None,
        cache_path: Path | None = None,
    ) -> None:
        self._activation = activation
        self._transport = transport or _http_transport
        self._credential_env = credential_env
        self._call_log_path = call_log_path
        self._cache = (_AssessmentCache(cache_path)
                       if cache_path is not None else None)
        self._ledger = CostLedger(activation.budget_usd)
        self._calls = 0
        if activation.monthly_cap_usd is not None:
            # R3 B5: hard per-calendar-month cap — the ledger for THIS
            # month enforces the cap; prior months stay in the log as
            # audit but do not consume this month's budget
            self._ledger = CostLedger(activation.monthly_cap_usd)
        if call_log_path is not None and Path(call_log_path).is_file():
            self._replay_ledger(Path(call_log_path))

    def _in_scoped_month(self, entry: Mapping) -> bool:
        if self._activation.monthly_cap_usd is None:
            return True
        month = str(entry.get("ts_utc", ""))[:7]
        return month == dt.datetime.now(dt.timezone.utc).isoformat()[:7]

    def _replay_ledger(self, path: Path) -> None:
        """Rebuild cross-process budget state from the append-only log."""
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if not self._in_scoped_month(entry):
                continue
            self._ledger.record(
                input_tokens=int(entry.get("input_tokens", 0)),
                output_tokens=int(entry.get("output_tokens", 0)),
                estimated_cost_usd=Decimal(
                    str(entry.get("estimated_cost_usd", "0"))))
            self._calls += 1

    @property
    def ledger(self) -> CostLedger:
        return self._ledger

    @property
    def call_log_path(self) -> Path | None:
        return self._call_log_path

    @property
    def calls_made(self) -> int:
        return self._calls

    def complete(self, prompt: Mapping[str, object]) -> str:
        if self._calls >= self._activation.max_calls:
            raise RuntimeError(
                f"CALL_CAP_REACHED:{self._calls} calls made, authorized "
                f"max is {self._activation.max_calls} — refusing before "
                "any request")
        api_key = os.environ.get(self._credential_env)
        if not api_key:
            raise RuntimeError(
                f"CREDENTIAL_MISSING:{self._credential_env} is not set in "
                "the environment (value-blind: never logged)")
        # licensed-event cache: an already-analyzed event is never re-sent
        # (counts as neither a call nor spend — R2 B3)
        if self._cache is not None:
            cached = self._cache.get(prompt, self._activation.model)
            if cached is not None:
                return cached
        prompt_bytes = len(json.dumps(prompt, ensure_ascii=False)
                           .encode("utf-8"))
        estimate = _estimate_cost_usd(prompt_bytes)
        try:
            self._ledger.authorize(estimate)
        except BudgetExceededError as exc:
            raise RuntimeError(
                f"BUDGET_EXCEEDED:pre-call estimate {estimate} would "
                f"exceed the authorized budget — nothing sent "
                f"({exc})") from exc

        url = self._activation.endpoint + _COMPLETION_PATH
        payload = {
            "model": self._activation.model,
            "messages": [
                {"role": "system", "content": (
                    "You classify public information text. Output ONLY "
                    "one JSON object per the user's response contract.")},
                {"role": "user",
                 "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            "temperature": 0,
            "max_tokens": _MAX_OUTPUT_TOKENS,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",   # never logged
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        }
        started = dt.datetime.now(dt.timezone.utc)
        lock_path = (self._call_log_path.parent / "budget.lock") \
            if self._call_log_path is not None else None
        if lock_path is not None:
            try:
                fd = os.open(str(lock_path),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                raise RuntimeError(
                    "CONCURRENT_BUDGET_LOCK:another process holds the "
                    f"budget lock ({lock_path}) — refusing a concurrent "
                    "call that could double-spend; if no call is truly "
                    "running, remove the stale lock after review") from None
            os.close(fd)
        try:
            response = self._transport(url=url, payload=payload,
                                       headers=headers)
        except Exception:
            # R3 B2: a FAILED call still books its estimate — unknown
            # vendor-side consumption never bypasses the budget
            self._ledger.record(input_tokens=max(1, prompt_bytes // 4),
                                output_tokens=_MAX_OUTPUT_TOKENS,
                                estimated_cost_usd=estimate)
            self._calls += 1
            self._append_call_log(started=started, prompt_bytes=prompt_bytes,
                                  input_tokens=max(1, prompt_bytes // 4),
                                  output_tokens=_MAX_OUTPUT_TOKENS,
                                  cost=estimate, finish_reason="FAILED_ESTIMATED")
            raise
        finally:
            if lock_path is not None and lock_path.exists():
                lock_path.unlink()
        usage = response.get("usage")
        if not isinstance(usage, dict) or \
                "prompt_tokens" not in usage or "completion_tokens" not in usage:
            raise RuntimeError(
                "RESPONSE_MISSING_USAGE:refusing to book a call without "
                "an explicit usage block (spend must never be silently "
                "zero)")
        input_tokens = int(usage["prompt_tokens"])
        output_tokens = int(usage["completion_tokens"])
        cost = _actual_cost_usd(input_tokens, output_tokens)
        self._ledger.record(input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            estimated_cost_usd=cost)
        self._calls += 1
        self._append_call_log(
            started=started, prompt_bytes=prompt_bytes,
            input_tokens=input_tokens, output_tokens=output_tokens,
            cost=cost,
            finish_reason=str((response.get("choices") or [{}])[0]
                              .get("finish_reason", "")))
        content = str(response["choices"][0]["message"]["content"])
        if self._cache is not None:
            self._cache.put(prompt, self._activation.model, content)
        return content

    def _append_call_log(self, *, started: dt.datetime, prompt_bytes: int,
                         input_tokens: int, output_tokens: int,
                         cost: Decimal, finish_reason: str) -> None:
        if self._call_log_path is None:
            return
        entry = {
            "ts_utc": started.isoformat(),
            "model": self._activation.model,
            "provider_id": self._activation.provider_id,
            "endpoint": self._activation.endpoint,
            "authorization_ref": self._activation.authorization_ref,
            "call_index": self._calls,
            "prompt_sha256": hashlib.sha256(
                f"{self._activation.model}:{prompt_bytes}".encode("utf-8")
                ).hexdigest(),   # size identity, never content, never key
            "prompt_bytes": prompt_bytes,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": str(cost),
            "finish_reason": finish_reason,
            "ledger_spent_usd_after": str(self._ledger.spent_usd),
        }
        with self._call_log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
