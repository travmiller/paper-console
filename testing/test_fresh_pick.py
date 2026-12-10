from app.fresh_pick import pick_fresh


def test_pick_fresh_does_not_repeat_until_half_the_list_is_used():
    items = [f"quote {n}" for n in range(10)]
    picks = [pick_fresh("test_quotes", items)[0] for _ in range(5)]
    assert len(set(picks)) == 5


def test_pick_fresh_still_picks_from_a_tiny_list():
    assert pick_fresh("test_one", ["only"]) == ["only"]
    assert pick_fresh("test_one", ["only"]) == ["only"]


def test_pick_fresh_handles_dicts_and_counts():
    items = [{"quoteText": str(n)} for n in range(6)]
    first = pick_fresh("test_dicts", items, count=3)
    second = pick_fresh("test_dicts", items, count=3)
    assert len(first) == 3 and len(second) == 3
    assert not {d["quoteText"] for d in first} & {d["quoteText"] for d in second}


def test_pick_fresh_empty_list():
    assert pick_fresh("test_empty", []) == []
