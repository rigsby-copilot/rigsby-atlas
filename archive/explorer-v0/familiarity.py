def familiarity_style(passes: int) -> tuple[str, str]:
    """Return (color, label) for the road-familiarity scale."""
    if passes <= 0:
        return "#9CA3AF", "Unexplored"
    if passes <= 2:
        return "#3B82F6", "Encountered"
    if passes <= 5:
        return "#EAB308", "Getting familiar"
    if passes <= 9:
        return "#F97316", "Familiar"
    return "#16A34A", "Well known"
