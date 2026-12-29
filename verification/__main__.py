"""Run the bounded Personal Agent Protocol models and replay their traces."""

import argparse
from importlib import import_module
import json
import shlex
import sys

from .contract import Model
from .engine import replay, state_data, verify


_MODEL_MODULES = (
    "control",
    "input",
    "work",
    "terminal",
    "delegation",
    "host",
    "storage",
    "streams",
    "composition",
    "interop",
    "fairness",
)
_DEFAULT_MAX_STATES = 100_000


def main(argv: list[str] | None = None) -> int:
    """Return 0 for successful verification or replay, 1 for a failed check."""
    args = _parse_args(argv)
    try:
        models = _load_models()
        if args.replay is not None:
            name, *events = args.replay
            _print_replay(_get_model(models, name), events, args.fault)
            return 0

        selected = _select_models(models, args.model)
        report = _verify_models(selected, args.max_states)
        if args.json:
            _print_json(report)
        else:
            _print_report(report)
        return 0 if report["passed"] else 1
    except Exception as error:
        # The command boundary keeps checker exceptions distinct from counterexamples.
        message = f"{type(error).__name__}: {error}"
        if args.json:
            _print_json({"passed": False, "error": message})
        else:
            print(f"Verification error: {message}", file=sys.stderr)
        return 1


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python3 -m verification",
        description=__doc__,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--model", action="append", default=[], metavar="NAME",
        help="verify this model (repeat to select several, omit to verify all)",
    )
    mode.add_argument(
        "--replay", nargs="+", metavar="MODEL_OR_EVENT",
        help="replay a model with zero or more event names after the model name",
    )
    parser.add_argument("--fault", default="", help="replay with this mutation enabled")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable verification report")
    parser.add_argument(
        "--max-states", type=int, metavar="N",
        help=f"limit per nominal or mutated graph (default: {_DEFAULT_MAX_STATES:,})",
    )
    args = parser.parse_args(argv)
    if args.max_states is not None and args.max_states < 1:
        parser.error("--max-states must be positive")
    if args.replay is not None and (args.json or args.max_states is not None):
        parser.error("--json and --max-states apply only to verification")
    if args.fault and args.replay is None:
        parser.error("--fault requires --replay")
    return args


def _load_models() -> dict[str, Model]:
    registry = {}
    for name in _MODEL_MODULES:
        module = import_module(f".{name}", package=__package__)
        models = module.models()
        if not models:
            raise ValueError(f"model module {name!r} is empty")
        for model in models:
            if not model.name or model.name in registry:
                raise ValueError(f"empty or duplicate model name: {model.name!r}")
            registry[model.name] = model
    return registry


def _get_model(models: dict[str, Model], name: str) -> Model:
    if name not in models:
        available = ", ".join(sorted(models))
        raise ValueError(f"unknown model {name!r}. Available models: {available}")
    return models[name]


def _select_models(models: dict[str, Model], names: list[str]) -> list[Model]:
    return [_get_model(models, name) for name in sorted(set(names or models))]


def _print_replay(model: Model, events: list[str], fault: str) -> None:
    states = replay(model, events, fault)
    print(f"{model.name} ({fault or 'nominal'})")
    print(f"  0 initial: {json.dumps(state_data(states[0]), sort_keys=True)}")
    for step, (event, state) in enumerate(zip(events, states[1:], strict=True), start=1):
        print(f"  {step} {event}: {json.dumps(state_data(state), sort_keys=True)}")


def _verify_models(models: list[Model], max_states: int | None) -> dict:
    limit = _DEFAULT_MAX_STATES if max_states is None else max_states
    results = [verify(model, max_states=limit) for model in models]
    return {
        "passed": all(case["passed"] for case in results),
        "max_states": limit,
        "models": results,
        "totals": _totals(results),
    }


def _totals(results: list[dict]) -> dict[str, int]:
    nominal = [case["nominal"] for case in results]
    goals = [trace for case in nominal for trace in case["goals"].values()]
    progress = [rule for case in nominal for rule in case["progress"].values()]
    mutations = [case for result in results for case in result["mutations"].values()]
    fairness = [rule["fairness"] for rule in progress if "fairness" in rule]
    return {
        "models": len(results),
        "models_passed": sum(case["passed"] for case in results),
        "complete_nominal_graphs": sum(case["complete"] for case in nominal),
        "nominal_states_explored": sum(case["states"] for case in nominal),
        "nominal_transitions_explored": sum(case["transitions"] for case in nominal),
        "witness_checks": len(goals),
        "witnesses_found": sum(trace is not None for trace in goals),
        "progress_checks": len(progress),
        "progress_checks_passed": sum(rule["passed"] for rule in progress),
        "mutation_checks": len(mutations),
        "mutations_detected": sum(case["detected"] for case in mutations),
        "nominal_terminal_states": sum(case["deadlocks"]["count"] for case in nominal if case["complete"]),
        "goal_free_dead_ends_per_rule": sum(rule["goal_free_dead_ends"] for rule in progress),
        "rules_with_goal_free_cycles": sum(rule["goal_free_cyclic_components"] > 0 for rule in progress),
        "weak_fairness_checks": len(fairness),
        "weak_fairness_without_counterexample": sum(
            rule["counterexample"] is None for rule in fairness
        ),
    }

def _print_json(report: dict) -> None:
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))


def _print_report(report: dict) -> None:
    for case in report["models"]:
        nominal = case["nominal"]
        progress = nominal["progress"].values()
        status = "PASS" if case["passed"] else "FAIL"
        detected = sum(mutation["detected"] for mutation in case["mutations"].values())
        print(
            f"{status} {case['model']}: {nominal['states']:,} states, "
            f"{nominal['transitions']:,} transitions, "
            f"{detected}/{len(case['mutations'])} mutations detected"
        )
        if nominal["complete"]:
            witnessed = sum(trace is not None for trace in nominal["goals"].values())
            recoverable = sum(check["recoverability_passed"] for check in progress)
            cyclic = sum(check["goal_free_cyclic_components"] > 0 for check in progress)
            print(
                f"  {witnessed}/{len(nominal['goals'])} witnesses, "
                f"{recoverable}/{len(progress)} recovery checks, "
                f"{nominal['deadlocks']['count']} terminal states, "
                f"{cyclic} recovery checks with goal-free cycles"
            )
            fairness = [check["fairness"] for check in progress if "fairness" in check]
            if fairness:
                eventual = sum(check["counterexample"] is None for check in fairness)
                print(f"  {eventual}/{len(fairness)} eventual recovery checks under weak fairness")
        _print_failures(case)
    totals = report["totals"]
    print(
        f"{totals['models_passed']}/{totals['models']} models passed, "
        f"{totals['nominal_states_explored']:,} nominal states and "
        f"{totals['nominal_transitions_explored']:,} nominal transitions explored"
    )
    print(
        f"  {totals['witnesses_found']}/{totals['witness_checks']} witnesses, "
        f"{totals['progress_checks_passed']}/{totals['progress_checks']} progress checks, "
        f"{totals['mutations_detected']}/{totals['mutation_checks']} mutations detected"
    )
    print(
        f"  {totals['nominal_terminal_states']} terminal states, "
        f"{totals['goal_free_dead_ends_per_rule']} goal-free dead ends summed over progress rules, "
        f"{totals['rules_with_goal_free_cycles']} rules with goal-free cycles, "
        f"{totals['weak_fairness_without_counterexample']}/{totals['weak_fairness_checks']} "
        f"weak fairness checks without counterexamples"
    )
    if totals["complete_nominal_graphs"] < totals["models"]:
        print("  Witness, progress and terminal-state totals use only complete nominal graphs.")


def _print_failures(case: dict) -> None:
    nominal = case["nominal"]
    for property_id, trace in sorted(nominal["failures"].items()):
        _print_trace(case["model"], "", property_id, trace)
    if not nominal["complete"]:
        cutoff = nominal["cutoff"]
        _print_trace(case["model"], "", f"cutoff at {cutoff['max_states']:,} states", cutoff["trace"])
    for fault, mutation in sorted(case["mutations"].items()):
        if mutation["detected"]:
            continue
        result = mutation["result"]
        if not result["complete"]:
            _print_trace(case["model"], fault, f"{fault}: graph cutoff", result["cutoff"]["trace"])
        else:
            print(f"  {fault}: expected failure {mutation['expected']} was not detected")


def _print_trace(model: str, fault: str, label: str, trace: dict) -> None:
    if "events" not in trace:
        detail = trace.get("reason", trace)
        print(f"  {label}: {detail}")
        return
    cycle = trace.get("cycle")
    events = trace["events"] if cycle is None else trace["events"] + cycle["events"]
    if len(events) > 12:
        print(f"  {label}: {len(events)} events (use --json for the full trace)")
        return
    command = ["python3", "-m", "verification", "--replay", model, *events]
    if fault:
        command.extend(["--fault", fault])
    print(f"  {label}: {shlex.join(command)}")


if __name__ == "__main__":
    raise SystemExit(main())
