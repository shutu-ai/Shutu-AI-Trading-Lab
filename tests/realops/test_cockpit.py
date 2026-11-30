"""Cockpit (R5-R7 D线) read-only generator tests.

Pinned contracts:

- Missing real artifacts degrade gracefully: the affected block renders an
  honest NOT_STARTED / UNKNOWN section — never placeholder metrics, never a
  crashed page (all nine blocks still present).
- Every block carries evidence-path annotations (data-evidence attribute and
  a visible 证据: footer line), including blocks whose sources are missing.
- No fabricated metric values: every number visible in the generated HTML
  must appear in the real source artifacts (or be a count derived from them,
  or an explicitly-exempt generated timestamp).
- Read-only independence: the generator only imports the stdlib, opens
  artifacts read-only (SQLite via mode=ro), performs exactly one write —
  the report itself — and never touches OMS/risk/ledger modules.
"""

from __future__ import annotations

import ast
import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location(
    "cockpit_generate", REPO_ROOT / "cockpit" / "generate.py"
)
cockpit_generate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cockpit_generate)  # noqa: E402

mod = cockpit_generate

EXPECTED_BLOCK_IDS = [
    "run-status", "data-quality", "competition", "shadow", "deepseek",
    "learning", "champion", "alerts", "milestones",
]

ALL_REAL = all(p.exists() for p in mod.DEFAULT_SOURCES.values())
# These two are expected to be absent today (JSONL migrated into SQLite;
# first-forward acceptance evidence is written by tonight's wrapper) and are
# honestly rendered as such — they do not block the real-data tests.
EXPECTED_ABSENT = {"llm_calls_jsonl", "first_forward_evidence"}
CORE_REAL = all(p.exists() for k, p in mod.DEFAULT_SOURCES.items()
                if k not in EXPECTED_ABSENT)


def _missing_sources(tmp_path: Path) -> dict[str, Path]:
    return {name: tmp_path / f"missing__{name}" for name in mod.DEFAULT_SOURCES}


def _sections(html: str) -> dict[str, str]:
    found = re.findall(
        r'<section class="block[^"]*" id="([^"]+)"[^>]*data-status="([^"]*)"', html)
    return dict(found)


# ---------------------------------------------------------------------------
# 1. Graceful NOT_STARTED degradation when every real file is missing
# ---------------------------------------------------------------------------


def test_missing_sources_render_not_started_blocks(tmp_path):
    html = mod.generate_html(sources=_missing_sources(tmp_path), generated_at="FIXED")
    statuses = _sections(html)
    assert set(statuses) == set(EXPECTED_BLOCK_IDS), "all nine blocks must still render"

    # Blocks whose whole existence depends on one file declare NOT_STARTED.
    assert statuses["shadow"] == "NOT_STARTED"
    assert statuses["run-status"] == "NOT_STARTED"
    # Blocks that at least list what is missing declare UNKNOWN.
    for bid in ("data-quality", "competition", "deepseek", "learning", "champion"):
        assert statuses[bid] == "UNKNOWN", (bid, statuses[bid])

    # Honest vocabulary present, and none of the missing areas shows numbers.
    assert "NOT_STARTED" in html
    assert "等待数据" in html
    assert "UNKNOWN" in html
    assert "shadow_accounts.json" in html  # the probed path is disclosed


def test_missing_sources_still_carry_evidence_paths(tmp_path):
    html = mod.generate_html(sources=_missing_sources(tmp_path), generated_at="FIXED")
    evidences = re.findall(r'data-evidence="([^"]*)"', html)
    assert len(evidences) == len(EXPECTED_BLOCK_IDS)
    assert all(e.strip() for e in evidences), "evidence annotation even when files are missing"


# ---------------------------------------------------------------------------
# 2. Evidence-path annotations on every block (real artifacts)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CORE_REAL, reason="real cockpit evidence paths not present")
def test_every_block_carries_evidence_paths():
    html = mod.generate_html(generated_at="FIXED")
    sections = re.split(r'(?=<section class="block)', html)
    blocks = [s for s in sections if s.startswith('<section class="block')]
    assert len(blocks) == len(EXPECTED_BLOCK_IDS)
    for block in blocks:
        bid = re.search(r'id="([^"]+)"', block).group(1)
        assert bid in EXPECTED_BLOCK_IDS
        evidence = re.search(r'data-evidence="([^"]*)"', block).group(1)
        assert evidence.strip(), f"block {bid} lacks evidence paths"
        assert "证据:" in block, f"block {bid} lacks a visible evidence footer"
        # annotated paths must be real existing artifacts (or repo/doc refs);
        # expected-absent sources stay annotated but are excluded from the check
        expected_absent_paths = {str(mod.DEFAULT_SOURCES[k]) for k in EXPECTED_ABSENT}
        for path in evidence.split(" | "):
            core = path.split("（")[0].strip()
            if core.startswith("C:") or core.startswith("src/") or core.startswith("docs/"):
                if core in expected_absent_paths:
                    continue
                assert (REPO_ROOT / core.replace("/", "\\")).exists() or Path(core).exists(), (
                    f"block {bid} annotates a non-existent evidence path: {path}")


# ---------------------------------------------------------------------------
# 3. No fabricated metric values anywhere in the rendered HTML
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CORE_REAL, reason="real cockpit evidence paths not present")
def test_no_fabricated_metric_values():
    html = mod.generate_html(generated_at="2026-11-30T00:00:00Z")

    # corpus: every real source's full text + the evidence path strings
    corpus_parts: list[str] = []
    for path in mod.DEFAULT_SOURCES.values():
        corpus_parts.append(str(path))
        if not path.exists() or path.is_dir():
            continue
        if path.suffix == ".sqlite3":
            rows, _ = mod.read_sqlite_rows_ro(path)
            corpus_parts.append(json.dumps([list(map(str, r)) for r in rows]))
        else:
            corpus_parts.append(path.read_text(encoding="utf-8", errors="replace"))
    corpus = "\n".join(corpus_parts)

    visible = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    visible = re.sub(r"<script>.*?</script>", " ", visible, flags=re.S)
    visible = re.sub(r'<span data-exempt="generated-at">.*?</span>', " ", visible, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"<!--.*?-->", " ", visible, flags=re.S)
    import html as html_lib
    visible = html_lib.unescape(visible)

    # counts/derivations the generator is allowed to compute from real data
    rep, _ = mod.read_json(mod.DEFAULT_SOURCES["competition_report"])
    learning, _ = mod.read_json(mod.DEFAULT_SOURCES["learning_replay"])
    fwd, _ = mod.read_json(mod.DEFAULT_SOURCES["forward_evidence"])
    shadow, _ = mod.read_json(mod.DEFAULT_SOURCES["shadow_accounts"])
    auth, _ = mod.read_json(mod.DEFAULT_SOURCES["auth_states"])
    state, _ = mod.read_json(mod.DEFAULT_SOURCES["daily_state"])
    budget_rows, _ = mod.read_sqlite_rows_ro(mod.DEFAULT_SOURCES["budget_sqlite"])
    calls_rows, _ = mod.read_sqlite_rows_ro(mod.DEFAULT_SOURCES["llm_calls_sqlite"])
    legacy_rows, _ = mod.read_jsonl(mod.DEFAULT_SOURCES["legacy_llm_jsonl"])

    ranking = rep.get("ranking") or []
    runs = (fwd.get("forward_run_evidence") or {}).get("runs") or []
    folds = (rep.get("walk_forward") or {}).get("folds") or []
    versions = learning.get("versions") or []
    asof_date = dt.date.fromisoformat(str(fwd.get("forward_run_evidence", {}).get("date")))
    gap = (asof_date - mod.latest_train_end(learning)).days

    derived = {str(gap), str(mod.TRIGGER_MIN_GAP_DAYS)}
    derived |= {str(i) for i in range(0, len(ranking) + 1)}   # rank column / counts
    derived |= {str(i) for i in range(0, len(runs) + 1)}      # run index column
    for n in (len(ranking), len(runs), len(folds), len(versions),
              len(budget_rows), len(calls_rows), len(legacy_rows),
              len(shadow.get("accounts") or {}), len(auth.get("states") or {}),
              len(state.get("blocked_cycles") or []), len(state.get("completed_cycles") or []),
              budget_rows and sum(1 for r in budget_rows if r[4] == "COMMITTED")):
        derived.add(str(n))

    fabricated = []
    for token in re.findall(r"\d+(?:\.\d+)?", visible):
        if token not in corpus and token not in derived:
            fabricated.append(token)
    assert not fabricated, f"numbers not traceable to real artifacts: {fabricated[:20]}"


# ---------------------------------------------------------------------------
# 4. Read-only + independence guarantees (AST-level)
# ---------------------------------------------------------------------------


def test_readonly_and_independence_guarantees():
    source = (REPO_ROOT / "cockpit" / "generate.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    # stdlib-only, no production-module or network imports
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    allowed = {"__future__", "argparse", "datetime", "html", "json", "sqlite3", "pathlib"}
    assert imported <= allowed, f"unexpected imports: {imported - allowed}"

    # file writes: only the report itself ("w"); everything else read modes
    write_modes = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fname = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if fname == "open":
                mode = None
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = kw.value.value
                assert mode in ("r", "w"), f"open() with unexpected mode {mode!r}"
                if mode == "w":
                    write_modes.append(node)
    assert len(write_modes) == 1, "exactly one write: the generated report"

    # SQLite is read-only; no ledger/state mutation statements anywhere
    assert "mode=ro" in source
    for forbidden in ("INSERT INTO", "UPDATE ", "DELETE FROM", "CREATE TABLE",
                      "DROP TABLE", ".commit(", "executescript"):
        assert forbidden not in source, f"forbidden write construct: {forbidden}"


# ---------------------------------------------------------------------------
# 5. Single-file page: inline styling, both themes, no external references
# ---------------------------------------------------------------------------


def test_page_is_self_contained_with_both_themes(tmp_path):
    html = mod.generate_html(sources=_missing_sources(tmp_path), generated_at="FIXED")
    assert "<style>" in html
    assert "prefers-color-scheme:dark" in html
    assert 'data-theme="dark"' in html  # manual override theme
    assert 'name="viewport"' in html
    assert "<script src=" not in html
    assert 'rel="stylesheet"' not in html
    assert not re.search(r'(src|href)="https?://', html), "no external CDN/resource references"
    assert 'data-exempt="generated-at"' in html  # timestamp exemption is explicit


# ---------------------------------------------------------------------------
# 6. Granular case: only the first-forward acceptance evidence is missing
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CORE_REAL, reason="real cockpit evidence paths not present")
def test_first_forward_evidence_missing_marks_not_started(tmp_path):
    sources = dict(mod.DEFAULT_SOURCES)
    sources["first_forward_evidence"] = tmp_path / "absent_acceptance_evidence.json"
    html = mod.generate_html(sources=sources, generated_at="FIXED")
    statuses = _sections(html)
    assert statuses["run-status"] == "REAL"      # everything else is real data
    assert statuses["competition"] == "REAL"
    run_status_block = re.search(
        r'<section class="block[^"]*" id="run-status".*?</section>', html, re.S).group(0)
    assert "NOT_STARTED" in run_status_block
    assert "acceptance_evidence.json" in run_status_block
