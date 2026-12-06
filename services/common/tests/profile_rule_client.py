"""Reference acceptance client for already-authorized, typed interaction fields.

This is not an API service or a parser of chat/card text. The caller must first
verify every input's owner, scope, revision, permission and temporal validity.
Only exact field/value pairs named by the supplied trusted rule set can match.
"""


def resolve(rules, visible):
    """Choose effects by rank, specificity, then omit conflicting ties."""
    chosen = {}
    for rule in rules:
        conditions = rule['when']
        if not conditions or not all(key in visible and type(visible[key]) is type(value)
                                     and visible[key] == value for key, value in conditions.items()):
            continue
        axis, action = rule['axis'], rule['do']
        score = (rule['rank'], len(conditions))
        previous = chosen.get(axis)
        if previous is None or score > previous[0]:
            chosen[axis] = (score, {action})
        elif score == previous[0]:
            previous[1].add(action)
    return {axis: next(iter(actions)) for axis, (_, actions) in chosen.items() if len(actions) == 1}
