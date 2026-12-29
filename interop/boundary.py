"""Independent PAP native endpoint acceptance cases."""
import argparse
import importlib.util
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep

HERE = Path(__file__).resolve()
KEY = dict(requestId="req-count", inputRef="text-count", inputVersion="1")
SUBMIT = dict(KEY, action="submit", text="red green blue")
STOP = dict(requestId="req-count", cancelId="cancel-count")
RECEIPT = dict(STOP, state="stopped")
UNKNOWN = {"code":"unknown"}
ORIGINAL = ("ee9b871aa2a81c1ed801ff3f655e192e6afb42f24e9ab6ef19c0b64a326eb827",
            "92b3e04f4df28cdffef6e3fe0c79806fe9588f54e846d18dae8dd10d1020f680")
REVISED = ("2269122e05c3abff15ca73117ca12526e47652be53fd5d2b12a8f68cc34dcdeb",
           "f815f652eff9ee65bc75f6a9cb111694161d1cd676f9c4035fff657f4fec1676")


def load(path):
    return json.loads(path.read_bytes())


def log(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def emit(row):
    print(json.dumps(row, ensure_ascii=False), file=sys.stderr, flush=True)


def probe(host_dir, argv):
    sys.path.insert(0, host_dir)
    from pap_host import Host, Journal, authority_reader, validate_fixture
    from pap_wire import Failure, Pipe, Refusal
    config, journal, _, _, plan = argv
    try:
        fixture = validate_fixture(load(Path(config)))
        with Journal(journal, fixture) as store:
            host = Host(store, Pipe(), fixture, authority_reader(None), emit)
            host.guard()
            session = host.session
            session.open(host.recovery_entries, host.reconcile_reply)
            emit({"event":"ready"})
            for item in load(Path(plan)):
                if "waitFile" in item:
                    deadline = monotonic() + 0.350
                    while not Path(item["waitFile"]).exists() and monotonic() < deadline:
                        sleep(0.001)
                    if not Path(item["waitFile"]).exists():
                        raise Failure("operator delivery barrier timed out")
                    continue
                if "receive" in item:
                    for _ in range(item["receive"]):
                        envelope = session.receive(host.clock.deadline(250))
                        if envelope is not None:
                            response, _ = envelope
                            emit(dict(event="operator-reply", label=response["type"], type=response["type"],
                                      body=response["body"], replyTo=response["replyTo"]))
                    continue
                op, body = item["operation"], item["body"]
                if item.get("asyncSend"):
                    session.allowed(op)
                    session.send(op, body, pad=item.get("pad"))
                    if "expectCredit" in item:
                        response = session.receive(host.clock.deadline(250))
                        if response is not None or session.credit != item["expectCredit"]:
                            raise Failure("operator did not observe expected native ACK credit")
                    continue
                start = monotonic()
                try:
                    reply = session.request(op, body, 800, pad=item.get("pad"))
                except (Failure, Refusal):
                    emit(dict(event="operator-failure", label=item["label"],
                              elapsedMs=round((monotonic()-start)*1000)))
                    raise
                emit(dict(event="operator-reply", label=item["label"], type=reply["type"],
                          body=reply["body"], replyTo=reply["replyTo"]))
            session.settle()
            host.guard()
    except (Failure, Refusal) as exc:
        emit(dict(event="closed", reason=getattr(exc, "code", str(exc))))
        return 2
    return 0


def query(label, operation, body, **extra):
    return dict(label=label, operation=operation, body=body, **extra)


def load_driver(interop):
    spec = importlib.util.spec_from_file_location("driver", interop / "host-agent" / "run.py")
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    return driver


def slot(ledger):
    return next(iter(ledger["slots"].values()), {})


def no_effect(ledger):
    return not ledger["events"] and all("order" not in r for r in slot(ledger).values())


def experiment_class(driver):
    class Boundary(driver.Experiment):
        probe = False

        def __init__(self, args, case, manifests):
            super().__init__(args.scratch/case, "pipe", "early-cancel", args.host, args.agent, manifests, None)
            self.trace.record("independent-case", case=case, runnerSha256=sha256(HERE.read_bytes()).hexdigest(),
                              specRevisions=["5687223bf809a38c8f9098e9485cb9021c0d0c54",
                                             "221f2684bb82db918af95922de0ac93fa9a08c3f"])
            self.baseline_host = load(self.host_args[1])
            self.baseline_agent = load(self.context)
            self.baseline_grant = json.loads(self.command(
                self.agent/"agent.py", "inspect-authority", *self.authority_args))["grants"]["grant-count"]

        def argv(self, script, *args):
            if self.probe and script.name == "pap_host.py" and "run" in args:
                config, journal, run, flag, plan = args[1], args[3], args[4], args[5], args[6]
                return super().argv(HERE, "probe", self.host, config, journal, run, flag, plan)
            return super().argv(script, *args)

        def make_authority(self, name, *, version="1", read=("count-text",), host=None):
            grant = json.loads(json.dumps(self.baseline_grant))
            grant["version"] = version
            directions = grant["directions"][self.baseline_host["host"]["principal"]]
            if read:
                directions["work.read"] = list(read)
            else:
                directions.pop("work.read")
            if host:
                grant["identities"].pop(self.baseline_host["host"]["endpoint"])
                grant["identities"][host["endpoint"]] = host
                grant["endpoints"] = sorted(grant["identities"])
            settings = self.root / f"{name}.authority.json"
            db = self.root / f"{name}.authority.db"
            driver.put(settings, {"clockMs":0, "grants":{"grant-count":grant}})
            self.command(self.agent/"agent.py", "init-authority", "--authority", db, "--fixture", settings)
            return db

        def exchange(self, name, actions, *, journal="journal", probe=False, policy=None,
                     authority=None, host_changes=None, agent_changes=None):
            h_path = self.root/f"{name}.host.cfg.json"
            a_path = self.root/f"{name}.agent.cfg.json"
            driver.put(h_path, {**self.baseline_host, **(host_changes or {})})
            driver.put(a_path, {**self.baseline_agent, **(agent_changes or {})})
            self.context = a_path
            self.host_args = ("--config", h_path, "--journal", self.root/f"{journal}.db")
            self.probe = probe
            snapshot = self.authority_args
            if authority is not None:
                self.authority_args = ("--authority", authority)
            self.trace.record("boundary", binding=name, entry="Session.request/send" if probe else "stock Host CLI")
            try:
                return self.pipe(name, actions, policy or driver.forward)
            finally:
                self.authority_args = snapshot
                self.probe = False

        def inspect(self, name):
            path = self.root/f"{name}.ledger.json"
            path.write_bytes(self.command(self.agent/"agent.py", "inspect", *self.agent_args))
            return load(path)

        def frames(self, binding, kind=None):
            root = self.root/"trace"
            rows = log(root/"events.jsonl")
            result = []
            for row in rows:
                if row["event"] == "capture" and row["binding"] == binding and row["complete"]:
                    frame = json.loads((root/row["file"]).read_bytes()[4:])
                    if kind is None or frame["type"] == kind:
                        result.append(dict(frame, trace={k:row[k] for k in ("index","length","sha256","elapsedNs")}))
            return result

        def replies(self, name):
            return {r["label"]:{k:r[k] for k in ("type","body","replyTo")}
                    for r in log(self.root/f"{name}.host.stderr") if r["event"] == "operator-reply"}

        def finish(self, expected, observed, ok):
            verdict = "pass" if ok else "fail"
            self.trace.finish(expected=expected, observed=observed, verdict=verdict)
            return verdict

    return Boundary


def tombstones(run, driver, revised):
    begin = run.exchange("stop", [dict(STOP, action="cancel")])
    original = run.inspect("early")
    before = run.exchange("before", [query("before", "chat.send", KEY)], probe=True, journal="before")
    late = run.exchange("late", [SUBMIT], journal="fresh")
    after = run.exchange("after", [
        query("after", "chat.send", KEY),
        query("wrong-version", "chat.send", dict(KEY, inputVersion="2")),
        query("status", "work.status", {"requestId": KEY["requestId"]}),
    ], probe=True, journal="after")
    final = run.inspect("final")
    prepare = run.frames("late", "input.prepare")
    response = run.frames("late", "cancel.receipt")
    observed = dict(begin=begin, late=late, probeCodes=[before, after],
                    packetPrepare=prepare, packetReceipt=response,
                    laterSubmitCount=len(run.frames("late", "chat.send")),
                    appReceivedStop=any(x["event"]=="cancel.receipt" and x["body"]==RECEIPT
                                        for x in log(run.root/"late.host.stderr")),
                    before=run.replies("before"), after=run.replies("after"),
                    durableStopUnchanged=original["slots"]==final["slots"] and original["stops"]==final["stops"],
                    zeroExecution=no_effect(final), noManifests=all("manifests" not in x for x in slot(final).values()))
    expected = dict(originalRule="5687223 permits a matching late chat.send to recover a visible stop before manifest lookup",
                    revisedRule="221f268 requires unknown without exact retained explicit-work proof",
                    prepare=RECEIPT, directEarly=UNKNOWN, directAfterPrepare=UNKNOWN,
                    wrongVersion=UNKNOWN, status=RECEIPT)
    ok = (begin==late==before==after==[0,0] and len(prepare)==len(response)==1
          and response[0]["body"]==RECEIPT and response[0]["replyTo"]==prepare[0]["id"]
          and observed["appReceivedStop"] and observed["laterSubmitCount"]==0
          and observed["durableStopUnchanged"] and observed["zeroExecution"] and observed["noManifests"]
          and observed["after"].get("status", {}).get("body")==RECEIPT
          and all(source.get(label, {}).get("body")==UNKNOWN for source,label in [
              (observed["before"], "before"), (observed["after"], "after"), (observed["after"], "wrong-version")]))
    return run.finish(expected, observed, ok)


def retained(run, driver, revised):
    def drop_reply(frame):
        if frame.direction=="agent-to-host" and frame.observed_type()=="input.prepared":
            return driver.Action(copies=0,close=True)
        return driver.Action()
    prepare = run.exchange("prepare", [SUBMIT], policy=drop_reply)
    original = run.inspect("prepared")
    stop = run.exchange("stop", [dict(STOP, action="cancel")], journal="stop")
    send = run.exchange("send", [
        query("exact", "chat.send", KEY),
        query("wrong-version", "chat.send", dict(KEY, inputVersion="2")),
        query("wrong-ref", "chat.send", dict(KEY, inputRef="absent-ref")),
    ], probe=True, journal="send")
    final = run.inspect("final")
    initial_manifest = slot(original).get(KEY["requestId"], {}).get("manifests", {})
    current_manifest = slot(final).get(KEY["requestId"], {}).get("manifests", {})
    replies = run.replies("send")
    persisted = initial_manifest and initial_manifest==current_manifest and no_effect(final)
    ok = (prepare[0]==2 and stop==send==[0,0] and persisted
          and replies.get("exact", {}).get("body")==RECEIPT
          and replies.get("wrong-version", {}).get("body")==UNKNOWN
          and replies.get("wrong-ref", {}).get("body")==UNKNOWN)
    return run.finish(dict(exact=RECEIPT, wrongVersion=UNKNOWN, wrongRef=UNKNOWN, retainedManifest=True),
                      dict(codes=[prepare,stop,send], persistedWithoutEffect=bool(persisted), replies=replies), ok)


def visibility(run, driver, revised):
    read = dict(action="read", requestId=KEY["requestId"])
    result = dict(action="result", requestId=KEY["requestId"])
    limited = run.make_authority("scope-other", version="2", read=("other-scope",))
    denied = run.make_authority("no-lookup-scope", version="3", read=())
    seed = run.exchange("seed", [SUBMIT, dict(action="hold", ms=180), result, read])
    original = run.inspect("after-seed")
    existing = dict(target=dict(requestId=KEY["requestId"], orderId="ord-count"),
                    kind="report", ref="count-report-v1")
    absent = dict(existing, target=dict(requestId="req-absent", orderId="ord-absent"), ref="report-absent")
    controls = run.exchange("visible", [query("existing", "work.read", existing),
                                         query("absent-ref", "work.read", dict(existing, ref="absent-ref"))], probe=True)
    partial = run.exchange("limited", [query("hidden", "work.read", existing),
                                        query("absent", "work.read", absent),
                                        query("hidden-result", "work.result.get", existing["target"]),
                                        query("absent-result", "work.result.get", absent["target"])],
                           probe=True, authority=limited,
                           host_changes=dict(grantVersion="2", priorGrantVersions=["1"]),
                           agent_changes=dict(grantVersion="2"))
    missing = run.exchange("denied", [query("hidden", "work.read", existing), query("absent", "work.read", absent)],
                           probe=True, authority=denied,
                           host_changes=dict(grantVersion="3", priorGrantVersions=["1"]),
                           agent_changes=dict(grantVersion="3"))
    final = run.inspect("final")
    authorized, hidden, refused = (run.replies(x) for x in ("visible","limited","denied"))
    stable = all(original[field]==final[field] for field in ("slots","stops","events"))
    order = slot(final).get(KEY["requestId"], {}).get("order", {})
    ok = (seed==controls==partial==missing==[0,0] and stable and order.get("invocations")==1
          and len(run.frames("seed","work.content"))==1
          and authorized.get("existing",{}).get("body",{}).get("content")=={"text":"Word count: 3."}
          and authorized.get("absent-ref",{}).get("body")==UNKNOWN
          and len(hidden)==4 and all(x["type"]=="error" and x["body"]==UNKNOWN for x in hidden.values())
          and len(refused)==2 and all(x["type"]=="error" and x["body"]=={"code":"denied"} for x in refused.values()))
    return run.finish(dict(lookupScope=UNKNOWN, missingLookupScope={"code":"denied"}, unchanged=True),
                      dict(codes=[seed,controls,partial,missing], authorized=authorized, limited=hidden,
                           denied=refused, unchanged=stable, invocations=order.get("invocations")), ok)


def crossed(run, driver, revised):
    both = run.exchange("both-dial", [], agent_changes=dict(direction="dial"), journal="wrong-agent")
    first = run.inspect("wrong-agent")
    new_host = dict(run.baseline_host["host"], endpoint="03-host")
    alternate = run.make_authority("host-higher", host=new_host)
    second = run.exchange("higher-host", [], journal="wrong-host", authority=alternate,
                          agent_changes=dict(direction="dial", peer=new_host),
                          host_changes=dict(host=new_host))
    another = run.inspect("wrong-host")
    normal = run.exchange("normal", [], journal="normal")
    elected = run.inspect("elected")
    bytes_out = [len(run.frames(name)) for name in ("both-dial","higher-host")]
    errors = [(run.root/f"{name}.{side}.stderr").read_text() for name,side in
              [("both-dial","agent"),("higher-host","host")]]
    ok = (both==[2,2] and second[0]==2 and normal==[0,0] and bytes_out==[0,0]
          and first["epochs"]==another["epochs"]=={} and len(elected["epochs"])==1
          and len(run.frames("normal","hello"))==2 and "denied" in errors[0]
          and "elected dialer path" in errors[1])
    return run.finish(dict(incorrectFrames=[0,0], incorrectEpochs=[0,0], correctHellos=2),
                      dict(codes=[both,second,normal], frames=bytes_out, errors=errors,
                           epochs=[len(x["epochs"]) for x in (first,another,elected)]),ok)


def credit(run, driver, revised):
    manifest = dict(KEY, intent="work", content={"text":"café"}, attachments=[])
    limit = dict(windowBytes=256,maxBytes=256)
    exits = run.exchange("paused", [
        query("full", "input.prepare", manifest, pad=256, asyncSend=True, expectCredit=0),
        query("priority-stop", "work.cancel", STOP),
        query("second-data", "input.prepare", dict(manifest, requestId="req-new")),
    ], probe=True, host_changes=limit, agent_changes=dict(limit,pauseIngress=True))
    data = run.frames("paused","input.prepare")
    zero = [x for x in run.frames("paused","ack") if x["body"]["creditBytes"]==0]
    stop = run.frames("paused","work.cancel")
    reply = run.replies("paused")
    errors = [x for x in log(run.root/"paused.host.stderr") if x["event"] in {"closed","operator-failure"}]
    final = run.inspect("paused")
    ok = (exits[0]==2 and len(data)==len(zero)==len(stop)==1 and data[0]["trace"]["length"]==256
          and zero[0]["body"]["through"]==data[0]["seq"]
          and zero[0]["trace"]["index"]<stop[0]["trace"]["index"]
          and reply.get("priority-stop",{}).get("body")==RECEIPT and len(errors)==2
          and 470<=errors[0].get("elapsedMs",-1)<=750 and errors[1]["reason"]=="data credit stalled"
          and no_effect(final) and all("manifests" not in x for x in slot(final).values()))
    return run.finish(dict(windowBytes=256, priorityStop=RECEIPT, stallMs=500,
                           fullBilateral="unverified"),
                      dict(exits=exits, data=data, zero=zero, stop=stop, reply=reply, errors=errors,
                           fullBilateral="unverified"),ok)



def bilateral(run, driver, revised):
    seed = run.exchange("seed", [SUBMIT, dict(action="hold", ms=180)])
    target = dict(requestId=KEY["requestId"], orderId="ord-count")
    report = dict(target=target, kind="report", ref="count-report-v1")
    pause_signal = run.root / "ingress-pause-command-queued"
    zero_signal = run.root / "agent-zero-ack-captured"
    prefill = dict(KEY, requestId="req-credit", intent="work", content={"text":"café"}, attachments=[])
    stop = dict(requestId="req-credit", cancelId="cancel-credit")
    expected_receipt = dict(stop, state="stopped")

    def after_capture(frame):
        if frame.direction != "agent-to-host":
            return driver.Action()
        value = json.loads(frame.payload)
        if value["type"] == "work.content":
            run.command(run.agent/"agent.py", "ingress", *run.agent_args, "pause")
            sleep(0.020)
            pause_signal.touch()
        if value["type"] == "ack" and value["body"]["creditBytes"] == 0:
            zero_signal.touch()
        return driver.Action()

    exits = run.exchange("saturated", [
        query("fill-agent-send-window", "work.read", report, asyncSend=True, expectCredit=256),
        {"waitFile":str(pause_signal)},
        query("fill-host-send-window", "input.prepare", prefill, asyncSend=True, pad=256),
        {"waitFile":str(zero_signal)},
        query("priority-stop", "work.cancel", stop, asyncSend=True),
        {"receive":3},
    ], probe=True, policy=after_capture, host_changes=dict(maxBytes=233,windowBytes=233),
       agent_changes=dict(maxBytes=256,windowBytes=256))
    timeline = run.frames("saturated")
    interesting = []
    for item in timeline:
        if item["type"] in {"work.content","input.prepare","work.cancel","cancel.receipt","ack"}:
            interesting.append(item)
    data = {x["type"]:x for x in interesting if x["type"]!="ack"}
    zero = [x for x in interesting if x["id"].startswith("a") and x["type"]=="ack" and x["body"]["creditBytes"]==0]
    host_acks = [x for x in interesting if x["id"].startswith("h") and x["type"]=="ack"]
    reply = run.replies("saturated")
    final = run.inspect("saturated")
    blocked_slot = slot(final).get(stop["requestId"], {})
    order = slot(final).get(KEY["requestId"],{}).get("order",{})
    payload_fit = (data.get("work.content",{}).get("trace",{}).get("length")==233
                   and data.get("input.prepare",{}).get("trace",{}).get("length")==256)
    saturation = (len(zero)==len(host_acks)==1 and payload_fit
                  and zero[0]["body"]["through"]==data["input.prepare"]["seq"]
                  and host_acks[0]["body"]["through"]==data["work.content"]["seq"]
                  and data["work.content"]["trace"]["index"] < data["input.prepare"]["trace"]["index"]
                  < zero[0]["trace"]["index"] < data.get("work.cancel",{"trace":{"index":-1}})["trace"]["index"]
                  < host_acks[0]["trace"]["index"])
    ok = (seed==exits==[0,0] and saturation and order.get("invocations")==1
          and reply.get("cancel.receipt",{}).get("body")==expected_receipt
          and blocked_slot.get("tombstone")==stop["cancelId"]
          and "manifests" not in blocked_slot and "order" not in blocked_slot)
    return run.finish(dict(agentSendWindow=233,hostSendWindow=256, concurrentSenderCreditZero=True,
                           priorityStop=expected_receipt),
                      dict(seed=seed, exits=exits, observedConcurrentSenderCreditZero=saturation,
                           frames=interesting, replies=reply, blockedSlot=blocked_slot,
                           seedInvocations=order.get("invocations")),ok)



def reserved(run, driver, revised):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Empty, Queue
    from threading import Event

    sys.path[:0] = [str(run.host), str(run.agent)]
    from pap_host import Host, Journal, authority_reader, validate_fixture
    from pap_wire import DeadlineExpired, InProcess
    from channel import Session as AgentSession
    from store import Store

    to_agent = Queue(maxsize=16)
    to_host = Queue(maxsize=16)
    zero = Event()
    retire = Event()
    limit = dict(maxBytes=256, windowBytes=256)
    host_config = validate_fixture(dict(run.baseline_host, **limit, binding="queues"))
    agent_config = dict(run.baseline_agent, **limit, binding="queue", pauseIngress=True)
    authority = run.authority_args[1]
    manifest = dict(KEY, intent="work", content={"text":"café"}, attachments=[])
    journal = run.root / "reserved-host.db"
    events = []

    def trace_wire(direction, raw):
        frame = run.trace.capture(direction=direction, binding="reserved", transport="queue",
                                  length=len(raw), raw=raw, complete=True)
        run.trace.disposition(frame, "observed-complete")

    def agent_loop():
        local = Store(run.agent_args[1])
        auth = Store(authority)

        def send(raw):
            trace_wire("agent-to-host", raw)
            to_host.put(len(raw).to_bytes(4, "big") + raw, timeout=0.2)
            message = json.loads(raw)
            if message["type"]=="ack" and message["body"]["creditBytes"]==0:
                zero.set()

        try:
            agent = AgentSession(agent_config, local, auth, send)
            agent.flush()
            deadline = monotonic() + 2.0
            while not retire.is_set() and monotonic() < deadline and not zero.is_set():
                try:
                    frame = to_agent.get(timeout=0.005)
                except Empty:
                    pass
                else:
                    if int.from_bytes(frame[:4], "big") != len(frame) - 4:
                        raise ValueError("invalid native queue frame")
                    trace_wire("host-to-agent", frame[4:])
                    agent.receive(frame[4:])
                agent.tick()
            if not zero.is_set():
                raise RuntimeError("Agent did not advertise zero credit")
            if not retire.wait(timeout=2):
                raise RuntimeError("Owner did not retire the full transport")
        finally:
            local.db.close()
            auth.db.close()

    overflow_reason = None
    elapsed_ms = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(agent_loop)
        try:
            with Journal(journal, host_config) as store:
                host = Host(store, InProcess(to_host,to_agent), host_config, authority_reader(None), events.append)
                host.guard()
                wire = host.session
                wire.open(host.recovery_entries,host.reconcile_reply)
                wire.allowed("input.prepare")
                wire.send("input.prepare", manifest, pad=256)
                if wire.receive(host.clock.deadline(250)) is not None or wire.credit != 0 or not zero.wait(timeout=0.2):
                    raise RuntimeError("Host failed to observe the Agent's native zero-credit ACK")
                run.trace.record("operator-hold-queue-consumer", binding="reserved", dataCredit=wire.credit)
                for index in range(16):
                    wire.allowed("work.cancel")
                    wire.send("work.cancel", dict(requestId=f"req-{index:02}",cancelId=f"cancel-{index:02}"))
                last_committed_sequence = wire.out_seq
                start = monotonic()
                try:
                    wire.allowed("work.cancel")
                    wire.send("work.cancel", dict(requestId="req-16",cancelId="cancel-16"))
                except DeadlineExpired as exc:
                    overflow_reason = str(exc)
                    elapsed_ms = round((monotonic()-start)*1000)
                sequence_after = wire.out_seq
                with to_agent.mutex:
                    queued_native_frames = list(to_agent.queue)
                queued = []
                for frame in queued_native_frames:
                    if int.from_bytes(frame[:4], "big") != len(frame) - 4:
                        raise ValueError("invalid native queue frame")
                    trace_wire("host-to-agent-held",frame[4:])
                    queued.append(json.loads(frame[4:]))
                driver.put(run.root/"host-events.json",events)
        finally:
            retire.set()
        future.result(timeout=3)
    final = run.inspect("reserved-after-retire")
    valid = (len(queued)==16 and all(r["type"]=="work.cancel" for r in queued)
             and [r["body"]["requestId"] for r in queued]==[f"req-{index:02}" for index in range(16)]
             and sequence_after==last_committed_sequence and overflow_reason=="queue deadline"
             and 230<=elapsed_ms<=450 and no_effect(final) and not slot(final))
    return run.finish(dict(completeControls=16, overflow="queue deadline", overflowCommittedSequence=False,
                           additionalEffects=0),
                      dict(completeControls=len(queued), overflow=overflow_reason, elapsedMs=elapsed_ms,
                           sequenceBefore=last_committed_sequence, sequenceAfter=sequence_after,
                           dataCredit=wire.credit, noAgentSlots=not slot(final)), valid)


def main():
    if sys.argv[1:2] == ["probe"]:
        return probe(sys.argv[2],sys.argv[3:])
    cases = dict(tombstones=tombstones, retained=retained, visibility=visibility, crossed=crossed, credit=credit, bilateral=bilateral, reserved=reserved)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interop",type=Path,required=True)
    parser.add_argument("--scratch",type=Path,required=True)
    parser.add_argument("--host",type=Path)
    parser.add_argument("--agent",type=Path)
    parser.add_argument("--host-manifest",type=Path)
    parser.add_argument("--agent-manifest",type=Path)
    parser.add_argument("--case",action="append",choices=cases)
    args=parser.parse_args()
    args.interop=args.interop.resolve()
    args.scratch=args.scratch.resolve()
    args.host=(args.host or args.interop/"host").resolve()
    args.agent=(args.agent or args.interop/"agent").resolve()
    sys.path.insert(0,str(args.interop))
    driver=load_driver(args.interop)
    hashes = {}
    for side in ("host","agent"):
        folder=getattr(args,side)
        manifest=getattr(args,f"{side}_manifest")
        if manifest is None:
            manifest=folder.parent/"second.manifest" if folder.name=="revision" else args.interop/f"{side}.first.sha256"
        manifest=manifest.resolve()
        hashes[side]=driver.verify_manifest(folder,manifest)
    pair=tuple(hashes.values())
    if pair not in (ORIGINAL,REVISED):
        raise ValueError("unrecognized endpoint pair")
    args.scratch.mkdir()
    cls=experiment_class(driver)
    verdicts={}
    for case in args.case or cases:
        instance=None
        try:
            instance=cls(args,case,hashes)
            verdicts[case]=cases[case](instance,driver,pair==REVISED)
        except Exception as exc:
            if instance is not None:
                instance.trace.finish(expected={},observed={"driverError":f"{type(exc).__name__}: {exc}"},
                                      verdict="equipment-error")
            verdicts[case]=f"equipment-error: {type(exc).__name__}: {exc}"
    driver.put(args.scratch/"verdicts.json",verdicts)
    print(json.dumps(verdicts))
    return int(any(value!="pass" for value in verdicts.values()))


if __name__=="__main__":
    sys.exit(main())
