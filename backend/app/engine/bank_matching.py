"""Bounded, deterministic matching for bank and ledger entries."""

import re
import unicodedata
from collections import defaultdict

MATCH_WINDOW_DAYS = 5
MAX_GROUP_CANDIDATES = 80
GROUP_WORK_BUDGET = 180_000


def exact_index(items):
    index = defaultdict(list)
    for item in items:
        if item["date_obj"] and item["abs_amount"]:
            index[item["type"], item["abs_amount"], item["date_obj"].toordinal()].append(item)
    return index


def amount_candidates(item, index):
    day = item["date_obj"]
    if day is None:
        return []
    day = day.toordinal()
    key = (item["type"], item["abs_amount"])
    for distance in range(MATCH_WINDOW_DAYS + 1):
        days = (day,) if distance == 0 else (day - distance, day + distance)
        candidates = [entry for date in days for entry in index.get((*key, date), ()) if not entry["matched"]]
        if candidates:
            return candidates
    return []


def _normalized(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def best_exact_match(item, index):
    candidates = amount_candidates(item, index)
    if len(candidates) <= 1:
        return (candidates[0] if candidates else None), False
    identifying_fields = {value for field in ("history", "counterparty") if (value := _normalized(item.get(field)))}
    same_party = [
        entry for entry in candidates
        if any(_normalized(entry.get(field)) in identifying_fields for field in ("history", "counterparty"))
    ]
    return (same_party[0], False) if len(same_party) == 1 else (None, True)


def unique_group(target, amounts, budget):
    """Return the sole group of positive amounts, or a reason to defer review."""
    if len(amounts) > MAX_GROUP_CANDIDATES:
        return None, budget, "muitos candidatos na competência"
    if sum(amounts) < target:
        return None, budget, None
    paths = {0: ()}
    for index, amount in enumerate(amounts):
        budget -= len(paths)
        if budget < 0:
            return None, 0, "limite de busca de agrupamentos atingido"
        for subtotal, path in tuple(paths.items()):
            total = subtotal + amount
            if total <= target:
                paths[total] = None if total in paths or path is None else (*path, index)
        if target in paths and paths[target] is None:
            return None, budget, "mais de um agrupamento tem o mesmo valor"
    return paths.get(target), budget, None
