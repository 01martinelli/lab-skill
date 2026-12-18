#!/usr/bin/env python3
"""A lab (skill: lab). This file is the whole lab: config, hypotheses, scenarios and step functions. Edit it top to
bottom; the engine is in labcore/ next to it and you do not need to read it.

Create a lab:  python3 -I <skill-dir>/templates/run_lab.py new {case-folder}/lab/labN --case=<number>
Then, from the lab folder:  python3 -I run_lab.py doctor | plan | render | E1 C0 C1 ... | all | open | status | teardown
(`help` lists every command and the exit codes: 0 ok, 1 a step failed or was refused, 2 unknown command or step.)

What a step function can use (all are plain names here, added by the last lines of this file):
  s = Step(st, "C1")              start the step; every call below saves the state and rewrites report.html
  s.reset("what was cleaned")     declare the clean state; only runs that declare it count as independent replications
  es("GET", "/idx/_count")        Elasticsearch of THIS lab, as (status, json); http(method, url, body, auth=False) for other URLs
  sh("docker exec ...")           shell, as (rc, output); docker_logs(name, since_iso, grep) for this lab's containers
  s.evidence(source, data)        a real observation taken another way (file, socket). A typed value is not evidence
  s.cmd(text)  s.obs(label, data) what was run and what came back (shown in the details)
  s.repro(title, "PUT _x\n{...}", look_for, output)   a request this step really sent, for the customer's repro (Dev Tools form)
  s.check(label, ok, detail)      a check; s.negative_check(label, caught) in the control: the check caught a bad input
  s.saw("one line")               what was observed, in one plain line
  s.judge_by("H1", measured_bool) True: H1's prediction held, False: refuted, None: unclear. From a measured value
  s.invalid("why")                the lab failed (lost events): the run counts for nothing
  s.not_reproduced("note")        no symptom and NO hypothesis predicted that: missing information, not a refutation
  s.done("ok"|"warn"|"fail", text, result=True|False|None)   or s.verdict_from_checks(ok_text, warn_text, result)
  wait_for(desc, fn, timeout)  send_and_verify(s, send, count, expected)  counter_delta(read, names, action)
  repeat(n, attempt, step=s)  bisect_changes(changes, symptom_with)  utc_now_iso()
  write_summary(st, summary, answer, limits, hold=[], next_steps=[], customer=dict(...))   customer= is the ONLY source of customer text
  stack.start_elasticsearch / wait_elasticsearch / set_kibana_system_password / start_kibana / wait_kibana / fleet_prepare /
  start_fleet_server / wait_fleet_server / agent_policy / start_agent / wait_agent / start_logstash / wait_logstash /
  logstash_plugins / stop / logs / version    (this PREFIX only, ports on 127.0.0.1; see references/stack-recipes.md)
  PASS (this lab's random password, conf/.lab-secret), LAB, CONF, DATA, RESULTS, ES_URL.
A scenario must make at least one real call (es, http, sh, stack, s.evidence): a lab of typed values concludes nothing.
"""
import importlib.util, os, sys

# ============================================================================ CONFIG (`new` fills CASE, PREFIX, PORTS)
MODE = "fast"        # "fast": mechanical problems block, method rules are warnings in `plan` and in the report.
                     # "full": every method rule blocks (two rivals, HL, discrimination, one change, reversal, 3-3-2 runs).
                     # Use full when the cause is disputed, the result contradicts engineering, or it becomes a KB or an escalation claim.
CASE = "0000000"
PREFIX = "lab"       # containers are <PREFIX>-es, <PREFIX>-kib ...; nothing else is ever touched
PORTS = dict(es=19200, kibana=15601, fleet=18220, logstash=19600)   # host ports on 127.0.0.1; `doctor` checks they are free
SKILL_DIR_HINT = ""
ES_VERSION = "0.0.0"                 # the customer's version; the report shows the version read from the running node
ES_PORT = PORTS["es"]
ES_URL = f"http://127.0.0.1:{ES_PORT}"
LS_API_URL = ""                      # Logstash node API (http://127.0.0.1:PORT), only used by `fidelity`
TITLE = "TODO: Case 0000000 - the question this lab answers"
DIAGRAM_SVG = ""                     # optional inline SVG: where each component runs
STEP_TIMEOUT = 900                   # seconds per step; per step: timeout=... in STEP_DEFS. See SKILL.md on tool timeouts
FIDELITY_FOCUS = []                  # globs for `fidelity`, e.g. ["pipeline:logs-nginx*", "node_setting:ingest.*"]
LEAK_NAMES = []                      # colleague and internal names that must never reach a customer package
SECRETS = []                         # other lab-only secrets (tokens, API keys) to keep out of the package

# The four things that most often block a reproduction. "unknown: <what was asked, when>" when the customer has not said.
INTAKE = dict(versions="TODO: exact version of every component involved",
              trigger="TODO: what triggers the symptom and in which order of events",
              config="TODO: non-default and cross-component configuration that touches the symptom",
              platform="TODO: platform (ECH, ECE, ECK, self-managed; OS, architecture, container runtime)")

# Explanations the lab can tell apart, written BEFORE anything runs. One is enough in fast mode ("does the fix work").
#   kind="external": cannot be settled in the lab; give `customer_check`.
#   claims_cause=False: names no cause to revert ("works as designed", "the change is unrelated", "the fix works"): no reversal needed.
HYPOTHESES = {
    "H1": dict(text="TODO: the first explanation in one sentence.", source="TODO: case, issue, code or docs"),
    "H2": dict(text="TODO: a rival explanation that predicts something different in at least one scenario.", source="TODO"),
    "HL": dict(text="The lab is wrong: the symptom or its absence comes from the lab itself (setup, timing, lost events).", source="always listed"),
    "HC": dict(text="The customer's setup differs from the lab in a way that matters.", source="always listed", kind="external",
               customer_check="TODO: one thing the customer can run or send that tells this apart."),
}

# E* build the environment, C* are scenarios. Per scenario, BEFORE it runs:
#   predicts / refutes_if  {hypothesis id: what we see if it is true / what would refute it}
#   role     control (must work) | symptom | reversal (undoes `reverts`, as its own step) | variant | fix;  expect: what the report shows as "Expected"
#   changes  the ONE variable that differs from the control (or from `base`); `change` says it as a sentence
#   negative_check (control): the deliberately bad input the check must catch
#   needs    Environment steps this scenario depends on (default: all); it is refused while one of them is failed
#   timeout  seconds for this step, when it needs more or less than STEP_TIMEOUT
STEP_DEFS = {
    "E1": dict(group="Environment", title="Start Elasticsearch", what="Single node, same version as the customer.", simple="Start Elasticsearch", timeout=600),
    "C0": dict(group="Scenarios", role="control", title="C0 - control", simple="Control: the thing that should work",
               change="Nothing changed.", changes=[], what="Arrangement without the suspected change. It must work, and the check must be able to fail.",
               negative_check="TODO: the deliberately bad input (an event that must be rejected, a marker never sent) that the check must report as bad",
               predicts={"HL": "C0 fails or events are lost"}, refutes_if={"HL": "C0 works and every event arrives"}),
    "C1": dict(group="Scenarios", role="symptom", title="C1 - symptom", simple="The one suspected change is applied",
               change="TODO: the one change versus C0, as a sentence.", changes=["TODO: the one variable"], what="Reproduce the customer's symptom with a single change.",
               predicts={"H1": "TODO: what we see if H1 is true", "H2": "TODO: what we see if H2 is true (it must differ from H1)"},
               refutes_if={"H1": "TODO: the observation that refutes H1", "H2": "TODO: the observation that refutes H2"}),
    "C2": dict(group="Scenarios", role="reversal", reverts="C1", title="C2 - reversal", simple="Undo the change of C1",
               change="The change of C1 is reverted, nothing else.", what="If the change is the cause, the symptom must go away again.",
               predicts={"H1": "the symptom is gone", "H2": "TODO: what H2 predicts after the reversal", "HL": "the symptom stays: something else in the lab causes it"},
               refutes_if={"H1": "the symptom stays", "H2": "TODO", "HL": "the symptom is gone"}),
}
STEP_ORDER = ["E1", "C0", "C1", "C2"]


# ============================================================================ steps (replace these examples)
def E1(st):
    s = Step(st, "E1")
    stack.stop(PREFIX, "es")                                                     # clean start; only <PREFIX>-es is touched
    name, cmd = stack.start_elasticsearch(PREFIX, ES_VERSION, ES_PORT, PASS)     # refuses a busy port and a wrong-architecture image
    s.cmd(cmd)
    st["meta"]["env"]["Elasticsearch"] = stack.wait_elasticsearch(ES_URL, PASS)  # the version is read from the running node
    s.done("ok", "Elasticsearch is up.")


def C0(st):
    s = Step(st, "C0")
    s.reset("TODO: what was cleaned before this run (index deleted, new marker)")
    measured = None   # TODO: measure it with es(...) (for example: all 5 events arrived -> True)
    caught = None     # TODO: send the bad input named in `negative_check`; True only if the check reported it as bad
    works = s.check("the control behaves as expected", measured is True, f"observed: {measured}")
    detects = s.negative_check("the check can fail: a deliberately bad input is reported as bad", caught, f"observed: {caught}")
    s.saw("put what you saw here, in one line")
    s.judge_by("HL", not (works and detects))      # HL predicted a failing control
    s.verdict_from_checks("Control works, as expected.", "Control differs from the expectation: fix the lab before any other scenario.", result=True)


def C1(st):
    s = Step(st, "C1")
    s.reset("TODO: the clean state of this run")
    symptom = None   # TODO: measure it: True / False. If events were lost, call s.invalid("...") instead of judging.
    s.saw("put what you saw here, in one line")
    # No symptom: when a hypothesis predicted exactly that (the change is not the cause), just judge below.
    # When nobody predicted it, it is missing information: call s.not_reproduced("no symptom with the single change").
    s.judge_by("H1", symptom)                                    # H1 predicted the symptom
    s.judge_by("H2", None if symptom is None else not symptom)   # H2 predicted no symptom
    s.done("ok" if symptom is not None else "warn", "Say what happened.", result=None if symptom is None else not symptom)


def C2(st):
    s = Step(st, "C2")
    s.reset("TODO: the clean state of this run")
    gone = None      # TODO: after undoing ONLY the change of C1: True if the symptom is gone
    s.saw("put what you saw here, in one line")
    s.judge_by("H1", gone)
    s.judge_by("H2", None)                                       # TODO: H2's prediction for the reversal, from a measured value
    s.judge_by("HL", None if gone is None else not gone)
    s.done("ok" if gone is not None else "warn", "Say what happened.", result=gone)


STEP_FUNCS = {"E1": E1, "C0": C0, "C1": C1, "C2": C2}

# ============================================================================ engine (do not edit below)
LAB = os.path.dirname(os.path.abspath(__file__))
_init = os.path.join(LAB, "labcore", "__init__.py")
if not os.path.exists(_init):
    raise SystemExit("labcore/ is missing next to run_lab.py. Create labs with: python3 -I <skill-dir>/templates/run_lab.py new <lab folder>")
sys.dont_write_bytecode = True      # no __pycache__ in the lab or in the skill folder
_spec = importlib.util.spec_from_file_location(f"labcore_{len(sys.modules)}", _init, submodule_search_locations=[os.path.dirname(_init)])
_pkg = importlib.util.module_from_spec(_spec)      # loaded by path: works with `python3 -I`, imports nothing else from this folder
sys.modules[_spec.name] = _pkg
_spec.loader.exec_module(_pkg)
_pkg.bind(globals())

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
