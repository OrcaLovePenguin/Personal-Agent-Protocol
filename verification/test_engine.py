"""Regression cases with known finite graphs for the verification engine."""

from dataclasses import dataclass, replace
from enum import IntEnum
import json
import unittest

from .contract import Model, Progress
from .engine import check, replay, verify


@dataclass(frozen=True)
class _State:
    name: str


class EngineTests(unittest.TestCase):
    def test_breadth_first_witness_and_edge_violation(self):
        model = _model(
            {"start": [("long", "via"), ("direct", "goal")], "via": [("arrive", "goal")]},
            unsafe_events={"direct", "arrive"},
        )
        result = check(model)

        self.assertEqual(result["states"], 3)
        self.assertEqual(result["transitions"], 3)
        self.assertEqual(result["goals"]["arrive"]["events"], ["direct"])
        self.assertEqual(result["failures"]["unsafe"]["events"], ["direct"])
        self.assertEqual(replay(model, ["direct"]), [_State("start"), _State("goal")])
        self.assertFalse(result["passed"])
        with self.assertRaises(ValueError):
            replay(model, ["absent"])

    def test_existing_state_and_self_loop_are_checked(self):
        model = _model(
            {"start": [("arrive", "goal"), ("loop", "start")]},
            unsafe_events={"loop"},
        )
        result = check(model)

        self.assertEqual(result["failures"]["unsafe"]["events"], ["loop"])
        self.assertTrue(result["progress"]["finish"]["passed"])
        cycle = result["progress"]["finish"]["cycle_example"]["cycle"]
        self.assertEqual(cycle["events"], ["loop"])
        self.assertEqual(cycle["states"][0], cycle["states"][-1])
        self.assertEqual(result["deadlocks"]["count"], 1)
        self.assertEqual(result["progress"]["finish"]["goal_free_dead_ends"], 0)

    def test_reachable_goal_does_not_hide_a_trapped_trigger(self):
        model = _model({"start": [("arrive", "goal"), ("abandon", "dead")]})
        result = check(model)
        progress = result["progress"]["finish"]

        self.assertEqual(result["goals"]["arrive"]["events"], ["arrive"])
        self.assertEqual(result["failures"]["progress:finish"]["events"], ["abandon"])
        self.assertEqual(progress["trapped_trigger_states"], 1)
        self.assertEqual(progress["goal_free_dead_ends"], 1)
        self.assertEqual(progress["dead_end_example"]["events"], ["abandon"])

    def test_multistate_cycle_can_have_a_goal_exit(self):
        model = _model(
            {"start": [("up", "next")], "next": [("back", "start"), ("arrive", "goal")]}
        )
        result = check(model)
        progress = result["progress"]["finish"]

        self.assertTrue(result["passed"])
        self.assertEqual(progress["goal_free_cyclic_components"], 1)
        cycle = progress["cycle_example"]["cycle"]
        self.assertEqual(cycle["events"], ["up", "back"])
        self.assertEqual(cycle["states"][0], cycle["states"][-1])

    def test_cycle_crossing_goal_is_not_a_nonprogress_cycle(self):
        model = _model({"start": [("arrive", "goal")], "goal": [("reset", "start")]})
        progress = check(model)["progress"]["finish"]

        self.assertTrue(progress["passed"])
        self.assertEqual(progress["goal_free_cyclic_components"], 0)

    def test_blocking_all_operations_fails_required_witness(self):
        result = check(_model({}))

        self.assertIn("goal:arrive", result["failures"])
        self.assertIsNone(result["goals"]["arrive"])
        self.assertEqual(result["deadlocks"]["example"]["events"], [])

    def test_cutoff_is_inconclusive_and_exact_limit_can_complete(self):
        model = _model({"start": [("arrive", "goal")]})
        truncated = check(model, max_states=1)
        complete = check(model, max_states=2)

        self.assertEqual(truncated["status"], "inconclusive")
        self.assertEqual(truncated["cutoff"]["trace"]["events"], ["arrive"])
        self.assertNotIn("goal:arrive", truncated["failures"])
        self.assertFalse(truncated["passed"])
        self.assertTrue(complete["passed"])

    def test_mutation_must_reach_its_expected_failure(self):
        configuration = {
            "fail": {"start": [("arrive", "goal"), ("violate", "start")]},
            "blocked": {},
        }
        model = _model(
            {"start": [("arrive", "goal")]},
            unsafe_events={"violate"},
            fault_edges=configuration,
            mutations={"fail": "unsafe", "blocked": "unsafe"},
        )
        result = verify(model)

        self.assertFalse(result["passed"])
        self.assertTrue(result["mutations"]["fail"]["detected"])
        self.assertFalse(result["mutations"]["blocked"]["detected"])

    def test_cutoff_cannot_pass_mutation(self):
        model = _model(
            {"start": [("arrive", "goal")]},
            unsafe_events={"a_violate"},
            fault_edges={
                "cutoff": {"start": [("a_violate", "start"), ("arrive", "goal"), ("overflow", "extra")]}
            },
            mutations={"cutoff": "unsafe"},
        )
        result = verify(model, max_states=2)

        self.assertTrue(result["nominal"]["passed"])
        self.assertIn("unsafe", result["mutations"]["cutoff"]["result"]["failures"])
        self.assertFalse(result["mutations"]["cutoff"]["detected"])

    def test_deterministic_json_from_different_transition_order(self):
        first = _model({"start": [("alternate", "via"), ("direct", "goal")]})
        second = _model({"start": [("direct", "goal"), ("alternate", "via")]})
        self.assertEqual(json.dumps(check(first)), json.dumps(check(second)))

    def test_duplicate_event_names_rejected(self):
        model = _model({"start": [("ambiguous", "goal"), ("ambiguous", "start")]})
        with self.assertRaisesRegex(ValueError, "duplicate event"):
            check(model)

    def test_exit_only_fair_event_rules_out_infinite_waiting(self):
        model = _model(
            {"start": [("wait", "start"), ("deliver", "goal")]},
            fair_events=("deliver",),
        )
        result = check(model)
        progress = result["progress"]["finish"]

        self.assertTrue(result["passed"])
        self.assertEqual(progress["goal_free_cyclic_components"], 1)
        self.assertIsNone(progress["fairness"]["counterexample"])

    def test_transient_enablement_allows_goal_free_alternation(self):
        model = _model(
            {"start": [("up", "next"), ("deliver", "goal")], "next": [("back", "start")]},
            fair_events=("deliver",),
        )
        result = check(model)
        counterexample = result["failures"]["fairness:finish"]

        self.assertTrue(result["progress"]["finish"]["recoverability_passed"])
        self.assertFalse(result["progress"]["finish"]["passed"])
        self.assertEqual(counterexample["cycle"]["events"], ["up", "back"])

    def test_lasso_contains_every_justice_witness(self):
        model = _model(
            {
                "start": [("advance", "next"), ("one", "start"), ("two", "goal")],
                "next": [("return", "start"), ("two", "next"), ("one", "goal")],
            },
            fair_events=("one", "two"),
        )
        result = check(model)
        counterexample = result["failures"]["fairness:finish"]
        cycle = counterexample["cycle"]["events"]

        self.assertIn("one", cycle)
        self.assertIn("two", cycle)
        replayed = replay(model, counterexample["events"] + cycle + cycle)
        self.assertEqual(replayed[-1], replayed[-1 - len(cycle)])

    def test_fairness_cannot_exclude_a_finite_dead_end(self):
        model = _model(
            {"start": [("deliver", "goal"), ("give_up", "dead")]},
            fair_events=("deliver",),
        )
        failure = check(model)["failures"]["fairness:finish"]
        self.assertEqual(failure["kind"], "dead_end")
        self.assertEqual(failure["events"], ["give_up"])

    def test_progress_needs_an_unresolved_trigger(self):
        for trigger in (lambda state: False, lambda state: state.name == "goal"):
            with self.subTest(trigger=trigger):
                model = _model({"start": [("arrive", "goal")]}, trigger=trigger)
                result = check(model)
                self.assertIn("progress-vacuity:finish", result["failures"])
                self.assertNotIn("progress:finish", result["failures"])
                self.assertFalse(result["progress"]["finish"]["passed"])

    def test_missing_fairness_event_fails_only_nominal_coverage(self):
        model = _model(
            {"start": [("arrive", "goal")]},
            fault_edges={"blocked": {}},
            mutations={"blocked": "fairness:finish"},
            fair_events=("deliver",),
        )
        result = verify(model)

        self.assertIn("fairness-labels:finish", result["nominal"]["failures"])
        self.assertFalse(result["nominal"]["progress"]["finish"]["passed"])
        mutant = result["mutations"]["blocked"]
        self.assertTrue(mutant["detected"])
        self.assertNotIn("fairness-labels:finish", mutant["result"]["failures"])

    def test_initial_terminal_invariant_failure_has_empty_trace(self):
        model = replace(_model({}), goals={}, progress=(), invariants=lambda state: ("terminal",))
        result = check(model)
        self.assertFalse(result["passed"])
        self.assertEqual(result["failures"]["terminal"], {"events": [], "states": [{"name": "start"}]})
        self.assertEqual(result["transitions"], 0)

    def test_invariant_checked_once_per_reachable_state(self):
        observed = []

        def invariants(state):
            observed.append(state.name)
            return ("bad_state",) if state.name == "goal" else ()

        model = replace(
            _model({"start": [("a", "goal"), ("b", "goal")]}), invariants=invariants
        )
        result = check(model)
        self.assertEqual(observed, ["start", "goal"])
        self.assertEqual(result["failures"]["bad_state"]["events"], ["a"])

    def test_equal_python_fields_can_have_distinct_model_states(self):
        class Code(IntEnum):
            ZERO = 0

        @dataclass(frozen=True)
        class State:
            values: tuple

        initial = State((0,))
        boolean_state = State((False,))
        enum_state = State((Code.ZERO,))
        self.assertEqual(initial, boolean_state)
        self.assertEqual(initial, enum_state)

        def steps(state, fault):
            if type(state.values[0]) is int:
                yield "boolean", boolean_state
                yield "enum", enum_state

        model = replace(
            _model({}),
            initial=initial,
            steps=steps,
            goals={"boolean": lambda state: type(state.values[0]) is bool},
            progress=(),
            invariants=lambda state: ("enum",) if type(state.values[0]) is Code else (),
        )
        result = check(model)
        self.assertEqual(result["states"], 3)
        self.assertEqual(result["goals"]["boolean"]["events"], ["boolean"])
        self.assertEqual(result["failures"]["enum"]["events"], ["enum"])

    def test_mutable_state_is_rejected_even_if_hashable(self):
        @dataclass(unsafe_hash=True)
        class Mutable:
            name: str

        with self.assertRaisesRegex(TypeError, "frozen"):
            check(replace(_model({}), initial=Mutable("invalid")))


def _model(
    edges, *, unsafe_events=(), fault_edges=None, mutations=None, fair_events=(), trigger=None
):
    def steps(state, fault):
        table = fault_edges[fault] if fault else edges
        return [(event, _State(target)) for event, target in table.get(state.name, [])]

    def violations(before, event, after):
        return ("unsafe",) if event in unsafe_events else ()

    def at_goal(state):
        return state.name == "goal"

    return Model(
        name="engine regression",
        chapter="checker",
        bounds="explicit test graph",
        initial=_State("start"),
        steps=steps,
        violations=violations,
        goals={"arrive": at_goal},
        mutations=mutations or {},
        progress=(Progress("finish", trigger or (lambda state: not at_goal(state)), at_goal, fair_events),),
    )
