"""Replay portable PAP behavioral examples against the bounded models."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path

from . import composition, delegation, host, input, work
from .contract import Model
from .engine import replay


@dataclass(frozen=True)
class _Adapter:
    model: Model
    events: dict[str, str]
    observe: Callable[[list], dict]
    unavailable: tuple[str, ...] = ()


def check(path: Path) -> int:
    """Check one external fixture and return the number of model replays."""
    fixture = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_members)
    adapters = _adapters()
    return _check_fixture(fixture, adapters)


def main() -> int:
    """Run the shared behavioral examples from the supplied reference file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="path to the shared references/cases.json")
    args = parser.parse_args()
    try:
        count = check(args.path)
    except (OSError, ValueError) as error:
        parser.exit(1, f"PAP behavioral examples failed: {error}\n")
    print(f"PAP behavioral examples passed ({count} model replays)")
    return 0


def _check_fixture(fixture: dict, adapters: dict[str, tuple[_Adapter, ...]]) -> int:
    if not isinstance(fixture, dict) or set(fixture) != {"version", "cases"}:
        raise ValueError("expected a versioned cases object")
    if type(fixture["version"]) is not int or fixture["version"] != 1:
        raise ValueError("expected fixture version 1")
    cases = fixture["cases"]
    if not isinstance(cases, list):
        raise ValueError("cases must be an array")
    required = set(adapters)
    count = 0
    for case in cases:
        identifier = case.get("id") if isinstance(case, dict) else None
        if not isinstance(identifier, str) or identifier not in required:
            raise ValueError(f"unexpected or repeated case {identifier!r}")
        required.remove(identifier)
        count += _check_case(identifier, case, adapters[identifier])
    if required:
        raise ValueError(f"missing required cases {', '.join(sorted(required))}")
    return count


def _check_case(identifier: str, case: dict, adapters: tuple[_Adapter, ...]) -> int:
    if set(case) != {"id", "rule", "events", "unavailable", "expected"}:
        raise ValueError(f"{identifier}: unexpected or missing case members")
    rule = case["rule"]
    if not isinstance(rule, str) or ".md#" not in rule or "/" in rule:
        raise ValueError(f"{identifier}: expected a relative chapter anchor")

    expected = case["expected"]
    if not isinstance(expected, dict) or not expected:
        raise ValueError(f"{identifier}: expected facts must form a nonempty object")
    for adapter in adapters:
        events, unavailable = case["events"], case["unavailable"]
        _validate_steps(identifier, events, unavailable, adapter)
        states = _run(identifier, adapter, events, unavailable)
        actual = adapter.observe(states)
        if _compare_facts(actual, expected):
            continue
        raise ValueError(f"{identifier} ({adapter.model.name}): expected {expected!r}, observed {actual!r}")
    return len(adapters)


def _validate_steps(identifier: str, events: list, unavailable: list, adapter: _Adapter) -> None:
    for steps in (events, unavailable):
        if not isinstance(steps, list) or any(not isinstance(step, str) for step in steps):
            raise ValueError(f"{identifier}: events and unavailable must be arrays of event names")
    if set(unavailable) != set(adapter.unavailable):
        raise ValueError(f"{identifier}: missing or unexpected prohibited event")
    actual = events + unavailable
    if len(set(actual)) != len(actual) or set(actual) != set(adapter.events):
        raise ValueError(f"{identifier}: a scenario must exercise every prescribed semantic event")


def _run(identifier: str, adapter: _Adapter, events: list[str], unavailable: list[str]) -> list:
    model = adapter.model
    try:
        states = replay(model, [adapter.events[event] for event in events])
    except ValueError as error:
        raise ValueError(f"{identifier} ({model.name}): {error}") from error
    enabled = {event for event, _ in model.steps(states[-1], "")}
    for event in unavailable:
        if adapter.events[event] in enabled:
            raise ValueError(f"{identifier} ({model.name}): prohibited event {event!r} is enabled")
    return states


def _compare_facts(actual: dict, expected: dict) -> bool:
    # JSON comparison preserves distinctions such as false versus 0.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _unique_members(items: list[tuple[str, object]]) -> dict:
    result = {}
    for name, value in items:
        if name in result:
            raise ValueError(f"duplicate JSON member {name!r}")
        result[name] = value
    return result


def _model(models: list[Model], name: str) -> Model:
    return next(model for model in models if model.name == name)


def _adapters() -> dict[str, tuple[_Adapter, ...]]:
    return {
        "request-key-cross-kind": (
            _Adapter(
                _model(work.models(), "work-request-namespace"),
                {
                    "prepare-conversation": "forward a reserve reply",
                    "prepare-work-with-same-key": "forward a reserve work",
                    "submit-work-with-same-key": "forward a admit work",
                },
                _observe_namespace_key,
            ),
            _Adapter(
                _model(input.models(), "input-admission"),
                {
                    "prepare-conversation": "prepare/0",
                    "prepare-work-with-same-key": "prepare/4",
                    "submit-work-with-same-key": "unknown/chat/4",
                },
                _observe_input_key,
            ),
        ),
        "cancel-before-admission": (
            _Adapter(
                _model(work.models(), "work-request-namespace"),
                {
                    "record-early-stop": "forward a cancel -",
                    "submit-matching-delegation": "forward a admit delegate",
                },
                _observe_stop,
            ),
        ),
        "unknown-assignment-cannot-replace": (
            _Adapter(
                _model(composition.models(), "lost-delegation-assignment"),
                {
                    "send-original-assignment": "A sends original assignment work",
                    "lose-original-request": "lose original work.delegate",
                    "reconnect": "retire old A/B epoch and reconcile",
                    "look-up-original": "A queries original work.status: unknown",
                    "authorize-replacement": "A authorizes version 2 under the same operation",
                },
                _observe_assignment,
                ("authorize-replacement",),
            ),
        ),
        "admitted-assignment-replaced-after-fence": (
            _Adapter(
                _model(composition.models(), "lost-delegation-assignment"),
                {
                    "send-original-assignment": "A sends original assignment work",
                    "admit-original": "B admits original work.delegate",
                    "lose-original-receipt": "lose original child work.receipt",
                    "reconnect": "retire old A/B epoch and reconcile",
                    "look-up-original": "A queries original work.status: accepted",
                    "fence-original": "B freezes original assignment without executing",
                    "verify-unsent-proof": "A verifies B's same-round fenced unsent proof",
                    "authorize-replacement": "A authorizes version 2 under the same operation",
                    "dispatch-original": "B dispatches original external attempt",
                },
                _observe_assignment,
                ("dispatch-original",),
            ),
        ),
        "presenter-returns-with-old-offer": (
            _Adapter(
                _model(host.models(), "host-desktop"),
                {
                    "create-offer": "issue-offer",
                    "select-other-presenter": "select-b",
                    "return-to-original-presenter": "handback",
                    "deliver-queued-proposal": "deliver-queued",
                },
                _observe_presentation,
            ),
        ),
        "root-cancel-fences-before-relay": (_root_stop_adapter(relay=False),),
        "root-cancel-after-descendant-proof": (_root_stop_adapter(relay=True),),
        "stale-report-confirmation-after-handback": (_report_adapter(reconfirm=False),),
        "fresh-report-confirmation-after-handback": (_report_adapter(reconfirm=True),),
        "partial-artifact-status-after-handback": (_artifact_adapter(display=False),),
        "stored-and-presented-artifact-status": (_artifact_adapter(display=True),),
        "partial-transfer-receipt-lost": (
            _Adapter(
                _model(input.models(), "input-transfer"),
                {
                    "prepare-input": "prepare",
                    "open-text-transfer": "open:0",
                    "append-first-byte": "append:0:0",
                    "lose-connection": "disconnect",
                    "reauthenticate": "reauthenticate",
                    "query-committed-offset": "status:text",
                    "submit-incomplete-input": "chat.send",
                },
                _observe_partial,
                ("submit-incomplete-input",),
            ),
        ),
    }


def _root_stop_adapter(*, relay: bool) -> _Adapter:
    events = {
        "admit-child": "deliver request to 1",
        "record-grandchild-request": "persist grandchild request",
        "admit-grandchild": "deliver request to 2",
        "request-root-cancel": "request cancel at 0",
        "commit-root-fence": "commit branch fence at 0",
        "dispatch-grandchild": "commit external action at 2",
        "confirm-root-stop": "confirm stop at 0",
    }
    if relay:
        events |= {
            "relay-child-stop": "deliver stop to 1",
            "relay-grandchild-stop": "deliver stop to 2",
            "relay-sibling-stop": "deliver stop to 3",
            "verify-grandchild-stopped": "confirm stop at 2",
            "verify-child-stopped": "confirm stop at 1",
            "verify-sibling-stopped": "confirm stop at 3",
        }
    unavailable = ("dispatch-grandchild",) if relay else ("dispatch-grandchild", "confirm-root-stop")
    return _Adapter(
        _model(delegation.models(), "delegation-cancellation"),
        events, _observe_root_stop, unavailable,
    )


def _report_adapter(*, reconfirm: bool) -> _Adapter:
    events = {
        "propose-report": "A queue report.propose under current authority",
        "deliver-proposal": "receive A report.propose desktop-e1",
        "open-native-draft": "Human opens proposal as native draft",
        "confirm-original-draft": "Human confirms exact native draft",
        "select-other-presenter": "H switch presenter",
        "return-to-original-presenter": "H switch presenter",
        "submit-report": "H records one external submission",
    }
    if reconfirm:
        events["confirm-current-draft"] = "Human confirms exact native draft"
    return _Adapter(
        composition.desktop_model(), events, _observe_report,
        () if reconfirm else ("submit-report",),
    )


def _artifact_adapter(*, display: bool) -> _Adapter:
    events = {
        "offer-new-artifact": "offer-create",
        "persist-module": "persist-module",
        "persist-view": "persist-view",
        "queue-display": "queue-native-artifact",
        "query-artifact-status": "reconcile-receipt",
        "commit-display": "commit-native-artifact",
    }
    if not display:
        events |= {"leave-presenter": "lose-authority", "return-presenter": "restore-authority"}
    return _Adapter(
        _model(host.models(), "host-artifacts"), events, _observe_artifact,
        () if display else ("commit-display",),
    )


def _observe_root_stop(states: list) -> dict:
    after = states[-1]
    return {
        "rootFenceCommitted": after.target == 0,
        "grandchildStopRelayed": 2 in after.stops,
        "rootStopConfirmed": 0 in after.confirmed,
    }


def _observe_report(states: list) -> dict:
    after = states[-1]
    observed = states[-2] if after.submitted else after
    return {
        "draftStillAvailable": after.draft,
        "confirmationMatchesCurrentAuthority": observed.confirmed == observed.desktop_epoch,
        "confirmationPresent": bool(observed.confirmed),
        "reportSubmitted": after.submitted,
    }


def _observe_artifact(states: list) -> dict:
    after = states[-1]
    return {"stored": after.stored_receipt, "presented": after.presented_receipt}

def _observe_namespace_key(states: list) -> dict:
    first = states[-1].slots[0]
    conflicts = states[2].reply
    return {
        "changedKindPreparation": conflicts.split(":")[0],
        "originalKindPreserved": first is not None and first.kind == "reply" and first.stage == "reserved",
        "workAdmitted": any(slot is not None and slot.kind == "work" and slot.stage == "admitted"
                            for slot in states[-1].slots),
    }


def _observe_input_key(states: list) -> dict:
    after = states[-1]
    return {
        "changedKindPreparation": states[2].prepare_reply,
        "originalKindPreserved": after.first == 0 and after.prepared == {0},
        "workAdmitted": after.work_orders > 0,
    }


def _observe_assignment(states: list) -> dict:
    after = states[-1]
    return {
        "originalStatus": next((state.resolution for state in states if state.resolution in {"unknown", "accepted"}), None),
        "replacementAuthorized": after.replacement,
        "originalDispatched": after.attempted,
    }


def _observe_stop(states: list) -> dict:
    return {
        "lateAdmission": states[-1].reply,
        "runnable": any(slot is not None and slot.stage == "admitted" for slot in states[-1].slots),
    }


def _observe_presentation(states: list) -> dict:
    return {
        "proposalResult": states[-1].answer,
        "nativeActions": states[-1].completed,
        "offerConsumed": states[-1].consumed,
    }


def _observe_partial(states: list) -> dict:
    return {
        "nextOffset": states[-1].checkpoint,
        "storedBytes": len(states[-1].parts[0].payload),
        "inputAdmitted": states[-1].admitted,
    }


if __name__ == "__main__":
    raise SystemExit(main())
