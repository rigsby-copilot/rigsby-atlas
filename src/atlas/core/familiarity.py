"""Road familiarity levels and scores (spec 3.1)."""
from __future__ import annotations

import math

from .models import FamiliarityLevel

LABELS = ("Unexplored", "Encountered", "Getting familiar", "Familiar", "Well known")
COLOURS = ("#9CA3AF", "#3B82F6", "#EAB308", "#F97316", "#16A34A")


def levels(thresholds=(1, 3, 6, 10)) -> list[FamiliarityLevel]:
    bounds = (0, *thresholds)
    return [FamiliarityLevel(b, label, colour) for b, label, colour in zip(bounds, LABELS, COLOURS)]


def level_for(count: int, thresholds=(1, 3, 6, 10)) -> FamiliarityLevel:
    chosen = levels(thresholds)[0]
    for lvl in levels(thresholds):
        if count >= lvl.min_count:
            chosen = lvl
    return chosen


def familiarity_score(count: int, well_known: int = 10) -> float:
    """0 for never travelled, rising to 1 at the "well known" threshold.

    Logarithmic, because the first few traversals matter much more than the
    twentieth. This is evidence of familiarity, not proof (spec principle 3).
    """
    if count <= 0:
        return 0.0
    return min(1.0, math.log1p(count) / math.log1p(well_known))
