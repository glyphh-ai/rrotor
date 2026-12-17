"""Necessary conditions for future visible goals in the eight-operation list library."""

from rrotor import Result


def project(name, xs):
    if name == "reverse.apply":
        return xs[::-1]
    if name == "sort_asc.apply":
        return sorted(xs)
    if name == "drop_first.apply":
        return xs[1:]
    if name == "drop_last.apply":
        return xs[:-1]
    if name == "inc.apply":
        return [x + 1 for x in xs]
    if name == "double.apply":
        return [2 * x for x in xs]
    if name == "dedupe.apply":
        return list(dict.fromkeys(xs))
    if name == "keep_even.apply":
        return [x for x in xs if x % 2 == 0]
    raise ValueError("Unknown list cell")


def contains(row, goal):
    # Subsequence matching accounts for repeated values as separate occurrences.
    i = 0
    for value in row:
        if i < len(goal) and value == goal[i]:
            i += 1
    return i == len(goal)


def possible(rows, goal, left, mode):
    if not left:
        return rows == goal
    if mode == "preview":
        return True
    if any(len(xs) < len(ys) for xs, ys in zip(rows, goal, strict=True)):
        return False
    # Grant arbitrary deletions for one step. Real filters may require more or be impossible.
    left -= any(len(xs) > len(ys) for xs, ys in zip(rows, goal, strict=True))
    # Every surviving value experiences the same increasing affine map. Distinct maps
    # at each cost suffice, irrespective of intervening deletions and permutations.
    maps = {(1, 0)}
    for cost in range(left + 1):
        for a, b in maps:
            transformed = [[a * x + b for x in row] for row in rows]
            if not all(contains(sorted(xs), sorted(ys)) for xs, ys in zip(transformed, goal, strict=True)):
                continue
            if mode == "counts":
                return True
            pairs = list(zip(transformed, goal, strict=True))
            if all(contains(xs, ys) for xs, ys in pairs):
                return True
            if cost < left and (
                all(contains(xs[::-1], ys) for xs, ys in pairs) or all(sorted(ys) == ys for ys in goal)
            ):
                return True
            if cost + 2 <= left and all(sorted(ys, reverse=True) == ys for ys in goal):
                return True
        maps = {(a, b + 1) for a, b in maps} | {(2 * a, 2 * b) for a, b in maps}
    return False


def start(ctx, inputs):
    rows, goal = inputs["rows"], inputs["goal"]
    if len(rows) != len(goal):
        raise ValueError("Expected one target per row")
    flags = []
    for name in inputs["names"]:
        after = [project(name, xs) for xs in rows]
        flags.append(after != rows and possible(after, goal, inputs["depth"] - 1, inputs["mode"]))
    return Result.done({"preserved": flags})
