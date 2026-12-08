"""B-line per-source coverage reporting: converted counts, wire spend
and honest NOT_AUTHORIZED/NO_DATA states — the operator's picture of
what each source actually delivered in a window.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["coverage_report"]


def coverage_report(results: Mapping[str, Any], *,
                    registry: Mapping[str, Any] | None = None,
                    window: tuple[str, str]) -> dict[str, Any]:
    """``results`` maps source_id → FetchResult or None; ``registry`` (the
    executor registry) adds never-fetched sources with their honest
    authorization state. Blocked sources render ``NOT_AUTHORIZED``;
    authorized but unfetched render ``NO_DATA``."""
    report: dict[str, Any] = {"window": window}
    source_ids = list(registry.keys()) if registry is not None \
        else list(results.keys())
    for source_id in source_ids:
        result = results.get(source_id)
        entry = (registry or {}).get(source_id, result)
        if getattr(entry, "authorized", True) is False:
            report[source_id] = {"status": "NOT_AUTHORIZED",
                                 "converted": 0, "requests_spent": 0}
            continue
        stats = getattr(result, "stats", None) if result is not None else None
        if stats is None:
            report[source_id] = {"status": "NO_DATA",
                                 "converted": 0, "requests_spent": 0}
            continue
        report[source_id] = {
            "status": "OK" if stats.converted > 0 else "NO_DATA",
            "converted": stats.converted,
            "conversion_refused": stats.conversion_refused,
            "requests_spent": stats.requests_spent,
        }
    return report
