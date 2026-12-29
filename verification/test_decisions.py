"""Cross-product checks for wait settlement and late work admission."""

from itertools import product
import unittest

from .delegation import models as delegation_models
from .engine import replay
from .work import models as work_models


def _model(models, name):
    return next(model for model in models if model.name == name)


class WaitDecisionTests(unittest.TestCase):
    def test_live_and_stopping_orders_with_incoming_and_outgoing_waits(self):
        model = _model(delegation_models(), "delegation-coordination")
        for incoming, outgoing, stopped in product((False, True), repeat=3):
            with self.subTest(incoming=incoming, outgoing=outgoing, stopped=stopped):
                events = ["verify remaining live dependencies"]
                expected = set()
                if incoming:
                    events.append("wait 1->0")
                    expected.add((1, 0))
                if outgoing:
                    events.append("wait 0->2")
                    if not stopped:
                        expected.add((0, 2))
                if stopped:
                    events.append("stop waiter 0")
                state = replay(model, events)[-1]
                self.assertEqual(state.waits, expected)
                enabled = dict(model.steps(state, ""))
                self.assertEqual("wait 0->1" in enabled, not stopped and not incoming)
                self.assertEqual("wait 2->0" in enabled, not stopped and not outgoing)
                if incoming:
                    self.assertEqual(replay(model, [*events, "resolve wait 1->0"])[-1].waits, expected - {(1, 0)})
                    self.assertEqual(replay(model, [*events, "withdraw wait 1->0"])[-1].waits, expected - {(1, 0)})

    def test_prepared_wait_is_rejected_after_either_endpoint_stops(self):
        model = _model(delegation_models(), "delegation-coordination")
        for edge in ("0->1", "1->0"):
            with self.subTest(edge=edge):
                events = ["verify remaining live dependencies", f"prepare wait {edge}"]
                live = replay(model, events)[-1]
                self.assertIn(f"wait {edge}", dict(model.steps(live, "")))
                events.append("stop waiter 0")
                stopped = replay(model, events)[-1]
                self.assertNotIn(f"wait {edge}", dict(model.steps(stopped, "")))
                refused = replay(model, [*events, f"reject stopped wait {edge}"])[-1]
                self.assertEqual(refused.wait_rejected, edge)
                self.assertFalse(refused.waits)


class StoppedChatDecisionTests(unittest.TestCase):
    def test_scope_permission_and_intent_cross_product(self):
        model = _model(work_models(), "work-request-namespace")
        setups = (
            ("unbound", ("forward a cancel -",)),
            ("blocked-prepare", ("forward a cancel -", "forward a reserve work")),
            ("delegation", ("forward a cancel -", "forward a admit delegate")),
            ("retained", ("forward a reserve work", "forward a cancel -")),
            ("lost", ("forward a reserve work", "forward a cancel -", "lose exact work intent proof")),
        )
        for (intent, setup), scope, allowed, visible in product(setups, ("a", "b"), (False, True), (False, True)):
            with self.subTest(intent=intent, scope=scope, allowed=allowed, visible=visible):
                events = list(setup)
                if not allowed:
                    events.append("toggle work submission permission")
                if not visible:
                    events.append("hide or restore scope a")
                before, after = replay(model, [*events, f"forward {scope} admit work"])[-2:]
                if not allowed:
                    expected = "denied"
                elif intent == "retained" and scope == "a" and visible:
                    expected = "stopped"
                else:
                    expected = "unknown"
                self.assertEqual(after.reply, expected)
                self.assertEqual(after.returned_cancel_id, "c1" if expected == "stopped" else "")
                self.assertEqual(after.slots, before.slots)

    def test_visible_authorized_conflicts_and_status_recovery(self):
        model = _model(work_models(), "work-request-namespace")
        unbound = ("forward a cancel -",)
        delegated = (*unbound, "forward a admit delegate")
        retained = ("forward a reserve work", "forward a cancel -")
        cases = (
            (unbound, "forward b admit delegate", "conflict:scope"),
            (delegated, "forward a reserve work", "conflict:kind"),
            (retained, "forward a admit delegate", "conflict:kind"),
            (delegated, "forward a status -", "stopped"),
            ((*delegated, "toggle work submission permission"), "forward a status -", "stopped"),
            ((*delegated, "hide or restore scope a"), "forward a status -", "unknown"),
            (("forward a reserve reply",), "forward a admit work", "conflict:kind"),
        )
        for setup, event, expected in cases:
            with self.subTest(setup=setup, event=event):
                before, after = replay(model, [*setup, event])[-2:]
                self.assertEqual(after.reply, expected)
                self.assertEqual(after.slots, before.slots)
