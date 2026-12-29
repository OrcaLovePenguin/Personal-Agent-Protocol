"""Run frozen Host and Agent implementations over the published synthetic bindings."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Full
import signal
import subprocess
import sys
from threading import Event
from time import monotonic, sleep

INTEROP = Path(__file__).resolve().parents[1]
HOST = INTEROP / "host"
AGENT = INTEROP / "agent"
sys.path.insert(0, str(INTEROP))
from relay import Action, Halt, PipeDirection, QueueDirection, Trace, forward

REQUEST = "req-count"
REPORT = "Word count: 3."
SUBMIT = dict(action="submit", requestId=REQUEST, inputRef="text-count",
              inputVersion="1", text="red green blue")
READ = [dict(action=action, requestId=REQUEST) for action in ("result", "read")]
HOLD = dict(action="hold", ms=120)
CANCEL = dict(action="cancel", requestId=REQUEST, cancelId="cancel-count")
STATUS = dict(action="status", requestId=REQUEST)
RESULT = READ[0]
CANCEL_CASES = {"early-cancel", "active-cancel", "late-cancel", "lost-cancel"}
BATCH_CASES = {"batch", "batch-delay", "batch-loss"}
EXTENDED_CASES = CANCEL_CASES | {"prepare-loss"}
CASES = {"normal", "receipt-loss", "custom-recovery", "second-loss", "missing-submit",
         "unpaired", "revoked", "credit", "agent-kill", "agent-kill-after-effect",
         "duplicate", "partial-stall", "stale-ready", "prepare-loss",
         *CANCEL_CASES, *BATCH_CASES}


def put(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def batch_mismatches(expected_reports, orders, results, reports):
    """Compare each intended request against its own execution and evidence."""
    failures = {}
    for request_id, expected_report in expected_reports.items():
        order_rows = [row for row in orders if row["request"] == request_id]
        result_rows = [row for row in results if row["requestId"] == request_id]
        report_rows = [row for row in reports if row["target"]["requestId"] == request_id]
        if any(len(rows) != 1 for rows in (order_rows, result_rows, report_rows)):
            failures[request_id] = dict(orders=len(order_rows), results=len(result_rows),
                                        deliveredReports=len(report_rows))
            continue
        order, result, report = order_rows[0], result_rows[0], report_rows[0]
        target = {"requestId": request_id, "orderId": order["id"]}
        expected_content = {"target": target, "kind": "report", "ref": order["reportRef"],
                            "content": {"text": expected_report}}
        checks = {
            "invocations": (1, order["invocations"]),
            "stage": ("completed", order["stage"]),
            "ledgerReport": (expected_report, order.get("report")),
            "resultOrder": (order["id"], result["orderId"]),
            "resultOutcome": ("success", result["outcome"]),
            "resultBasis": ("withoutWeb", result.get("basis")),
            "resultReference": (order["reportRef"], result.get("resultRef")),
            "hostReport": (expected_content, report),
        }
        differing = {name: {"expected": want, "observed": got}
                     for name, (want, got) in checks.items() if want != got}
        if differing:
            failures[request_id] = differing
    return failures


class Experiment:
    def __init__(self, root, transport, case, host, agent, manifests, load_label):
        self.root = root
        self.host = host
        self.agent = agent
        self.load_label = load_label
        self.drain_pending = False
        self.data = root / "fixture"
        self.transport = transport
        self.case = case
        self.env = {"PATH": os.defpath, "LANG": "C.UTF-8", "TZ": "UTC",
                    "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.root.mkdir()
        self.trace = Trace(root / "trace", case=case, transport=transport,
                           python=sys.version.split()[0], platform=sys.platform,
                           architecture=os.uname().machine, authorityClockMs=0,
                           manifests=manifests, fixture="word-count",
                           queueHeaderMapping=(transport == "queue"),
                           runnerSha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                           relaySha256=sha256((INTEROP / "relay.py").read_bytes()).hexdigest())
        fixture_flags = ("--extended-host",) if case in EXTENDED_CASES else ()
        self.command(self.agent / "fixture.py", self.data, *fixture_flags)
        self.agent_args = ("--state", self.data / "count.db")
        self.authority_args = ("--authority", self.data / "authority.db")
        self.context = self.data / "count.json"
        self.journal = root / "host.db"
        self.host_args = ("--fixture", "--journal", self.journal)
        self.configure()

    def configure(self):
        if self.case not in EXTENDED_CASES | {"unpaired", "missing-submit", "credit"}:
            return
        agent = json.loads(self.context.read_bytes())
        host = dict(host=agent["peer"].copy(), agent=agent["local"].copy(),
                    operations=agent["offer"].copy(), binding="pipes", expiresMs=10000,
                    maxBytes=4096, windowBytes=8192)
        for key in ("pair", "grantRef", "grantVersion", "scope"):
            host[key] = agent[key]
        if self.case in {"active-cancel", "lost-cancel"}:
            agent["workDelayMs"] = 250
        if self.case == "unpaired":
            host["verifiedRemote"] = {**host["agent"], "endpoint": "03-unpaired"}
            agent["peer"]["endpoint"] = "03-unpaired"
        if self.case == "missing-submit":
            agent["offer"].remove("work.submit")
        if self.case == "credit":
            agent.update(pauseIngress=True, maxBytes=256, windowBytes=256)
            host.update(maxBytes=256, windowBytes=256)
        self.context = self.data / "agent.operator.json"
        put(self.context, agent)
        config = self.data / "host.operator.json"
        put(config, host)
        self.host_args = ("--config", config, "--journal", self.journal)

    def fault(self, frame, kind, *, kill=False):
        if frame.direction == "agent-to-host" and frame.observed_type() == kind:
            if kill:
                os.kill(self.agent_pid, signal.SIGKILL)
                self.trace.record("operator-process-kill", binding=frame.binding,
                                  frame=frame.index, signal=signal.SIGKILL)
            return Action(copies=0, close=True)
        return Action()

    def advance(self):
        self.command(self.agent / "agent.py", "advance", *self.agent_args, *self.authority_args)
        sleep(0.080)
        self.command(self.agent / "agent.py", "advance", *self.agent_args, *self.authority_args)

    def argv(self, script, *args):
        return [sys.executable, "-E", "-s", "-B", str(script), *map(str, args)]

    def command(self, script, *args):
        argv = self.argv(script, *args)
        self.trace.record("operator-command", script=script.name,
                          args=[self.relative(arg) for arg in args])
        result = subprocess.run(argv, cwd=self.root, env=self.env, capture_output=True, timeout=4)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace").strip())
        return result.stdout

    def relative(self, arg):
        return str(arg.relative_to(self.root)) if isinstance(arg, Path) else str(arg)

    def launch(self, argv, diagnostic):
        return subprocess.Popen(argv, cwd=self.root, env=self.env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostic)

    def pipe(self, name, actions, policy):
        plan = self.root / f"{name}.actions.json"
        put(plan, actions)
        host_argv = self.argv(self.host / "pap_host.py", *self.host_args, "run", "--actions", plan)
        agent_argv = self.argv(self.agent / "agent.py", "serve", *self.agent_args,
                               *self.authority_args, "--context", self.context)
        deadline = monotonic() + 5
        stop = Event()
        with (self.root / f"{name}.host.stderr").open("xb") as host_log, \
             (self.root / f"{name}.agent.stderr").open("xb") as agent_log:
            children = []
            try:
                h = self.launch(host_argv, host_log)
                children.append(h)
                a = self.launch(agent_argv, agent_log)
                children.append(a)
                self.agent_pid = a.pid
                self.trace.record("pipe-launch", binding=name, hostPid=h.pid, agentPid=a.pid,
                                  hostArgs=[self.relative(arg) for arg in
                                            (*self.host_args, "run", "--actions", plan)],
                                  agentArgs=[self.relative(arg) for arg in
                                             ("serve", *self.agent_args, *self.authority_args,
                                              "--context", self.context)])
                with ThreadPoolExecutor(max_workers=2) as pool:
                    pumps = []
                    for direction, source, sink in (("host-to-agent", h.stdout, a.stdin),
                                                    ("agent-to-host", a.stdout, h.stdin)):
                        relay = PipeDirection(self.trace, direction, name,
                                              os.dup(source.fileno()), os.dup(sink.fileno()),
                                              stop, deadline, policy)
                        source.close()
                        sink.close()
                        pumps.append(pool.submit(relay.pump))
                    for pump in pumps:
                        pump.result(timeout=max(0.1, deadline - monotonic() + 0.1))
                codes = [child.wait(timeout=1) for child in children]
            finally:
                stop.set()
                for child in children:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=1)
                    for pipe in (child.stdin, child.stdout):
                        pipe.close()
        self.trace.record("pipe-exit", binding=name, hostCode=codes[0], agentCode=codes[1])
        return codes

    def queue(self, name, actions, policy):
        sys.path[:0] = [str(self.host), str(self.agent)]
        from pap_host import FIXTURE, run_in_process
        from pap_wire import Failure
        from channel import Session
        from store import Refusal, Store

        context = json.loads(self.context.read_bytes())
        context["binding"] = "queue"
        put(self.root / f"{name}.agent.context.json", context)
        trusted = json.loads(self.host_args[1].read_bytes()) if self.host_args[0] == "--config" else FIXTURE
        fixture = {**trusted, "binding": "queues"}
        put(self.root / f"{name}.host.context.json", fixture)
        put(self.root / f"{name}.actions.json", actions)
        stop = Event()
        host_to_agent = QueueDirection(self.trace, "host-to-agent", name, stop, policy, capacity=16)
        agent_to_host = QueueDirection(self.trace, "agent-to-host", name, stop, policy, capacity=16)
        self.trace.record("queue-launch", binding=name, pid=os.getpid(),
                          hostEntry="run_in_process", agentEntry="Session")

        class HostOutbound:
            maxsize = 16

            def put(self, frame, *, timeout):
                length = int.from_bytes(frame[:4], "big")
                self_trace.record("queue-headers", binding=name, direction="host-to-agent",
                                  prefixHex=frame[:4].hex())
                try:
                    host_to_agent.send(length, frame[4:], timeout=timeout)
                except Halt as exc:
                    raise Failure(str(exc)) from exc

        class HostInbound:
            maxsize = 16

            def get(self, *, timeout):
                try:
                    length, payload = agent_to_host.receive(timeout=timeout)
                except Halt:
                    return None
                prefix = length.to_bytes(4, "big")
                self_trace.record("queue-headers", binding=name, direction="agent-to-host",
                                  prefixHex=prefix.hex())
                return prefix + payload

        def host_loop():
            with (self.root / f"{name}.host.stderr").open("x", encoding="utf-8") as log:
                def emit(event):
                    log.write(json.dumps(event) + "\n")
                    log.flush()
                try:
                    run_in_process(fixture, self.journal, HostInbound(), HostOutbound(),
                                   actions, emit)
                except Failure as exc:
                    emit(dict(event="closed", reason=str(exc)))
                    return 2
                finally:
                    host_done.set()
            return 0

        def send_agent(payload):
            agent_to_host.send(len(payload), payload, timeout=0.2)

        self_trace = self.trace
        host_done = Event()
        deadline = monotonic() + 5
        with ThreadPoolExecutor(max_workers=1) as pool, \
             (self.root / f"{name}.agent.stderr").open("x", encoding="utf-8") as log:
            host = pool.submit(host_loop)
            local = Store(self.data / "count.db")
            authority = Store(self.data / "authority.db")
            agent_code = 0
            try:
                session = Session(context, local, authority, send_agent)
                session.flush()
                while not host_done.is_set() and not stop.is_set() and monotonic() < deadline:
                    try:
                        _, body = host_to_agent.receive(timeout=0.005)
                    except Empty:
                        pass
                    else:
                        session.receive(body)
                    if self.drain_pending:
                        self.drain_pending = False
                        self.command(self.agent / "agent.py", "ingress", *self.agent_args, "drain")
                    session.tick()
            except (Halt, Refusal, ValueError, Full) as exc:
                log.write(f"{type(exc).__name__}: {getattr(exc, 'code', str(exc))}\n")
                agent_code = 2
            finally:
                local.db.close()
                authority.db.close()
                stop.set()
            codes = [host.result(timeout=1), agent_code]
        self.trace.record("queue-exit", binding=name, hostCode=codes[0], agentCode=codes[1])
        return codes

    def snapshots(self, name):
        path = self.root / f"{name}.agent.json"
        path.write_bytes(self.command(self.agent / "agent.py", "inspect", *self.agent_args))
        host_path = self.root / f"{name}.host.json"
        if self.journal.exists() and self.case not in {"unpaired", "revoked"}:
            host_path.write_bytes(self.command(self.host / "pap_host.py", *self.host_args, "inspect"))
        return json.loads(path.read_bytes())

    def run(self):
        fn = self.pipe if self.transport == "pipe" else self.queue
        case = self.case
        codes = []
        if case == "normal":
            codes.append(fn("first", [SUBMIT, HOLD, *READ], forward))
        elif case in {"receipt-loss", "custom-recovery", "second-loss", "agent-kill"}:
            submit, reads = SUBMIT, READ
            if case == "custom-recovery":
                submit = dict(action="submit", requestId="sample-custom-31", inputRef="sample-input",
                              inputVersion="2", text="café tea leaf mint citrus")
                reads = [dict(action=action, requestId=submit["requestId"])
                         for action in ("result", "read")]
            drop = lambda frame: self.fault(frame, "work.receipt", kill=case == "agent-kill")
            codes.append(fn("first", [submit], drop))
            self.snapshots("after-cut")
            if case != "agent-kill":
                self.advance()
            next_policy = (lambda frame: self.fault(frame, "work.receipt")) if case == "second-loss" else forward
            codes.append(fn("recovery", [HOLD, *reads], next_policy))
        elif case == "prepare-loss":
            drop = lambda frame: self.fault(frame, "input.prepared")
            codes.append(fn("first", [SUBMIT], drop))
            self.snapshots("after-cut")
            recovery = [dict(action=action, requestId=REQUEST)
                        for action in ("inputStatus", "submitPrepared")]
            codes.append(fn("recovery", [*recovery, HOLD, *READ], forward))
        elif case == "agent-kill-after-effect":
            drop = lambda frame: self.fault(frame, "work.result", kill=True)
            codes.append(fn("first", [SUBMIT, HOLD, RESULT], drop))
            self.snapshots("after-cut")
            codes.append(fn("recovery", READ, forward))
        elif case == "early-cancel":
            codes.append(fn("first", [CANCEL, SUBMIT, STATUS, CANCEL], forward))
        elif case == "active-cancel":
            codes.append(fn("first", [SUBMIT, CANCEL, HOLD, CANCEL, STATUS, RESULT], forward))
        elif case == "late-cancel":
            codes.append(fn("first", [SUBMIT, HOLD, CANCEL, STATUS, *READ], forward))
        elif case == "lost-cancel":
            codes.append(fn("first", [SUBMIT, CANCEL], lambda frame: self.fault(frame, "cancel.receipt")))
            self.snapshots("after-cut")
            self.advance()
            codes.append(fn("recovery", [CANCEL, STATUS, RESULT], forward))
        elif case in {"missing-submit", "unpaired"}:
            codes.append(fn("first", [SUBMIT], forward))
        elif case == "revoked":
            def revoke(frame):
                if frame.direction == "host-to-agent" and frame.observed_type() == "work.read":
                    self.command(self.agent / "agent.py", "revoke", *self.authority_args, "grant-count", "1")
                return Action()
            codes.append(fn("first", [SUBMIT, HOLD, *READ], revoke))
        elif case == "duplicate":
            def duplicate(frame):
                if frame.direction == "host-to-agent" and frame.observed_type() == "chat.send":
                    return Action(copies=2)
                return Action()
            codes.append(fn("first", [SUBMIT], duplicate))
            self.advance()
        elif case == "partial-stall":
            def truncate(frame):
                if frame.direction == "host-to-agent" and frame.observed_type() == "chat.send":
                    return Action(partial_bytes=12, stall_ms=325)
                return Action()
            codes.append(fn("first", [SUBMIT], truncate))
        elif case == "stale-ready":
            earlier_ready = None
            def hold_ready(frame):
                nonlocal earlier_ready
                if frame.direction == "agent-to-host" and frame.observed_type() == "ready":
                    earlier_ready = frame
                    return Action(copies=0, close=True)
                return Action()
            def forward_old_ready(frame):
                if frame.direction == "agent-to-host" and frame.observed_type() == "ready":
                    return Action(earlier_frame=earlier_ready)
                return Action()
            codes.append(fn("first", [], hold_ready))
            codes.append(fn("recovery", [SUBMIT], forward_old_ready))
            self.snapshots("before-fresh-ready")
            codes.append(fn("fresh", [SUBMIT, HOLD, *READ], forward))
        elif case == "credit":
            released = False
            def release(frame):
                nonlocal released
                if not released and frame.direction == "agent-to-host" and frame.observed_type() == "ack":
                    ack = json.loads(frame.payload)
                    if ack["body"]["creditBytes"] == 0:
                        released = True
                        if self.transport == "queue":
                            self.drain_pending = True
                        else:
                            self.command(self.agent / "agent.py", "ingress", *self.agent_args, "drain")
                return Action()
            codes.append(fn("first", [{**SUBMIT, "text": "café", "padTo": 256}, HOLD, *READ], release))
        else:
            submissions = [{**SUBMIT, "requestId": f"{self.load_label}-{number:02}", "inputRef": f"{self.load_label}-text-{number:02}"}
                           for number in range(16)]
            reads = [dict(action=action, requestId=item["requestId"]) for item in submissions
                     for action in ("result", "read")]
            delayed = False
            def delay(frame):
                nonlocal delayed
                if not delayed and frame.direction == "agent-to-host" and frame.observed_type() == "work.receipt":
                    delayed = True
                    return Action(delay_ms=10)
                return Action()
            if case == "batch-loss":
                codes.append(fn("first", submissions, lambda frame: self.fault(frame, "work.receipt")))
                self.snapshots("after-cut")
                self.advance()
                codes.append(fn("recovery", [*submissions[1:], HOLD, *reads], forward))
            else:
                codes.append(fn("first", [*submissions, HOLD, *reads],
                                delay if case == "batch-delay" else forward))
        ledger = self.snapshots("final")
        if case == "revoked":
            raw = self.command(self.agent / "agent.py", "inspect-authority", *self.authority_args)
            put(self.root / "final.authority.json", json.loads(raw))
        return self.assess(ledger, codes)

    def assess(self, ledger, codes):
        trace = self.root / "trace"
        events = [json.loads(line) for line in (trace / "events.jsonl").read_text().splitlines()]
        packets = []
        for row in events:
            if row["event"] == "capture" and row["complete"]:
                raw = (trace / row["file"]).read_bytes()
                payload = raw[4:] if row["transport"] == "pipe" else raw
                packets.append((row, json.loads(payload)))
        dispositions = {(e["frame"], e["action"]) for e in events
                        if e["event"] == "disposition"}

        def messages(kind, binding=None, direction=None):
            return [(row, item) for row, item in packets if item["type"] == kind
                    and (binding is None or row["binding"] == binding)
                    and (direction is None or row["direction"] == direction)]

        def dropped(kind, binding):
            return sum((row["frame"], "drop") in dispositions for row, _ in messages(kind, binding))

        def host_log(binding):
            path = self.root / f"{binding}.host.stderr"
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text().splitlines() if line.startswith("{")]

        def agent_diagnostic(code):
            text = (self.root / "first.agent.stderr").read_text().splitlines()
            return any(line == f"Channel retired ({code})" or line == f"Refusal: {code}"
                       for line in text)

        recovered = (self.root / "recovery.host.stderr").exists()
        host_events = host_log("first") + (host_log("recovery") if recovered else []) + host_log("fresh")
        reports = [event["body"] for event in host_events if event.get("event") == "work.content"]
        report_packets = [item for row, item in messages("work.content")
                          if (row["frame"], "drop") not in dispositions]
        results = [item["body"] for row, item in messages("work.result")
                   if (row["frame"], "drop") not in dispositions]
        cancel_receipts = [event["body"] for event in host_events if event.get("event") == "cancel.receipt"]
        sync = [item["body"] for _, item in messages("sync", "recovery", "host-to-agent")]
        recovery_queries = [query["body"] for page in sync for query in page["queries"]
                            if query["type"] == "work.status"]
        recovery_stops = [entry["body"] for page in sync for entry in page["stops"]
                          if entry["type"] == "work.cancel"]
        slots = [slot for namespace in ledger["slots"].values() for slot in namespace.values()]
        orders = [slot["order"] for slot in slots if slot.get("order")]
        stops = [stop for ns in ledger["stops"].values() for stop in ns.values()]
        submits = messages("chat.send")
        prepares = messages("input.prepare")
        expected, observed = {}, {}

        def check(name, want, got):
            expected[name] = want
            observed[name] = got

        def counts(submissions, preparations, order_count, invocations, report_count):
            check("submissions", submissions, len(submits))
            check("preparations", preparations, len(prepares))
            check("orders", order_count, len(orders))
            check("invocations", invocations, sum(order["invocations"] for order in orders))
            check("reportsDelivered", report_count, len(reports))

        def successful_report(request, text, expected_order=None, expected_ref=None):
            target_orders = [order for order in orders if order["request"] == request]
            target_results = [result for result in results if result["requestId"] == request]
            target_reports = [report for report in reports if report["target"]["requestId"] == request]
            target_packets = [item for item in report_packets
                              if item["body"]["target"]["requestId"] == request]
            if len(target_orders) != 1 or len(target_results) != 1 or len(target_reports) != 1:
                check("uniqueReportEvidence", [1, 1, 1],
                      [len(target_orders), len(target_results), len(target_reports)])
                return
            order, result, report = target_orders[0], target_results[0], target_reports[0]
            order_id = expected_order if expected_order is not None else order["id"]
            reference = expected_ref if expected_ref is not None else order["reportRef"]
            read_ids = {item["id"] for _, item in messages("work.read")
                        if item["body"]["target"]["requestId"] == request}
            check("workPair", [request, order_id], [result["requestId"], result["orderId"]])
            check("stage", "completed", order["stage"])
            check("result", ["success", "withoutWeb", reference],
                  [result["outcome"], result.get("basis"), result.get("resultRef")])
            check("ledgerReport", text, order.get("report"))
            check("hostReport", {"target": {"requestId": request, "orderId": order_id},
                                 "ref": reference, "kind": "report", "content": {"text": text}}, report)
            check("correlatedOnWire", True, len(target_packets) == 1
                  and target_packets[0]["replyTo"] in read_ids and target_packets[0]["body"] == report)

        case = self.case
        if case in {"normal", "receipt-loss", "custom-recovery", "credit", "late-cancel",
                    "agent-kill", "agent-kill-after-effect", "stale-ready", "prepare-loss"}:
            counts(1, 1, 1, 1, 1)
            request = "sample-custom-31" if case == "custom-recovery" else REQUEST
            text = {"custom-recovery": "Word count: 5.", "credit": "Word count: 1."}.get(case, REPORT)
            successful_report(request, text, "ord-count" if request == REQUEST else None,
                              "count-report-v1" if request == REQUEST else None)
            check("hostFinalExit", 0, codes[-1][0])
            if case in {"receipt-loss", "custom-recovery", "agent-kill"}:
                check("firstReceiptDropped", 1, dropped("work.receipt", "first"))
                check("recoveryQuery", [{"requestId": request}], recovery_queries)
                initial = json.loads((self.root / "after-cut.host.json").read_bytes())["records"]
                check("beforeRecovery", [(request, "uncertain", False)],
                      [(record["requestId"], record["submission"], "work" in record) for record in initial])
            if case in {"agent-kill", "agent-kill-after-effect"}:
                check("agentFirstExit", -signal.SIGKILL, codes[0][1])
            if case == "prepare-loss":
                check("preparedReceiptDropped", 1, dropped("input.prepared", "first"))
                check("noSubmissionWhenPreparationUncertain", 0, len(messages("chat.send", "first")))
                exact = {"requestId": REQUEST, "inputRef": "text-count", "inputVersion": "1"}
                check("lookupUsesOriginalPreparation", [exact],
                      [item["body"] for _, item in messages("input.status", "recovery")])
                lookup_ids = {item["id"] for _, item in messages("input.status", "recovery")}
                prepared = [item["body"] for _, item in messages("input.prepared", "recovery")
                            if item["replyTo"] in lookup_ids]
                check("samePreparationCorrelated", [exact], prepared)
                initial = json.loads((self.root / "after-cut.host.json").read_bytes())["records"]
                check("beforeRecovery", [("preparing", "none")],
                      [(record["preparation"], record["submission"]) for record in initial])
                before = json.loads((self.root / "after-cut.agent.json").read_bytes())
                before_slots = [s for scope in before["slots"].values() for s in scope.values()]
                check("manifestDurableWithoutAdmission", [(1, False)],
                      [(len(slot.get("manifests", {})), "order" in slot) for slot in before_slots])
            if case == "agent-kill-after-effect":
                check("firstResultDropped", 1, dropped("work.result", "first"))
                before = json.loads((self.root / "after-cut.agent.json").read_bytes())
                check("completedAtCut", ["completed"],
                      [s["order"]["stage"] for scope in before["slots"].values() for s in scope.values()])
            if case == "late-cancel":
                check("terminalCancellation", [("alreadyTerminal", "completed")],
                      [(receipt["state"], receipt.get("terminalStage")) for receipt in cancel_receipts])
            if case == "stale-ready":
                check("oldReadyForwardedToNewBinding", 1, sum(
                    row.get("action") == "late-delivery" and row.get("destinationBinding") == "recovery"
                    for row in events))
                check("replacementBindingStayedUnready", False,
                      any(event.get("event") == "ready" for event in host_log("recovery")))
                check("noMutationBeforeFreshReady", 0, len(messages("input.prepare", "recovery")))
                check("hostRejection", True, any(
                    event.get("event") == "closed" and "stale channel" in event.get("reason", "")
                    for event in host_log("recovery")))
            if case == "credit":
                acks = [item["body"] for _, item in messages("ack", "first", "agent-to-host")]
                full = [(idx, ack) for idx, ack in enumerate(acks) if ack["creditBytes"] == 0]
                check("preparedBytes", [256], [row["length"] for row, _ in prepares])
                check("zeroCreditThenSameWatermark", True, bool(full)
                      and any(after["creditBytes"] == 256 and after["through"] == full[0][1]["through"]
                              for after in acks[full[0][0] + 1:]))
        elif case == "second-loss":
            counts(1, 1, 1, 1, 0)
            check("workStillUnresolved", ["uncertain"],
                  [record["submission"] for record in json.loads((self.root / "final.host.json").read_bytes())["records"]])
            check("firstReceiptDropped", 1, dropped("work.receipt", "first"))
            check("recoveryReceiptDropped", 1, dropped("work.receipt", "recovery"))
            check("recoveryQuery", [{"requestId": REQUEST}], recovery_queries)
            check("successfulHostExit", False, codes[-1][0] == 0)
        elif case == "early-cancel":
            counts(0, 0, 0, 0, 0)
            check("states", ["stopped", "stopped", "stopped"],
                  [receipt["state"] for receipt in cancel_receipts])
            check("tombstone", [CANCEL["cancelId"]], [slot.get("tombstone") for slot in slots])
            check("stopLedgerCount", 1, len(stops))
        elif case in {"active-cancel", "lost-cancel"}:
            counts(1, 1, 1, 1, 0)
            check("stage", ["cancelled"], [order["stage"] for order in orders])
            check("reportEffect", [None], [order.get("report") for order in orders])
            check("terminalResult", ["cancelled"], [result["outcome"] for result in results])
            check("stopLedger", [("stopped", CANCEL["cancelId"])],
                  [(record["state"], record["original"]["cancelId"]) for record in stops])
            if case == "active-cancel":
                check("states", ["pending", "stopped"], [receipt["state"] for receipt in cancel_receipts])
            else:
                check("firstStopReceiptDropped", 1, dropped("cancel.receipt", "first"))
                check("syncStop", [{"requestId": REQUEST, "orderId": "ord-count",
                                    "cancelId": CANCEL["cancelId"]}], recovery_stops)
                check("recoveryQuery", [{"requestId": REQUEST, "orderId": "ord-count"}],
                      recovery_queries)
        elif case == "duplicate":
            check("submissionsAuthored", 1, len(submits))
            check("duplicateTransportDelivered", 2, sum(
                e.get("frame") == submits[0][0]["frame"]
                and e.get("action") == ("forward" if self.transport == "pipe" else "dequeue")
                for e in events) if submits else 0)
            check("atMostOneOrderAndInvocation", True, len(orders) <= 1
                  and sum(order["invocations"] for order in orders) <= 1)
            check("agentRejectedSequence", True, codes[0][1] == 2 and agent_diagnostic("gap"))
        elif case == "partial-stall":
            counts(1, 1, 0, 0, 0)
            check("partialBytesDelivered", [12], [e["bytesWritten"] for e in events
                                                 if e.get("action") == "partial-forward"])
            check("agentTimedOutIncompleteFrame", 2, codes[0][1])
            check("reportedAgentGap", True, "(gap)" in (self.root / "first.agent.stderr").read_text())
            check("uncertainHostSubmission", ["uncertain"],
                  [record["submission"] for record in json.loads((self.root / "final.host.json").read_bytes())["records"]])
        elif case == "missing-submit":
            counts(0, 0, 0, 0, 0)
            check("hostRefusal", ["unsupported"], [event["code"] for event in host_events
                                                   if event.get("event") == "refusal"])
        elif case == "unpaired":
            counts(0, 0, 0, 0, 0)
            check("noPAPBytes", 0, sum(row["rawBytes"] for row in events if row["event"] == "capture"))
            check("hostUnpairedDiagnostic", True,
                  any(event.get("event") == "closed" and event.get("reason") == "unpaired remote endpoint"
                      for event in host_events))
            check("agentDeniedUnpairedContext", True, codes[0][1] == 2 and agent_diagnostic("denied"))
        elif case == "revoked":
            counts(1, 1, 1, 1, 0)
            check("resultBeforeRevocation", ["success"], [result["outcome"] for result in results])
            check("attemptedReads", 1, len(messages("work.read")))
            check("reportBytes", 0, sum(row["length"] for row, _ in messages("work.content")))
            check("reportRetained", [REPORT], [order.get("report") for order in orders])
            authority = json.loads((self.root / "final.authority.json").read_bytes())
            check("originalGrantRevoked", True, ["grant-count", "1"] in authority["revoked"])
            read_ids = {item["id"] for _, item in messages("work.read")}
            correlated_denial = any(item.get("replyTo") in read_ids and item["body"] == {"code": "denied"}
                                    for _, item in messages("error", direction="agent-to-host"))
            check("revokedReadDenied", True,
                  correlated_denial or (codes[0][1] == 2 and agent_diagnostic("denied")))
        else:
            counts(16, 16, 16, 16, 16)
            expected_reports = {f"{self.load_label}-{number:02}": REPORT for number in range(16)}
            check("perRequestExecutionAndDelivery", {}, batch_mismatches(
                expected_reports, orders, results, reports))
            if case == "batch-loss":
                check("firstReceiptDropped", 1, dropped("work.receipt", "first"))
                check("recoveryQuery", [{"requestId": f"{self.load_label}-00"}], recovery_queries)
            if case == "batch-delay":
                check("delaysMs", [10], [event["milliseconds"] for event in events
                                          if event.get("action") == "delay"])

        started = {message["body"]["requestId"]: row["elapsedNs"] for row, message in submits}
        latency_ms = {item["body"]["target"]["requestId"]: round(
            (row["elapsedNs"] - started[item["body"]["target"]["requestId"]]) / 1e6, 3)
            for row, item in messages("work.content") if item["body"]["target"]["requestId"] in started}
        queued = {}
        peak = {}
        for event in events:
            if event.get("action") in {"enqueue", "dequeue"}:
                key = event["binding"] + "/" + event["direction"]
                current = queued.get(key, 0) + event.get("bytesQueued", 0) - event.get("bytesRead", 0)
                queued[key] = current
                peak[key] = max(current, peak.get(key, 0))
        verdict = "pass" if expected == observed else "fail"
        metrics = {"submitToContentMs": latency_ms, "queuedPayloadPeakBytes": peak,
                   "captureDurationMs": round(events[-1]["elapsedNs"] / 1e6, 3)}
        extra = {"packetKinds": [(row["binding"], row["direction"], item["type"]) for row, item in packets],
                 "exitCodes": codes, "metrics": metrics}
        self.trace.finish(expected=expected, observed={**observed, **extra}, verdict=verdict)
        return verdict


def verify_manifest(directory, manifest):
    import re

    raw = manifest.read_bytes()
    listed = set()
    for line in raw.decode().splitlines():
        digest, separator, name = line.partition("  ")
        candidate = directory / name
        relative = candidate.relative_to(directory)
        if (not separator or not re.fullmatch("[a-f0-9]{64}", digest)
                or not name or ".." in relative.parts or not candidate.is_file()
                or candidate.is_symlink() or not candidate.resolve().is_relative_to(directory)
                or relative in listed or sha256(candidate.read_bytes()).hexdigest() != digest):
            raise ValueError("submission does not match frozen manifest")
        listed.add(relative)
    actual = {path.relative_to(directory) for path in directory.rglob("*") if not path.is_dir()}
    if actual != listed or any(path.is_symlink() for path in directory.rglob("*")):
        raise ValueError("submission inventory does not match frozen manifest")
    return sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--transport", required=True, choices=("pipe", "queue"))
    parser.add_argument("--case", required=True, choices=sorted(CASES))
    parser.add_argument("--host-dir", type=Path, default=HOST)
    parser.add_argument("--agent-dir", type=Path, default=AGENT)
    parser.add_argument("--host-manifest", type=Path, default=INTEROP / "host.second.sha256")
    parser.add_argument("--agent-manifest", type=Path, default=INTEROP / "agent.second.sha256")
    parser.add_argument("--load-label", default="load")
    args = parser.parse_args()
    if args.transport != "pipe" and (args.case.startswith("agent-kill")
                                      or args.case in {"partial-stall", "stale-ready"}):
        parser.error("selected wire fault requires the pipe binding")
    host, agent = args.host_dir.resolve(), args.agent_dir.resolve()
    scratch = args.scratch.resolve()
    if any(scratch.is_relative_to(directory) for directory in (host, agent)):
        parser.error("scratch must be outside the submissions")
    if not 1 <= len(args.load_label) <= 20 or not args.load_label.isalnum():
        parser.error("load label must be 1 to 20 alphanumeric characters")
    manifests = {"host": verify_manifest(host, args.host_manifest),
                 "agent": verify_manifest(agent, args.agent_manifest)}
    exp = Experiment(scratch, args.transport, args.case, host, agent, manifests, args.load_label)
    try:
        verdict = exp.run()
    except Exception as exc:
        exp.trace.finish(expected="complete requested experiment",
                         observed={"error": f"{type(exc).__name__}: {exc}"},
                         verdict="equipment-error")
        raise
    print(verdict)
    return 0 if verdict == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
