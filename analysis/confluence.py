"""Stage 9 research diagnostics for cross-timeframe AOI intersections."""

from collections.abc import Mapping
from itertools import combinations
from math import isfinite

from analysis.aoi import AOIReport

DIRECTIONAL = {"BULLISH", "BEARISH"}


def compare_zones(reports: Mapping[str, AOIReport]) -> list[dict[str, object]]:
    """Compare active zones across frames, using the full AOI reports."""
    zones_by_frame = {
        timeframe: sorted(report.active(), key=lambda zone: zone["id"])
        for timeframe, report in reports.items()
    }
    intersections = []
    for first_tf, second_tf in combinations(sorted(zones_by_frame), 2):
        for first in zones_by_frame[first_tf]:
            for second in zones_by_frame[second_tf]:
                first_low, first_high = float(first["lower"]), float(first["upper"])
                second_low, second_high = float(second["lower"]), float(second["upper"])
                if not all(map(isfinite, (first_low, first_high, second_low, second_high))):
                    continue
                lower, upper = max(first_low, second_low), min(first_high, second_high)
                if lower >= upper:
                    continue
                first_bias, second_bias = first["bias"], second["bias"]
                relationship = "NEUTRAL"
                if first_bias in DIRECTIONAL and second_bias in DIRECTIONAL:
                    relationship = "ALIGNED" if first_bias == second_bias else "CONFLICT"
                intersections.append({
                    "timeframes": [first_tf, second_tf],
                    "zone_ids": [first["id"], second["id"]],
                    "biases": [first_bias, second_bias],
                    "lower": lower,
                    "upper": upper,
                    "relationship": relationship,
                })
    return intersections
