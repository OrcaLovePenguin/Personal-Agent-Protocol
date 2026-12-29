"""Explore finite transition graphs and return replayable verification evidence."""

from collections import deque
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from functools import cache
import math
import json

from .contract import Model


@dataclass
class _Graph:
    states: list[Hashable]
    parents: list[tuple[int, str] | None]
    edges: list[list[tuple[str, int]]]
    predecessors: list[list[int]]
    violations: dict[str, dict]
    cutoff: dict | None = None


def verify(model: Model, *, max_states: int = 100_000) -> dict:
    """Check a nominal graph and require each mutation to fail its named property."""
    nominal = check(model, max_states=max_states)
    mutations = {}
    for fault, expected in sorted(model.mutations.items()):
        result = check(model, fault, max_states=max_states)
        mutations[fault] = {
            "expected": expected,
            "detected": result["complete"] and expected in result["failures"],
            "result": result,
        }
    return {
        "model": model.name,
        "passed": nominal["passed"] and all(case["detected"] for case in mutations.values()),
        "nominal": nominal,
        "mutations": mutations,
    }


def check(model: Model, fault: str = "", *, max_states: int = 100_000) -> dict:
    """Return deterministic JSON-compatible results for one model and fault."""
    if max_states < 1:
        raise ValueError("max_states must be positive")
    if "" in model.mutations or (fault and fault not in model.mutations):
        raise ValueError(f"invalid mutation: {fault!r}")
    names = [property.name for property in model.progress]
    if len(set(names)) != len(names):
        raise ValueError("progress names must be unique")

    graph = _explore(model, fault, max_states)
    failures = graph.violations.copy()
    goals, progress = {}, {}
    deadlocks = None
    complete = graph.cutoff is None
    if complete:
        goals = _check_goals(model, graph, failures)
        progress = _check_progress(model, graph, failures, fault)
        deadlocks = _deadlocks(graph)

    return {
        "model": model.name,
        "chapter": model.chapter,
        "bounds": model.bounds,
        "fault": fault,
        "complete": complete,
        "passed": complete and not failures,
        "status": "inconclusive" if not complete else "failed" if failures else "passed",
        "states": len(graph.states),
        "transitions": sum(map(len, graph.edges)),
        "failures": failures,
        "goals": goals,
        "progress": progress,
        "deadlocks": deadlocks,
        "cutoff": graph.cutoff,
    }


def replay(model: Model, events: Iterable[str], fault: str = "") -> list[Hashable]:
    """Return states of the supplied path, raising ValueError for an unknown event."""
    if fault and fault not in model.mutations:
        raise ValueError(f"invalid mutation: {fault!r}")
    states = [model.initial]
    for event in events:
        transitions = dict(_transitions(model, states[-1], fault))
        if event not in transitions:
            raise ValueError(f"event {event!r} unavailable at step {len(states) - 1}")
        states.append(transitions[event])
    return states


def _explore(model: Model, fault: str, max_states: int) -> _Graph:
    graph = _Graph([model.initial], [None], [[]], [[]], {})
    state_ids = {_state_key(model.initial): 0}
    _check_invariants(model, graph, 0)
    for source, before in enumerate(graph.states):
        for event, after in _transitions(model, before, fault):
            key = _state_key(after)
            target = state_ids.get(key)
            if target is None:
                if len(graph.states) == max_states:
                    graph.cutoff = {"max_states": max_states, "trace": _extend(graph, source, event, after)}
                    return graph
                target = len(graph.states)
                state_ids[key] = target
                graph.states.append(after)
                graph.parents.append((source, event))
                graph.edges.append([])
                graph.predecessors.append([])
                _check_invariants(model, graph, target)
            graph.edges[source].append((event, target))
            graph.predecessors[target].append(source)
            for property in _new_failures(graph, model.violations(before, event, after)):
                graph.violations[property] = _extend(graph, source, event, after)
    return graph


def _check_invariants(model: Model, graph: _Graph, state: int) -> None:
    if model.invariants is not None:
        for property in _new_failures(graph, model.invariants(graph.states[state])):
            graph.violations[property] = _trace(graph, *_path(graph, state))


def _new_failures(graph: _Graph, reported: Iterable[str]) -> Iterable[str]:
    reserved = ("goal:", "progress:", "progress-vacuity:", "fairness:", "fairness-labels:")
    for property in sorted(set(reported)):
        if property.startswith(reserved):
            raise ValueError(f"reserved safety property prefix: {property!r}")
        if property not in graph.violations:
            yield property


def _state_key(state: Hashable) -> tuple:
    state_type = type(state)
    if not is_dataclass(state_type) or state_type.__hash__ is None:
        raise TypeError("model states must be hashable frozen dataclasses")
    return _typed_value(state)


@cache
def _state_fields(value_type: type) -> tuple[str, ...]:
    if not value_type.__dataclass_params__.frozen:
        raise TypeError("model state dataclasses must be frozen")
    return tuple(field.name for field in fields(value_type))


def _typed_value(value: object) -> tuple:
    # Python allows True == 1 and IntEnum members to compare equal to integers.
    # Model identity uses field values and types irrespective of __eq__.
    kind = type(value)
    if isinstance(value, Enum):
        return kind, value.name
    if value is None or kind in (bool, int, str):
        return kind, value
    if kind is float:
        if not math.isfinite(value):
            raise TypeError("model state floats must be finite")
        return kind, value.hex()
    if is_dataclass(kind):
        return kind, tuple(_typed_value(getattr(value, name)) for name in _state_fields(kind))
    if kind is tuple:
        return kind, tuple(map(_typed_value, value))
    if kind is frozenset:
        return kind, frozenset(map(_typed_value, value))
    raise TypeError(f"unsupported state field type: {kind.__qualname__}")


def _transitions(model: Model, state: Hashable, fault: str) -> list[tuple[str, Hashable]]:
    edges = sorted(model.steps(state, fault), key=lambda edge: edge[0])
    names = [event for event, _ in edges]
    if any(not isinstance(event, str) or not event for event in names):
        raise ValueError("event names must be nonempty strings")
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate event at state {state_data(state)!r}")
    return edges


def _path(graph: _Graph, endpoint: int) -> tuple[list[int], list[str]]:
    states, events = [endpoint], []
    while graph.parents[endpoint] is not None:
        endpoint, event = graph.parents[endpoint]
        states.append(endpoint)
        events.append(event)
    return states[::-1], events[::-1]


def _trace(graph: _Graph, states: list[int], events: list[str]) -> dict:
    return {"events": events, "states": [state_data(graph.states[state]) for state in states]}


def _extend(graph: _Graph, source: int, event: str, after: Hashable) -> dict:
    states, events = _path(graph, source)
    trace = _trace(graph, states, events)
    trace["events"].append(event)
    trace["states"].append(state_data(after))
    return trace


def state_data(value: object) -> object:
    """Render model state fields as JSON values shared by reports and replay."""
    if isinstance(value, Enum):
        kind = type(value)
        return {"enum": f"{kind.__module__}.{kind.__qualname__}", "member": value.name}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: state_data(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, tuple):
        return [state_data(item) for item in value]
    if isinstance(value, frozenset):
        return sorted((state_data(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
    raise TypeError(f"unsupported state field type: {type(value).__qualname__}")


def _check_goals(model: Model, graph: _Graph, failures: dict) -> dict:
    goals = {}
    for name, predicate in sorted(model.goals.items()):
        witness = next((index for index, state in enumerate(graph.states) if predicate(state)), None)
        goals[name] = None if witness is None else _trace(graph, *_path(graph, witness))
        if witness is None:
            failures[f"goal:{name}"] = {"reason": "unreachable in complete graph"}
    return goals


def _check_progress(model: Model, graph: _Graph, failures: dict, fault: str) -> dict:
    results = {}
    events = {event for edges in graph.edges for event, _ in edges}
    for property in sorted(model.progress, key=lambda item: item.name):
        triggers = [index for index, state in enumerate(graph.states) if property.trigger(state)]
        goals = {index for index, state in enumerate(graph.states) if property.goal(state)}
        can_finish = _reverse_reachable(graph, goals)
        trapped = [trigger for trigger in triggers if trigger not in can_finish]
        if trapped:
            failures[f"progress:{property.name}"] = _trace(graph, *_path(graph, trapped[0]))

        unresolved = [trigger for trigger in triggers if trigger not in goals]
        vacuous = not fault and not unresolved
        if vacuous:
            reason = "no reachable trigger" if not triggers else "every reachable trigger already satisfies the goal"
            failures[f"progress-vacuity:{property.name}"] = {"reason": reason}

        missing = sorted(set(property.fair_events) - events)
        missing_fairness_labels = not fault and bool(missing)
        if missing_fairness_labels:
            failures[f"fairness-labels:{property.name}"] = {"missing_events": missing}

        diagnostics = _nonprogress(graph, unresolved, goals, property.fair_events)
        fairness = diagnostics.get("fairness")
        fairness_failed = fairness is not None and fairness["counterexample"] is not None
        if fairness_failed:
            failures[f"fairness:{property.name}"] = fairness["counterexample"]

        results[property.name] = {
            "trigger_states": len(triggers),
            "goal_states": len(goals),
            "unresolved_trigger_states": len(unresolved),
            "trapped_trigger_states": len(trapped),
            "recoverability_passed": not trapped,
            "passed": not (trapped or vacuous or missing_fairness_labels or fairness_failed),
            **diagnostics,
        }
    return results


def _reverse_reachable(graph: _Graph, goals: set[int]) -> set[int]:
    reached = goals.copy()
    pending = deque(sorted(goals))
    while pending:
        for source in graph.predecessors[pending.popleft()]:
            if source not in reached:
                reached.add(source)
                pending.append(source)
    return reached


def _deadlocks(graph: _Graph) -> dict:
    deadlocks = [source for source, edges in enumerate(graph.edges) if not edges]
    return {
        "count": len(deadlocks),
        "example": _trace(graph, *_path(graph, deadlocks[0])) if deadlocks else None,
    }


def _nonprogress(
    graph: _Graph, triggers: list[int], goals: set[int], fair_events: tuple[str, ...]
) -> dict:
    parents = _goal_free_paths(graph, triggers, goals)
    dead_ends = [state for state in parents if not graph.edges[state]]
    components = [
        component
        for component in _components(graph, parents.keys())
        if len(component) > 1 or any(target == component[0] for _, target in graph.edges[component[0]])
    ]

    result = {
        "goal_free_dead_ends": len(dead_ends),
        "goal_free_cyclic_components": len(components),
        "dead_end_example": None,
        "cycle_example": None,
    }
    if dead_ends:
        result["dead_end_example"] = _trigger_trace(graph, parents, dead_ends[0])
    if components:
        component = min(components, key=min)
        entry = min(component)
        result["cycle_example"] = {
            **_trigger_trace(graph, parents, entry),
            "cycle": _cycle_trace(graph, component, entry),
        }
    if fair_events:
        result["fairness"] = _check_fairness(graph, parents, components, fair_events, result["dead_end_example"])
    return result


def _check_fairness(graph: _Graph, parents: dict, components: list[list[int]], fair_events: tuple[str, ...], dead_end: dict | None) -> dict:
    candidate = None
    if dead_end is not None:
        candidate = {"kind": "dead_end", **dead_end}

    for component in sorted(components, key=min):
        witnesses = _justice_witnesses(graph, component, fair_events)
        if witnesses is None:
            continue
        if candidate is None:
            entry = min(component)
            candidate = {
                "kind": "cycle",
                **_trigger_trace(graph, parents, entry),
                "cycle": _fair_cycle(graph, component, entry, witnesses),
            }
        break
    return {"assumed_events": list(fair_events), "counterexample": candidate}


def _justice_witnesses(graph: _Graph, component: list[int], fair_events: tuple[str, ...]) -> list[tuple[int, str | None, int]] | None:
    # Continuous enablement is judged in the full graph, including goal exits.
    # Internal occurrences are the only occurrences on an infinite goal-free run.
    members = set(component)
    witnesses = []
    for name in fair_events:
        witness = _justice_witness(graph, component, members, name)
        if witness is None:
            return None
        witnesses.append(witness)
    return witnesses


def _justice_witness(graph: _Graph, component: list[int], members: set[int], name: str) -> tuple[int, str | None, int] | None:
    for source in sorted(component):
        matching = [target for event, target in graph.edges[source] if event == name]
        if not matching:
            return source, None, source
        target = matching[0]
        if target in members:
            return source, name, target
    return None


def _fair_cycle(graph: _Graph, component: list[int], entry: int, witnesses: list[tuple[int, str | None, int]]) -> dict:
    members = set(component)
    states, events = [entry], []
    for source, event, target in witnesses:
        _join_path(graph, members, states, events, source)
        if event is not None:
            states.append(target)
            events.append(event)
    _join_path(graph, members, states, events, entry)

    if not events:
        return _cycle_trace(graph, component, entry)
    return _trace(graph, states, events)


def _join_path(graph: _Graph, members: set[int], states: list[int], events: list[str], goal: int) -> None:
    start = states[-1]
    parents = {start: None}
    pending = deque([start])
    while goal not in parents:
        source = pending.popleft()
        for event, target in graph.edges[source]:
            if target in members and target not in parents:
                parents[target] = (source, event)
                pending.append(target)

    tail_states, tail_events = [], []
    while goal != start:
        tail_states.append(goal)
        goal, event = parents[goal]
        tail_events.append(event)
    states.extend(reversed(tail_states))
    events.extend(reversed(tail_events))


def _goal_free_paths(graph: _Graph, triggers: list[int], goals: set[int]) -> dict:
    parents = {trigger: None for trigger in triggers if trigger not in goals}
    pending = deque(parents)
    while pending:
        source = pending.popleft()
        for event, target in graph.edges[source]:
            if target not in goals and target not in parents:
                parents[target] = (source, event)
                pending.append(target)
    return parents


def _trigger_trace(graph: _Graph, parents: dict, endpoint: int) -> dict:
    tail_states, tail_events = [endpoint], []
    while parents[endpoint] is not None:
        endpoint, event = parents[endpoint]
        tail_states.append(endpoint)
        tail_events.append(event)
    starts, events = _path(graph, endpoint)
    return {
        "trigger_step": len(events),
        **_trace(graph, starts[:-1] + tail_states[::-1], events + tail_events[::-1]),
    }


def _components(graph: _Graph, allowed: Iterable[int]) -> Iterable[list[int]]:
    # Kosaraju's algorithm uses two iterative depth-first passes to avoid
    # coupling the exploration bound to Python's recursion limit.
    finish_order = _finish_order(graph, allowed)
    remaining = set(allowed)
    for source in reversed(finish_order):
        if source not in remaining:
            continue
        remaining.remove(source)
        component, pending = [], [source]
        while pending:
            state = pending.pop()
            component.append(state)
            for predecessor in graph.predecessors[state]:
                if predecessor in remaining:
                    remaining.remove(predecessor)
                    pending.append(predecessor)
        yield component


def _finish_order(graph: _Graph, allowed: Iterable[int]) -> list[int]:
    unseen = set(allowed)
    finished = []
    for source in allowed:
        if source not in unseen:
            continue
        unseen.remove(source)
        stack = [(source, iter(graph.edges[source]))]
        while stack:
            state, outgoing = stack[-1]
            edge = next(outgoing, None)
            if edge is None:
                finished.append(state)
                stack.pop()
                continue
            _, target = edge
            if target in unseen:
                unseen.remove(target)
                stack.append((target, iter(graph.edges[target])))
    return finished


def _cycle_trace(graph: _Graph, component: list[int], entry: int) -> dict:
    # Distances back to entry identify a shortest nonempty cycle through entry.
    reachable = set(component)
    distances = {entry: 0}
    pending = deque([entry])
    while pending:
        state = pending.popleft()
        for predecessor in graph.predecessors[state]:
            if predecessor in reachable and predecessor not in distances:
                distances[predecessor] = distances[state] + 1
                pending.append(predecessor)

    event, state = min(
        ((event, target) for event, target in graph.edges[entry] if target in distances),
        key=lambda edge: distances[edge[1]],
    )
    states, events = [entry, state], [event]
    while state != entry:
        event, state = next(
            (event, target)
            for event, target in graph.edges[state]
            if distances.get(target) == distances[state] - 1
        )
        states.append(state)
        events.append(event)
    return _trace(graph, states, events)
