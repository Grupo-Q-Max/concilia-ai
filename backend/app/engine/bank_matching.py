"""Bounded matching for groups of positive bank entries."""

MAX_GROUP_CANDIDATES = 80
GROUP_WORK_BUDGET = 180_000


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
