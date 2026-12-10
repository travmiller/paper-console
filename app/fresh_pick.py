"""Random picks that don't repeat recent ones.

Quotes, journal prompts and On This Day draw from fixed lists. Picking with plain
``random`` can print the same thing twice in a week; this remembers what was printed
lately (in ``last_good/``, so it survives updates and a factory reset clears it) and
picks from the rest.
"""

from __future__ import annotations

import hashlib
import json
import random
from typing import Any, List, Sequence

from app import last_good

MAX_MEMORY = 200


def _fingerprint(item: Any) -> str:
    text = item if isinstance(item, str) else json.dumps(item, sort_keys=True, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def pick_fresh(key: str, items: Sequence[Any], count: int = 1) -> List[Any]:
    """Pick ``count`` items at random, skipping ones picked recently.

    It remembers up to half the list (at most ``MAX_MEMORY`` items), so a short list
    still has choices left. When too few fresh items remain it picks from all of them.
    """
    items = list(items)
    if not items or count <= 0:
        return []
    count = min(count, len(items))

    state_key = f"recent_{key}"
    stored = last_good.load(state_key)
    recent = stored[0] if stored and isinstance(stored[0], list) else []
    recent_set = set(recent)

    fresh = [item for item in items if _fingerprint(item) not in recent_set]
    pool = fresh if len(fresh) >= count else items
    chosen = random.sample(pool, count)

    memory = min(len(items) // 2, MAX_MEMORY)
    recent = [fp for fp in recent if fp not in {_fingerprint(c) for c in chosen}]
    recent = (recent + [_fingerprint(c) for c in chosen])[-memory:] if memory else []
    last_good.save(state_key, recent)
    return chosen
