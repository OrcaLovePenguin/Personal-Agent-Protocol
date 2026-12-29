"""Exercise command output and exits with a small, independent transition graph."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, replace
from enum import Enum
from io import StringIO
import json
import unittest
from unittest.mock import patch

from .__main__ import main
from .contract import Model, Progress


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = Model(
            name="fixture",
            chapter="example",
            bounds="Two states",
            initial=State(),
            steps=steps,
            violations=violations,
            goals={"completion": lambda state: state.done},
            mutations={"unsafe-complete": "unsafe"},
        )

    def test_json_report_is_deterministic_and_includes_shortest_trace(self) -> None:
        exit_code, output, errors = self.run_command("--model", "fixture", "--json")
        self.assertEqual(exit_code, 0)
        self.assertEqual(errors, "")
        self.assertEqual(output, self.run_command("--json")[1])

        case = json.loads(output)["models"][0]
        self.assertEqual(case["nominal"]["states"], 2)
        failure = case["mutations"]["unsafe-complete"]["result"]["failures"]["unsafe"]
        self.assertEqual(failure["events"], ["complete"])
        self.assertEqual(failure["states"], [{"done": False}, {"done": True}])

    def test_replay_uses_the_fault_from_the_report(self) -> None:
        self.assertEqual(self.run_command("--replay", "fixture", "complete")[0], 1)
        status, output, _ = self.run_command(
            "--replay", "fixture", "complete", "--fault", "unsafe-complete",
        )
        self.assertEqual(status, 0)
        self.assertIn('1 complete: {"done": true}', output)

    def test_replay_distinguishes_enum_from_string_in_the_same_field(self) -> None:
        self.model = replace(
            self.model,
            initial=TypedState("CURRENT"),
            steps=typed_steps,
            goals={"completion": lambda state: state.phase is Phase.CURRENT},
        )
        report = json.loads(self.run_command("--json")[1])
        trace = report["models"][0]["mutations"]["unsafe-complete"]["result"]["failures"]["unsafe"]
        status, output, _ = self.run_command("--replay", "fixture", "complete", "--fault", "unsafe-complete")
        self.assertEqual(status, 0)
        replayed = [json.loads(line.split(": ", 1)[1]) for line in output.splitlines()[1:]]
        self.assertEqual(replayed, trace["states"])
        self.assertEqual(replayed[0], {"phase": "CURRENT"})
        self.assertEqual(replayed[1], {
            "phase": {"enum": "verification.test_cli.Phase", "member": "CURRENT"},
        })

    def test_cutoff_is_inconclusive(self) -> None:
        exit_code, output, _ = self.run_command("--json", "--max-states", "1")
        self.assertEqual(exit_code, 1)
        report = json.loads(output)
        self.assertFalse(report["passed"])
        self.assertEqual(report["models"][0]["nominal"]["status"], "inconclusive")

    def test_mutation_must_detect_its_declared_failure(self) -> None:
        self.model = replace(self.model, mutations={"unsafe-complete": "different"})
        exit_code, output, _ = self.run_command("--json")
        self.assertEqual(exit_code, 1)
        mutation = json.loads(output)["models"][0]["mutations"]["unsafe-complete"]
        self.assertFalse(mutation["detected"])

    def test_unreachable_recovery_trigger_fails(self) -> None:
        self.model = replace(self.model, progress=(
            Progress("can-recover", lambda state: False, lambda state: state.done),
        ))
        exit_code, output, _ = self.run_command("--json")
        self.assertEqual(exit_code, 1)
        self.assertFalse(json.loads(output)["models"][0]["passed"])

    def test_checker_exception_is_reported_as_an_error(self) -> None:
        self.model = replace(self.model, steps=broken_steps)
        exit_code, output, _ = self.run_command("--json")
        self.assertEqual(exit_code, 1)
        self.assertEqual(json.loads(output), {"passed": False, "error": "ValueError: invalid graph"})

    def test_unknown_model_is_an_error(self) -> None:
        exit_code, _, errors = self.run_command("--model", "unknown")
        self.assertEqual(exit_code, 1)
        self.assertIn("unknown model 'unknown'", errors)

    def run_command(self, *args: str) -> tuple[int, str, str]:
        output, errors = StringIO(), StringIO()
        with (
            patch("verification.__main__._load_models", return_value={self.model.name: self.model}),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            status = main(list(args))
        return status, output.getvalue(), errors.getvalue()


@dataclass(frozen=True)
class State:
    done: bool = False


def steps(state: State, fault: str) -> list[tuple[str, State]]:
    if state.done:
        return []
    event = "complete" if fault == "unsafe-complete" else "approve-and-complete"
    return [(event, State(done=True))]


def violations(before: State, event: str, after: State) -> tuple[str, ...]:
    return ("unsafe",) if event == "complete" else ()


def broken_steps(state: State, fault: str) -> list[tuple[str, State]]:
    raise ValueError("invalid graph")

class Phase(Enum):
    CURRENT = "current"


@dataclass(frozen=True)
class TypedState:
    phase: str | Phase


def typed_steps(state: TypedState, fault: str) -> list[tuple[str, TypedState]]:
    if state.phase is Phase.CURRENT:
        return []
    event = "complete" if fault == "unsafe-complete" else "approve-and-complete"
    return [(event, TypedState(Phase.CURRENT))]
