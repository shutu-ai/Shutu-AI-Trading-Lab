"""Trading Cockpit — read-only operations dashboard generator (产品化整改).

Read-only contract (hard constraint):
- The cockpit modules ONLY read real artifacts (JSON via open(...,"r"),
  SQLite via ``mode=ro`` URIs) and write exactly one file: the generated
  HTML report. They never write to trading state, ledgers, authorization
  state, or any state path. They do not import oms/risk/broker/business
  modules — a standalone stdlib-only consumer of on-disk evidence, plus
  its cockpit siblings:
      discovery.py   artifact discovery + fail-soft readers
      metrics.py     pure derivations (equity curves, budget sums, deltas)
      support.py     shared constants + status vocabulary + readers
      blocks_data.py hero / run-status / schedule / accounts / competition /
                     learning / AI research blocks
      blocks_ops.py  DeepSeek / data-quality / heartbeat / report-index /
                     milestones / alerts blocks
      blocks_business_overview.py  统一投资者总览 — the seven investor
                     questions (R11 F2/F3) aggregated from the same real
                     artifacts + links to the detail pages
      page.py        HTML components + page skeleton (local echarts.min.js)

Latest-run discovery contract (unchanged):
- No run directory is ever hardcoded. discovery.py scans the runs / merged /
  updates trees, parses the timestamp out of each directory name, and
  resolves the newest artifact-bearing candidate (both ``<run>/summary.json``
  and ``<run>/daily_cycle/summary.json`` layouts). Shadow accounts follow
  the newest forward-run copy. A newer incomplete run directory is
  disclosed in the alerts block.

Three-state discipline (P0):
- Every headline block shows three independent chips: EXISTS 数据存在 /
  LATEST 数据最新 / SUCCESS 业务成功. A PENDING cycle is a legal business
  state: it renders as PENDING (neither success nor failure). Missing data
  renders NOT_STARTED / UNKNOWN — never placeholders, never a crash.

Honesty contract:
- Every displayed value comes verbatim from a real artifact, or is a count
  derived from a real artifact, or is a declared derivation (equity-curve
  return/drawdown, budget sums, weight deltas, trigger-rule simulation
  labelled 推演). The no-fabrication test recomputes the same derivations
  from the raw artifacts.

Usage:
    python cockpit/generate.py --out cockpit/index.html
    pwsh -File cockpit/refresh.ps1     (schtasks snapshot + regenerate + open)
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

try:
    from discovery import (  # noqa: F401  (re-exported for tests/cli)
        SOURCE_KEYS,
        auth_a_day_usage,
        discover_sources,
        mtime_iso,
        read_daily_requests_ro,
        read_json,
        read_jsonl,
        read_sqlite_rows_ro,
        read_text,
    )
    from metrics import (  # noqa: F401
        budget_totals,
        equity_series,
        max_drawdown_pct,
        normalize_schtasks_date,
        parse_provider_activation,
        return_pct,
        verdict_distribution_rows,
        weight_deltas,
    )
    from page import (  # noqa: F401  (re-exported)
        block_html,
        chip,
        details_html,
        esc,
        kpi_card,
        kv_rows,
        render_page,
        state_trio,
        table,
        ul,
    )
    from support import (  # noqa: F401
        AI_ROUNDS_CAP,
        HEARTBEAT_STALE_HOURS,
        NOT_STARTED,
        REPORT_INDEX_CAP,
        TRIGGER_MIN_GAP_DAYS,
        UNKNOWN,
        WAITING_DATA,
        evaluate_trigger_rule,
        heartbeat_verdict,
        latest_train_end,
    )
    from blocks_data import (  # noqa: F401
        build_accounts,
        build_ai_research,
        build_competition,
        build_hero,
        build_learning,
        build_run_status,
        build_schedule,
    )
    from blocks_ops import (  # noqa: F401
        build_alerts,
        build_data_quality,
        build_deepseek,
        build_heartbeat,
        build_milestones,
        build_ops_quality,
        build_report_index,
    )
    from blocks_business_overview import build_business_overview  # noqa: F401
except ImportError:  # unusual invocation modes: make this script's dir importable
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from discovery import (  # noqa: F401
        SOURCE_KEYS,
        auth_a_day_usage,
        discover_sources,
        mtime_iso,
        read_daily_requests_ro,
        read_json,
        read_jsonl,
        read_sqlite_rows_ro,
        read_text,
    )
    from metrics import (  # noqa: F401
        budget_totals,
        equity_series,
        max_drawdown_pct,
        normalize_schtasks_date,
        parse_provider_activation,
        return_pct,
        verdict_distribution_rows,
        weight_deltas,
    )
    from page import (  # noqa: F401
        block_html,
        chip,
        details_html,
        esc,
        kpi_card,
        kv_rows,
        render_page,
        state_trio,
        table,
        ul,
    )
    from support import (  # noqa: F401
        AI_ROUNDS_CAP,
        HEARTBEAT_STALE_HOURS,
        NOT_STARTED,
        REPORT_INDEX_CAP,
        TRIGGER_MIN_GAP_DAYS,
        UNKNOWN,
        WAITING_DATA,
        evaluate_trigger_rule,
        heartbeat_verdict,
        latest_train_end,
    )
    from blocks_data import (  # noqa: F401
        build_accounts,
        build_ai_research,
        build_competition,
        build_hero,
        build_learning,
        build_run_status,
        build_schedule,
    )
    from blocks_ops import (  # noqa: F401
        build_alerts,
        build_data_quality,
        build_deepseek,
        build_heartbeat,
        build_milestones,
        build_ops_quality,
        build_report_index,
    )
    from blocks_business_overview import build_business_overview  # noqa: F401

__all__ = [
    "SOURCE_KEYS",
    "generate_html",
    "read_daily_requests_ro",
    "auth_a_day_usage",
    "heartbeat_verdict",
    "evaluate_trigger_rule",
    "latest_train_end",
    "main",
]

# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

_BUILDERS = (
    build_hero,
    # §6 (2026-12-07): PARTIAL / sub-stage failures top the page — alerts
    # render immediately after the hero, above every other block.
    build_alerts,
    # R11 F2/F3 (统一投资者驾驶舱): the seven investor questions answered
    # from real artifacts, directly under the hero/alerts — this page stays
    # the single unified entry; detail blocks below remain the source of
    # truth (the overview only aggregates + links to them).
    build_business_overview,
    build_run_status,
    build_schedule,
    build_ops_quality,
    build_accounts,
    build_competition,
    build_learning,
    build_ai_research,
    build_deepseek,
    build_data_quality,
    build_heartbeat,
    build_report_index,
    build_milestones,
)


def generate_html(sources: dict | None = None,
                  generated_at: str | None = None,
                  html_dir: Path | None = None,
                  cockpit_dir: Path | None = None) -> str:
    """Build the full dashboard HTML from the given (real) sources.
    ``sources=None`` discovers the latest runs on this machine.
    ``html_dir`` is where the HTML will be written; relative report-index
    links are computed against it. Charts receive a payload of verbatim
    artifact strings (shadow equity curves, learning weight evolution).
    ``cockpit_dir`` relocates the cockpit-directory slots (the schedule
    snapshot the nightly wrapper writes next to the generated page when
    running from a frozen worktree)."""
    if sources is not None:
        src = dict(sources)
    else:
        src = dict(discover_sources(cockpit_dir=cockpit_dir))
    if generated_at is None:
        generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    charts: dict = {}
    blocks: list[str] = []
    for build in _BUILDERS:
        try:
            if build is build_report_index or build is build_business_overview:
                blocks.append(build(src, html_dir))
            elif build is build_accounts or build is build_learning:
                blocks.append(build(src, charts))
            else:
                blocks.append(build(src))
        except Exception as exc:  # fail-soft: a broken block must not kill the page
            blocks.append(block_html(
                build.__name__.replace("build_", "").replace("_", "-"),
                "区块渲染失败（如实标注）", UNKNOWN,
                [], f"<p>{esc(type(exc).__name__)}: {esc(exc)}</p>"))
    return render_page(blocks, generated_at, charts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate the read-only Trading Cockpit dashboard HTML.")
    parser.add_argument("--out", default="cockpit/index.html", help="output HTML path")
    parser.add_argument(
        "--cockpit-dir", default=None,
        help="cockpit directory whose schedule_snapshot.json feeds the "
             "scheduling block (default: this module's own directory)")
    args = parser.parse_args(argv)
    out = Path(args.out)
    cockpit_dir = Path(args.cockpit_dir) if args.cockpit_dir else None
    page = generate_html(html_dir=out.resolve().parent, cockpit_dir=cockpit_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"cockpit written: {out.resolve()} ({len(page)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
