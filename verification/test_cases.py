"""Exercise the runner and its failure modes against the external examples."""

from dataclasses import replace
import json
import os
from pathlib import Path
import unittest

from .cases import _adapters, _check_fixture, _compare_facts, _unique_members


class CasesTest(unittest.TestCase):
    def test_json_bool_cannot_replace_integer(self):
        self.assertFalse(_compare_facts({"offset": 0}, {"offset": False}))

    def test_duplicate_json_member_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
            json.loads('{"version": 1, "version": 2}', object_pairs_hook=_unique_members)

    def test_replays_shared_fixture(self):
        fixture = self._fixture()
        self.assertGreater(_check_fixture(fixture, _adapters()), len(fixture["cases"]))

    def test_a_changed_expectation_fails(self):
        fixture, adapters = self._single_case("request-key-cross-kind")
        expected = fixture["cases"][0]["expected"]
        expected["workAdmitted"] = not expected["workAdmitted"]
        with self.assertRaisesRegex(ValueError, "expected .* observed"):
            _check_fixture(fixture, adapters)

    def test_absent_required_case_fails(self):
        fixture = self._fixture()
        fixture["cases"] = [case for case in fixture["cases"] if case["id"] != "request-key-cross-kind"]
        with self.assertRaisesRegex(ValueError, "missing required cases request-key-cross-kind"):
            _check_fixture(fixture, _adapters())

    def test_missing_shared_event_fails(self):
        fixture, adapters = self._single_case("request-key-cross-kind")
        fixture["cases"][0]["events"].pop()
        with self.assertRaisesRegex(ValueError, "exercise every prescribed semantic event"):
            _check_fixture(fixture, adapters)

    def test_weakened_guard_fails_in_either_cross_kind_model(self):
        for index, fault in enumerate(("namespace-by-operation-kind", "stage_cross_kind")):
            self._assert_fault_fails("request-key-cross-kind", fault, index)

    def test_weakened_root_fence_fails_the_unavailable_probe(self):
        self._assert_fault_fails("root-cancel-fences-before-relay", "rely-on-local-stop")

    def test_preserved_stale_confirmation_fails_the_observations(self):
        self._assert_fault_fails(
            "stale-report-confirmation-after-handback", "retain_obsolete_confirmation"
        )

    def test_assumed_display_receipt_fails_the_observations(self):
        self._assert_fault_fails("partial-artifact-status-after-handback", "assume-presented")

    def _fixture(self):
        fixture_path = os.environ.get("PAP_CASES_FIXTURE")
        if not fixture_path:
            self.skipTest("set PAP_CASES_FIXTURE to the protocol reference cases.json")
        return json.loads(Path(fixture_path).read_text(encoding="utf-8"))

    def _single_case(self, identity):
        fixture = self._fixture()
        fixture["cases"] = [case for case in fixture["cases"] if case["id"] == identity]
        self.assertEqual(len(fixture["cases"]), 1)
        return fixture, {identity: _adapters()[identity]}

    def _assert_fault_fails(self, identity, fault, index=0):
        with self.subTest(fault=fault):
            fixture, adapters = self._single_case(identity)
            selected = list(adapters[identity])
            selected[index] = _force_fault(selected[index], fault)
            adapters[identity] = tuple(selected)
            with self.assertRaisesRegex(ValueError, selected[index].model.name):
                _check_fixture(fixture, adapters)


def _force_fault(adapter, selected_fault):
    original_steps = adapter.model.steps

    def steps(state, fault):
        return original_steps(state, selected_fault)

    return replace(adapter, model=replace(adapter.model, steps=steps))
