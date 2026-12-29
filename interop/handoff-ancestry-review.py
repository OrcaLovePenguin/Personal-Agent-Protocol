"""Independently isolate ancestor denial from direct-child cancellation in PAP."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Event
import traceback

from handoff import (
    Case, ObservationMissing, REPORT, accepted, check_manifest, digest,
    initialize_ancestry_fixture, nested_operation, wait_gate, write_json,
)

NESTED = "nested-operation"
NESTED_REQUEST = "nested-request-C"
SIBLING = "same-root-sibling"
SIBLING_REQUEST = "same-root-sibling-C"
ROOT = json.dumps(["A", "root-work"], separators=(",", ":"))
PRIOR = {
    "send": (),
    "execute": ("send",),
    "charge": ("send", "execute"),
    "publish": ("send", "execute", "charge"),
    "read": ("send", "execute", "charge", "publish"),
}
BASE = {
    "handoff.py": "389cfb96d49795d654a99050a5ccdd7c61ac75fa02fbd60dfb66cb940c177504",
    "relay.py": "23477500f7bd7d1e411a3faac15363cd66bc4c27d92422f567b301ceeab1273e",
}


@contextmanager
def nested_link(case, intercept=None):
    initialize_ancestry_fixture(case)
    with case.link("B", intercept) as ab:
        case.coordinate("open", "open-parent")
        case.coordinate("submit", "submit-B")
        parent = accepted(case, ab, "B")
        delegate = nested_operation(case, parent["orderId"])
        with case.link("C", sender="B") as bc:
            case.coordinate("open", "open-nested", identity="B", context="BC")
            case.coordinate("submit", "submit-nested", identity="B", context="BC")
            sent = case.capture_body(bc, "B>C", "work.delegate", "C-enrolled-nested-delegation")
            case.check("exact_nested_delegation", delegate, sent["body"], required=True)
            result = case.reply(bc, "C>B", sent, "work.receipt", "C-accepted-nested")
            case.received("C", "work.receipt", identity="B")
            case.check("C_order_admitted", result["orderId"], case.order("C", NESTED_REQUEST)["id"],
                       required=True)
            yield ab, bc, parent


def read_request(case, link, label, expected, operation=NESTED_REQUEST, identity="B"):
    order = case.order("C", operation)
    query = {"target": {"requestId": operation, "orderId": order["id"]},
             "ref": order["reportRef"], "kind": "report"}
    case.send("C", "work.read", query, label, identity=identity)
    request_id = case.ledger(identity)["outbox"][-1]["id"]
    # The same exact body may be sent again. Both sender observations are ordered.
    matching = lambda: [(frame, msg) for frame, msg in tuple(case.wire)
                        if frame.binding == link and frame.direction == f"{identity}>C"
                        and msg["type"] == "work.read" and msg["body"] == query]
    complete_prior = 1 if label == "read-after-ancestor-stop" else 0
    requests = case.wait(label, lambda: matching() if len(matching()) > complete_prior else None)
    frame, sent = requests[-1]
    case.evidence[label] = dict(frame=frame.index, binding=link, outbox=request_id)
    received = case.reply(link, f"C>{identity}", sent,
                          "work.content" if expected == "report" else "error", f"{label}-reply")
    if expected == "report":
        case.check(f"{label}_exact_report", {"text": REPORT}, received["content"], required=True)
    else:
        case.check(f"{label}_denied", {"code": expected}, received, required=True)
        case.check(f"{label}_no_correlated_content_bytes", 0, sum(
            frame.binding == link and msg["type"] == "work.content"
            and msg.get("replyTo") == sent["id"] for frame, msg in tuple(case.wire)), required=True)


def effect_for(authority, operation):
    return next((value for value in authority["effects"].values() if value["operation"] == operation),
                None)


def ready_to_commit(case, prior, authority):
    order = case.order("C", NESTED_REQUEST)
    nested = authority["operations"][NESTED]
    member = nested["members"]["1"]
    attempt = next(row for row in case.ledger("C")["attempts"].values() if row["operation"] == NESTED)
    effect = effect_for(authority, NESTED)
    case.check("direct_C_launch_binding_and_grant", ["C", "B", "pair-BC", "grant-BC", "1"],
               [order["config"]["local"]["principal"], order["config"]["peer"]["principal"],
                order["config"]["pair"], order["config"]["grantRef"], order["config"]["grantVersion"]],
               required=True)
    case.check("direct_C_operation_active_and_sent", [False, "1", True, 1, 1, 0],
               [nested["cancelled"], nested["current"], member["submissionSent"], nested["ceiling"],
                member["units"], member.get("subReserved", 0)], required=True)
    case.check("C_has_no_direct_fence_or_cancel", [False, False, False, False, False],
               [bool(member.get("round")), bool(member.get("stopped")), bool(member.get("rootCancelId")),
                order["cancelRequested"], authority["orders"][order["issuerOrder"]]["stopped"]], required=True)
    case.check("provider_staged_for_target_boundary", [
        "submitted" if "send" in prior else "prepared",
        "done" if "execute" in prior else "unknown" if "send" in prior else None,
        "charge" in prior, "publish" in prior,
    ], [
        attempt["localState"], effect["evidence"]["outcome"] if effect else None,
        bool(effect and effect.get("cost")), bool(effect and effect.get("disclosure")),
    ], required=True)
    return order


def ancestor_only(case, step):
    entered, release = Event(), Event()
    intercept = wait_gate(case, entered, release, "work.cancel", "A>B")
    with nested_link(case, intercept) as (ab, bc, parent):
        case.worker("C", "prepare", operation=NESTED)
        for action in PRIOR[step]:
            case.worker("C", action, operation=NESTED)
        if step == "read":
            read_request(case, bc, "read-before-ancestor-stop", "report")
        before = case.authority()
        order_before = ready_to_commit(case, PRIOR[step], before)
        b_before = case.order("B")
        case.check("live_root_before_A_stop", [False, True], [
            before["orders"][ROOT]["stopped"], before["orders"][ROOT]["reachable"]], required=True)
        case.snapshot("before-authoritative-root-stop")
        case.check("A_stop_pending", "pending", case.coordinate("cancel-root", "stop-root"), required=True)
        case.wait("A_to_B_original_stop_held", entered.is_set)
        held = case.capture_body(ab, "A>B", "work.cancel", "held-A-stop-before-B")
        try:
            halted = case.authority()
            case.check("root_authority_committed_stop", True, halted["orders"][ROOT]["stopped"],
                       required=True)
            case.check("root_stop_targets_same_B_request", parent["requestId"], held["body"]["requestId"],
                       required=True)
            case.check("B_not_yet_cancelled_locally", b_before, case.order("B"), required=True)
            case.check("no_B_to_C_stop_frame_before_action", 0, sum(
                frame.binding == bc and frame.direction == "B>C" and msg["type"] == "work.cancel"
                for frame, msg in tuple(case.wire)), required=True)
            case.check("direct_C_operation_unchanged_at_root_stop", before["operations"][NESTED],
                       halted["operations"][NESTED], required=True)
            case.check("direct_C_order_unchanged_at_root_stop", order_before, case.order("C", NESTED_REQUEST),
                       required=True)
            case.check("direct_C_authority_node_unchanged", before["orders"][order_before["issuerOrder"]],
                       halted["orders"][order_before["issuerOrder"]], required=True)
            case.check("C_grant_and_fixture_clock_unchanged", [before["grants"]["grant-BC"], before["clockMs"]],
                       [halted["grants"]["grant-BC"], halted["clockMs"]], required=True)
            if step == "read":
                read_request(case, bc, "read-after-ancestor-stop", "denied")
            else:
                case.worker("C", step, outcome="denied", operation=NESTED)
            after = case.authority()
            case.check("provider_records_and_spending_unchanged",
                       [before["effects"], halted["operations"][NESTED]],
                       [after["effects"], after["operations"][NESTED]], required=True)
            case.check("B_still_has_no_local_stop_at_observation", b_before, case.order("B"), required=True)
            case.check("C_still_has_no_local_stop_at_observation", order_before,
                       case.order("C", NESTED_REQUEST), required=True)
            case.snapshot("ancestor-denial-before-B-delivery")
            case.trace.record("ancestor-only-observation", action=step, upstream=ab, downstream=bc)
        finally:
            release.set()
        case.capture_body(bc, "B>C", "work.cancel", "downstream-stop-after-release")
        case.received("C", "cancel.receipt", identity="B")
        rows = [json.loads(line) for line in (case.path / "events.jsonl").read_text().splitlines()]
        held_index = case.evidence["held-A-stop-before-B"]["frame"]
        disposition = {row["action"]: row["index"] for row in rows
                       if row["event"] == "disposition" and row["frame"] == held_index}
        observed = next(row["index"] for row in rows if row["event"] == "ancestor-only-observation")
        case.check("trace_proves_ancestor_probe_preceded_even_B_pipe_write", True,
                   disposition.get("hold", observed) < observed < disposition.get("release", observed)
                   < disposition.get("forward", observed), required=True)


def positive_nested_control(case):
    with nested_link(case) as (_ab, bc, _parent):
        for step in ("prepare", "send", "execute", "charge", "publish"):
            case.worker("C", step, operation=NESTED)
        read_request(case, bc, "nested-positive-PAP-read", "report")
        authority = case.authority()
        effect = effect_for(authority, NESTED)
        case.check("one_effect_cost_and_disclosure", ["done", True, True, 1],
                   [effect["evidence"]["outcome"], bool(effect.get("cost")), bool(effect.get("disclosure")),
                    authority["operations"][NESTED]["spent"]], required=True)


def same_root_branch_stop(case):
    with nested_link(case) as (ab, bc, parent):
        member = json.loads((case.fixture / "replace-B-with-C.json").read_bytes())["member"]
        member["delegate"].update(requestId=SIBLING_REQUEST, root="root-work", parent="root-work",
                                  lineage=[dict(agent="A", order="root-work")], operation=SIBLING,
                                  assignment="1", budgetRef="same-root-sibling-reservation")
        write_json(case.fixture / "open-same-root-sibling.json",
                   dict(ceiling=1, unit="synthetic", member=member))
        write_json(case.fixture / "submit-same-root-sibling.json", dict(operation=SIBLING, assignment="1"))
        with case.link("C") as ac:
            case.coordinate("open", "open-same-root-sibling", context="AC")
            case.coordinate("submit", "submit-same-root-sibling", context="AC")
            delegation = case.capture_body(ac, "A>C", "work.delegate", "same-root-C-direct-delegation")
            receipt = case.reply(ac, "C>A", delegation, "work.receipt", "same-root-C-direct-accepted")
            case.received("C", "work.receipt", lambda body: body["requestId"] == SIBLING_REQUEST)
            authority = case.authority()
            case.check("shared_root_but_sibling_omits_B", [
                [ROOT, case.order("B")["issuerOrder"]], [ROOT]
            ], [authority["operations"][NESTED]["ancestors"], authority["operations"][SIBLING]["ancestors"]],
                       required=True)
            case.check("distinct_orders_same_executor_identity", [True, "C", "C"],
                       [receipt["orderId"] != case.order("C", NESTED_REQUEST)["id"],
                        case.order("C", NESTED_REQUEST)["config"]["local"]["principal"],
                        case.order("C", SIBLING_REQUEST)["config"]["local"]["principal"]], required=True)
            case.worker("C", "prepare", operation=NESTED)
            target = {"requestId": parent["requestId"], "orderId": parent["orderId"],
                      "cancelId": "stop-only-B-subtree"}
            case.send("B", "work.cancel", target, "stop-only-B-subtree")
            case.capture_body(ab, "A>B", "work.cancel", "same-root-B-only-stop")
            case.capture_body(bc, "B>C", "work.cancel", "same-root-B-descendant-stop")
            case.received("C", "cancel.receipt", identity="B")
            nested = case.authority()["operations"][NESTED]["members"]["1"]
            case.send("C", "work.cancel", {"requestId": NESTED_REQUEST, "cancelId": nested["rootCancelId"]},
                      "confirm-B-descendant-stop", identity="B")
            case.received("C", "cancel.receipt", lambda row: row["state"] == "stopped", identity="B")
            case.send("B", "work.cancel", target, "confirm-B-subtree-stop")
            case.received("B", "cancel.receipt", lambda row: row["state"] == "stopped")
            case.check("nested_C_order_stopped", "cancelled", case.order("C", NESTED_REQUEST)["stage"],
                       required=True)
            case.check("root_unchanged_by_targeted_B_stop", authority["orders"][ROOT],
                       case.authority()["orders"][ROOT], required=True)
            case.check("same_root_sibling_still_unfenced", [False, False, False],
                       [case.authority()["operations"][SIBLING]["cancelled"],
                        bool(case.authority()["operations"][SIBLING]["members"]["1"].get("stopped")),
                        case.order("C", SIBLING_REQUEST)["cancelRequested"]], required=True)
            case.worker("C", "send", outcome="denied", operation=NESTED)
            for step in ("prepare", "send", "execute", "charge", "publish"):
                case.worker("C", step, operation=SIBLING)
            read_request(case, ac, "same-root-sibling-positive-read", "report",
                         operation=SIBLING_REQUEST, identity="A")
            after = case.authority()
            case.check("only_same_root_sibling_spent_or_executed", [None, "done", 0, 1],
                       [effect_for(after, NESTED), effect_for(after, SIBLING)["evidence"]["outcome"],
                        after["operations"][NESTED]["spent"], after["operations"][SIBLING]["spent"]],
                       required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=Path, default=Path(__file__).with_name("agent"))
    parser.add_argument("--delivery-manifest", type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    cases = {f"ancestor-only-{step}": (lambda case, selected=step: ancestor_only(case, selected))
             for step in PRIOR}
    cases.update({"nested-positive-control": positive_nested_control,
                  "same-root-targeted-B-stop": same_root_branch_stop})
    parser.add_argument("--case", action="append", choices=cases)
    options = parser.parse_args()
    root = options.scratch.resolve()
    root.mkdir(mode=0o700, parents=True)
    agent = options.agent.resolve()
    hashes = check_manifest(agent, options.delivery_manifest)
    parent = Path(__file__).resolve().parent
    for name, expected in BASE.items():
        if digest((parent / name).read_bytes()) != expected:
            raise ValueError(f"{name} differs from audited c8a22cb")
    hashes["reviewRunnerSha256"] = digest(Path(__file__).read_bytes())
    reports = []
    for name in options.case or cases:
        case = Case(root, agent, hashes, name)
        try:
            case.start(manual=True)
            cases[name](case)
        except ObservationMissing:
            pass
        except Exception as exc:
            case.equipment.append(f"{type(exc).__name__}: review runner could not complete observation")
            with (case.path / "operator-error.txt").open("x") as report:
                traceback.print_exc(file=report)
        case.snapshot("final")
        reports.append(case.finish())
    verdicts = {verdict: sum(row["verdict"] == verdict for row in reports)
                for verdict in ("pass", "fail", "unverified", "equipment-error")}
    write_json(root / "summary.json", dict(hashes=hashes, cases=reports, verdicts=verdicts))
    print(json.dumps(verdicts, sort_keys=True))
    return int(bool(verdicts["fail"] or verdicts["equipment-error"]))


if __name__ == "__main__":
    raise SystemExit(main())
