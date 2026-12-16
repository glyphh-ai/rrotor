"""Meet one forward transition with a bounded backward wave over observed feature transitions."""

from rrotor import Result


def overlap(outcomes, wave):
    mass = sum(outcomes.values())
    if not mass:
        return 0
    return sum(count * wave.get(value, 0) for value, count in outcomes.items()) // mass


def start(ctx, inputs):
    graph, names = inputs["graph"], inputs["names"]
    pairs, depth = inputs["pairs"], inputs["depth"]
    support = [[0] * len(names) for _ in range(depth)]
    visits = 0
    # Reuse each goal's backward wave across all examples that share that feature value.
    waves = {}
    for source, goal in pairs:
        if goal not in waves:
            levels = [{goal: 1000}]
            for _ in range(depth - 1):
                previous = levels[-1]
                next_wave = {}
                for state, actions in graph.items():
                    best = 0
                    for outcomes in actions.values():
                        visits += len(outcomes)
                        best = max(best, overlap(outcomes, previous))
                    if best:
                        next_wave[state] = best * 4 // 5
                levels.append(next_wave)
            waves[goal] = levels
        for i, name in enumerate(names):
            forward = graph.get(source, {}).get(name, {})
            for horizon, wave in enumerate(waves[goal]):
                visits += len(forward)
                support[horizon][i] += overlap(forward, wave)
    return Result.done(
        {
            "support": [[value // len(pairs) for value in row] for row in support],
            "edge_visits": visits,
        }
    )
