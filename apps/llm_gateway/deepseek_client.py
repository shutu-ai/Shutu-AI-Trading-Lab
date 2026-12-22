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

__all__ = [
    "PRICE_INPUT_PER_1M", "PRICE_OUTPUT_PER_1M", "ActivationRefused",
    "DeepSeekActivation", "CostedDeepSeekClient", "load_activation",
]

PRICE_INPUT_PER_1M = Decimal("0.27")    # deepseek-chat, documented 2026-11-28
PRICE_OUTPUT_PER_1M = Decimal("1.10")   # deepseek-chat, documented 2026-11-28
_MAX_OUTPUT_TOKENS = 512                # default request max_tokens (estimate base)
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


def _estimate_cost_usd(prompt_bytes: int, max_output_tokens: int = _MAX_OUTPUT_TOKENS) -> Decimal:
    est_in = Decimal(max(1, prompt_bytes // 4))
    cost = (est_in / Decimal("1000000") * PRICE_INPUT_PER_1M
            + Decimal(max_output_tokens) / Decimal("1000000")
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
    """An ``LLMClient``-compatible real client behind a persistent
    SQLite budget transaction (R4 T1.2): reservation written BEFORE the
    call under BEGIN IMMEDIATE (concurrent processes re-read the
    ledger), actual cost confirmed from the usage block, failures booked
    at the estimate, unknown consumption parked conservatively. The
    optional JSONL call log remains the human-auditable mirror."""

    def __init__(
        self,
        activation: DeepSeekActivation,
        *,
        transport: Callable[..., dict] | None = None,
        credential_env: str = "DEEPSEEK_API_KEY",
        call_log_path: Path | None = None,
        cache_path: Path | None = None,
        budget_db_path: Path | None = None,
        max_output_tokens: int = _MAX_OUTPUT_TOKENS,
    ) -> None:
        from apps.llm_gateway.budget import BudgetLedger, BudgetTransaction, Caps

        # the structured-analysis reply contract must FIT in max_tokens —
        # a truncated reply is unparsable and the call is still booked
        # (found on a real call, 2026-12-08 §6); the estimate uses the
        # SAME cap (spend conservatism preserved)
        if not isinstance(max_output_tokens, int) or max_output_tokens < 64:
            raise ValueError(
                f"MAX_OUTPUT_TOKENS_INVALID: {max_output_tokens!r} "
                "(int >= 64 required)")
        self._max_output_tokens = max_output_tokens
        self._activation = activation
        self._transport = transport or _http_transport
        self._credential_env = credential_env
        self._call_log_path = call_log_path
        self._cache = (_AssessmentCache(cache_path)
                       if cache_path is not None else None)
        if budget_db_path is None:
            if call_log_path is not None:
                # R5-R7 closure fix: unify on <log-dir>/budget.sqlite3 so
                # every caller (daily cycle, R7 research) shares ONE
                # ledger — with_suffix() previously split the daily
                # client onto llm_calls.sqlite3, fragmenting the budget.
                budget_db_path = Path(call_log_path).parent / "budget.sqlite3"
            else:
                budget_db_path = Path("budget.sqlite3")
        self._caps = Caps(total_usd=activation.budget_usd,
                          monthly_usd=activation.monthly_cap_usd,
                          max_calls=activation.max_calls)
        self._ledger = BudgetLedger(budget_db_path, self._caps)
        self._ledger.reconcile_orphans()
        self._txn: BudgetTransaction | None = None
        self._calls = 0

    @property
    def ledger(self) -> "BudgetLedger":
        return self._ledger

    @property
    def model(self) -> str:
        return self._activation.model

    @property
    def spent_usd(self) -> Decimal:
        return self._ledger.occupied_usd()

    @property
    def budget_usd(self) -> Decimal:
        cap = self._caps.monthly_usd or self._caps.total_usd
        return Decimal(str(cap))

    @property
    def remaining_usd(self) -> Decimal:
        return self.budget_usd - self.spent_usd

    @property
    def calls_made(self) -> int:
        return self._ledger.calls_in_scope()

    @property
    def call_log_path(self) -> Path | None:
        return self._call_log_path

    def complete(self, prompt: Mapping[str, object]) -> str:
        api_key = os.environ.get(self._credential_env)
        if not api_key:
            raise RuntimeError(
                f"CREDENTIAL_MISSING:{self._credential_env} is not set in "
                "the environment (value-blind: never logged)")
        contract = prompt.get("response_contract")
        compact = isinstance(contract, Mapping) and contract.get("format") == "r10_compact_v1"
        # Event-only cache keys cannot represent time-dependent R10 context.
        cache = None if compact else self._cache
        # licensed-event cache: an already-analyzed event is never re-sent
        # (counts as neither a call nor spend — R2 B3)
        if cache is not None:
            cached = cache.get(prompt, self._activation.model)
            if cached is not None:
                # hit-rate accounting only — never a call, never spend
                self._append_call_log(
                    started=dt.datetime.now(dt.timezone.utc),
                    prompt_bytes=len(json.dumps(prompt, ensure_ascii=False)
                                     .encode("utf-8")),
                    input_tokens=0, output_tokens=0, cost=Decimal("0"),
                    finish_reason="CACHE_HIT", latency_ms=0, cache_hit=True)
                return cached
        prompt_bytes = len(json.dumps(prompt, ensure_ascii=False)
                           .encode("utf-8"))
        estimate = _estimate_cost_usd(prompt_bytes, self._max_output_tokens)

        # R4 T1.2 budget transaction: atomic cross-process re-read +
        # persistent PENDING reservation BEFORE any bytes are sent; all
        # caps (total/monthly/calls) enforced inside the reservation.
        from apps.llm_gateway.budget import BudgetExceeded, BudgetTransaction

        txn = BudgetTransaction(self._ledger)
        try:
            txn.reserve(model=self._activation.model, est_cost=estimate)
        except BudgetExceeded as exc:
            raise RuntimeError(
                f"BUDGET_EXCEEDED:{exc} — nothing sent") from exc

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
            "max_tokens": self._max_output_tokens,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",   # never logged
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        }
        started = dt.datetime.now(dt.timezone.utc)
        est_in = max(1, prompt_bytes // 4)
        try:
            response = self._transport(url=url, payload=payload,
                                       headers=headers)
        except Exception as exc:
            # failed call: the estimate stays booked (FAILED_ESTIMATED) —
            # unknown vendor-side consumption never bypasses the budget
            txn.fail_estimated(f"transport exception: {type(exc).__name__}")
            self._append_call_log(started=started, prompt_bytes=prompt_bytes,
                                  input_tokens=est_in,
                                  output_tokens=self._max_output_tokens,
                                  cost=estimate,
                                  finish_reason="FAILED_ESTIMATED")
            raise
        usage = response.get("usage")
        if not isinstance(usage, dict) or \
                "prompt_tokens" not in usage or "completion_tokens" not in usage:
            # no provable consumption: park conservatively at the estimate
            txn.unknown("response missing usage block")
            self._append_call_log(started=started, prompt_bytes=prompt_bytes,
                                  input_tokens=est_in,
                                  output_tokens=self._max_output_tokens,
                                  cost=estimate,
                                  finish_reason="UNKNOWN_NO_USAGE")
            raise RuntimeError(
                "RESPONSE_MISSING_USAGE:refusing to book a call without "
                "an explicit usage block — reservation parked at the "
                "conservative estimate (reconciliation required)")
        input_tokens = int(usage["prompt_tokens"])
        output_tokens = int(usage["completion_tokens"])
        cost = _actual_cost_usd(input_tokens, output_tokens)
        txn.confirm(actual_cost=cost, tokens=(input_tokens, output_tokens))
        latency_ms = int((dt.datetime.now(dt.timezone.utc) - started)
                         .total_seconds() * 1000)
        self._append_call_log(
            started=started, prompt_bytes=prompt_bytes,
            input_tokens=input_tokens, output_tokens=output_tokens,
            cost=cost, latency_ms=latency_ms, cache_hit=False,
            finish_reason=str((response.get("choices") or [{}])[0]
                              .get("finish_reason", "")))
        if compact:
            # Usage is already booked. Never accept even syntactically valid
            # JSON from an incomplete generation.
            choice = (response.get("choices") or [{}])[0]
            if choice.get("finish_reason") != "stop":
                return ""
        content = str(response["choices"][0]["message"]["content"])
        if cache is not None:
            cache.put(prompt, self._activation.model, content)
        return content

    def _append_call_log(self, *, started: dt.datetime, prompt_bytes: int,
                         input_tokens: int, output_tokens: int,
                         cost: Decimal, finish_reason: str,
                         latency_ms: int | None = None,
                         cache_hit: bool = False) -> None:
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
            # R4 经营指标: latency + cache hits for the business-validation
            # ledger (per-day/per-month rollups derive from these entries)
            "latency_ms": latency_ms,
            "cache_hit": cache_hit,
            "ledger_spent_usd_after": str(self._ledger.occupied_usd()),
        }
        with self._call_log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
