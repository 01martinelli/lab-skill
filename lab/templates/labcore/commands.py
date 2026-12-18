"""labcore.commands: the command line of run_lab.py, the scaffold (`new`) and the demo.

Exit codes: 0 ok; 1 a step failed, was refused or a check failed; 2 bad usage (unknown command or step id: nothing
was done); 130 interrupted.
"""
import contextlib, json, os, re, shutil, signal, threading

from . import SKILL_VERSION, core, deliver, doctor, leaks, plan as planmod, report, stack_helpers as stack, lab_tools as tools
from .core import L, evaluate, get_step, load_state, save_state, sync_plan, now, Step, is_scenario

COMMANDS = ("help", "new", "doctor", "plan", "demo", "render", "open", "all", "fidelity", "status", "teardown", "handoff", "drafts", "lint",
            "package", "remember", "seed", "bound")
FLAGS = ("--force-plan", "--yes", "--adopt-prefix", "--keep-going", "--full", "--json", "--share", "--offline", "--serverless")
OPTIONS = ("case", "prefix", "for", "reason", "version")              # --name=value, or --name value
IN_TEMPLATE = ("help", "new", "doctor", "seed", "bound", "plan", "lint")      # the only commands allowed inside the skill folder
DEMO_STATES = ("settled", "running", "inconclusive", "control", "error")
USAGE = """usage: python3 -I run_lab.py <command>
  new <lab folder> [--case=N] [--prefix=lN]  create a lab: copies run_lab.py and labcore/, picks a free prefix and free ports,
                      makes the lab's own password (run it from the skill: <skill-dir>/templates/run_lab.py)
  doctor [--json]     first-run checks: Docker, architecture, memory, disk, ports, Python, skill folder
  plan                check the plan; errors block the steps, warnings do not (fast mode). --full: every method rule is an error
  render [--share]    store the plan in results/state.json and rebuild report.html (never opens a browser).
                      --share: also report_share.html for a colleague, lab secrets and names masked, checked before it is written
  <step ids> | all    run steps in the given order. Stops at a failed environment step, and at a failed scenario
                      unless --keep-going. --force-plan runs although `plan` has errors (the report says so)
  open                show report.html: reloads the tab that already shows it, opens one when there is none
  status              this lab (steps, time, containers) and every registered lab
  teardown [--yes]    list this lab's containers; --yes removes them (this prefix only)
  fidelity <folder>   customer diagnostic vs the running lab
  handoff [--offline] drafts/reply.md (customer), repro.txt (only when the repro is more than one request) and findings.md
                      (internal; input for a KB article or an escalation). Runs `lint` on the reply. Nothing is sent
  lint <file> [--version=9.5|--serverless] [--offline]   style rules of a customer text; every doc link is fetched
  package --for customer|engineering --reason "<who asked and why>"   a zip, only on request; refuses on any leak
  remember            lab memory in the vault
  seed <words>        leads from earlier labs (vault) and the skill's gotchas
  bound <runs> [rate] what "0 of N runs" still allows
  demo [state]        a sample report from fake steps (no Docker, own state file, never opens a browser);
                      state: settled (default), running, inconclusive, control (failed control), error (failed environment)
exit codes: 0 ok, 1 a step failed, was refused or a check found problems, 2 bad usage (nothing was done), 130 interrupted"""


class StepTimeout(BaseException):      # not an Exception: a wait loop inside the step must not swallow it
    pass


class Interrupted(BaseException):
    pass


# ============================================================================ demo
def demo(kind="settled"):
    """Renders a sample report with fake steps, to check the layout. No Docker needed. Uses its own state file
    (results/demo_state.json), so the real lab state is never touched; the next `render` shows the real lab again.
    Nothing is registered, packaged or remembered from the demo, and no browser is opened.
    kind: settled | running | inconclusive | control (a failed control) | error (a failed environment step)."""
    L.STATE_FILE = os.path.join(L.RESULTS, "demo_state.json")
    L.MODE, L.CASE = ("fast" if kind == "running" else "full"), "01234567"
    L.INTAKE = dict(versions="Elasticsearch 9.5.3, Logstash 9.5.3", trigger="events from the app servers that have no user.name", config="ingest pipeline logs-app-custom, attached to the case",
                    platform="unknown: asked the customer on 2026-11-24")
    L.HYPOTHESES = {"H1": dict(text="The drop processor in the ingest pipeline removes every event that has no user.name, without an error.", source="demo"),
                    "H2": dict(text="Elasticsearch rejects the events with a mapping error and Logstash drops them after the rejection.", source="demo"),
                    "HL": dict(text="The lab is wrong: the lab itself loses the events (setup, timing).", source="always listed"),
                    "HC": dict(text="The customer's setup differs from the lab in a way that matters.", source="always listed", kind="external",
                               customer_check="Send the output of GET _nodes/stats/ingest for the pipeline logs-app-custom.")}
    L.STEP_DEFS = {"E1": dict(group="Environment", title="Start Elasticsearch 9.5.4", what="Fake step.", simple="Start Elasticsearch"),
                   "C0": dict(group="Scenarios", role="control", title="C0 - No ingest pipeline", simple="Control", change="Nothing. This is the working arrangement.", changes=[], what="Control.",
                              expect="200 of 200 events arrive, and the check catches one bad event that we send on purpose.",
                              negative_check="an event with a broken timestamp must be reported as missing",
                              predicts={"HL": "events are lost even without the pipeline"}, refutes_if={"HL": "200 of 200 arrive and the bad event is caught"}),
                   "C1": dict(group="Scenarios", role="symptom", title="C1 - Customer's ingest pipeline attached", simple="Customer's ingest pipeline attached",
                              change="The customer's ingest pipeline logs-app-custom is attached. Nothing else.", changes=["pipeline"], what="Symptom.",
                              expect="The customer's symptom: some events never arrive and nothing logs an error.",
                              predicts={"H1": "60 of 200 are missing, no error in the Logstash log", "H2": "60 of 200 are missing and Logstash logs HTTP 400 for each"},
                              refutes_if={"H1": "all events arrive, or Logstash logs a rejection", "H2": "no rejection in the Logstash log"}),
                   "C2": dict(group="Scenarios", role="reversal", reverts="C1", title="C2 - Drop processor removed again", simple="Drop processor removed again",
                              change="The drop processor is removed from the pipeline. Nothing else.", what="Reversal.", expect="The symptom goes away: 200 of 200 arrive again.",
                              predicts={"H1": "200 of 200 arrive again", "H2": "200 of 200 arrive again", "HL": "events are still missing"},
                              refutes_if={"H1": "events are still missing", "H2": "events are still missing", "HL": "200 of 200 arrive"}),
                   "C3": dict(group="Scenarios", role="variant", title="C3 - Same pipeline on 8.19.13", simple="Same pipeline, older version", change="Elasticsearch 8.19.13 instead of 9.5.4.",
                              changes=["version"], base="C1", what="Not run in the demo.",
                              predicts={"H1": "60 of 200 are missing, no error", "H2": "60 of 200 are missing and Logstash logs HTTP 400"},
                              refutes_if={"H1": "all events arrive", "H2": "no rejection in the Logstash log"})}
    L.STEP_ORDER = ["E1", "C0", "C1", "C2", "C3"]
    problems, warnings = planmod.plan_report(config=False, source=False)
    print("demo plan check:", "ok" if not problems else problems)
    st = {"meta": {"title": "Demo: why do some events from Logstash never reach the logs-app data stream?", "env": {}, "running": False, "current": None,
                   "summary": [], "answer": [], "limits": [], "plan_warnings": warnings}, "steps": []}
    st["fidelity"] = {"source": "demo diagnostic", "at": core.stamp(), "notes": ["demo rows, not a real bundle"], "rows": [
        {"key": "version:elasticsearch", "customer": "9.5.3", "lab": "9.5.4", "state": "different", "note": "Same minor."},
        {"key": "plugin:repository-s3", "customer": "9.5.3", "lab": "-", "state": "customer_only"},
        {"key": "license:type", "customer": "enterprise (active)", "lab": "trial (active)", "state": "different"},
        {"key": "pipeline:logs-app-custom", "customer": "definition 1a2b3c4d5e, 4 processors", "lab": "definition 1a2b3c4d5e, 4 processors", "state": "same"}]}
    save_state(st)   # the plan (hypotheses, predictions) is on disk before any step runs
    s = Step(st, "E1")
    s.cmd("docker run -d --name demo-es -p 127.0.0.1:19200:9200 docker.elastic.co/elasticsearch/elasticsearch:9.5.4")
    if kind == "error":
        core.fail_step(st, s.s, "Exception: Elasticsearch did not answer within 300 s", observed="TimeoutError: Elasticsearch did not answer within 300 s\nlast log line: bootstrap check failure")
    else:
        st["meta"]["env"]["Elasticsearch"] = "9.5.4"
        s.done("ok", "Node is up, version read back: 9.5.4.")

    def c0(i, ok=True, lost=False):
        s = Step(st, "C0"); s.reset("index deleted, new marker"); s.cmd("curl -s 'localhost:19200/logs-app-default/_count'")
        s.evidence("_count", f'{{"count": {200 if ok else 140}, "run": {i}}}')
        if lost:
            return s.invalid("Logstash was not ready when the events were sent") or s.done("warn", "Events were sent before Logstash was ready.", result=None)
        s.check("200 of 200 events are in logs-app-default", ok, f"count={200 if ok else 140}")
        s.negative_check("an event with a broken @timestamp is reported as missing", True, "marker bad-1 not found")
        s.saw("200 of 200 arrived. The bad event was caught." if ok else "140 of 200 arrived although no pipeline is attached.")
        s.judge_by("HL", not ok); s.verdict_from_checks("As expected.", "The control lost events: the lab itself is at fault.", result=ok)

    def c1(i, symptom=True):
        s = Step(st, "C1"); s.reset("index deleted, pipeline put again"); s.cmd("curl -s -X PUT localhost:19200/_ingest/pipeline/logs-app-custom -d @conf/pipeline.json")
        s.evidence("_count after 60 s", f'{{"count": {140 if symptom else 200}, "run": {i}}}')
        s.obs("Logstash log since the send (grep -i 'error|400|reject')", "(no lines)")
        s.check("60 of 200 events are missing", symptom, f"count={140 if symptom else 200}"); s.check("no rejection in the Logstash log", True, "0 lines match")
        s.saw("140 of 200 arrived. The 60 missing events are the ones without user.name. No error in the Logstash log." if symptom else "200 of 200 arrived. No event was missing.")
        for what, data in (("PUT /_ingest/pipeline/logs-app-custom", {"acknowledged": True, "run": i}), ("GET /logs-app-default/_count", {"count": 140 if symptom else 200, "run": i})):
            core.note_call("http", what, 200, data)      # the demo has no cluster: these stand for the calls a real step makes through es()
        s.repro("Create the pipeline with the drop processor", 'PUT _ingest/pipeline/logs-app-custom\n{ "processors": [ { "drop": { "if": "ctx.user?.name == null" } } ] }',
                "The response says acknowledged true.", output={"acknowledged": True})
        s.repro("Send your events through the pipeline, then count the documents", "GET logs-app-default/_count",
                "The count is lower than the number of events you sent, by the number of events that have no user.name.", output={"count": 140 if symptom else 200})
        if not symptom:
            s.not_reproduced("no symptom with the pipeline rebuilt from the customer's screenshot")
        s.judge_by("H1", symptom); s.judge_by("H2", False, "No HTTP 400 in the Logstash log.")
        s.done("ok", "Symptom reproduced." if symptom else "The symptom did not appear.", result=not symptom)
    if kind == "inconclusive":
        c0(0, lost=True)
    if kind != "error":
        for i in range(L.MIN_RUNS):   # determinism check: control and symptom MIN_RUNS times, the reversal cycle MIN_CYCLES times
            c0(i, ok=kind != "control")
            if kind == "running" and i:
                continue
            c1(i, symptom=kind != "inconclusive")
            if i < L.MIN_CYCLES and kind in ("settled", "control"):
                s = Step(st, "C2"); s.reset("index deleted"); s.evidence("_count", f'{{"count": 200, "undo": {i}}}')
                core.note_call("http", "DELETE /_ingest/pipeline/logs-app-custom", 200, {"acknowledged": True, "undo": i})
                s.repro("Remove the test pipeline", "DELETE _ingest/pipeline/logs-app-custom", "The response says acknowledged true.")
                s.saw("200 of 200 arrived again."); s.judge_by("H1", True); s.judge_by("H2", True); s.judge_by("HL", False)
                s.done("ok", "Symptom gone after the reversal.", result=True)
    if kind == "running":
        s = Step(st, "C1"); s.reset("index deleted, pipeline put again"); s.saw("Run 1: 140 of 200 arrived, no error in the Logstash log. Run 2 is in progress.")
        core._CUR[0] = None            # left running on purpose: this is what the page looks like in the middle of a step
    elif kind == "settled":
        core.write_summary(
            st, ["The events are removed by the drop processor in the customer's ingest pipeline. It drops every event that has no user.name, and it logs nothing when it does.",
                 "When we removed that processor, all events arrived again."],
            ["Name the drop processor and its condition. Offer the tag-instead-of-drop variant so they can see which users are affected."],
            ["The lab has one Elasticsearch node. The customer has 6 ingest nodes.", "Why the pipeline has this condition is a question for the customer, not for the lab."],
            hold=["Anything about volume or performance: the lab sent 200 events."],
            customer=dict(name="Dana", verdict="The drop processor at the end of your logs-app-custom pipeline is discarding these events.",
                          facts=["Its condition matches every event that has no user.name, and a drop processor discards a document without raising an error."],
                          try_this="To keep the events, change the condition of the drop processor or remove it.",
                          look_for="After the change, the document count of the data stream should match what Logstash sends.",
                          not_tested="We tested with one node and 200 events, so please try it on one pipeline first.",
                          links={"drop processor": "https://www.elastic.co/docs/reference/ingest-processor/drop-processor"}))
    elif kind == "inconclusive":
        core.write_summary(
            st, ["The lab could not make the events disappear. With the pipeline we rebuilt from the screenshot, all 200 events arrived in 3 of 3 runs.",
                 "This does not clear the pipeline. It most likely means our copy differs from the customer's."],
            ["Ask for the pipeline as JSON."], ["That the customer's pipeline is harmless: the lab used a hand-made copy of it."],
            hold=["Do not say that the ingest pipeline is not the cause. The lab did not test the customer's real pipeline.", "Do not name any cause yet."],
            next_steps=["When the pipeline JSON arrives: put it in conf/, run C1 again, then C2."],
            customer=dict(name="Dana", verdict="I could not make the events disappear in our test yet.",
                          asks=[dict(ask="Could you send the output of the get pipeline API for logs-app-custom?", why="The copy I built from the screenshot may differ from yours.",
                                     request="GET _ingest/pipeline/logs-app-custom")],
                          look_for="The response holds the full condition of each processor, which the screenshot cuts off.",
                          links={"get pipeline API": "https://www.elastic.co/docs/api/elasticsearch/operation/operation-ingest-get-pipeline"}))
    else:
        save_state(st)
    ev = evaluate(st)
    print(f"demo state: {kind}\ndemo outcome:", ev["outcome"] or "(none yet)")
    for hid, e in ev["hyp"].items():
        print(f"  {hid}: {e['status']} - {e['label']}" + (f" ({e['bound']})" if e.get("bound") else ""))
    print("demo evidence tier for customer wording:", deliver.evidence_tier(st, ev)[0])
    print("demo report (not opened; `render` shows the real lab again):", L.REPORT_FILE)
    return 0


# ============================================================================ registry, plan, status, teardown
def owns_prefix():
    """True when the registry says this lab folder registered this PREFIX."""
    return (tools.registry_load().get("labs", {}).get(L.LAB) or {}).get("prefix") == L.PREFIX


def register(adopt=False):
    """Record this lab in the registry so `status` can list labs that are still up.
    A prefix is claimed only when no container already carries it: containers that exist before the first
    registration belong to another lab (maybe an older one that has no registry entry) and must never be removed
    by this one. Returns "" when registered, else the reason."""
    try:
        stack.check_prefix(L.PREFIX)
        if not owns_prefix() and not adopt and stack.docker_ok():
            there = [n for n, _ in stack.containers(L.PREFIX)]
            if there:
                return (f"prefix {L.PREFIX!r} already has containers that this lab did not create ({', '.join(there[:6])}). "
                        "Pick a free prefix (see `status`). Only if they really are this lab's: add --adopt-prefix.")
        old = (tools.registry_load().get("labs", {}).get(L.LAB) or {}).get("names") or []
        seen = [n for n, _ in stack.containers(L.PREFIX)] if stack.docker_ok() else []      # every name this lab ever had: the content check uses them
        tools.registry_update(L.LAB, prefix=L.PREFIX, case=L.CASE, net=core.net(), ports=dict(L.PORTS or {}), version=SKILL_VERSION, torn_down=None,
                              names=sorted(set(old) | set(seen)))
        return ""
    except Exception as e:
        return str(e)


def cmd_plan():
    errors, warnings = planmod.plan_report()
    m = core.mode()
    if errors:
        print(f"plan check FAILED ({m} mode), {len(errors)} problems. Fix them before you build anything:")
        for x in errors:
            print("  -", x)
    else:
        print(f"plan ok ({m} mode): the plan has the required fields. This checks the form of the plan, not whether the design is good.")
    if warnings:
        print(f"{len(warnings)} method warnings. They do not block a step in fast mode, they are shown in the report, and they limit what "
              "the lab may claim (`--full` or MODE = \"full\" makes them errors):")
        for x in warnings:
            print("  ~", x)
    return 1 if errors else 0


def cmd_status():
    st = load_state()
    for line in core.mark_interrupted(st):
        print(line)
    sync_plan(st)
    ev = evaluate(st)
    done_n = sum(1 for s in st["steps"] if s.get("status") in ("done", "failed", "interrupted"))
    errors, warnings = planmod.plan_report()
    print(f"lab: {L.TITLE}\n  folder: {L.LAB}\n  prefix: {L.PREFIX}-   case: {L.CASE}   mode: {core.mode()}   ports: {dict(L.PORTS or {})}")
    inst = core.installed_version()
    print(f"  skill version of this lab: {SKILL_VERSION}" + (f" (the installed skill is {inst}; a lab is never upgraded in place)" if inst and inst != SKILL_VERSION else ""))
    if core.skill_warning():
        print("  " + core.skill_warning())
    print(f"  steps: {done_n} of {len(L.STEP_ORDER)} done, time in steps {report.dur(report.total_seconds(st)) or '0 s'}")
    for s in st["steps"]:
        if s.get("status") == "running":
            print(f"  running now: {s['id']} since {s.get('started')} (pid {s.get('pid')})")
        elif s.get("status") in ("failed", "interrupted"):
            print(f"  {s.get('status')}: {s['id']} - {(s.get('verdict') or {}).get('text', '')[:160]}")
    print(f"  plan: {'ok' if not errors else 'FAILS (run the plan command)'}" + (f", {len(warnings)} method warnings" if warnings else ""))
    print(f"  outcome: {ev['outcome'] or 'no scenario ran yet'}")
    up = stack.docker_ok()
    if not up:
        print("  Docker does not answer: container state unknown. If Docker is not started or asks for a sign-in, ask the user.")

    def show(prefix):
        try:
            cs = stack.containers(prefix) if up else None
        except Exception as e:
            return f"not checked ({e})"
        return "unknown" if cs is None else (", ".join(f"{n} [{s}]" for n, s in cs) or "no containers")
    print(f"  containers: {show(L.PREFIX)}")
    labs = tools.registry_load().get("labs", {})
    print(f"registered labs ({tools.registry_path()}): {len(labs)}")
    known = set()
    for path, e in sorted(labs.items(), key=lambda kv: kv[1].get("created", "")):
        known.add(e.get("prefix"))
        state = f"torn down {e['torn_down']}" if e.get("torn_down") else show(e.get("prefix"))
        gone = "" if os.path.isdir(path) else "  (its folder is gone)"
        print(f"  {e.get('prefix')}-  case {e.get('case')}  created {e.get('created')}  {state}{gone}\n      {path}")
    if up:
        _, out = stack.docker("ps", "-a", "--format", "{{.Names}}", check=False)
        groups = {}
        for n in out.split():
            if n.split("-")[0] not in known:
                key = n.split("-")[0] + "-" if "-" in n else n
                groups[key] = groups.get(key, 0) + 1
        if groups:
            print("other containers, not registered and never touched by this skill (these prefixes are taken): "
                  + ", ".join(f"{k} ({v})" if v > 1 else k for k, v in sorted(groups.items())))
    return 0


def cmd_teardown(yes):
    try:
        stack.check_prefix(L.PREFIX)
        if not owns_prefix():
            print(f"teardown refused: this lab never registered the prefix {L.PREFIX!r}, so its containers may belong to another lab. "
                  "Run a step of this lab first, or remove the containers by hand after checking them.")
            return 2
        names = stack.teardown(L.PREFIX, dry_run=True)
    except Exception as e:
        print(f"teardown refused: {e}")
        return 2
    print(f"containers of this lab ({L.PREFIX}-): {', '.join(names) or 'none'}; network {core.net()}")
    if not yes:
        print("nothing removed. Add --yes to remove exactly these and the network. A kind cluster of this lab: `kind delete cluster --name <its name>` first.")
        return 0
    stack.teardown(L.PREFIX)
    tools.registry_update(L.LAB, prefix=L.PREFIX, case=L.CASE, torn_down=tools.today())
    print("removed. Nothing outside this prefix was touched.")
    return 0


# ============================================================================ fidelity, seed, bound, drafts, package, remember
def run_fidelity(st, folder, es_get=None, logstash_get=None):
    """Compare the customer's diagnostic folder with the running lab and store the table in the state."""
    customer, notes = tools.read_diagnostic(folder)
    if not customer:
        print("no usable diagnostic file found in", folder)
        return 2
    es_get = es_get or (lambda path: core.es("GET", path))
    if logstash_get is None and L.LS_API_URL:
        logstash_get = lambda path: core.http("GET", L.LS_API_URL + path, auth=False)
    lab, lab_notes = tools.read_live(es_get, logstash_get)
    if not lab:
        print(f"the lab does not answer at {L.ES_URL}: run the environment steps first, then `fidelity` again")
        return 2
    rows = tools.fidelity_rows(customer, lab, L.FIDELITY_FOCUS)
    st["fidelity"] = {"source": os.path.basename(os.path.normpath(folder)), "at": core.stamp(), "rows": rows, "notes": notes + lab_notes, "focus": L.FIDELITY_FOCUS}
    save_state(st)
    c = tools.fidelity_counts(rows)
    print(f"customer vs lab: {c['different']} different, {c['customer_only']} customer only, {c['lab_only']} lab only, {c['same']} same, {c['not_compared']} kinds not compared")
    for r in rows:
        if r["state"] in ("different", "customer_only", "lab_only"):
            print(f"  {r['state']}: {r['key']}: customer {r['customer']} / lab {r['lab']}")
    for n in notes + lab_notes:
        print("  note:", n)
    return 0


def vault():
    """The vault folder for this lab, or "" when this is the template in the skill folder (nothing is remembered there)."""
    if os.environ.get("LAB_VAULT"):
        return tools.vault_dir(L.LAB, L.get("SKILL_DIR") or "")
    return "" if core.is_template() else tools.vault_dir(L.LAB, L.get("SKILL_DIR") or "")


def cmd_seed(words):
    v = vault()
    hits = tools.seed_candidates(v, words, L.get("SKILL_DIR") or "")
    if core.skill_warning():
        print(core.skill_warning())
    print(f"{len(hits)} leads from earlier labs for: {' '.join(words) or '(no keyword given)'}")
    print(f"  searched: vault {v or '(none: run seed from a lab folder to include your own earlier labs)'}; "
          f"skill gotchas {os.path.join(L.SKILL_DIR, 'references', 'elastic-gotchas.md') if L.get('SKILL_DIR') else '(skill folder not found)'}")
    for h in hits:
        print(f"  - [{h['source']}] {h['text']}")
    print("Each lead, and each KB search hit, becomes a candidate hypothesis with its own prediction and `source`, or a line in\n"
          "reading.md saying why not. Re-verify it in the customer's version: a lead is not an answer, and the real cause may be on no list.")
    return 0


def cmd_bound(args):
    try:
        n, target = int(args[0]), (float(args[1]) if len(args) > 1 else None)
    except (IndexError, ValueError):
        print("usage: run_lab.py bound <runs> [rate to rule out, as a fraction such as 0.1]")
        return 2
    print(core.rate_line(0, n, target / 100 if target and target >= 1 else target))
    return 0


def lab_secrets():
    """PASS, SECRETS, and every setting of run_lab.py whose name says it is a secret (ENCRYPTIONKEY, TOKEN, PASSWORD ...)."""
    named = [v for k, v in L._g.items() if isinstance(v, str) and len(v) >= 8 and k.isupper() and re.search(r"KEY|TOKEN|SECRET|PASSWORD", k)]
    return [s for s in dict.fromkeys([L.PASS] + list(L.SECRETS) + named) if s]


def customer_names():
    """CUSTOMER_NAMES, plus the name in the case folder ({number}-{Name}/lab/labN), for the "kb" profile."""
    parent = os.path.dirname(L.LAB)
    folder = os.path.basename(os.path.dirname(parent)) if os.path.basename(parent) == "lab" else ""
    m = re.match(r"\d{6,}[-_ ]+(.{3,})$", folder)
    return list(L.get("CUSTOMER_NAMES") or []) + ([m.group(1).replace("_", " ").strip()] if m else [])


def leak_context(profile):
    names, customers = leaks.known_names(L.LEAK_NAMES)
    entry = tools.registry_load().get("labs", {}).get(L.LAB) or {}
    registered = set(entry.get("names") or []) | set(L.get("LAB_NAMES") or []) | {core.net()}
    try:
        if stack.docker_ok():
            registered |= {n for n, _ in stack.containers(L.PREFIX)}
    except Exception:      # noqa: BLE001
        pass
    return leaks.context(profile, prefix=L.PREFIX, secrets=lab_secrets(), names=names, other_customers=customers, registered=sorted(registered), case=L.CASE,
                         lab_dir=L.LAB, ids=list(L.HYPOTHESES) + list(L.STEP_ORDER), customer_names=customer_names(), allow=L.get("LEAK_ALLOW") or [])


def _replaced(counts):
    return ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())) or "nothing"


def _stale(files):
    """A draft from an earlier state must not look current."""
    for name in ("reply.md", "repro.txt"):
        old = os.path.join(L.LAB, "drafts", name)
        if name not in files and os.path.exists(old):
            os.replace(old, old + ".stale")
            print(f"an earlier drafts/{name} no longer matches the lab: renamed to {name}.stale")


def cmd_handoff(st, is_offline=False):
    """Write drafts/reply.md (customer), drafts/repro.txt (only when the repro is more than one request) and
    drafts/findings.md (internal). Exit 0 only when the reply was written and passes the lint, links included."""
    sync_plan(st)
    ev = evaluate(st)
    tier, hid, info = deliver.evidence_tier(st, ev)
    if tier == "none":
        print(f"nothing to hand off yet: {info['why']}")
        _stale(())
        return 1
    c = st["meta"].get("customer") or {}
    repro, snippet, entries, notes = deliver.build_repro(st, ev, L.CASE, hid, not_tested=str(c.get("not_tested") or ""))
    version = deliver.lab_customer_version()
    checked = deliver.check_links(list((c.get("links") or {}).values()), version, is_offline or None)
    link_ok = {r["url"]: r["ok"] or "offline" in r["problem"] for r in checked}      # offline: kept in the draft, and the lint fails loudly
    cctx, ectx, counts = leak_context("customer"), leak_context("engineering"), {}
    files = {"findings.md": leaks.sanitize(deliver.build_findings(st, ev, L.CASE, tier, hid, info, entries), ectx, "engineering", counts)}
    reply, problems = deliver.build_reply(st, ev, tier, hid, info, snippet, L.get("SIGNATURE") or os.environ.get("LAB_SIGNATURE") or "", link_ok)
    if reply:
        files["reply.md"] = leaks.sanitize(reply, cctx, "customer", counts, L.PORTS)
    if repro and reply:
        files["repro.txt"] = leaks.sanitize(repro, cctx, "customer", counts, L.PORTS)
    _stale(files)
    for p in deliver.write_files(L.LAB, files):
        print("written:", p)
    print(f"evidence tier: {tier} - the customer reads: {deliver.TIERS[tier][0]}\n  allowed wording: {deliver.TIERS[tier][1]}")
    if tier in ("once", "repeated") and info["claims_cause"]:
        print(f"  to raise the tier: run the control and the symptom scenario {L.MIN_RUNS} times each from a clean state and the reversal {L.MIN_CYCLES} times")
    print(f"customer version for doc links: {version or 'unknown (set CUSTOMER_VERSION or INTAKE versions)'}; lab values replaced: {_replaced(counts)}")
    for x in notes + problems:
        print("  ~", x)
    if "repro.txt" in files:
        print("  ~ drafts/repro.txt holds the tested requests: attach it, and say in one sentence of the reply what the customer should look for")
    if not entries and tier != "not_reproduced":
        print("  ~ no request was recorded with s.repro(): the customer gets no tested request to try")
    for r in checked:
        if not r["ok"] and "offline" not in r["problem"]:
            print(f"  !! link not accepted, left as DOC? in the reply: {r['problem']}: {r['url']}")
    ok = bool(reply)
    if reply:
        lines, lint_ok = deliver.lint_report(deliver.lint_customer_text(files["reply.md"], version, tier, is_offline=is_offline or None, checked=checked), "drafts/reply.md")
        print("\n".join(lines))
        hits = leaks.scan({k: v for k, v in files.items() if k != "findings.md"}, cctx)
        for x in leaks.hit_lines(hits):
            print("  !! content check (customer):", x)
        ok = lint_ok and not hits
    for x in leaks.hit_lines(leaks.scan({"findings.md": files["findings.md"]}, ectx)):
        print("  !! content check (findings.md, internal):", x)
    kb = files["findings.md"].split("## Facts for a KB", 1)[-1].split("\n## ", 1)[0]
    n_kb = len(leaks.scan({"Facts for a KB": kb}, leak_context("kb")))
    if n_kb and "- none:" not in kb:
        print(f"  ~ \"Facts for a KB\" holds {n_kb} strings that must not be published (names, ids, case data): rewrite them as product behaviour before a KB article")
    print("Nothing was sent. Next: finish drafts/reply.md with your reply workflow, then `python3 -I run_lab.py lint <the final text>`.\n"
          "findings.md feeds a KB article (\"Facts for a KB\") and an engineering escalation. A zip is built only on request: `package --for ... --reason ...`.")
    return 0 if ok else 1


def cmd_lint(args, opts, flags):
    if len(args) != 1 or not os.path.isfile(args[0]):
        print("usage: run_lab.py lint <file> [--version=9.5 | --version=8.19 | --serverless] [--offline]")
        return 2
    with open(args[0], encoding="utf-8") as f:
        text = f.read()
    version = "serverless" if "--serverless" in flags else deliver.customer_version(opts.get("version")) or ("" if core.is_template() else deliver.lab_customer_version())
    problems = deliver.lint_customer_text(text, version, is_offline=("--offline" in flags) or None)
    lines, ok = deliver.lint_report(problems, os.path.basename(args[0]) + f" (customer version: {version or 'unknown'})")
    print("\n".join(lines))
    if not core.is_template():
        hits = leaks.scan({os.path.basename(args[0]): text}, leak_context("customer"))
        for x in leaks.hit_lines(hits):
            print("  !! content check (customer):", x)
        ok = ok and not hits
    return 0 if ok else 1


def cmd_package(st, opts):
    audience, reason = opts.get("for"), str(opts.get("reason") or "").strip()
    if audience not in ("customer", "engineering") or len(reason) < 8:
        print("package refused: a zip is built only when someone asked for it, and the reason is written into its manifest.\n"
              "  python3 -I run_lab.py package --for customer --reason \"<who asked and why>\"      (or --for engineering)\n"
              "The default deliverables are `handoff`: drafts/reply.md for the customer, repro.txt when the repro is more than one\n"
              "request, findings.md for colleagues. \"The lab is finished\" is not a reason for a zip.")
        return 2
    sync_plan(st)
    ev = evaluate(st)
    tier, hid, info = deliver.evidence_tier(st, ev)
    c = st["meta"].get("customer") or {}
    repro, _, entries, notes = deliver.build_repro(st, ev, L.CASE, hid, not_tested=str(c.get("not_tested") or ""), as_file=True)
    ctx = leak_context(audience)
    findings = deliver.build_findings(st, ev, L.CASE, tier, hid, info, entries) if audience == "engineering" else ""
    res = leaks.build_bundle(L.LAB, st, ev, audience, reason, ctx, tier, info, entries, L.CASE, repro_text=repro, versions=deliver.versions_text(st),
                             ports=L.PORTS, findings=findings)
    for x in notes:
        print("  ~", x)
    if res["refused"]:
        print(f"bundle NOT built: {res['refused']}")
        return 1
    if res["hits"]:
        print(f"bundle NOT built, the content check ({audience}) found {len(res['hits'])} problems. Each line: file:line: rule: masked excerpt")
        for x in leaks.hit_lines(res["hits"]):
            print("  -", x)
        print("Fix the source (the customer block, the s.repro entries, the file), or add a string you have checked to LEAK_ALLOW in run_lab.py "
              "(it is then written into the manifest).")
        return 1
    print(f"bundle built for {audience}, content check clean: {res['zip']}\n  files: {', '.join(res['files'])}\n  lab values replaced: {_replaced(res['replaced'])}")
    print(f"  READ THIS FIRST: {res['review']} lists every host, e-mail, long number and name in the bundle. A scan cannot judge names.\n"
          "Nothing was uploaded: the user sends it.")
    return 0


def cmd_share(st):
    """report_share.html: the report for a colleague, with lab secrets replaced and lab names made neutral. It is checked
    with the engineering profile before it is written; with a hit it is not written."""
    sync_plan(st)
    ctx, counts = leak_context("engineering"), {}

    def walk(x):
        if isinstance(x, str):
            return leaks.sanitize(x, ctx, "engineering", counts)
        if isinstance(x, list):
            return [walk(i) for i in x]
        return {k: walk(v) for k, v in x.items()} if isinstance(x, dict) else x
    vm = walk(report.view_model(st, evaluate(st)))
    vm.update(running=False, shared=True, teardown="")
    path = os.path.join(L.LAB, "report_share.html")
    hits = leaks.scan({"report_share.html": json.dumps(vm, ensure_ascii=False, indent=1)}, ctx)
    if hits:
        if os.path.exists(path):
            os.remove(path)
        print(f"report_share.html NOT written, the content check (engineering) found {len(hits)} problems:")
        for x in leaks.hit_lines(hits):
            print("  -", x)
        return 1
    report.write_report(vm, path, None)
    print(f"shared copy written: {path}\n  lab values replaced: {_replaced(counts)}\n  It still holds what the lab saw of the customer's data: for colleagues only, never for a customer.")
    return 0


def cmd_remember(st):
    sync_plan(st)
    ev = evaluate(st)
    if not str(L.CASE).strip("0 ") or not ev["outcome"] or st["meta"].get("running"):
        print("nothing remembered: set CASE and finish the scenarios first")
        return 1
    try:
        v = tools.vault_dir(L.LAB, L.get("SKILL_DIR") or "")
    except ValueError as e:
        print(e)
        return 1
    entry, n = tools.remember(st, ev, v, L.CASE, L.LAB)
    print(f"lab index updated: {tools.index_path(v)}")
    print(f"{n} verified behaviours written to {tools.gotchas_path(v)} (strong evidence only)" if n else
          "no behaviour written to the vault gotchas: no conclusion has strong evidence")
    print("Nothing was written to the skill folder. A finding worth sharing goes to the skill's elastic-gotchas.md by a reviewed change, "
          "as product behaviour with version and date, without case or customer.")
    return 0


# ============================================================================ scaffold
def cmd_new(args, opts):
    """Create a lab folder: run_lab.py, labcore/, conf/, data/, results/, a free prefix, free ports, its own password."""
    if len(args) != 1:
        print("usage: run_lab.py new <lab folder, for example {case-folder}/lab/lab1> [--case=<number>] [--prefix=<lN>]")
        return 2
    dest = os.path.abspath(os.path.expanduser(args[0]))
    skill = L.get("SKILL_DIR") or ""
    src = L.get("__file__") if core.is_template() else os.path.join(skill, "templates", "run_lab.py")
    if not src or not os.path.isfile(src):
        print("new: the template was not found. Run it from the skill: python3 -I <skill-dir>/templates/run_lab.py new <lab folder>")
        return 2
    if skill and os.path.commonpath([dest, os.path.abspath(skill)]) == os.path.abspath(skill):
        print("new refused: a lab is never created inside the skill folder. Use {case-folder}/lab/labN.")
        return 2
    if os.path.exists(os.path.join(dest, "run_lab.py")) or os.path.exists(os.path.join(dest, "labcore")):
        print(f"new refused: {dest} already holds a lab. Choose the next labN.")
        return 2
    reg = tools.registry_load().get("labs", {})
    used = {e.get("prefix") for e in reg.values()}
    taken_ports = {int(p) for e in reg.values() if not e.get("torn_down") for p in (e.get("ports") or {}).values()}
    names = []
    if stack.docker_ok():
        names = stack.docker("ps", "-a", "--format", "{{.Names}}", check=False)[1].split()
    prefix = opts.get("prefix")
    if prefix:
        try:
            stack.check_prefix(prefix)
        except ValueError as e:
            print(f"new refused: {e}")
            return 2
        if prefix in used or any(n.startswith(prefix + "-") for n in names):
            print(f"new refused: prefix {prefix!r} is taken (a registered lab or existing containers). Leave --prefix out to get a free one.")
            return 2
    else:
        prefix = next(f"l{i}" for i in range(1, 1000) if f"l{i}" not in used and not any(n.startswith(f"l{i}-") for n in names))
    ports = {}
    for name, start in (("es", 19200), ("kibana", 15601), ("fleet", 18220), ("logstash", 19600)):
        ports[name] = stack.free_port(start, taken=taken_ports | set(ports.values()))
    for d in ("conf", "data", "results"):
        os.makedirs(os.path.join(dest, d), exist_ok=True)
    shutil.copytree(os.path.dirname(os.path.abspath(__file__)), os.path.join(dest, "labcore"), ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    with open(src, encoding="utf-8") as f:
        text = f.read()
    case = opts.get("case") or "0000000"
    stamps = [(r'^CASE = "[^"]*"', f'CASE = "{case}"'), (r'^PREFIX = "[^"]*"', f'PREFIX = "{prefix}"'),
              (r"^PORTS = dict\([^)]*\)", "PORTS = dict(" + ", ".join(f"{k}={v}" for k, v in ports.items()) + ")"),
              (r'^SKILL_DIR_HINT = "[^"]*"', f"SKILL_DIR_HINT = {skill!r}".replace("'", '"'))]
    for rx, new in stamps:
        text, n = re.subn(rx, lambda m: new, text, count=1, flags=re.M)
        if n != 1:
            print(f"new: could not stamp {new.split(' = ')[0]} into run_lab.py; set it by hand")
    with open(os.path.join(dest, "run_lab.py"), "w", encoding="utf-8") as f:
        f.write(text)
    secret = os.path.join(dest, "conf", ".lab-secret")
    fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(__import__("secrets").token_hex(12) + "\n")
    tools.registry_update(dest, prefix=prefix, case=case, net=f"{prefix}-net", ports=ports, version=SKILL_VERSION, torn_down=None)
    print(f"lab created: {dest}\n  prefix {prefix}- (containers {prefix}-es, {prefix}-kib ...), network {prefix}-net\n  ports on 127.0.0.1: "
          + ", ".join(f"{k} {v}" for k, v in ports.items()) + f"\n  password: random, in conf/.lab-secret (PASS in run_lab.py)\n  skill version {SKILL_VERSION}")
    print("next: write reading.md, edit CONFIG, HYPOTHESES, STEP_DEFS and the step functions in run_lab.py (you do not need to read labcore/), then\n"
          f"  cd {dest} && python3 -I run_lab.py doctor && python3 -I run_lab.py plan && python3 -I run_lab.py render")
    return 0


# ============================================================================ running steps
@contextlib.contextmanager
def _time_limit(seconds):
    """Stop the step when it runs longer than its limit (POSIX, main thread). Elsewhere there is no limit."""
    usable = hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread() and seconds and seconds > 0
    if not usable:
        yield
        return

    def on_alarm(signum, frame):
        raise StepTimeout()
    old = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def blocked(st, sid):
    """Why this step must not run now, or "". A scenario is refused while an Environment step it depends on is failed or
    interrupted (`needs` in STEP_DEFS; default: every Environment step): its target is not the lab the plan describes,
    and a call could even reach something else. A step that another live process is running is refused too."""
    s = get_step(st, sid) or {}
    if s.get("status") == "running" and s.get("pid") != os.getpid() and core.pid_alive(s.get("pid")):
        return f"{sid} is already running in another process (pid {s.get('pid')}, since {s.get('started')})"
    d = L.STEP_DEFS[sid]
    if not is_scenario(d):
        return ""
    needs = d["needs"] if "needs" in d else [e for e in L.STEP_ORDER if e in L.STEP_DEFS and not is_scenario(L.STEP_DEFS[e])]
    bad = [e for e in needs if (get_step(st, e) or {}).get("status") in ("failed", "interrupted")]
    return f"environment step {', '.join(bad)} is {(get_step(st, bad[0]) or {}).get('status')}: fix it and run it again before {sid}" if bad else ""


def run_step(st, sid):
    """Run one step function with its time limit. Returns the final status: done, failed or interrupted."""
    limit = L.STEP_DEFS[sid].get("timeout") or L.get("STEP_TIMEOUT") or 900
    print(f"== {sid} {L.STEP_DEFS[sid]['title']} ({now()}, limit {int(limit)} s)", flush=True)

    def cur():
        return get_step(st, sid) if (get_step(st, sid) or {}).get("status") == "running" else Step(st, sid).s
    try:
        with _time_limit(limit):
            L.STEP_FUNCS[sid](st)
        s = get_step(st, sid)
        if s is None or s.get("status") == "running":
            core.fail_step(st, cur(), "The step function returned without calling done(): nothing was concluded.")
    except StepTimeout:
        core.fail_step(st, cur(), f"Timed out after {int(limit)} s (STEP_TIMEOUT, or `timeout` in STEP_DEFS[{sid!r}]). The run counts for nothing.")
    except (KeyboardInterrupt, Interrupted):
        core.fail_step(st, cur(), "Interrupted by a signal before it finished. This run counts for nothing; run the step again.", status="interrupted")
        raise
    except Exception as e:  # record the failure; the caller decides whether later steps run
        core.fail_step(st, cur(), f"Exception: {e}", observed=f"{type(e).__name__}: {e}")
    s = get_step(st, sid) or {}
    print("   ", s.get("status"), report.dur(s.get("seconds")), ("- " + (s.get("verdict") or {}).get("text", "")[:300]) if s.get("status") != "done" else "", flush=True)
    return s.get("status")


def run_steps(st, todo, keep_going=False):
    rc, old = 0, None
    if hasattr(signal, "SIGTERM") and threading.current_thread() is threading.main_thread():
        def on_term(signum, frame):
            raise Interrupted()
        old = signal.signal(signal.SIGTERM, on_term)
    try:
        for i, sid in enumerate(todo):
            rest = todo[i + 1:]
            why = blocked(st, sid)
            status = "refused" if why else run_step(st, sid)
            if why:
                print(f"== {sid} refused: {why}", flush=True)
            if status == "done":
                continue
            rc = 1
            if not is_scenario(L.STEP_DEFS[sid]):
                print(f"STOPPED: environment step {sid} {status}. The lab is not built, so nothing after it was run"
                      + (f" ({', '.join(rest)})" if rest else "") + ". Fix it and run it again.", flush=True)
                break
            if not keep_going and rest:
                print(f"STOPPED at {sid} ({status}). Not run: {', '.join(rest)}. Fix {sid}, or add --keep-going to run the later scenarios anyway.", flush=True)
                break
    except (KeyboardInterrupt, Interrupted):
        print("INTERRUPTED: the running step is marked interrupted and counts for nothing.", flush=True)
        rc = 130
    finally:
        if old is not None:
            signal.signal(signal.SIGTERM, old)
    return rc


def main(argv):
    argv, raw = [], list(argv)
    while raw:      # `--for customer` is read as `--for=customer`
        a = raw.pop(0)
        argv.append(f"{a}={raw.pop(0)}" if a[2:] in OPTIONS and a.startswith("--") and raw and not raw[0].startswith("--") else a)
    opts = {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in argv if a.startswith("--") and "=" in a}
    flags = {a for a in argv if a.startswith("-") and "=" not in a}
    args = [a for a in argv if not a.startswith("-")]
    if flags & {"-h", "--help"} or (args and args[0] == "help"):
        print(USAGE)
        return 0
    cmd = args[0] if args else "render"
    steps_asked = [] if cmd in COMMANDS else args
    unknown = sorted(flags - set(FLAGS)) + sorted("--" + k for k in opts if k not in OPTIONS) + \
        [a for a in steps_asked if a not in L.STEP_FUNCS or a not in L.STEP_DEFS]
    if unknown:      # checked before any side effect: a typo must never look like a command that ran
        print(f"unknown command, step id or option: {', '.join(unknown)}. Nothing was done.\n"
              f"steps of this lab: {', '.join(L.STEP_ORDER) or 'none'}\n{USAGE}")
        return 2
    if "--full" in flags:
        core._FORCE_FULL[0] = True
    if core.is_template() and cmd not in IN_TEMPLATE:
        print("This run_lab.py is the template inside the skill folder, and nothing is ever written there.\n"
              "Create a lab first: python3 -I run_lab.py new <lab folder> [--case=<number>], then run commands from that folder.")
        return 2
    force, yes, adopt = "--force-plan" in flags, "--yes" in flags, "--adopt-prefix" in flags
    if cmd == "new":
        return cmd_new(args[1:], opts)
    if cmd == "doctor":
        return doctor.run("--json" in flags)
    if cmd == "demo":
        if args[1:] and args[1] not in DEMO_STATES:
            print(f"usage: run_lab.py demo [{' | '.join(DEMO_STATES)}]")
            return 2
        return demo(*args[1:2])
    if cmd == "lint":
        return cmd_lint(args[1:], opts, flags)
    if cmd == "plan":
        return cmd_plan()
    if cmd == "status":
        return cmd_status()
    if cmd == "teardown":
        return cmd_teardown(yes)
    if cmd in ("seed", "bound"):
        return {"seed": cmd_seed, "bound": cmd_bound}[cmd](args[1:])
    st = load_state()
    for line in core.mark_interrupted(st):
        print(line, flush=True)
    if cmd == "open":
        report.render(st)
        return report.open_report(force=True)
    if cmd == "fidelity":
        if len(args) != 2 or not os.path.isdir(args[1]):
            print("usage: run_lab.py fidelity <extracted diagnostic folder>")
            return 2
        return run_fidelity(st, args[1])
    if cmd in ("handoff", "drafts"):         # `drafts` is the old name of `handoff`
        return cmd_handoff(st, "--offline" in flags)
    if cmd == "package":
        return cmd_package(st, opts)
    if cmd == "remember":
        return cmd_remember(st)
    errors, warnings = planmod.plan_report()
    st["meta"]["plan_problems"], st["meta"]["plan_warnings"] = errors, warnings
    if cmd == "render":
        save_state(st)   # registers the plan (hypotheses, predictions) in state.json with its timestamp, then renders
        why = register(adopt)
        if why:
            print(f"   (lab not registered: {why})")
        print("render ok" + (f" (plan check: {len(errors)} problems, run the plan command)" if errors else "")
              + (f" ({len(warnings)} method warnings, see the plan command)" if warnings else "") + f": {L.REPORT_FILE}")
        return cmd_share(st) if "--share" in flags else 0
    if errors and not force:
        print(f"refused: the plan check fails with {len(errors)} problems. Run `python3 -I run_lab.py plan`, fix them, "
              "or add --force-plan to run anyway (the report will say so).")
        return 1
    why = register(adopt)
    if why:
        print(f"refused: {why}")
        return 1
    st["meta"]["plan_override"] = bool(errors) or bool(st["meta"].get("plan_override"))
    todo = list(L.STEP_ORDER) if cmd == "all" else steps_asked
    core.backup_state()
    save_state(st)  # predictions are on disk before the first step runs
    report.open_report()   # once per lab, by the first real step; reuses the tab that already shows the report
    return run_steps(st, todo, keep_going="--keep-going" in flags)
