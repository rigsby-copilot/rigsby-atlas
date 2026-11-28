from explorer.familiarity import familiarity_style


def test_familiarity_bands():
    assert familiarity_style(0)[1] == "Unexplored"
    assert familiarity_style(1)[1] == "Encountered"
    assert familiarity_style(3)[1] == "Getting familiar"
    assert familiarity_style(6)[1] == "Familiar"
    assert familiarity_style(10)[1] == "Well known"
