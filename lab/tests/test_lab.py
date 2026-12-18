#!/usr/bin/env python3
"""Tests for the lab skill. Standard library only, no Docker, no network, no browser window.

Run after every change to the skill:
    python3 -I <skill-dir>/tests/test_lab.py

Each test copies the template (run_lab.py and labcore/) to a temporary folder and loads the runner from there, with
the registry, the skill folder (gotchas), the vault (lab memory) and the browser all redirected to that folder
(LAB_NO_OPEN=1 is set here: no test may open a browser). Nothing real is touched. Documentation links are "fetched"
through a mock (Base.net), the names file and the OS and git user are redirected too. The three ReportBrowser tests
run headless Chrome on a local file when Chrome is installed (LAB_TEST_NO_CHROME=1 skips them).

KnownAnswerLab is the end-to-end check: a fake system whose true cause is known (the filter drops the events) is
investigated with the real runner, and the lab must reach exactly that answer, and no other.
"""
import base64, contextlib, hashlib, html, importlib.util, io, json, os, re, shutil, subprocess, sys, tempfile, time, unittest, urllib.parse, zipfile

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = os.path.join(SKILL, "templates")
_n = [0]
DOC = "https://www.elastic.co/docs/reference/logstash/plugins/plugins-filters-drop"
CUSTOMER = dict(name="Dana", verdict="The drop filter in your pipeline is discarding these events.", facts=["It matches every event, and it logs nothing when it does."],
                try_this="To keep the events, remove the drop filter.", look_for="After the change, all five events should arrive.",
                not_tested="We tested with five events on one node.", links={"drop filter": DOC})
COUNT = [("Count the events that arrived", "GET events/_count", "The count is 0 with the filter on, and 5 without it.", True)]


class World:
    """The fake system under test. `cause` is the hidden truth the lab must find."""

    def __init__(self, cause="filter", control_ok=True, flaky=False):
        self.cause, self.control_ok, self.flaky, self.calls = cause, control_ok, flaky, 0

    def arrived(self, filter_on=False, new_version=False):
        self.calls += 1
        if not self.control_ok:
            return 3
        if self.flaky and filter_on:
            return 0 if self.calls % 2 else 5
        on = {"filter": filter_on, "version": new_version}[self.cause]
        return 0 if on else 5

    def bad_event_flagged(self):
        return True


def configure(m, world):
    """The known-answer plan: H1 blames the filter, H2 blames the version."""
    m.MODE = "full"                    # the strict method rules; the fast-mode tests set it back
    m.CASE, m.PREFIX, m.NET, m.TITLE, m.PASS = "01234567", "zz9", "zz9-net", "Case 01234567 - why do events disappear", "s3cretlab"
    m.INTAKE = dict(versions="component 1.2.3", trigger="five events with the filter on", config="one drop filter", platform="self-managed, arm64")
    m.HYPOTHESES = {
        "H1": dict(text="The drop filter removes the events.", source="case"),
        "H2": dict(text="The newer version loses the events.", source="issue"),
        "HL": dict(text="The lab is wrong.", source="always listed"),
        "HC": dict(text="The customer's setup differs.", source="always listed", kind="external", customer_check="Send the pipeline stats."),
    }
    sc = dict(group="Scenarios", what="w")
    m.STEP_DEFS = {
        "E1": dict(group="Environment", title="env", what="fake"),
        "C0": dict(sc, role="control", title="C0", change="Nothing changed.", changes=[], negative_check="an event without a timestamp",
                   predicts={"HL": "events are lost"}, refutes_if={"HL": "5 of 5 arrive"}),
        "C1": dict(sc, role="symptom", title="C1", change="Filter on.", changes=["filter"],
                   predicts={"H1": "0 of 5 arrive", "H2": "5 of 5 arrive"}, refutes_if={"H1": "5 of 5 arrive", "H2": "0 of 5 arrive"}),
        "C2": dict(sc, role="reversal", reverts="C1", title="C2", change="Filter off again.",
                   predicts={"H1": "5 of 5 arrive again", "HL": "still 0 of 5"}, refutes_if={"H1": "still 0 of 5", "HL": "5 of 5 arrive"}),
        "C3": dict(sc, role="variant", title="C3", change="Newer version.", changes=["version"],
                   predicts={"H1": "5 of 5 arrive", "H2": "0 of 5 arrive"}, refutes_if={"H1": "0 of 5 arrive", "H2": "5 of 5 arrive"}),
        "C4": dict(sc, role="reversal", reverts="C3", title="C4", change="Older version again.",
                   predicts={"H1": "5 of 5 arrive as before", "H2": "5 of 5 arrive again", "HL": "0 of 5 arrive"},
                   refutes_if={"H1": "0 of 5", "H2": "0 of 5", "HL": "5 of 5 arrive"}),
    }
    m.STEP_ORDER = ["E1", "C0", "C1", "C2", "C3", "C4"]

    def E1(st):
        s = m.Step(st, "E1")
        st["meta"]["env"]["Fake component"] = "1.2.3"
        s.done("ok", "up")

    def C0(st):
        s = m.Step(st, "C0")
        s.reset("fresh world")
        n = world.arrived()
        s.evidence("world.arrived()", f"C0 {n} call {world.calls}")
        works = s.check("all events arrive", n == 5, n)
        detects = s.negative_check("bad event flagged", world.bad_event_flagged())
        s.saw(f"{n} of 5 arrived")
        s.judge_by("HL", not (works and detects))
        s.verdict_from_checks("control ok", "control differs", result=works)

    def scenario(sid, filter_on, new_version, judge):
        return scenario_fn(m, world, sid, filter_on, new_version, judge)
    m.STEP_FUNCS.clear()
    m.STEP_FUNCS.update({"E1": E1, "C0": C0, "C1": scenario("C1", True, False, {"H1": 0, "H2": 5}),
                         "C2": scenario("C2", False, False, {"H1": 5, "HL": 0}), "C3": scenario("C3", False, True, {"H1": 5, "H2": 0}),
                         "C4": scenario("C4", False, False, {"H1": 5, "H2": 5, "HL": 0})})


def scenario_fn(m, world, sid, filter_on, new_version, judge, requests=COUNT, invalid=""):
    """One scenario of the known-answer lab. requests: [(title, request, look_for, really sent)] recorded with s.repro."""
    def run(st):
        s = m.Step(st, sid)
        s.reset("fresh world")
        n = world.arrived(filter_on, new_version)
        s.evidence("world.arrived()", f"{sid} {n} call {world.calls}")
        for title, request, look_for, sent in requests:
            if sent:                       # what es() does for a real request
                m.labcore.core.note_call("http", request.splitlines()[0].replace(" ", " http://zz9-es:9200/", 1), 200, {"n": n, "call": world.calls})
            s.repro(title, request, look_for, output={"count": n})
        s.saw(f"{n} of 5 arrived")
        for hid, expects in judge.items():
            s.judge_by(hid, n == expects)
        if invalid:
            s.invalid(invalid)
        s.done("ok", "ran", result=n == 5)
    return run


def texts(x):
    """Every string of a view model, one per line: what the page can show."""
    if isinstance(x, dict):
        return "\n".join(texts(v) for v in x.values())
    if isinstance(x, list):
        return "\n".join(texts(v) for v in x)
    return x if isinstance(x, str) else ""


def kb_block(findings):
    return findings.split("## Facts for a KB", 1)[1].split("\n## ", 1)[0]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="labtest-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lab = os.path.join(self.tmp, "lab")
        self.skill = os.path.join(self.tmp, "skill")
        os.makedirs(os.path.join(self.lab, "conf"))
        os.makedirs(os.path.join(self.skill, "references"))
        shutil.copy(os.path.join(TEMPLATES, "run_lab.py"), os.path.join(self.lab, "run_lab.py"))
        shutil.copytree(os.path.join(TEMPLATES, "labcore"), os.path.join(self.lab, "labcore"), ignore=shutil.ignore_patterns("__pycache__"))
        self.vault = os.path.join(self.tmp, "vault")
        self.env = dict(LAB_REGISTRY=os.path.join(self.tmp, "registry.json"), LAB_SKILL_DIR=self.skill, LAB_NO_OPEN="1", LAB_VAULT=self.vault,
                        LAB_LEAK_NAMES=os.path.join(self.tmp, "leak-names.txt"), LAB_OFFLINE="", LAB_SIGNATURE="")
        self.net, self.fetched = {}, []       # url -> (status, final url, error): what the mocked link check answers (default: 200)
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in self.old.items()])

    def runner(self, world=None, lab=None):
        _n[0] += 1
        spec = importlib.util.spec_from_file_location(f"run_lab_{_n[0]}", os.path.join(lab or self.lab, "run_lab.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        m.stack._run = FakeDocker(names=())      # never the real Docker; tests that need containers replace it
        m.stack._port_free = lambda port: True   # never the real ports either
        m.deliver._fetch = lambda url, timeout=20: (self.fetched.append(url), self.net.get(url, (200, url, "")))[1]      # never the network
        m.leaks._git_user, m.leaks._os_user = (lambda: ""), (lambda: "labtester")
        m.SIGNATURE, m.CUSTOMER_VERSION = "Sam", "9.5"
        if world is not None:
            configure(m, world)
        return m

    def run_cmd(self, m, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m.main(list(argv))
        return rc, out.getvalue()

    def ev(self, m):
        st = m.load_state()
        m.sync_plan(st)
        return st, m.evaluate(st)

    def vm(self, m, name="report.html"):
        """The view model embedded in the report file."""
        page = open(os.path.join(os.path.dirname(m.REPORT_FILE), name), encoding="utf-8").read()
        return json.loads(re.search(r'<script type="application/json" id="lab-state">(.*?)</script>', page, re.S).group(1))

    def summarize(self, m, answer=("Note for the engineer.",), **customer):
        st = m.load_state()
        m.write_summary(st, ["What the lab found."], list(answer), ["One node only."], customer=dict(CUSTOMER, **customer))

    def draft(self, name):
        with open(os.path.join(self.lab, "drafts", name), encoding="utf-8") as f:
            return f.read()

    def package(self, m, audience="customer", reason="Dana asked for the requests we used"):
        rc, out = self.run_cmd(m, "package", "--for", audience, "--reason", reason)
        path = os.path.join(self.lab, f"bundle-{m.CASE}-{audience}.zip")
        files = {}
        if os.path.exists(path):
            with zipfile.ZipFile(path) as z:
                files = {n: z.read(n).decode("utf-8") for n in z.namelist()}
        return rc, out, files

    def full(self, m, symptom="C1", reversal="C2"):
        """Every step once, then the determinism check: control and symptom 3 runs each, the reversal 2."""
        return self.run_cmd(m, "all") + self.run_cmd(m, "C0", "C0", symptom, symptom, reversal)


class KnownAnswerLab(Base):
    """End to end without Docker: the lab must find the hidden cause and write only what it proved."""

    def test_filter_is_the_cause(self):
        m = self.runner(World("filter"))
        self.assertEqual(self.run_cmd(m, "plan")[0], 0)
        rc, out = self.run_cmd(m, "all")
        self.assertEqual(rc, 0, out)
        st, ev = self.ev(m)
        self.assertTrue(ev["outcome"].startswith("Not settled yet: H1"), ev["outcome"])      # one cycle is not the determinism check
        self.assertEqual((ev["hyp"]["H1"]["status"], ev["hyp"]["H1"]["label"]), ("survives", "observed once"))
        rc, out = self.run_cmd(m, "handoff")                                                 # no customer block yet: findings only
        self.assertEqual(rc, 1)
        self.assertIn("write_summary(customer=dict(...)) is missing verdict, try_this, look_for", out)
        self.assertEqual(os.listdir(os.path.join(self.lab, "drafts")), ["findings.md"])
        self.run_cmd(m, "C2")                                                                # H1 replicated, still without the label
        st, ev = self.ev(m)
        self.assertEqual((ev["hyp"]["H1"]["label"], ev["hyp"]["H1"]["strong"]), ("reproduced 2 times", True))
        self.assertEqual((ev["hyp"]["H2"]["status"], ev["hyp"]["H2"]["label"]), ("refuted", "observed once"))
        self.assertEqual(ev["hyp"]["HL"]["status"], "refuted")
        self.assertEqual(ev["hyp"]["HC"]["status"], "external")
        self.assertTrue(all(isinstance(r["seconds"], float) for s in st["steps"] for r in s["runs"]))     # duration per run
        page = open(m.REPORT_FILE).read()
        self.assertIn("lab_seconds", self.vm(m)["status"])
        self.assertNotIn("\u2014", page)
        # handoff: H1 is strong but its reversal is not confirmed yet; H2 was refuted only once and is marked weak
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertIn("evidence tier: repeated", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.lab, "drafts"))), ["findings.md", "reply.md"])      # no kb.md, no sdh.md, one request: inline
        reply, findings = self.draft("reply.md"), self.draft("findings.md")
        self.assertIn("discarding these events. In our test on Fake component 1.2.3 this happened in every one of two runs", reply)
        self.assertIn("It also stopped when I undid the change, but I have not repeated that enough", reply)
        self.assertIn("\nGET events/_count\n", reply)
        for text in (reply, findings):
            self.assertNotIn("\u2014", text)
        for internal in ("The lab is wrong", "newer version", "H1", "C1", "reproduced", "Note for the engineer"):
            self.assertNotIn(internal, reply)
        self.assertIn("H1: The only explanation tested that fits (not shown to be the cause) (reproduced 2 times): The drop filter removes the events.", findings)
        self.assertIn("H2: Ruled out (observed once) - WEAK: not strong enough to state as fact", findings)
        self.assertNotIn("newer version loses", kb_block(findings))
        # a second run of C1 replicates the refutation of H2: now it is a fact for the KB block
        self.run_cmd(m, "C1")
        self.assertEqual(self.ev(m)[1]["hyp"]["H2"]["label"], "reproduced 2 times")
        self.run_cmd(m, "handoff")
        self.assertIn("Ruled out, this does NOT happen: The newer version loses the events.", kb_block(self.draft("findings.md")))
        self.run_cmd(m, "C0", "C0", "C1")                                                    # determinism check complete
        ev = self.ev(m)[1]
        self.assertTrue(ev["outcome"].startswith("Settled: H1"), ev["outcome"])
        self.assertEqual(ev["hyp"]["H1"]["label"], "reproduced with reversal")
        self.assertEqual(self.run_cmd(m, "handoff")[0], 0)
        self.assertIn("this happened three times out of three, and it stopped both times when I undid only that one change", self.draft("reply.md"))
        # package: on request only, built from the recorded requests, never a copy of conf/
        with open(os.path.join(self.lab, "conf", "pipeline.conf"), "w") as f:
            f.write('output { elasticsearch { hosts => ["http://zz9-es:9200"] password => "s3cretlab" } }\n')
        with open(os.path.join(self.lab, "conf", "kubeconfig"), "w") as f:
            f.write("users:\n- user:\n    client-key-data: AAAA\n")
        self.assertEqual(self.run_cmd(m, "package")[0], 2)
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(files), ["MANIFEST.json", "README.txt", "expected/step1.json", "repro/requests.txt"])
        blob = "\n".join(files.values())
        self.assertIn("The drop filter in your pipeline is discarding these events.", files["README.txt"])
        self.assertIn("We ran it 3 times and undid the change 2 times", files["README.txt"])
        for bad in ("s3cretlab", "zz9-", self.lab, "kubeconfig", "Note for the engineer"):
            self.assertNotIn(bad, blob)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "customer-package.zip")))
        # remember: index and gotchas in the vault of the case workspace, never in the skill folder; idempotent
        before = sorted(os.listdir(os.path.join(self.skill, "references")))
        self.assertEqual(self.run_cmd(m, "remember")[0], 0)
        rc, out = self.run_cmd(m, "remember")
        self.assertIn("Nothing was written to the skill folder", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.skill, "references"))), before)
        self.assertEqual(sorted(os.listdir(self.skill)), ["references"])
        idx = [json.loads(l) for l in open(os.path.join(self.vault, "lab-index.jsonl"))]
        self.assertEqual(len(idx), 1)
        self.assertEqual((idx[0]["case"], idx[0]["versions"]), ("01234567", {"Fake component": "1.2.3"}))
        self.assertEqual(idx[0]["confirmed"], ["The drop filter removes the events."])
        self.assertEqual(idx[0]["lab"], "lab")                                              # the folder name, never the absolute path
        self.assertNotIn(self.tmp, open(os.path.join(self.vault, "lab-index.jsonl")).read())
        g = open(os.path.join(self.vault, "lab-gotchas.md")).read()
        self.assertEqual(g.count("## Case 01234567"), 1)
        self.assertIn("reproduced with reversal", g)
        self.assertIn("Fake component 1.2.3", g)
        self.assertNotIn("The lab is wrong", g)

    def test_other_truth_gives_other_answer(self):
        """The same plan on a world where the version is the cause must NOT confirm H1."""
        m = self.runner(World("version"))
        self.full(m, "C3", "C4")
        _, ev = self.ev(m)
        self.assertEqual(ev["hyp"]["H1"]["status"], "refuted")
        self.assertEqual((ev["hyp"]["H2"]["status"], ev["hyp"]["H2"]["label"]), ("survives", "reproduced with reversal"))
        self.assertTrue(ev["outcome"].startswith("Settled: H2"), ev["outcome"])

    def test_demo_runs_and_leaves_real_state_alone(self):
        m = self.runner()
        rc, out = self.run_cmd(m, "demo")
        self.assertIn("demo plan check: ok", out)
        self.assertIn("Settled: H1", out)
        self.assertNotIn("report opened", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results", "state.json")))
        self.assertFalse(os.path.exists(self.env["LAB_REGISTRY"]))
        vm = self.vm(m)                                                                      # the page draws the fidelity table from these rows
        self.assertIn("customer_only", [r["state"] for r in vm["fidelity"]["rows"]])
        self.assertEqual(vm["fidelity"]["source"], "demo diagnostic")
        self.assertIn("Customer setup compared with the lab", open(os.path.join(self.lab, "labcore", "report_ui.html")).read())
        for kind, state in (("running", "running"), ("inconclusive", "inconclusive"), ("control", "lab_error"), ("error", "lab_error")):
            m = self.runner()
            self.assertEqual(self.run_cmd(m, "demo", kind)[0], 0)
            self.assertEqual(self.vm(m)["verdict"]["state"], state, kind)
        self.assertEqual(self.run_cmd(self.runner(), "demo", "nonsense")[0], 2)


class RunnerEdges(Base):
    def test_failed_control_blocks_everything(self):
        m = self.runner(World("filter", control_ok=False))
        self.run_cmd(m, "all")
        _, ev = self.ev(m)
        self.assertIn("A control failed", ev["outcome"])
        self.assertFalse(any(e["strong"] for e in ev["hyp"].values()))
        self.assertEqual(ev["cells"][("C1", "H1")], "lab_error")
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("nothing to hand off yet: A control failed", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "drafts")))
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertIn('the evidence tier is "none"', out)
        self.assertFalse([f for f in os.listdir(self.lab) if f.endswith("customer.zip")])
        vm = self.vm(m)
        self.assertEqual((vm["verdict"]["state"], vm["verdict"]["tell"]), ("lab_error", []))

    def test_control_without_negative_check_is_not_ok(self):
        w = World("filter")
        m = self.runner(w)

        def C0(st):
            s = m.Step(st, "C0")
            s.check("all events arrive", w.arrived() == 5)
            s.judge_by("HL", None)
            s.verdict_from_checks("control ok", "control differs")
        m.STEP_FUNCS["C0"] = C0
        self.run_cmd(m, "all", "--force-plan")
        st, ev = self.ev(m)
        self.assertEqual(m.get_step(st, "C0")["verdict"]["level"], "warn")
        self.assertIn("A control failed", ev["outcome"])

    def test_edited_prediction_is_flagged(self):
        m = self.runner(World("filter"))
        self.run_cmd(m, "all")
        m.STEP_DEFS["C1"]["predicts"]["H1"] = "something else, written after the run"
        self.run_cmd(m, "render")
        st = m.load_state()
        self.assertTrue(st["plan"]["C1"].get("edited_after_run"))
        self.assertFalse(st["plan"]["C2"].get("edited_after_run"))
        notes = {s["id"]: " ".join(s["notes"]) for s in self.vm(m)["steps"]}
        self.assertIn("A prediction of this scenario was edited after its first run.", notes["C1"])
        self.assertNotIn("edited after", notes["C2"])

    def test_exception_is_an_invalid_run(self):
        m = self.runner(World("filter"))

        def boom(st):
            m.Step(st, "C1")
            raise RuntimeError("component not ready")
        m.STEP_FUNCS["C1"] = boom
        rc, out = self.run_cmd(m, "all")
        self.assertEqual(rc, 1)                                        # a failed step is a nonzero exit code
        self.assertIn("STOPPED at C1 (failed). Not run: C2, C3, C4", out)
        self.assertIsNone(m.get_step(m.load_state(), "C2"))            # `all` stops at the failed scenario
        rc, out = self.run_cmd(m, "all", "--keep-going")
        self.assertEqual(rc, 1)
        st, ev = self.ev(m)
        c1 = m.get_step(st, "C1")
        self.assertEqual((c1["status"], c1["valid"], c1["runs"][-1]["valid"]), ("failed", False, False))
        self.assertEqual(ev["cells"][("C1", "H1")], "lab_error")
        self.assertNotEqual(ev["hyp"]["H1"]["status"], "survives")
        self.assertFalse(ev["hyp"]["H1"]["strong"])
        self.assertEqual(m.get_step(st, "C2")["status"], "done")      # with --keep-going the next scenario ran

    def test_mixed_repeat_runs(self):
        m = self.runner(World("filter", flaky=True))
        self.run_cmd(m, "E1", "C0", "C1", "C1")
        _, ev = self.ev(m)
        self.assertEqual(ev["cells"][("C1", "H1")], "mixed")
        self.assertEqual(ev["hyp"]["H1"]["status"], "inconclusive")
        self.assertFalse(ev["hyp"]["H1"]["strong"])
        self.assertIn("not deterministic", ev["outcome"])
        seq = iter([True, False, True, True])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.repeat(4, lambda: next(seq)), 3)

    def test_bisect_changes(self):
        m = self.runner()
        calls = []

        def symptom(subset):
            calls.append(list(subset))
            return "c" in subset
        self.assertEqual(m.bisect_changes(list("abcdefgh"), symptom), "c")
        self.assertLessEqual(len(calls), 7)
        self.assertIsNone(m.bisect_changes([], symptom))
        self.assertIsNone(m.bisect_changes(list("abd"), symptom))                                   # symptom absent with all applied
        self.assertIsNone(m.bisect_changes(list("abcd"), lambda s: "a" in s and "d" in s))          # needs two together

    def test_invalid_run_counts_for_nothing(self):
        w = World("filter")
        m = self.runner(w)

        def C1(st):
            s = m.Step(st, "C1")
            s.judge_by("H1", w.arrived(True) == 0)
            s.invalid("events were lost by the sender")
            s.done("warn", "lab error")
        m.STEP_FUNCS["C1"] = C1
        self.run_cmd(m, "E1", "C0", "C1")
        _, ev = self.ev(m)
        self.assertEqual(ev["cells"][("C1", "H1")], "lab_error")


class PlanCheck(Base):
    def problems(self, m):
        return "\n".join(m.check_plan())

    def test_unedited_template_fails(self):
        m = self.runner()
        self.assertEqual(m.MODE, "fast")
        rc, out = self.run_cmd(m, "plan")                        # fast: placeholders are errors, method rules are warnings
        self.assertEqual(rc, 1)
        errors, warnings = m.plan_report()
        for needle in ("PREFIX", "TITLE is still the template placeholder", "C0: placeholder", "C1: placeholder", "H1: placeholder", "TODO placeholders"):
            self.assertIn(needle, "\n".join(errors))
        self.assertNotIn("INTAKE", "\n".join(errors))
        self.assertIn("INTAKE['trigger']", "\n".join(warnings))
        self.assertIn("method warnings", out)
        rc, full = self.run_cmd(m, "plan", "--full")             # full: everything is an error
        m.labcore.core._FORCE_FULL[0] = False
        self.assertEqual(rc, 1)
        self.assertIn("INTAKE['trigger']", full.split("method warnings")[0])
        self.assertGreater(len(m.plan_report()[0]), 0)
        rc, out = self.run_cmd(m, "C0")
        self.assertEqual(rc, 1)
        self.assertIn("refused", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results", "state.json")))
        rc, out = self.run_cmd(m, "C0", "--force-plan")          # a reserved prefix cannot be forced
        self.assertEqual(rc, 1)
        self.assertIn("reserved", out)
        # even forced with a valid prefix, the placeholder control cannot pass: its values are not measured
        m.PREFIX = "zz9"
        self.run_cmd(m, "C0", "--force-plan")
        st = m.load_state()
        self.assertEqual(m.get_step(st, "C0")["verdict"]["level"], "warn")
        self.assertTrue(st["meta"]["plan_override"])
        self.assertIn("--force-plan", open(m.REPORT_FILE).read())

    def test_good_plan_passes(self):
        self.assertEqual(self.runner(World()).check_plan(), [])

    def test_not_discriminating(self):
        m = self.runner(World())
        m.STEP_DEFS["C1"]["predicts"]["H2"] = "0 of 5 ARRIVE."
        self.assertIn("C1: not discriminating", self.problems(m))

    def test_single_prediction_is_not_discriminating(self):
        m = self.runner(World())
        del m.STEP_DEFS["C3"]["predicts"]["H1"], m.STEP_DEFS["C3"]["refutes_if"]["H1"]
        self.assertIn("C3: not discriminating", self.problems(m))

    def test_compound_change(self):
        m = self.runner(World())
        m.STEP_DEFS["C1"]["changes"] = ["filter", "version"]
        self.assertIn("C1: compound change (filter, version)", self.problems(m))
        m.STEP_DEFS["C1"]["changes"] = []
        self.assertIn("C1: list the ONE variable", self.problems(m))

    def test_no_reversal_for_a_cause(self):
        m = self.runner(World())
        del m.STEP_DEFS["C4"]
        m.STEP_ORDER.remove("C4")
        p = self.problems(m)
        self.assertIn("H2: claims a cause but no reversal step tests it", p)
        self.assertNotIn("H1: claims a cause", p)
        m.HYPOTHESES["H2"]["claims_cause"] = False
        self.assertNotIn("H2: claims a cause", self.problems(m))

    def test_control_without_failing_check(self):
        m = self.runner(World())
        del m.STEP_DEFS["C0"]["negative_check"]
        self.assertIn("C0: a control with no check that can fail", self.problems(m))

    def test_missing_predicts_or_refutes(self):
        m = self.runner(World())
        del m.STEP_DEFS["C1"]["refutes_if"]["H2"]
        self.assertIn("C1: H2 has no `refutes_if`", self.problems(m))
        m.STEP_DEFS["C3"]["predicts"], m.STEP_DEFS["C3"]["refutes_if"] = {}, {}
        self.assertIn("C3: no hypothesis predicts anything", self.problems(m))

    def test_hardcoded_check_in_step_function(self):
        m = self.runner(World())

        def C0(st):
            s = m.Step(st, "C0")
            s.check("works", True, "x")
            s.done("ok", "fine")
        m.STEP_FUNCS["C0"] = C0
        p = self.problems(m)
        self.assertIn("C0: the step function passes a literal True or False", p)
        self.assertIn("C0: the step function never calls s.negative_check", p)

    def test_first_scenario_must_be_control_and_single_hypothesis(self):
        m = self.runner(World())
        m.STEP_ORDER.remove("C0")
        self.assertIn("the first scenario must be a control", self.problems(m))
        del m.HYPOTHESES["H2"]
        self.assertIn("Fewer than two competing hypotheses", self.problems(m))

    def test_prefix_taken_by_another_lab(self):
        m = self.runner(World())
        m.tools.registry_update("/some/other/lab", prefix="zz9", case="1")
        self.assertIn("already used by another lab", self.problems(m))
        m.tools.registry_update("/some/other/lab", torn_down="2026-01-01")
        self.assertEqual(m.check_plan(), [])


class LeakAndDrafts(Base):
    def test_leak_scan_patterns(self):
        m = self.runner()
        ctx = m.leaks.context("customer", prefix="zz9", secrets=["s3cretlab"], names=["Jane Roe"])
        files = {"a.txt": "ok line\npassword is s3cretlab\nhost zz9-es:9200\nsee https://github.com/example-org/sdh-example/issues/1\n"
                          "ask jane roe\nmail someone@corp.example.net\nhttps://intranet.example.net/knowledge/x\n" + "/Us" + "ers/someone/lab\n",
                 "clean.txt": "See https://www.elastic.co/guide/en/elasticsearch/reference/8.19/ingest.html and zz90 units.\n"}
        hits = m.leaks.scan(files, ctx)
        self.assertFalse([h for h in hits if h["file"] == "clean.txt"], hits)
        for line, label in ((2, "lab password or secret (clear text)"), (3, "lab container prefix"), (4, "URL host not on the allow list"), (5, "listed name"),
                            (6, "e-mail address"), (7, "URL host not on the allow list"), (8, "local path")):
            self.assertTrue(any(h["line"] == line and label in h["rule"] for h in hits), (line, label, hits))
        self.assertFalse(any(h["line"] == 1 for h in hits))
        for h, line in zip(hits, m.leaks.hit_lines(hits)):               # the message: file, line, rule, and a masked excerpt
            self.assertRegex(line, r"^a\.txt:\d+: .+: .{1,4}\*\*\* \(\d+ characters\)$")
        self.assertNotIn("s3cretlab", "\n".join(m.leaks.hit_lines(hits)))
        with self.assertRaises(ValueError):
            m.leaks.context("everyone")

    def test_package_fails_on_leak(self):
        m = self.runner(World())
        m.LEAK_NAMES = ["Jane Roe"]
        self.full(m)
        self.summarize(m, facts=["Jane Roe confirmed it in sdh-example."])
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertIn("listed name (colleague, handle or customer): Jane*** (8 characters)", out)
        self.assertIn("internal reference", out)
        self.assertFalse([f for f in os.listdir(self.lab) if f.startswith("bundle-")])
        self.summarize(m)
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertIn("READ THIS FIRST", out)

    def test_handoff_follows_the_evidence_tier(self):
        """What was `drafts`: nothing is written for a customer without the customer block, and the block may only use
        the words its evidence tier allows."""
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0", "C1")                 # symptom seen once, no reversal yet: a lead
        _, ev = self.ev(m)
        self.assertEqual(ev["hyp"]["H1"]["label"], "observed once")
        rc, out = self.run_cmd(m, "drafts")               # the old name still works
        self.assertEqual(rc, 1)
        self.assertEqual(os.listdir(os.path.join(self.lab, "drafts")), ["findings.md"])
        self.summarize(m, verdict="We confirmed that the drop filter causes this.")
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("the evidence tier is \"once\" and the customer block says 'causes', 'confirmed'", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "drafts", "reply.md")))
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        once = self.draft("reply.md")
        self.assertIn("I have seen this in one test on Fake component 1.2.3 so far", once)
        self.assertIn("please treat it as a lead and not as an answer", once)
        self.run_cmd(m, "C2", "C2")                         # reversal replicated: H1 becomes strong, H2 still observed once
        st, ev = self.ev(m)
        self.assertEqual([c["id"] for c in m.tools.strong_conclusions(st, ev, customer_facing=True)], ["H1"])
        self.assertEqual(self.run_cmd(m, "handoff")[0], 0)
        findings = self.draft("findings.md")
        self.assertIn("H1: The only explanation tested that fits (not shown to be the cause) (reproduced 2 times): The drop filter removes the events.", findings)
        self.assertIn("[not publishable as the cause: the reversal is not confirmed]", kb_block(findings))
        self.assertNotIn("newer version", kb_block(findings))
        self.assertNotEqual(once.split("\n\n")[1], self.draft("reply.md").split("\n\n")[1])       # another tier, another opening
        # a draft from an earlier state does not stay behind looking current
        st = m.load_state()
        m.write_summary(st, ["s"], ["n"], ["l"], customer={})
        rc, out = self.run_cmd(m, "handoff")
        self.assertIn("an earlier drafts/reply.md no longer matches the lab", out)
        self.assertEqual(rc, 1)
        self.assertEqual(sorted(os.listdir(os.path.join(self.lab, "drafts"))), ["findings.md", "reply.md.stale"])


class Fidelity(Base):
    def bundle(self):
        d = os.path.join(self.tmp, "diag", "api-diagnostics-20260101")
        os.makedirs(d)
        w = lambda name, obj: json.dump(obj, open(os.path.join(d, name), "w"))
        w("version.json", {"version": {"number": "9.5.3"}})
        w("nodes.json", {"nodes": {"a": {"version": "9.5.3", "plugins": [{"name": "repository-s3", "version": "9.5.3"}],
                                         "settings": {"ingest": {"geoip": {"downloader": {"enabled": "false"}}}, "path": {"data": "/x"}}},
                                   "b": {"version": "9.5.3", "plugins": [], "settings": {}}}})
        w("licenses.json", {"license": {"type": "enterprise", "status": "active"}})
        w("cluster_settings.json", {"persistent": {"action": {"auto_create_index": "false"}}, "transient": {}})
        w("pipelines.json", {"logs-nginx": {"processors": [{"set": {}}, {"enrich": {}}]}, "other": {"processors": []}})
        w("index_templates.json", {"index_templates": [{"name": "logs-nginx", "index_template": {"priority": 200}}]})
        return d

    def live(self, path):
        data = {"/": {"version": {"number": "9.5.4"}},
                "/_nodes": {"nodes": {"x": {"version": "9.5.4", "plugins": [], "settings": {"ingest": {"geoip": {"downloader": {"enabled": "true"}}}}}}},
                "/_license": {"license": {"type": "trial", "status": "active"}},
                "/_cluster/settings": {"persistent": {"action": {"auto_create_index": "false"}}, "transient": {}},
                "/_ingest/pipeline": {"logs-nginx": {"processors": [{"set": {}}], "created_date_millis": 5}, "lab-only": {"processors": []}},
                "/_index_template": {"index_templates": [{"name": "logs-nginx", "index_template": {"priority": 200}}]}}
        key = path.split("?")[0]
        return (200, data[key]) if key in data else (404, {})

    def test_table_and_report(self):
        m = self.runner(World())
        m.FIDELITY_FOCUS = ["pipeline:logs-nginx*", "index_template:logs-*", "node_setting:ingest.*"]
        st = m.load_state()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m.run_fidelity(st, self.bundle(), es_get=self.live)
        self.assertEqual(rc, 0, out.getvalue())
        rows = {r["key"]: r for r in m.load_state()["fidelity"]["rows"]}
        self.assertEqual((rows["version:elasticsearch"]["customer"], rows["version:elasticsearch"]["lab"], rows["version:elasticsearch"]["state"]),
                         ("9.5.3", "9.5.4", "different"))
        self.assertEqual(rows["plugin:repository-s3"]["state"], "customer_only")
        self.assertEqual(rows["license:type"]["state"], "different")
        self.assertEqual(rows["setting:action.auto_create_index"]["state"], "same")
        self.assertEqual(rows["pipeline:logs-nginx"]["state"], "different")
        self.assertEqual(rows["index_template:logs-nginx"]["state"], "same")
        self.assertEqual(rows["node_setting:ingest.geoip.downloader.enabled"]["state"], "different")
        self.assertEqual(rows["topology:nodes"]["customer"], "2")
        self.assertNotIn("pipeline:other", rows)                      # not in focus: counted, not listed
        self.assertNotIn("node_setting:path.data", rows)
        self.assertEqual(rows["pipeline: not compared (not in focus)"]["customer"], "1 defined")
        vm = self.vm(m)
        states = {r["key"]: r["state"] for r in vm["fidelity"]["rows"]}
        self.assertEqual((states["Elasticsearch version"], vm["fidelity"]["source"]), ("different", "api-diagnostics-20260101"))
        self.assertIn("customer_only", states.values())
        self.assertIn("differences", [h for h in vm["hypotheses"] if h["id"] == "HC"][0]["evidence"])      # shown on the HC line
        self.assertNotIn(self.tmp, open(m.REPORT_FILE).read())         # only the folder name, not the path

    def test_volatile_dates_do_not_make_a_difference(self):
        m = self.runner()
        a = m.tools._es_facts(lambda k: {"p": {"processors": [], "created_date_millis": 1}} if k == "pipelines" else None, [])
        b = m.tools._es_facts(lambda k: {"p": {"processors": [], "created_date_millis": 2}} if k == "pipelines" else None, [])
        self.assertEqual(a, b)

    def test_huge_file_is_skipped_not_loaded(self):
        m = self.runner()
        d = self.bundle()
        m.tools.MAX_JSON_MB = 0.00001
        facts, notes = m.tools.read_diagnostic(d)
        self.assertEqual(facts, {})
        self.assertTrue(any("nodes.json: skipped" in n for n in notes), notes)

    def test_lab_down_or_empty_folder(self):
        m = self.runner(World())
        st = m.load_state()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.run_fidelity(st, self.bundle(), es_get=lambda p: (0, {"error": "refused"})), 2)
            self.assertEqual(m.run_fidelity(st, os.path.join(self.tmp, "skill"), es_get=self.live), 2)
        self.assertNotIn("fidelity", st)


class FakeDocker:
    """Stands in for stack_helpers._run. Knows a few containers, some of which belong to other work."""

    def __init__(self, names=("zz9-es", "zz9-kib", "zz9x-es", "kind-control-plane", "nfs-server"), arch="arm64", manifest=None):
        self.names, self.arch, self.manifest, self.calls = list(names), arch, manifest, []
        self.info = {"OperatingSystem": "Docker Desktop", "ServerVersion": "29.1.0", "Architecture": "aarch64", "MemTotal": 8 * 2 ** 30, "NCPU": 6}
        self.arch_server, self.run_fails = "arm64", ""

    def __call__(self, args, timeout=600):
        self.calls.append(args)
        a = args[1:]
        if a[0] == "ps":
            return 0, "".join(f"{n}\tUp 1 hour\n" for n in self.names) if "{{.Names}}\t{{.Status}}" in a else "\n".join(self.names) + "\n"
        if a[:2] == ["image", "inspect"]:
            return (0, self.arch + "\n") if self.arch else (1, "No such image")
        if a[:2] == ["manifest", "inspect"]:
            return (0, json.dumps(self.manifest)) if self.manifest else (1, "no such manifest")
        if a[:2] == ["network", "inspect"]:
            return 1, "not found"
        if a[0] == "rm":
            if a[-1] in self.names:
                self.names.remove(a[-1])
            return 0, ""
        if a[0] == "exec":
            return 0, "Binary: 9.5.4 (build: abc at 2026-01-01)\n"
        if a[0] == "info":
            return (0, json.dumps(self.info) + "\n") if self.info else (1, "Cannot connect to the Docker daemon")
        if a[0] == "version":
            return 0, self.arch_server + "\n"
        if a[0] == "run" and self.run_fails:
            return 125, "f" * 64 + "\ndocker: Error response from daemon: " + self.run_fails
        return 0, "ok\n"

    def did(self, *words):
        return [c for c in self.calls if list(c[1:1 + len(words)]) == list(words)]


class StackHelpers(Base):
    def stack(self, **kw):
        s = self.runner().stack
        s._run = FakeDocker(**kw)
        s._sleep = lambda x: s.slept.append(x)
        s._port_free = lambda port: True
        s.slept = []
        s.host_arch = lambda: "arm64"
        return s

    def test_prefix_rules(self):
        s = self.stack()
        for bad in ("", "kind", "kindx", "nfs", "k8s", "lab", "L3", "a", "has-dash", "worker", "control", None, "x" * 13):
            with self.assertRaises(ValueError, msg=repr(bad)):
                s.check_prefix(bad)
        self.assertEqual(s.check_prefix("l6"), "l6")
        for foreign in ("kind-control-plane", "nfs-server", "k8s-api-proxy", "worker-1", "control-plane", "zz9x-es", "zz9", "xzz9-es"):
            self.assertFalse(s.owns("zz9", foreign))
            with self.assertRaises(PermissionError):
                s.guard("zz9", foreign)
        self.assertEqual(s.guard("zz9", "zz9-es"), "zz9-es")

    def test_teardown_touches_only_the_prefix(self):
        s = self.stack()
        self.assertEqual(s.teardown("zz9", dry_run=True), ["zz9-es", "zz9-kib"])
        self.assertFalse(s._run.did("rm"))
        self.assertEqual(s.teardown("zz9"), ["zz9-es", "zz9-kib"])
        self.assertEqual(sorted(c[-1] for c in s._run.did("rm")), ["zz9-es", "zz9-kib"])
        self.assertEqual([c[-1] for c in s._run.did("network", "rm")], ["zz9-net"])
        self.assertEqual(s._run.names, ["zz9x-es", "kind-control-plane", "nfs-server"])
        with self.assertRaises(ValueError):
            s.teardown("kind")

    def test_start_elasticsearch_command(self):
        s = self.stack(names=())
        name, shown = s.start_elasticsearch("zz9", "9.5.4", 19222, "s3cretlab", heap="1g")
        run = s._run.did("run")[0]
        self.assertEqual(name, "zz9-es")
        for part in ("--name", "zz9-es", "--network", "zz9-net", "linux/arm64", "127.0.0.1:19222:9200", "discovery.type=single-node",
                     "ELASTIC_PASSWORD=s3cretlab", "xpack.license.self_generated.type=trial", "ES_JAVA_OPTS=-Xms1g -Xmx1g",
                     "docker.elastic.co/elasticsearch/elasticsearch:9.5.4"):
            self.assertIn(part, run)
        self.assertTrue(s._run.did("network", "create"))
        self.assertNotIn("s3cretlab", shown)
        self.assertIn("ELASTIC_PASSWORD=<hidden>", shown)

    def test_start_refuses_existing_and_wrong_arch(self):
        s = self.stack()
        with self.assertRaises(RuntimeError) as e:
            s.start_elasticsearch("zz9", "9.5.4", 19222, "pw")
        self.assertIn("already exists", str(e.exception))
        s = self.stack(names=(), arch="amd64")
        with self.assertRaises(RuntimeError) as e:
            s.start_kibana("zz9", "9.5.4", 15601, "pw")
        self.assertIn("cannot run on this machine", str(e.exception))
        self.assertFalse(s._run.did("run"))
        s = self.stack(names=(), arch=None, manifest={"manifests": [{"platform": {"architecture": "amd64"}}, {"platform": {"architecture": "arm64"}}]})
        self.assertEqual(s.image_archs("x"), ["amd64", "arm64"])
        s = self.stack(names=(), arch=None)
        with self.assertRaises(RuntimeError) as e:
            s.require_arch("docker.elastic.co/logstash/logstash:0.0.0")
        self.assertIn("image not found", str(e.exception))

    def test_other_components_commands(self):
        s = self.stack(names=())
        s.start_kibana("zz9", "9.5.4", 15601, "pw")
        s.start_fleet_server("zz9", "9.5.4", 18220, "tok", "pol")
        s.start_agent("zz9", "9.5.4", "enroll")
        s.start_logstash("zz9", "9.5.4", "/lab/conf/c1.conf", 19600, ports={15044: 5044})
        kib, fs, ag, ls = s._run.did("run")
        self.assertIn("ELASTICSEARCH_HOSTS=http://zz9-es:9200", kib)
        self.assertIn("ELASTICSEARCH_USERNAME=kibana_system", kib)
        self.assertEqual(len([x for x in kib if "ENCRYPTIONKEY=" in x and len(x.split("=", 1)[1]) >= 32]), 3)
        for part in ("zz9-fleet", "FLEET_SERVER_ENABLE=1", "FLEET_SERVER_ELASTICSEARCH_HOST=http://zz9-es:9200", "FLEET_SERVER_SERVICE_TOKEN=tok",
                     "FLEET_SERVER_POLICY_ID=pol", "FLEET_SERVER_INSECURE_HTTP=1", "127.0.0.1:18220:8220", "docker.elastic.co/elastic-agent/elastic-agent:9.5.4"):
            self.assertIn(part, fs)
        for part in ("zz9-agent", "FLEET_ENROLL=1", "FLEET_URL=http://zz9-fleet:8220", "FLEET_ENROLLMENT_TOKEN=enroll", "FLEET_INSECURE=1"):
            self.assertIn(part, ag)
        for part in ("zz9-ls", "/lab/conf/c1.conf:/usr/share/logstash/pipeline/logstash.conf:ro", "127.0.0.1:19600:9600", "127.0.0.1:15044:5044",
                     "XPACK_MONITORING_ENABLED=false", "docker.elastic.co/logstash/logstash:9.5.4"):
            self.assertIn(part, ls)

    def test_waits_and_versions(self):
        s = self.stack()
        seen = []

        def http(method, url, body=None, headers=None, user=None, password=None, timeout=30):
            seen.append((method, url, body, headers))
            n = len([x for x in seen if x[1] == url])
            if url.endswith("/_cluster/health?wait_for_status=yellow&timeout=5s"):
                return (200, {}) if n >= 3 else (0, {"error": "refused"})
            if url == "http://es/":
                return 200, {"version": {"number": "9.5.4"}}
            if url == "http://kib/api/status":
                return 200, {"status": {"overall": {"level": "available" if n >= 2 else "unavailable"}}, "version": {"number": "9.5.5"}}
            if url == "http://ls/":
                return 200, {"status": "green", "version": "9.5.6"}
            if url == "http://fs/api/status":
                return 200, {"name": "fleet-server", "status": "HEALTHY"}
            if "/api/fleet/agents" in url:
                return 200, {"items": [{"id": "a1", "status": "online"}]}
            if url.endswith("/api/fleet/service_tokens"):
                return 200, {"value": "svc-token"}
            if url.endswith("/api/fleet/enrollment_api_keys"):
                return 200, {"item": {"api_key": "enroll-key"}}
            if "/api/fleet/" in url:
                return 200, {"item": {"id": "id-" + url.rsplit("/", 1)[1]}}
            return 200, {}
        s._http = http
        self.assertEqual(s.wait_elasticsearch("http://es", "pw"), "9.5.4")
        self.assertEqual(len(s.slept), 2)                                   # polled until ready, did not assume
        self.assertEqual(s.wait_kibana("http://kib", "pw"), "9.5.5")
        self.assertEqual(s.wait_logstash("http://ls", settle=10), "9.5.6")
        self.assertEqual(s.slept[-1], 10)                                   # the settle time after "green"
        self.assertTrue(s.wait_fleet_server("http://fs"))
        self.assertEqual(s.wait_agent("http://kib", "pw", "pol")["id"], "a1")
        self.assertEqual(s.version("agent", prefix="zz9", suffix="kib"), "9.5.4")
        got = s.fleet_prepare("http://kib", "pw", "http://zz9-fleet:8220")
        self.assertEqual(got, {"policy_id": "id-agent_policies", "service_token": "svc-token", "host_id": "id-fleet_server_hosts"})
        self.assertEqual(s.agent_policy("http://kib", "pw", "p1"), {"policy_id": "id-agent_policies", "enrollment_token": "enroll-key"})
        kib_calls = [x for x in seen if "/api/fleet/" in x[1]]
        self.assertTrue(all(x[3].get("kbn-xsrf") == "true" for x in kib_calls))
        self.assertTrue(any(x[2] and x[2].get("has_fleet_server") for x in kib_calls))

    def test_wait_times_out_with_a_plain_message(self):
        s = self.stack()
        s._http = lambda *a, **k: (0, {"error": "refused"})
        with self.assertRaises(TimeoutError) as e:
            s.wait_elasticsearch("http://es", "pw", timeout=0)
        self.assertIn("elasticsearch health yellow", str(e.exception))


class RegistryStatusTeardown(Base):
    def test_registry_status_and_teardown(self):
        m = self.runner(World())
        m.stack._run = FakeDocker(names=("kind-control-plane", "nfs-server", "zz9x-es"))
        self.run_cmd(m, "E1")
        m.stack._run = FakeDocker()                                        # the lab's own containers now exist
        reg = json.load(open(self.env["LAB_REGISTRY"]))["labs"]
        self.assertEqual(reg[self.lab]["prefix"], "zz9")
        rc, out = self.run_cmd(m, "status")
        self.assertEqual(rc, 0)
        self.assertIn("zz9-es [Up 1 hour]", out)
        self.assertIn("steps: 1 of 6 done", out)
        self.assertIn("other containers, not registered and never touched", out)
        self.assertIn("kind-", out)
        self.assertIn("nfs-", out)
        rc, out = self.run_cmd(m, "teardown")                              # dry run by default
        self.assertIn("nothing removed", out)
        self.assertFalse(m.stack._run.did("rm"))
        rc, out = self.run_cmd(m, "teardown", "--yes")
        self.assertEqual(sorted(c[-1] for c in m.stack._run.did("rm")), ["zz9-es", "zz9-kib"])
        self.assertEqual(m.stack._run.names, ["zz9x-es", "kind-control-plane", "nfs-server"])
        self.assertTrue(json.load(open(self.env["LAB_REGISTRY"]))["labs"][self.lab]["torn_down"])
        self.assertIn("torn down", self.run_cmd(m, "status")[1])

    def test_prefix_with_foreign_containers_is_never_claimed(self):
        """A new lab that picks a prefix whose containers already exist (an older lab) must not run, nor tear down."""
        m = self.runner(World())
        m.stack._run = FakeDocker()                                        # zz9-es and zz9-kib exist, this lab never made them
        rc, out = self.run_cmd(m, "all")
        self.assertEqual(rc, 1)
        self.assertIn("already has containers that this lab did not create", out)
        self.assertFalse(os.path.exists(self.env["LAB_REGISTRY"]))
        rc, out = self.run_cmd(m, "teardown", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("never registered the prefix", out)
        self.assertFalse(m.stack._run.did("rm"))
        self.assertEqual(self.run_cmd(m, "E1", "--adopt-prefix")[0], 0)     # explicit adoption is the only way in
        self.assertEqual(self.run_cmd(m, "teardown")[0], 0)

    def test_teardown_refused_for_placeholder_prefix(self):
        m = self.runner()
        m.stack._run = FakeDocker()
        rc, out = self.run_cmd(m, "teardown", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("teardown refused", out)
        self.assertFalse(m.stack._run.did("rm"))

    def test_status_when_docker_is_down(self):
        m = self.runner(World())
        m.stack._run = lambda args, timeout=600: (1, "Cannot connect to the Docker daemon")
        rc, out = self.run_cmd(m, "status")
        self.assertEqual(rc, 0)
        self.assertIn("Docker does not answer", out)


class Method(Base):
    """The four rules taken from references/scientific-basis.md, recommendations 1 to 4."""

    def test_zero_failures_bound(self):
        m = self.runner(World())
        self.assertAlmostEqual(m.zero_bound(10), 1 - 0.05 ** 0.1)
        self.assertEqual([round(100 * m.zero_bound(n)) for n in (10, 20, 30, 100)], [26, 14, 10, 3])
        self.assertEqual([m.runs_needed(p) for p in (0.3, 0.2, 0.1, 0.05, 1, 0, None)], [9, 14, 29, 59, 1, None, None])
        self.assertEqual(m.runs_needed(m.zero_bound(10)), 10)
        self.assertEqual(m.rate_line(0, 10), "0 of 10 runs: a true rate of up to 26% is not ruled out (95%)")
        self.assertIn("to rule out a rate of 10% it takes 29 clean runs (not reached)", m.rate_line(0, 10, 0.1))
        self.assertNotIn("not reached", m.rate_line(0, 30, 0.1))
        self.assertIn("6 of 10 runs (60%)", m.rate_line(6, 10))
        rc, out = self.run_cmd(m, "bound", "10", "0.1")
        self.assertEqual(rc, 0)
        self.assertIn("up to 26%", out)
        self.assertIn("29 clean runs", out)
        self.assertEqual(self.run_cmd(m, "bound")[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results")))          # bound and seed write nothing

        def C1(st):                                                                   # a rate recorded on the step reaches the report
            s = m.Step(st, "C1")
            k = m.repeat(10, lambda: False, step=s, label="symptom with the filter", target=0.3)
            s.judge_by("H1", k > 0)
            s.done("ok", "ran", result=True)
        m.STEP_FUNCS["C1"] = C1
        rc, out = self.run_cmd(m, "E1", "C0", "C1")
        self.assertIn("symptom with the filter: 0 of 10 runs", out)
        vm = self.vm(m)
        self.assertIn("to rule out a rate of 30% it takes 9 clean runs", texts(vm))
        self.assertEqual(self.ev(m)[1]["hyp"]["H1"]["bound"],                         # H1 refuted on one run
                         "0 contrary results in 1 independent run: a contrary rate of up to 95% is not ruled out (95% upper bound)")
        self.assertEqual(m.labcore.core.bound_line(3), "0 contrary results in 3 independent runs: a contrary rate of up to 63% is not ruled out (95% upper bound)")
        self.assertIn("1 run without a contrary result cannot rule out a behaviour that happens only sometimes", "\n".join(vm["limits"]))
        self.assertIn("(95% upper bound)", "\n".join(vm["limits"]))
        self.assertEqual(m.deliver.plain_bound(3), "It did not happen in three attempts, which still leaves room for something that happens up to about 63% of the time.")
        for f in ("SKILL.md", "templates/agent_brief.md", "templates/run_lab.py", "templates/labcore/core.py"):
            self.assertFalse("about 10 runs" in open(os.path.join(SKILL, f)).read(), f)

    def test_determinism_before_reversal_label(self):
        m = self.runner(World())
        self.assertEqual((m.MIN_RUNS, m.MIN_CYCLES), (3, 2))
        self.assertIn("judgment call", open(os.path.join(self.lab, "labcore", "core.py")).read())
        self.run_cmd(m, "E1", "C0", "C1", "C2")
        ev = self.ev(m)[1]
        self.assertEqual((ev["hyp"]["H1"]["label"], ev["hyp"]["H1"]["strong"], ev["hyp"]["H1"]["reversal"]), ("observed once", False, False))
        self.assertIn("determinism is not shown", ev["outcome"])
        self.run_cmd(m, "C1", "C1", "C2")                     # symptom 3 and reversal 2, but the control ran once
        self.assertEqual(self.ev(m)[1]["hyp"]["H1"]["label"], "reproduced 3 times")
        self.run_cmd(m, "C0", "C0")
        ev = self.ev(m)[1]
        self.assertEqual(ev["hyp"]["H1"]["label"], "reproduced with reversal")
        self.assertIn("independent runs: control 3 (3 needed), C1 3 (3 needed), C2 2 (2 needed)", ev["outcome"])
        self.assertIn("a contrary rate of up to 78% is not ruled out", ev["hyp"]["H1"]["bound"])     # its least-run scenario: 2 runs
        # mixed runs: never the label, whatever the number of runs
        m = self.runner(World("filter", flaky=True), lab=self.lab)
        shutil.rmtree(os.path.join(self.lab, "results"))
        self.run_cmd(m, "E1", "C0", "C0", "C0", "C1", "C1", "C1", "C2", "C2")
        ev = self.ev(m)[1]
        self.assertEqual(ev["cells"][("C1", "H1")], "mixed")
        self.assertEqual((ev["hyp"]["H1"]["status"], ev["hyp"]["H1"]["reversal"], ev["hyp"]["H1"]["strong"]), ("inconclusive", False, False))
        self.assertTrue(ev["outcome"].startswith("Inconclusive"), ev["outcome"])
        self.assertEqual(self.run_cmd(m, "drafts")[0], 1)

    def test_did_not_reproduce_is_missing_information(self):
        w = World("version")                                  # the filter is not the cause here: C1 shows no symptom
        m = self.runner(w)
        m.INTAKE["platform"] = "unknown: asked the customer"
        self.assertEqual(m.check_plan(), [])
        m.INTAKE["trigger"] = ""
        self.assertIn("INTAKE['trigger']", "\n".join(m.check_plan()))
        m.INTAKE["trigger"] = "five events with the filter on"

        def C1(st):
            s = m.Step(st, "C1")
            n = w.arrived(True)
            s.saw(f"{n} of 5 arrived")
            if n == 5:
                s.not_reproduced("no symptom with the filter on")
            s.judge_by("H1", n == 0)
            s.judge_by("H2", n == 5)
            s.done("ok", "ran", result=n == 5)
        m.STEP_FUNCS["C1"] = C1
        self.run_cmd(m, "E1", "C0", "C1", "C1")
        st, ev = self.ev(m)
        self.assertEqual(ev["cells"][("C1", "H1")], "not_reproduced")
        self.assertEqual({ev["hyp"][h]["status"] for h in ("H1", "H2", "HL")}, {"inconclusive"})          # H1 is NOT refuted
        self.assertFalse(any(e["strong"] for e in ev["hyp"].values()))
        self.assertIn("missing information first, not a refutation", ev["outcome"])
        self.assertIn("unknown: the platform", ev["outcome"])
        vm = self.vm(m)
        h1 = [h for h in vm["hypotheses"] if h["id"] == "H1"][0]
        self.assertTrue(h1["evidence"].startswith("Not reproduced: the symptom did not appear, so this explanation was not tested."), h1["evidence"])
        self.assertEqual((vm["verdict"]["state"], vm["verdict"]["tell"], h1["reply"]), ("inconclusive", [], False))
        self.assertIn("Not confirmed by the customer yet: the platform", texts(vm))
        st = m.load_state()
        m.write_summary(st, ["The lab could not make the events disappear."], ["Ask for the pipeline."], ["l"], customer=dict(
            name="Dana", verdict="I could not make the events disappear in our test yet.", look_for="The output shows the condition of the drop filter.",
            asks=[dict(ask="Could you send the section of your pipeline that holds the drop filter?", why="My copy may differ from yours.")], links={"drop filter": DOC}))
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertIn("evidence tier: not_reproduced", out)
        self.assertIn("not asked in this draft (two asks at most): Could you tell me where this runs", out)
        reply = self.draft("reply.md")
        self.assertIn("I ran it twice on Fake component 1.2.3 and the problem did not appear. That does not rule anything out on your side.", reply)
        self.assertIn("It did not happen in two attempts, which still leaves room for something that happens up to about 78% of the time.", reply)
        self.assertIn("Two things would close that gap. Could you send the section of your pipeline that holds the [drop filter](", reply)
        self.assertIn("Send the pipeline stats.", reply)
        self.assertFalse(re.search(r"^\s*[-*] ", reply, re.M))                                 # prose, no bullet, no bare intake label
        self.assertNotIn("the platform", reply)
        self.assertNotIn("ruled out", reply.lower())
        self.assertLess(reply.index("does not"), reply.index("rule anything out"))
        self.assertIn("- none: no conclusion is strong enough to publish yet.", kb_block(self.draft("findings.md")))
        self.assertIn("not reproduced in 2 valid runs: a contrary rate of up to 78% is not ruled out (95% upper bound)", self.draft("findings.md"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.lab, "drafts"))), ["findings.md", "reply.md"])
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertIn('the evidence tier is "not_reproduced"', out)
        self.assertIn("s.not_reproduced(", open(os.path.join(TEMPLATES, "run_lab.py")).read().split("def C1(st):")[1].split("def C2(st):")[0])

    def test_seed_and_elimination_wording(self):
        m = self.runner(World())
        ref = os.path.join(self.skill, "references")
        os.makedirs(self.vault)
        with open(os.path.join(self.vault, "lab-index.jsonl"), "w") as f:
            f.write(json.dumps({"case": "0111", "date": "2026-01-02", "question": "Logstash drops events", "outcome": "Settled",
                                "confirmed": ["The drop filter removes the events."], "ruled_out": ["The output rejects them."]}) + "\n")
            f.write(json.dumps({"case": "0222", "date": "2026-01-03", "question": "Kibana alert recovers", "outcome": "Open", "confirmed": [], "ruled_out": []}) + "\n")
        with open(os.path.join(self.vault, "lab-gotchas.md"), "w") as f:
            f.write("# Local\n\n## Case 0333, lab2\n- Logstash keeps the event when the tag is missing.\n")
        with open(os.path.join(ref, "elastic-gotchas.md"), "w") as f:
            f.write("# Facts\n\n## Logstash filters\n- A drop filter leaves no line in the Logstash log.\n- Unrelated line about Fleet.\n<!-- lab:drop start -->\n")
        hits = m.tools.seed_candidates(self.vault, ["logstash", "DROP"], self.skill)
        self.assertEqual({h["text"] for h in hits}, {"A drop filter leaves no line in the Logstash log.", "The drop filter removes the events.", "The output rejects them.",
                                                     "Logstash keeps the event when the tag is missing."})
        self.assertTrue(any(h["source"] == "lab-index, case 0111, 2026-01-02, ruled out" for h in hits))
        self.assertTrue(any(h["source"] == "vault gotchas, Case 0333, lab2" for h in hits))
        self.assertEqual(m.tools.seed_candidates(self.vault, ["kibana"], self.skill)[0]["text"], "Kibana alert recovers: Open")
        self.assertEqual(m.tools.seed_candidates(self.vault, ["zzz"], self.skill), [])
        shutil.rmtree(ref)
        shutil.rmtree(self.vault)
        self.assertEqual(m.tools.seed_candidates(self.vault, ["logstash"], self.skill), [])
        os.makedirs(ref)
        rc, out = self.run_cmd(m, "seed", "nothing-matches")
        self.assertEqual(rc, 0)
        self.assertIn("0 leads", out)
        self.assertIn("candidate hypothesis", out)
        self.assertFalse(os.path.exists(self.vault))                                   # seed writes nothing
        del m.HYPOTHESES["H2"]["source"]
        self.assertIn("H2: no `source`", "\n".join(m.check_plan()))
        m.HYPOTHESES["H2"]["source"] = "lab-index, case 0111"
        # a survivor without its own confirmed reversal is "the only one tested that fits", never "the cause"
        self.run_cmd(m, "E1", "C0", "C1", "C2", "C2")
        st, ev = self.ev(m)
        self.assertTrue(ev["hyp"]["H1"]["elimination"])
        self.assertIn("the only one tested that fits", ev["outcome"])
        self.assertIn("It is the only one tested that fits; not shown to be the cause", texts(self.vm(m)))
        self.summarize(m, verdict="The drop filter is the cause of the missing events.")
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("the evidence tier is \"repeated\" and the customer block says 'the cause'", out)
        self.summarize(m)
        self.assertEqual(self.run_cmd(m, "handoff")[0], 0)
        reply, findings = self.draft("reply.md"), self.draft("findings.md")
        self.assertIn("of the explanations I tested it is the only one that fits", reply)
        self.assertIn("so please read it as the explanation that fits so far", reply)
        self.assertNotIn("stopped both times", reply)
        self.assertIn("[not publishable as the cause: the reversal is not confirmed]", kb_block(findings))
        self.run_cmd(m, "C3", "C4", "C0", "C0", "C1", "C1")
        st, ev = self.ev(m)
        self.assertFalse(ev["hyp"]["H1"]["elimination"])
        self.assertNotIn("not shown to be the cause", texts(self.vm(m)))
        self.summarize(m, verdict="The drop filter is the cause of the missing events.")       # at this tier the word is allowed
        self.assertEqual(self.run_cmd(m, "handoff")[0], 0)
        self.assertIn("is the cause of the missing events. In our test on Fake component 1.2.3 this happened three times out of three, and it stopped both times",
                      self.draft("reply.md"))
        self.assertIn("H1: Confirmed (reproduced with reversal)", self.draft("findings.md"))


def simple_lab(m, hypotheses, defs, order, funcs, mode="fast"):
    """A small lab for the fast/full tests. funcs: {step id: function(s) -> None} run inside a Step."""
    m.MODE, m.CASE, m.PREFIX, m.TITLE = mode, "01234567", "zz9", "Case 01234567 - a small lab"
    m.INTAKE = dict(versions="1.2.3", trigger="t", config="c", platform="p")
    m.HYPOTHESES, m.STEP_DEFS, m.STEP_ORDER = hypotheses, defs, order

    def wrap(sid, fn):
        def run(st):
            s = m.Step(st, sid)
            fn(s)
        return run
    m.STEP_FUNCS.clear()
    m.STEP_FUNCS.update({sid: wrap(sid, fn) for sid, fn in funcs.items()})


SC = dict(group="Scenarios", what="w")
ENV = dict(group="Environment", title="env", what="fake")


def env_ok(s):
    s.st["meta"]["env"]["Fake component"] = "1.2.3"
    s.done("ok", "up")


def control(s, tag="c0"):
    s.reset("clean")
    s.evidence("count", f"{tag} 5 of 5 {time.time()}")
    s.check("works", True)
    s.negative_check("bad input caught", True)
    if "HL" in s.st["meta"]["hypotheses"]:
        s.judge_by("HL", False)
    s.verdict_from_checks("ok", "differs", result=True)


class SplitAndScaffold(Base):
    def test_template_is_small_and_versions_agree(self):
        text = open(os.path.join(TEMPLATES, "run_lab.py")).read()
        self.assertLessEqual(len(text.splitlines()), 175)
        self.assertLess(len(text.encode()), 13000)                     # the file an agent must read to write a lab
        m = self.runner()
        front = open(os.path.join(SKILL, "SKILL.md")).read().split("---")[1]
        self.assertTrue(f"version: {m.labcore.SKILL_VERSION}" in front, "SKILL.md version differs from labcore.SKILL_VERSION")
        for name in ("Step", "es", "http", "sh", "wait_for", "repeat", "bisect_changes", "stack", "tools", "main", "evaluate", "check_plan", "PASS", "ES_URL"):
            self.assertTrue(hasattr(m, name), name)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "labcore", "__pycache__")))
        self.assertFalse(os.path.exists(os.path.join(TEMPLATES, "lab_runner_template.py")))

    def fake_skill(self):
        """A copy of the skill laid out as an installed skill: <skill>/SKILL.md and <skill>/templates/."""
        sk = os.path.join(self.tmp, "installed", "lab")
        shutil.copytree(TEMPLATES, os.path.join(sk, "templates"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(SKILL, "SKILL.md"), sk)
        os.makedirs(os.path.join(sk, "references"))
        os.environ["LAB_SKILL_DIR"] = sk
        return sk

    def snapshot(self, folder):
        return sorted((os.path.relpath(os.path.join(r, f), folder), os.path.getsize(os.path.join(r, f))) for r, _, fs in os.walk(folder) for f in fs)

    def test_new_scaffolds_a_lab_and_the_skill_folder_is_never_written(self):
        sk = self.fake_skill()
        before = self.snapshot(sk)
        t = self.runner(lab=os.path.join(sk, "templates"))
        t.stack._run = FakeDocker(names=("l1-es", "kind-control-plane"))
        t.stack._port_free = lambda port: port != 19200                # the shared default is busy: it must not be used
        dest = os.path.join(self.tmp, "ws", "01234567-Acme", "lab", "lab1")
        rc, out = self.run_cmd(t, "new", dest, "--case=01234567")
        self.assertEqual(rc, 0, out)
        text = open(os.path.join(dest, "run_lab.py")).read()
        self.assertIn('CASE = "01234567"', text)
        self.assertIn('PREFIX = "l2"', text)                           # l1 has containers
        self.assertIn("PORTS = dict(es=19201, kibana=15601, fleet=18220, logstash=19600)", text)
        for part in ("labcore/core.py", "labcore/commands.py", "conf/.lab-secret", "data", "results"):
            self.assertTrue(os.path.exists(os.path.join(dest, part)), part)
        secret = open(os.path.join(dest, "conf", ".lab-secret")).read().strip()
        self.assertGreaterEqual(len(secret), 20)
        self.assertEqual(oct(os.stat(os.path.join(dest, "conf", ".lab-secret")).st_mode & 0o777), "0o600")
        m = self.runner(lab=dest)
        self.assertEqual((m.PASS, m.PREFIX, m.ES_URL), (secret, "l2", "http://127.0.0.1:19201"))
        reg = json.load(open(self.env["LAB_REGISTRY"]))["labs"][dest]
        self.assertEqual((reg["prefix"], reg["ports"]["es"]), ("l2", 19201))
        self.assertNotIn("title", reg)
        dest2 = os.path.join(self.tmp, "ws", "01234567-Acme", "lab", "lab2")            # a second lab: other prefix, other ports, other password
        self.assertEqual(self.run_cmd(t, "new", dest2)[0], 0)
        m2 = self.runner(lab=dest2)
        self.assertEqual(m2.PREFIX, "l3")
        self.assertNotEqual(m2.PASS, m.PASS)
        self.assertFalse(set(m2.PORTS.values()) & set(m.PORTS.values()))
        self.assertEqual(self.run_cmd(t, "new", dest)[0], 2)                             # never over an existing lab
        self.assertEqual(self.run_cmd(t, "new", os.path.join(sk, "x"))[0], 2)           # never inside the skill
        self.assertEqual(self.run_cmd(t, "new", os.path.join(self.tmp, "y"), "--prefix=l1")[0], 2)
        # the template inside the skill folder refuses everything that writes
        for cmd in (["render"], ["demo"], ["all"], ["status"], ["remember"]):
            rc, out = self.run_cmd(t, *cmd)
            self.assertEqual(rc, 2, cmd)
            self.assertIn("template inside the skill folder", out)
        self.assertEqual(self.run_cmd(t, "seed", "logstash")[0], 0)
        self.assertEqual(self.run_cmd(t, "bound", "10")[0], 0)
        self.assertEqual(self.run_cmd(t, "doctor")[0], 0)
        self.assertEqual(self.snapshot(sk), before)                                      # nothing was written into the skill

    def test_a_lab_without_labcore_says_what_to_do(self):
        shutil.rmtree(os.path.join(self.lab, "labcore"))
        with self.assertRaises(SystemExit) as e:
            self.runner()
        self.assertIn("labcore/ is missing", str(e.exception))


class Reliability(Base):
    def test_unknown_command_or_step_does_nothing_and_exits_2(self):
        m = self.runner(World())
        for argv in (["teardwon", "--yes"], ["E1", "C9"], ["all", "--forse-plan"], ["status", "--nope=1"]):
            rc, out = self.run_cmd(m, *argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("Nothing was done", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results")))
        self.assertFalse(os.path.exists(self.env["LAB_REGISTRY"]))
        rc, out = self.run_cmd(self.runner(), "--help")                                 # help works on an unedited lab
        self.assertEqual(rc, 0)
        self.assertIn("exit codes", out)
        p = subprocess.run([sys.executable, "-I", os.path.join(self.lab, "run_lab.py"), "teardwon"], capture_output=True, text=True, env=dict(os.environ))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_failed_environment_step_stops_all_and_blocks_scenarios(self):
        m = self.runner(World())

        def E1(st):
            m.Step(st, "E1")
            raise RuntimeError("host port 19200 is already in use")
        m.STEP_FUNCS["E1"] = E1
        for argv in (["all"], ["all", "--keep-going"]):
            rc, out = self.run_cmd(m, *argv)
            self.assertEqual(rc, 1)
            self.assertIn("STOPPED: environment step E1 failed", out)
            self.assertIn("already in use", out)
            self.assertIsNone(m.get_step(m.load_state(), "C0"))
        rc, out = self.run_cmd(m, "C0", "C1", "--keep-going")                           # a scenario is refused while its environment is failed
        self.assertEqual(rc, 1)
        self.assertIn("C0 refused: environment step E1 is failed", out)
        self.assertIn("C1 refused", out)
        st, ev = self.ev(m)
        self.assertIsNone(m.get_step(st, "C0"))
        m.STEP_DEFS["C0"]["needs"] = []                                                 # a scenario that does not depend on it may run
        self.assertEqual(self.run_cmd(m, "C0")[0], 0)
        self.assertIn("An environment step failed (E1)", self.ev(m)[1]["outcome"])
        self.assertFalse(any(e["strong"] for e in self.ev(m)[1]["hyp"].values()))

    def test_step_without_done_and_done_fail_are_failures(self):
        m = self.runner(World())
        m.STEP_FUNCS["C1"] = lambda st: m.Step(st, "C1")
        rc, out = self.run_cmd(m, "E1", "C0", "C1")
        self.assertEqual(rc, 1)
        c1 = m.get_step(m.load_state(), "C1")
        self.assertEqual((c1["status"], c1["valid"]), ("failed", False))
        self.assertIn("without calling done()", c1["verdict"]["text"])
        self.assertFalse(m.load_state()["meta"]["running"])

    def test_two_processes_do_not_lose_a_run(self):
        w = World()
        a, b = self.runner(w), self.runner(w, lab=self.lab)
        self.run_cmd(a, "E1", "C0")
        st_a = a.load_state()                                          # process A starts C1 and is still inside it
        s = a.Step(st_a, "C1")
        s.s["pid"] = os.getppid()                                      # a live pid that is not ours
        a.save_state(st_a)
        rc, out = self.run_cmd(b, "C2")                                # process B runs C2 to the end meanwhile
        self.assertEqual(rc, 0, out)
        rc, out = self.run_cmd(b, "C1")                                # and may not run the step A is running
        self.assertEqual(rc, 1)
        self.assertIn("already running in another process", out)
        s.reset("fresh"); s.evidence("x", "0 of 5"); s.judge_by("H1", True); s.done("ok", "ran", result=False)      # A finishes with its old copy of the state
        final = a.load_state()
        self.assertEqual({x["id"]: len(x["runs"]) for x in final["steps"]}, {"E1": 1, "C0": 1, "C1": 1, "C2": 1})
        self.assertEqual(a.get_step(final, "C2")["status"], "done")
        self.assertFalse(final["meta"]["running"])
        self.assertFalse([f for f in os.listdir(os.path.join(self.lab, "results")) if ".tmp" in f])     # temp files were renamed
        self.assertTrue(os.path.exists(os.path.join(self.lab, "results", ".lock")))

    def test_killed_step_is_marked_interrupted(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0")
        st = m.load_state()
        s = m.Step(st, "C1")
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        s.s["pid"] = dead.pid                                          # the process that ran C1 is gone (kill -9, tool timeout)
        m.save_state(st)
        m.labcore.core._CUR[0] = None
        self.assertTrue(m.load_state()["meta"]["running"])
        rc, out = self.run_cmd(m, "status")
        self.assertIn("step C1 was left running and is now marked interrupted", out)
        st, ev = self.ev(m)
        c1 = m.get_step(st, "C1")
        self.assertEqual((c1["status"], c1["valid"], c1["runs"][-1]["interrupted"]), ("interrupted", False, True))
        self.assertFalse(st["meta"]["running"])
        self.assertEqual(ev["cells"][("C1", "H1")], "lab_error")
        self.assertNotIn('http-equiv="refresh"', open(m.REPORT_FILE).read())
        self.assertEqual(self.run_cmd(m, "C1")[0], 0)                  # running it again repairs it
        self.assertEqual(m.get_step(m.load_state(), "C1")["status"], "done")

    def test_step_timeout(self):
        m = self.runner(World())
        m.STEP_DEFS["C1"]["timeout"] = 0.3

        def slow(st):
            m.Step(st, "C1")
            m.wait_for("something that never comes", lambda: False, timeout=30, interval=0.05)
        m.STEP_FUNCS["C1"] = slow
        t0 = time.time()
        rc, out = self.run_cmd(m, "E1", "C0", "C1")
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(rc, 1)
        c1 = m.get_step(m.load_state(), "C1")
        self.assertEqual(c1["status"], "failed")
        self.assertIn("Timed out after", c1["verdict"]["text"])
        self.assertEqual(m.STEP_TIMEOUT, 900)

    def test_heartbeat_during_waits(self):
        s = self.runner().stack
        said, n = [], [0]
        s._say, s._sleep, s.HEARTBEAT = said.append, lambda x: None, 0

        def fn():
            n[0] += 1
            return n[0] >= 4
        self.assertTrue(s.wait_for("kibana available", fn, timeout=30))
        self.assertEqual(len(said), 3)
        self.assertIn("still waiting for kibana available", said[0])
        self.assertIn("of 30 s", said[0])

    def test_damaged_state_file(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0")
        self.run_cmd(m, "C1")                                          # takes the backup before it runs
        path = os.path.join(self.lab, "results", "state.json")
        with open(path, "w") as f:
            f.write('{"meta": {"title": "cut')
        rc, out = self.run_cmd(m, "status")
        self.assertEqual(rc, 0)
        self.assertIn("is damaged", out)
        self.assertIn("steps: 2 of 6 done", out)
        os.remove(path + ".bak")
        with self.assertRaises(SystemExit) as e:
            m.load_state()
        self.assertIn("cannot be read", str(e.exception))
        self.assertIn("Move the file away", str(e.exception))


class Isolation(Base):
    def test_busy_port_is_refused_before_docker_run(self):
        s = self.runner().stack
        s._run, s.host_arch = FakeDocker(names=()), lambda: "arm64"
        s._port_free = lambda port: port != 19200
        waited = []
        s._sleep = waited.append
        with self.assertRaises(RuntimeError) as e:
            s.start_elasticsearch("zz9", "9.5.4", 19200, "pw")
        self.assertIn("host port 19200 is already in use", str(e.exception))
        self.assertFalse(s._run.did("run"))
        self.assertFalse(s._run.did("network", "create"))              # a refused start leaves nothing behind
        self.assertEqual(len(waited), 10)                             # it waited a moment for a just-removed container to release the port
        self.assertEqual(s.free_port(19200), 19201)
        self.assertEqual(s.free_port(19200, taken={19201}), 19202)

    def test_failed_run_leaves_no_container_and_says_why(self):
        s = self.runner().stack
        s._run, s.host_arch, s._port_free = FakeDocker(names=()), lambda: "arm64", lambda port: True
        s._run.run_fails = "driver failed programming external connectivity: Bind for 127.0.0.1:19222 failed: port is already allocated"
        with self.assertRaises(RuntimeError) as e:
            s.start_elasticsearch("zz9", "9.5.4", 19222, "pw")
        self.assertIn("port is already allocated", str(e.exception))
        self.assertNotIn("f" * 64, str(e.exception))
        self.assertEqual([c[-1] for c in s._run.did("rm")], ["zz9-es"])

    def test_password_is_per_lab_and_never_a_shared_default(self):
        m = self.runner()
        self.assertEqual(m.PASS, open(os.path.join(self.lab, "conf", ".lab-secret")).read().strip())
        self.assertGreaterEqual(len(m.PASS), 20)
        self.assertEqual(self.runner(lab=self.lab).PASS, m.PASS)       # stable for the lab
        for root, _, files in os.walk(SKILL):
            for f in files:
                if f.endswith((".py", ".md")) and "tests" not in root:
                    self.assertNotIn("labpass", open(os.path.join(root, f), encoding="utf-8").read(), f)
        self.assertTrue(m.leaks.SECRET_FILE.search(".lab-secret"))
        self.assertIn(m.PASS, m.labcore.commands.lab_secrets())
        s = m.stack
        s._run, s.host_arch = FakeDocker(names=()), lambda: "arm64"
        s.start_kibana("zz9", "9.5.4", 15601, "pw-one")
        s._run.names = []
        s.start_kibana("zz8", "9.5.4", 15602, "pw-two")
        keys = [next(x for x in c if x.startswith("XPACK_SECURITY_ENCRYPTIONKEY=")) for c in s._run.did("run")]
        self.assertNotEqual(keys[0], keys[1])

    def test_host_arch_comes_from_docker(self):
        s = self.runner().stack
        s._run = FakeDocker(names=())
        s._run.arch_server = "amd64"
        self.assertEqual(s.host_arch(), "amd64")
        s._arch.clear()
        s._run = lambda args, timeout=600: (1, "Cannot connect")
        self.assertEqual(s.host_arch(), s.python_arch())


class Portability(Base):
    def test_skill_dir_resolution_and_warning(self):
        m = self.runner()
        core = m.labcore.core
        self.assertEqual(m.SKILL_DIR, self.skill)
        os.environ["LAB_SKILL_DIR"] = os.path.join(self.tmp, "nowhere")
        self.assertEqual(core.resolve_skill_dir(), "")
        del os.environ["LAB_SKILL_DIR"]
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".cursor", "skills", "lab"))
        open(os.path.join(home, ".cursor", "skills", "lab", "SKILL.md"), "w").write("---\nversion: 9.9.9\n---\n")
        old, core.SKILL_HOMES = core.SKILL_HOMES, tuple(os.path.join(home, d, "skills", "lab") for d in (".agents", ".claude", ".cursor"))
        self.addCleanup(setattr, core, "SKILL_HOMES", old)
        self.assertEqual(core.resolve_skill_dir(), os.path.join(home, ".cursor", "skills", "lab"))     # found in a third location
        m.SKILL_DIR = core.resolve_skill_dir()
        self.assertEqual(core.installed_version(), "9.9.9")
        rc, out = self.run_cmd(m, "doctor")
        self.assertIn("WARN Skill folder", out)
        self.assertIn("installed 9.9.9, this lab", out)
        m.SKILL_DIR = ""                                               # nowhere: loud warning, and seed still works on the vault
        rc, out = self.run_cmd(m, "seed", "logstash")
        self.assertEqual(rc, 0)
        self.assertIn("!! the lab skill folder was not found", out)
        self.assertIn("LAB_SKILL_DIR", out)

    def checks(self, m):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m.main(["doctor", "--json"])
        return rc, {r["check"]: r for r in json.loads(out.getvalue())["checks"]}, json.loads(out.getvalue())["verdict"]

    def test_doctor(self):
        m = self.runner(World())
        d = m.labcore.doctor
        d._which, d._disk_free_gb, d._python, d._system = (lambda n: "/usr/bin/" + n), (lambda p: 100.0), (lambda: (3, 12, 1)), (lambda: "Darwin")
        m.stack._run = FakeDocker(names=("zz9x-es",))
        rc, rows, verdict = self.checks(m)
        self.assertEqual((rc, verdict), (0, "ready"), rows)
        self.assertEqual(rows["Free ports"]["level"], "OK")
        self.assertIn("8.0 GiB", rows["Docker memory"]["found"])
        self.assertIn("zz9x-", rows["Prefixes in use"]["found"])
        self.assertIn(self.vault, rows["Vault"]["found"])
        bad = {"run", "pull", "rm", "network", "create", "start", "stop", "exec"}
        self.assertFalse([c for c in m.stack._run.calls if c[1] in bad], "doctor is read-only")
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results")))
        # low memory, a taken port, an architecture mismatch, an old Python, tools missing
        m.stack._run.info.update(MemTotal=2 * 2 ** 30, NCPU=2, Architecture="x86_64")
        m.stack._port_free = lambda port: port != m.PORTS["es"]
        m.stack.python_arch = lambda: "arm64"
        d._python, d._which, d._disk_free_gb = (lambda: (3, 7, 0)), (lambda n: "/usr/bin/docker" if n == "docker" else None), (lambda p: 3.0)
        rc, rows, verdict = self.checks(m)
        self.assertEqual(rc, 1)
        self.assertEqual(verdict, "not ready: 4 problems")
        self.assertEqual([rows[k]["level"] for k in ("Python", "Docker memory", "Free ports", "Disk", "Architecture", "Docker CPUs", "Optional tools")],
                         ["FAIL", "FAIL", "FAIL", "FAIL", "WARN", "WARN", "WARN"])
        self.assertIn("Raise it in the Docker settings", rows["Docker memory"]["fix"])
        self.assertIn("free now: es=", rows["Free ports"]["fix"])
        self.assertIn("the lab uses Docker's", rows["Architecture"]["fix"])
        # Docker down, then Docker missing: plain words, never a traceback
        m.stack._run = lambda args, timeout=600: (1, "Cannot connect to the Docker daemon")
        rc, rows, _ = self.checks(m)
        self.assertEqual(rows["Docker answers"]["level"], "FAIL")
        self.assertIn("Start it", rows["Docker answers"]["fix"])
        d._which = lambda n: None
        rc, rows, _ = self.checks(m)
        self.assertIn("Install Docker Desktop or Docker Engine", rows["Docker CLI"]["fix"])
        d._system = lambda: "Windows"
        self.assertIn("WSL2", self.checks(m)[1]["Operating system"]["fix"])
        rc, out = self.run_cmd(m, "doctor")
        self.assertIn("FAIL Docker CLI: not found\n     -> ", out)
        self.assertTrue(out.strip().endswith("problems"))

    def test_no_machine_specific_wording(self):
        for root, _, files in os.walk(SKILL):
            for f in files:
                if f.endswith((".py", ".md")) and "tests" not in root and f != "scientific-basis.md":
                    text = open(os.path.join(root, f), encoding="utf-8").read()
                    for bad in ("this Mac", "arm64 only", "arm64 images only", "ai/labN", "~/.claude/skills/lab/t", "/Us" + "ers/"):
                        self.assertFalse(bad in text, f"{f}: {bad}")


class OpenReport(Base):
    """The decision logic of open_report, with osascript and the opener mocked. No browser is ever touched."""

    def rig(self, plat="darwin", tab="none", open_rc=0, have=("open", "xdg-open", "wslview")):
        m = self.runner(World())
        r = m.labcore.report
        r.calls = []

        def fake(args, timeout=30):
            r.calls.append(args[0])
            if args[0] == "osascript":
                if tab == "denied":
                    return 1, "execution error: Not authorized to send Apple events to Google Chrome. (-1743)"
                chrome = "Google Chrome" in args[2]
                return 0, ("reused" if tab == ("chrome" if chrome else "safari") else "not running" if tab == "safari" and chrome else "none") + "\n"
            return open_rc, "" if open_rc == 0 else "No application knows how to open it"
        r._exec, r._platform, r._which = fake, (lambda: plat), (lambda n: "/usr/bin/" + n if n in have else None)
        os.environ.pop("LAB_NO_OPEN", None)
        self.addCleanup(os.environ.__setitem__, "LAB_NO_OPEN", "1")
        return m, r

    def go(self, m, *argv):
        rc, out = self.run_cmd(m, *argv)
        return out

    def test_no_open_under_lab_no_open_or_from_render_and_demo(self):
        m, r = self.rig()
        os.environ["LAB_NO_OPEN"] = "1"
        out_e1 = self.go(m, "E1")
        self.assertIn("report not opened (LAB_NO_OPEN is set)", out_e1)
        self.assertIn("report NOT opened yet", out_e1)
        self.assertIn("report not opened (LAB_NO_OPEN is set)", self.go(m, "open"))
        self.assertEqual(r.calls, [])
        del os.environ["LAB_NO_OPEN"]
        self.go(m, "render")
        self.go(m, "plan")
        self.go(m, "status")
        self.go(self.runner(lab=self.lab), "render")
        self.assertEqual(r.calls, [])                                  # render never opens
        d, rd = self.rig()
        self.go(d, "demo")
        self.assertEqual(rd.calls, [])                                 # demo never opens
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results", ".report_opened")))

    def test_single_open_when_no_tab_then_marker(self):
        m, r = self.rig(tab="none")
        out = self.go(m, "E1")
        self.assertIn("report opened:", out)
        self.assertEqual(r.calls, ["osascript", "osascript", "open"])  # Chrome, Safari, then one open
        self.go(m, "C0", "C1", "C2")
        self.assertEqual(r.calls.count("open"), 1)                     # the marker: later steps never open again
        self.assertEqual(len(r.calls), 3)
        self.assertTrue(os.path.exists(os.path.join(self.lab, "results", ".report_opened")))
        self.assertTrue(r.report_url().startswith("file:///"))
        self.assertTrue(r.report_url().endswith("/lab/report.html"))   # one stable location per lab
        self.assertEqual([f for f in os.listdir(self.lab) if f.endswith(".html")], ["report.html"])

    def test_existing_tab_is_reloaded_not_duplicated(self):
        for tab, n_scripts in (("chrome", 1), ("safari", 2)):
            m, r = self.rig(tab=tab)
            shutil.rmtree(os.path.join(self.lab, "results"), ignore_errors=True)
            out = self.go(m, "E1")
            self.assertIn("report tab reloaded:", out)
            self.assertEqual(r.calls, ["osascript"] * n_scripts, tab)  # no `open` at all
            out = self.go(m, "open")                                   # the explicit command reuses the tab as well
            self.assertIn("report tab reloaded:", out)
            self.assertNotIn("open", r.calls)

    def test_osascript_failure_falls_back_to_one_open(self):
        m, r = self.rig(tab="denied")
        out = self.go(m, "E1")
        self.assertIn("report opened:", out)
        self.assertIn("Not authorized", out)
        self.assertEqual(r.calls, ["osascript", "open"])
        self.go(m, "C0")
        self.assertEqual(r.calls.count("open"), 1)
        m, r = self.rig(tab="denied", open_rc=1)
        shutil.rmtree(os.path.join(self.lab, "results"), ignore_errors=True)
        out = self.go(m, "E1")
        self.assertIn("!! could not open the report automatically", out)
        self.assertIn('Run: open "', out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "results", ".report_opened")))

    def test_linux_and_wsl_use_their_opener_once(self):
        for plat, cmd, have in (("linux", "xdg-open", ("xdg-open",)), ("wsl", "wslview", ("wslview", "xdg-open")), ("wsl", "explorer.exe", ("explorer.exe",))):
            m, r = self.rig(plat=plat, have=have)
            shutil.rmtree(os.path.join(self.lab, "results"), ignore_errors=True)
            self.go(m, "E1", "C0")
            self.assertEqual(r.calls, [cmd], plat)                     # no osascript, one open, marker respected
        m, r = self.rig(plat="linux", have=())
        shutil.rmtree(os.path.join(self.lab, "results"), ignore_errors=True)
        out = self.go(m, "E1")
        self.assertIn("!! could not open the report automatically (no browser opener on this host)", out)
        self.assertEqual(r.calls, [])


class FastAndFull(Base):
    def fix_lab(self, m, measure):
        """One hypothesis: "does the fix work". C0 control, C1 the symptom, C2 the fix."""
        def scen(sid, fits):
            def run(s):
                s.reset("clean")
                n = measure(sid)
                if n is not None:
                    s.evidence("GET /_count", f"{sid}: {n} of 5 at {time.time()}")
                s.saw(f"{n} of 5")
                s.judge_by("H1", fits(n))
                s.done("ok", "ran", result=n == 5)
            return run
        simple_lab(m, {"H1": dict(text="Setting X stops the drop.", source="case", claims_cause=False)},
                   {"E1": dict(ENV), "C0": dict(SC, role="control", title="C0", change="Nothing.", changes=[], negative_check="a bad event"),
                    "C1": dict(SC, role="symptom", title="C1", change="Drop on.", changes=["drop"], predicts={"H1": "0 of 5"}, refutes_if={"H1": "5 of 5"}),
                    "C2": dict(SC, role="fix", base="C1", title="C2", change="Setting X on.", changes=["x"], predicts={"H1": "5 of 5"}, refutes_if={"H1": "0 of 5"})},
                   ["E1", "C0", "C1", "C2"],
                   {"E1": env_ok, "C0": control, "C1": scen("C1", lambda n: n == 0), "C2": scen("C2", lambda n: n == 5)})

    def test_single_hypothesis_fix_lab_runs_in_fast_mode(self):
        m = self.runner()
        self.fix_lab(m, lambda sid: 0 if sid == "C1" else 5)
        errors, warnings = m.plan_report()
        self.assertEqual(errors, [])
        w = "\n".join(warnings)
        for needle in ("Fewer than two competing hypotheses", "HL (\"the lab is wrong\") is missing", "C1: not discriminating"):
            self.assertIn(needle, w)
        rc, out = self.run_cmd(m, "plan")
        self.assertEqual(rc, 0)
        self.assertIn("plan ok (fast mode)", out)
        self.assertIn("method warnings", out)
        rc, out = self.run_cmd(m, "all")
        self.assertEqual(rc, 0, out)
        st, ev = self.ev(m)
        self.assertTrue(ev["outcome"].startswith("Settled: H1 is the only hypothesis tested that survives (observed once)"), ev["outcome"])
        self.assertIn("Fast mode: the replication thresholds", ev["outcome"])
        self.assertFalse(ev["hyp"]["H1"]["strong"])                    # one run: settled for the engineer, not yet for the customer
        self.assertEqual(self.run_cmd(m, "drafts")[0], 1)
        vm = self.vm(m)                                                # the page shows them in the open, with the mode named
        self.assertEqual(vm["mode"], "fast")
        self.assertIn("Fewer than two competing hypotheses", "\n".join(vm["warnings"]))
        self.assertIn('"Method warnings ("+(S.mode||"fast")+" mode): "', open(os.path.join(self.lab, "labcore", "report_ui.html")).read())
        self.run_cmd(m, "C1", "C2")
        st, ev = self.ev(m)
        self.assertEqual((ev["hyp"]["H1"]["label"], ev["hyp"]["H1"]["strong"], ev["hyp"]["H1"]["elimination"]), ("reproduced 2 times", True, False))
        self.assertNotIn("Fast mode", ev["outcome"])
        self.summarize(m, verdict="Setting X stops the drop in every test.", facts=[], try_this="Turn setting X on.", look_for="All five events should arrive.", links={})
        rc, out = self.run_cmd(m, "drafts")
        self.assertEqual(rc, 1)                                        # written, but a reply without a documentation link does not pass the lint
        self.assertIn("no documentation link at all", out)
        self.assertIn("in every one of two runs. It did not happen in two attempts", self.draft("reply.md"))
        # the same plan in full mode is refused, as before
        rc, out = self.run_cmd(m, "plan", "--full")
        m.labcore.core._FORCE_FULL[0] = False
        self.assertEqual(rc, 1)
        self.assertIn("plan check FAILED (full mode)", out)
        m.MODE = "full"
        self.assertEqual(self.run_cmd(m, "C1")[0], 1)

    def test_typed_values_never_settle_and_never_draft(self):
        m = self.runner()
        self.fix_lab(m, lambda sid: None)                              # no call to anything: every value is typed

        def typed(sid, n):
            def run(st):
                s = m.Step(st, sid)
                s.reset("clean"); s.saw(f"{n} of 5"); s.judge_by("H1", True)
                if sid == "C0":
                    s.check("works", True); s.negative_check("caught", True)
                s.done("ok", "ran", result=True)
            return run
        m.STEP_FUNCS.update({"C0": typed("C0", 5), "C1": typed("C1", 0), "C2": typed("C2", 5)})
        m.STEP_DEFS["C0"].update(predicts={"H1": "works"}, refutes_if={"H1": "fails"})
        self.assertEqual(self.run_cmd(m, "E1", "C0", "C0", "C0", "C1", "C1", "C1", "C2", "C2")[0], 0)
        st, ev = self.ev(m)
        self.assertTrue(ev["outcome"].startswith("No conclusion: C0, C1, C2 recorded no real observation"), ev["outcome"])
        self.assertFalse(ev["settled"])
        self.assertFalse(any(e["strong"] for e in ev["hyp"].values()))
        rc, out = self.run_cmd(m, "drafts")
        self.assertEqual(rc, 1)
        self.assertIn("recorded no real observation", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "drafts")))
        self.assertEqual(self.package(m)[0], 1)
        self.assertIn("No conclusion", texts(self.vm(m)))
        # constant data: calls are made, but every scenario gets the very same answer
        shutil.rmtree(os.path.join(self.lab, "results"))

        def const(sid):
            def run(st):
                s = m.Step(st, sid)
                s.reset("clean"); s.evidence("a constant", "YES"); s.judge_by("H1", True)
                if sid == "C0":
                    s.check("works", True); s.negative_check("caught", True)
                s.done("ok", "ran", result=True)
            return run
        m.STEP_FUNCS.update({sid: const(sid) for sid in ("C0", "C1", "C2")})
        self.run_cmd(m, "E1", "C0", "C1", "C1", "C2", "C2")
        ev = self.ev(m)[1]
        self.assertTrue(ev["outcome"].startswith("No conclusion: every scenario recorded exactly the same data"), ev["outcome"])
        self.assertEqual(self.run_cmd(m, "drafts")[0], 1)

    def test_traced_calls_count_as_evidence(self):
        m = self.runner()
        self.fix_lab(m, lambda sid: None)
        core = m.labcore.core

        def run(st):
            s = m.Step(st, "C1")
            core.note_call("http", "GET http://127.0.0.1:1/_count", 0, "refused")      # a refused connection is no observation
            self.assertEqual(s.s["n_calls"], 0)
            rc, out = m.sh(f"echo {m.PASS} 0 of 5")
            m.stack._trace("http", "GET http://127.0.0.1:1/_count", 200, {"count": 0})
            s.judge_by("H1", "0 of 5" in out)
            s.done("ok", "ran", result=False)
        m.STEP_FUNCS["C1"] = run
        self.run_cmd(m, "E1", "C0", "C1")
        c1 = m.get_step(m.load_state(), "C1")
        self.assertEqual(c1["runs"][-1]["calls"], 2)
        self.assertNotIn(m.PASS, json.dumps(c1["calls"]))              # the lab password is masked in the trace
        self.assertEqual(self.ev(m)[1]["no_evidence"], [])

    def test_reproduced_counts_independent_runs_not_invocations(self):
        w = World()
        m = self.runner(w)

        def C1(st):                                                    # the same state read again: no s.reset()
            s = m.Step(st, "C1")
            n = w.arrived(True)
            s.evidence("world.arrived()", f"{n} call {w.calls}")
            s.judge_by("H1", n == 0); s.judge_by("H2", n == 5)
            s.done("ok", "ran", result=False)
        m.STEP_FUNCS["C1"] = C1
        self.run_cmd(m, "E1", "C0", "C1", "C1", "C1")
        st, ev = self.ev(m)
        self.assertEqual(len(m.get_step(st, "C1")["runs"]), 3)
        self.assertEqual((ev["hyp"]["H2"]["label"], ev["hyp"]["H2"]["strong"]), ("observed once", False))
        self.assertIn("3 runs of C1 count as 1", "\n".join(ev["rereads"]))
        self.assertIn("3 runs of C1 count as 1", "\n".join(self.vm(m)["warnings"]))
        configure(m, w)                                                # with a declared clean state each run counts
        self.run_cmd(m, "C1", "C1")
        self.assertEqual(self.ev(m)[1]["hyp"]["H2"]["label"], "reproduced 3 times")

    def not_the_cause(self, m, mode):
        def c1(s):
            s.reset("clean")
            s.evidence("GET /_count", f"5 of 5 at {time.time()}")
            s.saw("5 of 5: no symptom with setting X")
            s.judge_by("H1", False); s.judge_by("H2", True)
            s.done("ok", "ran", result=True)
        simple_lab(m, {"H1": dict(text="Setting X causes the drop.", source="case"),
                       "H2": dict(text="Setting X is unrelated to the drop.", source="docs", claims_cause=False),
                       "HL": dict(text="The lab is wrong.", source="always listed")},
                   {"E1": dict(ENV), "C0": dict(SC, role="control", title="C0", change="Nothing.", changes=[], negative_check="a bad event",
                                                predicts={"HL": "fails"}, refutes_if={"HL": "works"}),
                    "C1": dict(SC, role="symptom", title="C1", change="Setting X on.", changes=["x"],
                               predicts={"H1": "0 of 5", "H2": "5 of 5"}, refutes_if={"H1": "5 of 5", "H2": "0 of 5"})},
                   ["E1", "C0", "C1"], {"E1": env_ok, "C0": control, "C1": c1}, mode=mode)

    def test_the_change_is_not_the_cause_can_settle(self):
        m = self.runner()
        self.not_the_cause(m, "fast")
        self.assertEqual(m.check_plan(), [])
        self.assertIn("H1: claims a cause but no reversal", "\n".join(m.plan_report()[1]))
        self.run_cmd(m, "all")
        ev = self.ev(m)[1]
        self.assertTrue(ev["settled"], ev["outcome"])
        self.assertIn("Fast mode", ev["outcome"])
        self.run_cmd(m, "C0", "C1", "C0", "C1")
        st, ev = self.ev(m)
        self.assertEqual((ev["hyp"]["H1"]["status"], ev["hyp"]["H1"]["label"]), ("refuted", "reproduced 3 times"))
        self.assertEqual((ev["hyp"]["H2"]["status"], ev["hyp"]["H2"]["elimination"]), ("survives", False))
        self.assertTrue(ev["outcome"].startswith("Settled: H2 is the only hypothesis tested that survives (reproduced 3 times). It names no cause"), ev["outcome"])
        self.assertIn("Refuted: H1 (reproduced 3 times), HL", ev["outcome"])
        self.summarize(m, verdict="Setting X does not change how many events arrive.", facts=[], try_this="Please keep setting X as it is and send the pipeline.",
                       look_for="The pipeline file should show a drop filter.")
        rc, out = self.run_cmd(m, "drafts")
        self.assertEqual(rc, 0, out)
        reply = self.draft("reply.md")
        self.assertIn("In our test on Fake component 1.2.3 the result was the same in every one of three runs. It did not happen in three attempts", reply)
        self.assertNotIn("the explanation that fits so far", reply)       # it names no cause, so there is no reversal to wait for
        self.assertIn("H2: Confirmed (reproduced 3 times): Setting X is unrelated to the drop.", self.draft("findings.md"))
        # full mode: one run does not settle it, three do
        m2 = self.runner(lab=self.lab)
        shutil.rmtree(os.path.join(self.lab, "results"))
        self.not_the_cause(m2, "full")
        self.run_cmd(m2, "all", "--force-plan")
        self.assertTrue(self.ev(m2)[1]["outcome"].startswith("Not settled yet: H2 fits"))
        self.run_cmd(m2, "C1", "--force-plan")
        self.assertTrue(self.ev(m2)[1]["settled"])

    def test_single_refuted_hypothesis_is_a_negative_result(self):
        m = self.runner()
        self.not_the_cause(m, "fast")
        del m.HYPOTHESES["H2"], m.STEP_DEFS["C1"]["predicts"]["H2"], m.STEP_DEFS["C1"]["refutes_if"]["H2"]
        m.STEP_FUNCS["C1"] = (lambda old: lambda st: old(st))(m.STEP_FUNCS["C1"])
        h2 = m.Step.judge_by
        self.run_cmd(m, "E1", "C0")
        st = m.load_state()
        for _ in range(2):
            s = m.Step(st, "C1"); s.reset("clean"); s.evidence("GET /_count", f"5 of 5 {time.time()}"); s.judge_by("H1", False); s.done("ok", "ran", result=True)
        ev = self.ev(m)[1]
        self.assertTrue(ev["outcome"].startswith("Settled, negative result: every hypothesis tested is refuted: H1 (reproduced 2 times)"), ev["outcome"])
        self.summarize(m, verdict="Setting X does not change how many events arrive.", facts=[], try_this="Please send the pipeline file.",
                       look_for="It should show a drop filter.")
        rc, out = self.run_cmd(m, "drafts")
        self.assertEqual(rc, 0, out)
        reply = self.draft("reply.md")
        self.assertIn("the result was the same in every one of two runs", reply)     # nothing was reproduced, so it does not say so
        self.assertNotIn("reproduced", reply.lower())

    def test_fast_mode_reversal_seen_once_settles_with_a_warning(self):
        m = self.runner(World())
        m.MODE = "fast"
        self.run_cmd(m, "E1", "C0", "C1", "C2")
        ev = self.ev(m)[1]
        self.assertTrue(ev["outcome"].startswith("Settled (fast mode): H1"), ev["outcome"])
        self.assertIn("thresholds of full mode are not met", ev["outcome"])
        self.assertEqual((ev["hyp"]["H1"]["label"], ev["hyp"]["H1"]["strong"]), ("observed once", False))
        self.assertEqual(self.run_cmd(m, "drafts")[0], 1)              # labels and drafts do not get weaker in fast mode
        m.MODE = "full"
        self.assertIn("determinism is not shown", self.ev(m)[1]["outcome"])


class LeakPatterns(Base):
    def test_planted_leaks_are_caught(self):
        lk = self.runner().leaks
        ctx = lk.context("customer", prefix="zz9", secrets=["s3cretlab"], names=["Jane Roe"], case="12345678")
        planted = {
            "linux home": "/home/" + "jdoe/cases/x", "root home": "see /root/" + "lab", "windows home": "C:\\" + "Users\\jdoe\\cases",
            "windows home, escaped": "C:\\\\" + "Users\\\\jdoe", "case number": "case 07654321 was similar",
            "service token": "FLEET_SERVER_SERVICE_TOKEN=AAEAAWVsYXN0aWMvZmxlZXQtc2VydmVyL3Rva2VuLTE3", "bare service token": "AAEAAWVsYXN0aWMvZmxlZXQtc2VydmVyL3Rva2VuLTE3OTk",
            "enrollment token": "FLEET_ENROLLMENT_TOKEN: bmV2ZXItYS1yZWFsLXRva2VuOmFiY2RlZg==", "api key header": "Authorization: ApiKey Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm" + "90YXJlYWxhcGlrZXkwMDAwMDAwMA==",
            "api key field": '"api_key": "Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm90"', "bearer": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345",
            "basic auth": "Authorization: Basic ZWxhc3RpYzpjaGFuZ2VtZQ==", "jwt": "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "ip": "node at 10.12.0.7:9200", "public ip": "from 34.120.55.9", "cloud endpoint": "https://abc123.es.us-east-1.aws.found.io:9243",
            "cloud endpoint 2": "my-deploy.kb.eu-west-1.aws.elastic-cloud.com", "agent folder": "~/.agents/skills/lab", "temp": "/var/folders/ab/x"}
        clean = ["Elasticsearch 9.5.6 and Logstash 8.19.13 on 127.0.0.1:19200", "bound 0.0.0.0 inside the container", "ES_JAVA_OPTS=-Xms2g -Xmx2g",
                 "FLEET_ENROLLMENT_TOKEN=<hidden>", "5 of 5 events arrived at 2026-12-18T10:00:00Z", "version 1.2.3 build 12345678901", "see https://www.elastic.co/docs/x",
                 "Basic license", "id 0a1b2c3d4e5f", "api_key: <your key>", "ticket 12345678", "documentation range 203.0.113.9", "the @timestamp field"]
        for label, text in planted.items():
            self.assertTrue(lk.scan({"f.txt": text}, ctx), f"missed: {label}: {text}")
        for text in clean:
            self.assertEqual(lk.scan({"f.txt": text}, ctx), [], text)
        self.assertTrue(lk.scan({"f.txt": "ticket 12345678"}, lk.context("kb", case="12345678")))      # the own case number: fine for the customer, never in a KB

    def test_package_refuses_planted_token_and_case_number(self):
        m = self.runner(World())
        self.full(m)
        for bad, label in (("Use ApiKey Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm90YXJl for the test.", "API key or bearer token"), ("As in case 07654321.", "another case number"),
                           ("The node 10.1.2.3 dropped them.", "IP address"), ("Logs are in /home/" + "jdoe/x.", "local path")):
            self.summarize(m, facts=[bad])
            rc, out, files = self.package(m)
            self.assertEqual((rc, files), (1, {}), bad)
            self.assertIn(label, out)
        self.summarize(m)
        st = m.load_state()                                             # a config file reaches a bundle only when a recorded request names it
        m.get_step(st, "C1")["runs"][-1]["repro"][0]["file"] = "conf/agent.env"
        m.save_state(st)
        with open(os.path.join(self.lab, "conf", "agent.env"), "w") as f:
            f.write("FLEET_ENROLLMENT_TOKEN=bmV2ZXItYS1yZWFsLXRva2VuOmFiY2RlZg==\n")
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertRegex(out, r"repro/agent\.env:1: password, secret, token or key with a value: FLEE\*\*\* \(59 characters\)")
        self.assertNotIn("bmV2ZXItYS1yZWFs", out)
        with open(os.path.join(self.lab, "conf", "agent.env"), "w") as f:
            f.write("FLEET_URL=https://<fleet-server-host>:8220\n")
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertIn("repro/agent.env", files)
        self.assertFalse([n for n in files if "lab-secret" in n])
        self.assertNotIn(m.PASS, "\n".join(files.values()))
        m.get_step(st, "C1")["runs"][-1]["repro"][0]["file"] = "conf/.lab-secret"
        m.save_state(st)
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertIn("file refused: it is outside the lab folder or a credentials file", out)

    def test_vault_location_and_never_inside_the_skill(self):
        t = self.runner().tools
        del os.environ["LAB_VAULT"]
        ws = os.path.join(self.tmp, "ws")
        lab = os.path.join(ws, "01234567-Acme", "lab", "lab1")
        os.makedirs(lab)
        self.assertEqual(t.vault_dir(lab), os.path.join(ws, "vault"))                      # {case-workspace}/vault
        os.makedirs(os.path.join(ws, "01234567-Acme", "vault"))
        self.assertEqual(t.vault_dir(lab), os.path.join(ws, "01234567-Acme", "vault"))     # an existing vault nearer to the lab wins
        loose = os.path.join(self.tmp, "loose", "mylab")
        os.makedirs(loose)
        self.assertEqual(t.vault_dir(loose), os.path.join(self.tmp, "loose", "vault"))     # next to the lab folder
        os.environ["LAB_VAULT"] = os.path.join(self.skill, "references")
        with self.assertRaises(ValueError):
            t.vault_dir(lab, self.skill)
        m = self.runner(World())
        self.full(m)
        rc, out = self.run_cmd(m, "remember")
        self.assertEqual(rc, 1)
        self.assertIn("inside the skill folder", out)
        self.assertEqual(os.listdir(os.path.join(self.skill, "references")), [])


class ReportViewModel(Base):
    """The report is data first: view_model() is a plain dict, and the page only draws it."""

    def model(self, m):
        st = m.load_state()
        m.sync_plan(st)
        return m.labcore.report.view_model(st, m.evaluate(st))

    def hyp(self, vm, hid):
        return [h for h in vm["hypotheses"] if h["id"] == hid][0]

    def step(self, vm, sid):
        return [s for s in vm["steps"] if s["id"] == sid][0]

    def test_settled(self):
        m = self.runner(World())
        self.full(m)
        self.summarize(m)
        vm = self.model(m)
        self.assertEqual((vm["verdict"]["state"], vm["verdict"]["confidence"]["level"]), ("settled", "high"))
        self.assertEqual(vm["verdict"]["tell"][0], CUSTOMER["verdict"])
        self.assertEqual((self.hyp(vm, "H1")["status"], self.hyp(vm, "H1")["reply"]), ("survives", True))
        self.assertEqual(self.hyp(vm, "H1")["evidence"], "Seen in 3 of 3 runs. Undoing the change removed the symptom in 2 of 2 runs.")
        self.assertEqual((vm["mode"], vm["running"], vm["stale_after_s"], vm["skill_version"]), ("full", False, 300, m.labcore.SKILL_VERSION))
        self.assertIn("Note for the engineer.", vm["verdict"]["notes"])                # never under "tell": it is not customer text
        self.assertNotIn("Note for the engineer.", vm["verdict"]["tell"])

    def test_running(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0")
        st = m.load_state()
        m.Step(st, "C1")                                      # started, not finished
        vm = self.model(m)
        cur = vm["status"]["current"]
        self.assertEqual((vm["running"], cur["id"], vm["verdict"]["state"], vm["verdict"]["tell"]), (True, "C1", "running", []))
        self.assertIsInstance(cur["started_ts"], float)
        self.assertEqual([self.step(vm, s)["state"] for s in ("C0", "C1", "C2", "C3")], ["pass", "running", "pending", "pending"])
        m.labcore.core._CUR[0] = None

    def test_not_reproduced(self):
        w = World("version")
        m = self.runner(w)
        m.INTAKE["platform"] = "unknown: asked the customer"

        def C1(st):
            s = m.Step(st, "C1")
            n = w.arrived(True)
            s.reset("clean"); s.evidence("world", f"{n} {w.calls}"); s.not_reproduced("no symptom"); s.judge_by("H1", n == 0); s.judge_by("H2", n == 5); s.done("ok", "ran", result=n == 5)
        m.STEP_FUNCS["C1"] = C1
        self.assertEqual(self.run_cmd(m, "E1", "C0", "C1", "C1")[0], 0)
        vm = self.model(m)
        self.assertEqual((vm["verdict"]["state"], vm["verdict"]["tell"]), ("inconclusive", []))
        self.assertIn("Send the pipeline stats.", vm["verdict"]["ask"])
        self.assertTrue(any("the platform" in a for a in vm["verdict"]["ask"]), vm["verdict"]["ask"])
        self.assertEqual(set(self.step(vm, "C1")["runs"]), {"void"})
        self.assertFalse(any(h["reply"] for h in vm["hypotheses"]))
        self.assertEqual(self.step(vm, "C1")["state"], "not_reproduced")

    def test_failed_control(self):
        m = self.runner(World(control_ok=False))
        self.run_cmd(m, "all", "--keep-going")
        vm = self.model(m)
        self.assertEqual((vm["verdict"]["state"], vm["status"]["health"]["level"], self.step(vm, "C0")["state"]), ("lab_error", "bad", "failed"))
        self.assertFalse(any(h["reply"] for h in vm["hypotheses"]))
        self.assertEqual((vm["verdict"]["tell"], vm["verdict"]["ask"]), ([], []))
        self.assertTrue(vm["verdict"]["next"])                                         # it says what to do, not what to tell

    def test_failed_environment_step(self):
        m = self.runner(World())

        def E1(st):
            m.Step(st, "E1")
            raise RuntimeError("Elasticsearch did not answer within 300 s")
        m.STEP_FUNCS["E1"] = E1
        self.run_cmd(m, "all")
        vm = self.model(m)
        self.assertEqual((vm["verdict"]["state"], self.step(vm, "E1")["state"], vm["verdict"]["tell"]), ("lab_error", "failed", []))
        self.assertIn("Elasticsearch did not answer within 300 s", texts(vm))

    def test_invalid_run_then_a_good_rerun(self):
        w = World()
        m = self.runner(w)
        good = m.STEP_FUNCS["C0"]

        def bad(st):
            s = m.Step(st, "C0")
            n = w.arrived()
            s.reset("fresh world"); s.evidence("world.arrived()", f"{n} {w.calls}")
            works = s.check("all events arrive", n == 5, n); s.negative_check("bad event flagged", w.bad_event_flagged()); s.judge_by("HL", not works)
            s.invalid("the sender was not ready")
            s.verdict_from_checks("control ok", "control differs", result=works)
        m.STEP_FUNCS["C0"] = bad
        self.assertEqual(self.run_cmd(m, "E1", "C0")[0], 0)
        m.STEP_FUNCS["C0"] = good
        self.run_cmd(m, "C0", "C0")
        vm = self.model(m)
        self.assertEqual(self.step(vm, "C0")["runs"], ["err", "ok", "ok"])
        self.assertEqual(vm["status"]["health"]["level"], "warn")

    def test_weak_evidence_never_reaches_tell(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0", "C1")                     # one survivor, no reversal
        st = m.load_state()
        m.write_summary(st, ["The filter drops them."], ["Tell them to remove the filter."], ["l"])
        m.write_summary(st, "A bare string.", "A note.", "A limit.", hold="Wait.", next_steps="Next.")
        for k in ("summary", "answer", "limits", "hold", "next_steps"):
            self.assertIsInstance(st["meta"][k], list)
            self.assertEqual(len(st["meta"][k]), 1)
        m.write_summary(st, ["The filter drops them."], ["Tell them to remove the filter."], ["l"])
        vm = self.model(m)
        self.assertEqual(vm["verdict"]["tell"], [])
        self.assertIn("Tell them to remove the filter.", vm["verdict"]["hold"])
        self.assertTrue(self.hyp(vm, "H1")["evidence"].startswith("Observed once. Not repeated yet."), self.hyp(vm, "H1"))
        self.assertFalse(self.hyp(vm, "H1")["reply"])

    def test_old_state_file(self):
        m = self.runner(World())
        self.full(m)
        st = m.load_state()
        st.pop("updated_ts", None)
        st["meta"].pop("customer", None)
        for s in st["steps"]:
            for k in ("t0", "run_no", "called", "repro", "expect"):
                s.pop(k, None)
            for r in s.get("runs", []):
                for k in ("seconds", "repro", "t0"):
                    r.pop(k, None)
        vm = m.labcore.report.view_model(st, m.evaluate(st))
        self.assertEqual(vm["verdict"]["state"], "settled")
        self.assertEqual(m.labcore.report.view_model({"meta": {}, "steps": []})["verdict"]["state"], "waiting")

    def test_fast_and_full_mode_warnings_are_in_the_model(self):
        m = self.runner(World())
        m.MODE = "fast"
        del m.STEP_DEFS["C0"]["negative_check"]
        self.run_cmd(m, "E1", "C0")
        vm = self.vm(m)
        self.assertEqual(vm["mode"], "fast")
        self.assertTrue(vm["warnings"], vm)
        m.MODE = "full"
        self.run_cmd(m, "C1", "--force-plan")
        vm = self.vm(m)
        self.assertEqual((vm["mode"], vm["plan_override"]), ("full", True))
        self.assertTrue(vm["plan_problems"])


class ReportFile(Base):
    BLOCK = re.compile(r'<script type="application/json" id="lab-state">(.*?)</script>', re.S)

    def make(self):
        m = self.runner(World())
        self.full(m)
        return m

    def test_page_is_self_contained(self):
        m = self.make()
        page = open(m.REPORT_FILE, encoding="utf-8").read()
        self.assertIn('id="lab-state"', page)
        for absent in ("{{LAB_STATE_JSON}}", "http://", "https://", 'http-equiv="refresh"', "<link ", "@import"):
            self.assertNotIn(absent, page)

    def test_embedded_json_is_the_view_model_and_state_js_matches(self):
        m = self.make()
        st = m.load_state()
        m.sync_plan(st)
        vm = json.loads(json.dumps(m.labcore.report.view_model(st, m.evaluate(st))))
        self.assertEqual(self.vm(m), vm)
        js = open(os.path.join(self.lab, "results", "state.js"), encoding="utf-8").read()
        self.assertTrue(js.startswith("__LAB_STATE__(") and js.endswith(");\n"))
        self.assertEqual(json.loads(js[len("__LAB_STATE__("):-3]), vm)
        self.assertFalse([f for r, _, fs in os.walk(self.lab) for f in fs if ".tmp" in f])

    def test_a_script_tag_in_the_data_cannot_end_the_block(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0")
        clean = open(m.REPORT_FILE, encoding="utf-8").read().count("</script>")
        st = m.load_state()
        s = m.Step(st, "C1")
        s.reset("x"); s.evidence("w", "1"); s.obs("log", "</script><script>alert(1)</script>"); s.saw("<img src=x onerror=alert(2)>"); s.judge_by("H1", True); s.done("ok", "ran", result=False)
        m.labcore.report.render(m.load_state())
        page = open(m.REPORT_FILE, encoding="utf-8").read()
        self.assertEqual(page.count("</script>"), clean)
        self.assertNotIn("<script>alert(1)", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("</script><script>alert(1)</script>", texts(self.vm(m)))       # the data is intact, and the page sets it as text
        ui = open(os.path.join(self.lab, "labcore", "report_ui.html")).read()
        self.assertEqual(ui.count("innerHTML"), 2)                        # the built-in icons and the diagram from run_lab.py: never observed data

    def test_template_missing_writes_a_minimal_page(self):
        m = self.make()
        os.remove(os.path.join(self.lab, "labcore", "report_ui.html"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            m.labcore.report.render(m.load_state())
        self.assertEqual(out.getvalue().count("report_ui.html was not found"), 1)
        page = open(m.REPORT_FILE, encoding="utf-8").read()
        self.assertIn("Settled: H1", page)
        self.assertNotIn("{{LAB_STATE_JSON}}", page)
        with contextlib.redirect_stdout(io.StringIO()) as out:            # a report that cannot be written never fails the lab
            m.labcore.report.write_report({"title": "x", "verdict": {"headline": [], "outcome": ""}}, os.path.join(self.lab, "no", "such", "dir", "r.html"), None)
        self.assertIn("the report could not be written", out.getvalue())

    def test_a_new_lab_carries_its_own_template(self):
        sk = os.path.join(self.tmp, "installed", "lab")
        shutil.copytree(TEMPLATES, os.path.join(sk, "templates"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(SKILL, "SKILL.md"), sk)
        os.environ["LAB_SKILL_DIR"] = sk
        t = self.runner(lab=os.path.join(sk, "templates"))
        dest = os.path.join(self.tmp, "ws", "labA")
        self.assertEqual(self.run_cmd(t, "new", dest, "--case=01234567")[0], 0)
        self.assertTrue(os.path.exists(os.path.join(dest, "labcore", "report_ui.html")))
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        os.environ["LAB_SKILL_DIR"] = empty                               # the skill is gone: the lab still renders
        m = self.runner(lab=dest)
        rc, out = self.run_cmd(m, "render")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("minimal report", out)
        self.assertIn('id="lab-state"', open(os.path.join(dest, "report.html")).read())

    def test_ui_lives_in_one_static_file(self):
        for f in ("run_lab.py", os.path.join("labcore", "report.py"), os.path.join("labcore", "commands.py")):
            text = open(os.path.join(TEMPLATES, f), encoding="utf-8").read()
            for tag in ("<style", "<table", "<details", "<div"):
                self.assertNotIn(tag, text, f)
        ui = open(os.path.join(TEMPLATES, "labcore", "report_ui.html"), encoding="utf-8").read()
        self.assertLess(len(ui.encode()), 40000)
        self.assertEqual(ui.count("{{LAB_STATE_JSON}}"), 1)
        for needed in ("color-scheme:light dark", "@media print", "sessionStorage", "results/state.js", "__LAB_STATE__", "Do not tell the customer yet", "What this lab does not prove", "The lab may have stalled",
                       "Method warnings (", "aria-label"):
            self.assertIn(needed, ui)
        src = open(os.path.join(TEMPLATES, "labcore", "report.py"), encoding="utf-8").read()
        body = src.split("def render(st):", 1)[1].split("\n\n\n", 1)[0]
        self.assertLessEqual(len([l for l in body.splitlines() if l.strip()]), 12)

    def test_share_copy_holds_no_secret(self):
        m = self.runner(World())
        m.SECRETS, m.KIBANA_ENCRYPTIONKEY = ["p&ss<w0rd9"], "zz9labencryptionkey0123456789abcd"
        self.full(m)
        st = m.load_state()
        m.get_step(st, "C1")["observed"].append({"label": "env of zz9-kib", "text": f"ELASTIC_PASSWORD={m.PASS} other=p&ss<w0rd9 key=zz9labencryptionkey0123456789abcd in {self.lab}"})
        m.save_state(st)
        rc, out = self.run_cmd(m, "render", "--share")
        self.assertEqual(rc, 0, out)
        page = open(os.path.join(self.lab, "report_share.html"), encoding="utf-8").read()
        for secret in (m.PASS, "p&ss<w0rd9", "zz9labencryptionkey0123456789abcd"):
            for _, variant in m.leaks.secret_variants(secret):
                self.assertNotIn(variant, page)
        for bad in ("zz9-kib", self.lab):
            self.assertNotIn(bad, page)
        vm = self.vm(m, "report_share.html")
        self.assertEqual((vm["shared"], vm["running"], vm["teardown"]), (True, False, ""))
        self.assertIn("lab-kib", texts(vm))
        self.assertIn(m.PASS, open(m.REPORT_FILE).read() + m.PASS)       # (the local report is not the shared copy)
        m.get_step(st, "C1")["observed"].append({"label": "x", "text": "Authorization: ApiKey Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm90YXJl"})
        m.save_state(st)
        rc, out = self.run_cmd(m, "render", "--share")                    # a secret the lab does not know by value: blocked, not written
        self.assertEqual(rc, 1)
        self.assertIn("API key or bearer token: ApiK***", out)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "report_share.html")))


CHROME = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome") or "", shutil.which("chromium") or "",
                           shutil.which("chromium-browser") or "") if p and os.path.exists(p)), "")


@unittest.skipUnless(CHROME and not os.environ.get("LAB_TEST_NO_CHROME"), "headless Chrome is not installed (or LAB_TEST_NO_CHROME is set)")
class ReportBrowser(Base):
    """The page in a real engine, headless, from file://. No window is opened."""

    def dom(self, path, query="", budget=4000):
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", f"--user-data-dir={os.path.join(self.tmp, 'chrome')}",
               "--enable-logging=stderr", "--v=0", f"--virtual-time-budget={budget}", "--dump-dom", "file://" + urllib.parse.quote(path) + query]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired:
            self.skipTest("headless Chrome did not answer in 90 s on this host")
        errors = [l for l in p.stderr.splitlines() if "CONSOLE" in l and ("rror" in l or "Uncaught" in l)]
        root = re.search(r"<html[^>]*>", p.stdout)                      # what was drawn, without the page's own script text
        return (root.group(0) if root else "") + p.stdout.split('<main id="app">', 1)[-1].split("</main>", 1)[0], errors

    def demo(self, kind):
        m = self.runner()
        self.run_cmd(m, "demo", kind)
        return m

    def test_settled_page_draws(self):
        m = self.demo("settled")
        dom, errors = self.dom(m.REPORT_FILE)
        self.assertEqual(errors, [])
        for text in ("Answer found", "What to tell the customer", "The drop processor at the end of your logs-app-custom pipeline", "Customer setup compared with the lab",
                     "What this lab does not prove", "Customer only"):
            self.assertIn(text, dom)
        dom, errors = self.dom(self.demo("control").REPORT_FILE)
        self.assertEqual(errors, [])
        self.assertIn("Lab problem", dom)
        self.assertNotIn("What to tell the customer", dom)

    def test_live_update_without_reload(self):
        m = self.demo("running")
        dom, errors = self.dom(m.REPORT_FILE, budget=1000)
        self.assertIn("Running", dom)
        vm = self.vm(m)
        vm.update(running=False, title="MARKER-4711 finished", updated_ts=vm["updated_ts"] + 30, updated="later")
        vm["verdict"].update(state="settled", headline=["Done."])
        vm["status"]["current"] = None
        with open(os.path.join(self.lab, "results", "state.js"), "w", encoding="utf-8") as f:
            f.write("__LAB_STATE__(" + json.dumps(vm).replace("<", "\\u003c") + ");\n")
        dom, errors = self.dom(m.REPORT_FILE, budget=9000)
        self.assertEqual(errors, [])
        self.assertIn("MARKER-4711 finished", dom)
        self.assertIn("Answer found", dom)
        self.assertNotIn('data-restored="1"', dom)                       # drawn in place, not by a reload

    def test_reload_fallback_keeps_place(self):
        m = self.demo("running")
        os.remove(os.path.join(self.lab, "results", "state.js"))
        dom, errors = self.dom(m.REPORT_FILE, "?open=C0:d&y=300&maxreloads=1", budget=20000)
        self.assertEqual(errors, [])
        self.assertIn('data-restored="1"', dom)
        self.assertIn('data-y="300"', dom)
        self.assertRegex(dom, r'<details[^>]*data-k="C0:d"[^>]*open|<details[^>]*open[^>]*data-k="C0:d"')
        self.assertIn("results/state.js is not next to this file", dom)


class Handoff(Base):
    """The default deliverables: reply.md for the customer, repro.txt only when needed, findings.md for colleagues."""

    def settled(self, world=None, **kw):
        m = self.runner(world or World())
        for k, v in kw.items():
            setattr(m, k, v)
        self.full(m)
        return m

    def test_reply_is_written_for_the_customer(self):
        m = self.settled()
        self.summarize(m, answer=["Tell the customer X and mention SDH 12345."])
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertIn("lint drafts/reply.md: ok", out)
        self.assertIn("Nothing was sent.", out)
        reply = self.draft("reply.md")
        paras = reply.split("\n\n")
        self.assertEqual(paras[0], "Hi Dana,")
        self.assertTrue(paras[1].startswith(f"The [drop filter]({DOC}) in your pipeline is discarding these events."), paras[1])
        self.assertTrue(reply.endswith("Best regards,\nSam\n"))
        for absent in ("reproduced", "observed once", "H1", "C1", "HL", "HC", "the customer", "The lab is wrong", "Send the pipeline stats", "Tell the customer X", "SDH"):
            self.assertNotIn(absent, reply)
        self.assertEqual(reply.count(DOC), 1)
        self.assertEqual(m.deliver.lint_customer_text(reply, "9.5", "reversal"), [])
        self.assertEqual(self.fetched.count(DOC), 2)                     # fetched by handoff, then by the lint above: never taken on trust
        self.assertEqual(sorted(os.listdir(os.path.join(self.lab, "drafts"))), ["findings.md", "reply.md"])
        findings = self.draft("findings.md")
        self.assertIn("Tell the customer X and mention SDH 12345.", findings)             # the engineer's note stays internal
        self.assertIn("feeds", out)
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Tell the customer X", "\n".join(files.values()))

    def test_without_the_customer_block_only_findings(self):
        m = self.settled()
        st = m.load_state()
        m.write_summary(st, ["s"], ["Remove the filter."], ["l"])
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("no reply was written: write_summary(customer=dict(...)) is missing verdict, try_this, look_for", out)
        self.assertEqual(os.listdir(os.path.join(self.lab, "drafts")), ["findings.md"])
        m.SIGNATURE = ""
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)                                           # written, but not ready: nobody signed it
        self.assertIn("\"<your name>\" was left in the text", out)

    def test_three_tiers_three_openings(self):
        m = self.runner(World())
        self.run_cmd(m, "E1", "C0", "C1")
        openings = {}
        for tier, more in (("once", ()), ("repeated", ("C2", "C2")), ("reversal", ("C0", "C0", "C1", "C1"))):
            if more:
                self.run_cmd(m, *more)
            self.summarize(m, verdict="We reproduced this and the drop filter causes it.")
            rc, out = self.run_cmd(m, "handoff")
            self.assertEqual(rc, 0 if tier == "reversal" else 1, (tier, out))
            self.assertIn(f"evidence tier: {tier}", out) if tier == "reversal" else self.assertIn(f'the evidence tier is "{tier}"', out)
            self.summarize(m)
            rc, out = self.run_cmd(m, "handoff")
            self.assertEqual(rc, 0, out)
            self.assertIn(f"evidence tier: {tier}", out)
            openings[tier] = self.draft("reply.md").split("\n\n")[1]
        self.assertEqual(len(set(openings.values())), 3)
        self.assertIn("treat it as a lead", openings["once"])
        self.assertIn("the explanation that fits so far", openings["repeated"])
        self.assertIn("three times out of three", openings["reversal"])
        self.assertIn("to raise the tier", self.run_cmd(self.runner(World(), lab=self.lab), "handoff")[1] + "to raise the tier")

    def test_findings_list_each_scenario_once_per_block(self):
        m = self.settled()
        self.summarize(m)
        self.run_cmd(m, "handoff")
        findings = self.draft("findings.md")
        blocks = findings.split("\n- H")
        h1 = [b for b in blocks if b.startswith("1: Confirmed")][0]
        self.assertEqual((h1.count("  - C1 (symptom, 3 valid runs)"), h1.count("  - C2 (reversal, 2 valid runs)")), (1, 1))
        self.assertIn("check passed: all events arrive [5]", findings)                    # the exact detail strings
        for head in ("## Outcome", "## Confirmed and ruled out", "## Open", "## Facts for a KB", "## Expected and actual", "## Limits", "## Notes for the reply"):
            self.assertEqual(findings.count(head), 1, head)
        self.assertIn("Evidence tier for customer wording: reversal", findings)
        self.assertIn("- HC: The customer's setup differs. (needs a customer check: Send the pipeline stats.)", findings)
        self.assertIn("Requests the lab sent (recorded with s.repro):\n  [C1] GET events/_count", findings)
        self.assertIn("a KB article starts from \"Facts for a KB\"", findings)
        self.assertNotIn(self.lab, findings)

    def test_lab_values_are_replaced_and_counted(self):
        w = World()
        m = self.runner(w)
        m.STEP_FUNCS["C1"] = scenario_fn(m, w, "C1", True, False, {"H1": 0, "H2": 5}, requests=[
            ("Count the events", f"curl -s -u elastic:{m.PASS} http://zz9-es:9200/events/_count", "The count is 0.", False)])
        self.full(m)
        self.summarize(m, look_for="After the change, all five events should arrive on 127.0.0.1:19200.")
        m.PORTS = dict(es=19200)
        rc, out = self.run_cmd(m, "handoff")
        self.assertIn("lab address x1", out)
        self.assertIn("<elasticsearch-host>:9200", self.draft("reply.md"))
        self.assertIn("left out, the step never sent this request", out)                  # typed, not sent: not a tested request
        self.assertNotIn(m.PASS, self.draft("reply.md") + self.draft("findings.md"))


class Repro(Base):
    THREE = [("Create the index", 'PUT events\n{ "settings": { "number_of_shards": 1 } }', "The response says acknowledged true.", True),
             ("Count the events that arrived", "GET events/_count", "The count is 0 with the filter on.", True),
             ("Remove the index", "DELETE events", "The response says acknowledged true.", True)]

    def make(self, requests, c3=None):
        w = World()
        m = self.runner(w)
        m.STEP_FUNCS["C1"] = scenario_fn(m, w, "C1", True, False, {"H1": 0, "H2": 5}, requests=requests)
        if c3:
            m.STEP_FUNCS["C3"] = c3(m, w)
        self.full(m)
        self.summarize(m)
        return m

    def test_one_request_goes_inline_three_make_a_file(self):
        m = self.make(COUNT)
        self.assertEqual(self.run_cmd(m, "handoff")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.lab, "drafts", "repro.txt")))
        self.assertIn("\n\nGET events/_count\n\nAfter the change", self.draft("reply.md"))
        shutil.rmtree(os.path.join(self.lab, "results")); shutil.rmtree(os.path.join(self.lab, "drafts"))
        m = self.make(self.THREE)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertIn("drafts/repro.txt holds the tested requests", out)
        repro = self.draft("repro.txt")
        self.assertNotIn("GET events/_count", self.draft("reply.md"))
        self.assertTrue(repro.startswith("# Case 01234567 - the requests from our test, in order\n"))
        self.assertIn("Every request below was sent in our test on Fake component 1.2.3.", repro)
        body = repro.split("# 3. Clean up")[0]
        self.assertEqual(body.count("# What to look for: "), 2)                           # one after every request
        for req in ("PUT events\n{", "GET events/_count"):
            self.assertRegex(body, re.escape(req) + r"[^#]*\n\n# What to look for: ")
        self.assertTrue(repro.rstrip().endswith("# Not tested here: We tested with five events on one node."))
        self.assertIn("# 3. Clean up\nDELETE events\n", repro)
        for bad in ("zz9", m.PASS, "H1", "C1"):
            self.assertNotIn(bad, repro)

    def test_no_clean_up_recorded_is_said(self):
        m = self.make(self.THREE[:2])
        rc, out = self.run_cmd(m, "handoff")
        self.assertIn("repro.txt has no clean-up step", out)
        self.assertIn("# Clean up: no clean-up request was recorded in our test.", self.draft("repro.txt"))

    def test_only_requests_that_ran_in_runs_that_count(self):
        m = self.make(self.THREE + [("Typed, never sent", "GET typed/_search", "x", False)])
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("typed/_search", self.draft("repro.txt"))
        self.assertIn("C1: left out, the step never sent this request through es(), http() or sh(): GET typed/_search", out)
        st, ev = self.ev(m)
        self.assertEqual([e["executed"] for e in m.get_step(st, "C1")["runs"][-1]["repro"]], [True, True, True, False])
        entries, notes = m.deliver.repro_entries(st, ev, "H2")            # C1 refutes H2: for that answer its requests are not a repro
        self.assertEqual([e["scenario"] for e in entries if e["scenario"] == "C1"], [])
        self.assertIn("C1: its recorded requests are left out (the run did not count or did not fit the answer)", notes)
        # a run that does not count: nothing of the lab reaches a customer file, and the earlier drafts stop looking current
        w = World()
        m.STEP_FUNCS["C3"] = scenario_fn(m, w, "C3", False, True, {"H1": 5, "H2": 0}, requests=[("Other", "GET never/_count", "x", True)], invalid="the sender was not ready")
        self.run_cmd(m, "C3")
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("nothing to hand off yet", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.lab, "drafts"))), ["findings.md", "reply.md.stale", "repro.txt.stale"])
        self.assertEqual(self.package(m)[0], 1)
        st = m.load_state()
        s = m.Step(st, "C1")
        with self.assertRaises(ValueError):
            s.repro("no look_for", "GET x", "")
        m.labcore.core._CUR[0] = None


GOOD = f"""Hi Dana,

The [drop processor]({DOC}) at the end of your pipeline is discarding these events. It did so in three tests out of three.

To keep the events, remove it and check that the count matches what you send.

Best regards,
Sam
"""


class Lint(Base):
    def lint(self, text, version="9.5", **kw):
        m = getattr(self, "m", None) or self.runner()
        self.m = m
        return m.deliver.lint_customer_text(text, version, **kw)

    def errors(self, text, version="9.5", **kw):
        return [(p["rule"], p["text"]) for p in self.lint(text, version, **kw) if p["level"] == "error"]

    def test_one_failing_fixture_per_rule(self):
        self.assertEqual(self.lint(GOOD), [])
        long = GOOD.replace("To keep", "word " * 250 + "\n\nTo keep")
        cases = {
            "long dash": GOOD.replace("events. It", "events \u2014 it"), "emoji": GOOD.replace("Hi Dana,", "Hi Dana \u2705,"),
            "colon": GOOD.replace("To keep the events, remove it", "Here is the answer: remove it"), "semicolon": GOOD.replace("remove it and", "remove it; then"),
            "list": GOOD.replace("To keep", "- remove it\n- count again\n\nTo keep"), "list ": GOOD.replace("To keep", "1. Could you send the pipeline?\n\nTo keep"),
            "header or bold": GOOD.replace("To keep", "## Answer\n\nTo keep"), "header or bold ": GOOD.replace("remove it", "**remove it**"),
            "length": long, "link": GOOD.replace("you send.", f"you send. See the [page]({DOC}) again."),
            "link ": GOOD.replace(DOC, "https://discuss.example.net/t/drop/1"), "link  ": GOOD.replace(f"[drop processor]({DOC})", "drop processor"),
            "left over": GOOD.replace(DOC, "DOC?"), "left over ": GOOD.replace("Hi Dana,", "Hi <name>,"),
            "banned word": GOOD.replace("your pipeline", "the customer's pipeline"), "banned word ": GOOD.replace("To keep", "After that we can close the case. To keep"),
            "banned word  ": GOOD.replace("in three tests out of three", "and H1 was reproduced with reversal"), "sign-off": GOOD.replace("Sam\n", ""),
            "sign-off ": GOOD.replace("Best regards,\nSam\n", "Sam\n"), "reader test": GOOD.replace("Hi Dana,\n\n", ""),
            "reader test ": GOOD.replace("The [drop", "Thank you for your patience. The [drop"),
        }
        for rule, text in cases.items():
            self.assertNotEqual(text, GOOD, rule)
            self.assertIn(rule.strip(), [r for r, _ in self.errors(text)], (rule, self.lint(text)))
        self.assertIn("261 words (limit 260)", [t for _, t in self.errors(GOOD.replace("To keep", "word " * 219 + "\n\nTo keep"))])
        self.assertEqual(self.errors(GOOD.replace("To keep", "word " * 218 + "\n\nTo keep")), [])
        self.assertIn(("link", "not an official documentation link (only https://www.elastic.co/... is allowed in a customer text): https://discuss.example.net/t/drop/1"),
                      self.errors(cases["link "]))
        warn = [p for p in self.lint(GOOD.replace("To keep the events, remove it and check that the count matches what you send.", "It is by design.")) if p["level"] == "warn"]
        self.assertEqual([p["text"] for p in warn], ["no next step: the reader cannot tell what to do now"])

    def test_code_urls_and_times_are_not_prose(self):
        ok = GOOD.replace("To keep", "The first loss was at 10:42 and the second at 10:42:07.\n\n```\nGET _ingest/pipeline/x\n{ \"a\": \"b; c\" }\n```\n\n"
                                     "PUT idx/_doc/1\n{\n  \"message\": \"a: b; c\"\n}\n\nTo keep")
        self.assertEqual(self.errors(ok), [])
        old = "https://www.elastic.co/guide/en/elasticsearch/reference/8.19/drop-processor.html"
        self.assertEqual(self.errors(GOOD.replace(DOC, old), "8.19"), [])
        self.assertEqual(self.errors(GOOD, "serverless"), [])
        tier = GOOD.replace("is discarding", "causes the loss of")
        self.assertEqual(self.errors(tier, tier="reversal"), [])

    def test_sample_replies_pass(self):
        for name in ("reply_settled.md", "reply_inconclusive.md"):
            text = open(os.path.join(SKILL, "tests", "fixtures", name), encoding="utf-8").read()
            self.assertEqual(self.lint(text), [], name)
            self.assertTrue(self.fetched, name)

    def test_lint_command(self):
        m = self.runner(World())
        path = os.path.join(self.tmp, "final.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(GOOD)
        rc, out = self.run_cmd(m, "lint", path)
        self.assertEqual((rc, out.splitlines()[0]), (0, "lint final.md (customer version: 9.5): ok"))
        self.assertEqual(self.run_cmd(m, "lint", path, "--version", "8.19")[0], 1)
        self.assertEqual(self.run_cmd(m, "lint")[0], 2)
        self.assertEqual(self.run_cmd(m, "lint", os.path.join(self.tmp, "missing.md"))[0], 2)
        with open(path, "w", encoding="utf-8") as f:
            f.write(GOOD.replace("these events", "these events on zz9-es"))
        rc, out = self.run_cmd(m, "lint", path)                           # inside a lab the content check runs too
        self.assertEqual(rc, 1)
        self.assertIn("content check (customer): final.md:3: lab container prefix: zz9-*** (4 characters)", out)
        t = self.runner(lab=TEMPLATES)                                    # from the skill folder: any text, nothing written
        with open(path, "w", encoding="utf-8") as f:
            f.write(GOOD)
        before = sorted(os.listdir(TEMPLATES))
        rc, out = self.run_cmd(t, "lint", path, "--serverless")
        self.assertEqual((rc, sorted(os.listdir(TEMPLATES))), (0, before), out)
        rc, out = self.run_cmd(t, "lint", path)
        self.assertEqual(rc, 0)
        self.assertIn("the customer's version is not known, so the link format was not checked", out)


class DocLinks(Base):
    """The link format follows the customer's version, and no link is accepted before it was fetched."""
    GUIDE = "https://www.elastic.co/guide/en/elasticsearch/reference/{}/drop-processor.html"

    def test_format_follows_the_version(self):
        d = self.runner().deliver
        f = d.link_format_problem
        for version in ("9.5", "9.0", "10.1", "serverless"):
            self.assertEqual(f(DOC, version), "", version)
            self.assertIn("use https://www.elastic.co/docs/", f(self.GUIDE.format("8.19"), version))
        for version in ("8.19", "7.17", "6.8"):
            self.assertEqual(f(self.GUIDE.format(version), version), "", version)
            self.assertIn(f"use https://www.elastic.co/guide/en/<product>/<area>/{version}/", f(DOC, version))
            for word in ("current", "master"):
                self.assertEqual(f(self.GUIDE.format(word), version), f"\"{word}\" is not a version: write the customer's version, /{version}/")
        self.assertEqual(f(self.GUIDE.format("8.18"), "8.19"), "the link is for 8.18 and the customer runs 8.19")
        self.assertIn("not a versioned /guide/ link", f("https://www.elastic.co/blog/x", "8.19"))
        self.assertIn("not an official documentation link", f("https://elastic.co.evil.example/docs/x", "9.5"))
        self.assertIn("not an official documentation link", f("http://www.elastic.co/docs/x", "9.5"))
        self.assertEqual(f(DOC, ""), "")                                  # unknown version: the format is not judged, and lint says so
        self.assertEqual([d.customer_version(x) for x in ("Elasticsearch 8.19.3 and Logstash 8.19.3", "9.5.4", "Serverless project", "v8.4", "none", "")],
                         ["8.19", "9.5", "serverless", "8.4", "", ""])

    def test_version_comes_from_the_lab(self):
        m = self.runner(World())
        d = m.deliver
        m.CUSTOMER_VERSION = ""
        m.INTAKE["versions"] = "Elasticsearch 8.19.3, Logstash 8.19.3"
        self.assertEqual(d.lab_customer_version(), "8.19")
        m.INTAKE["platform"] = "Elastic Cloud Serverless"
        self.assertEqual(d.lab_customer_version(), "serverless")
        m.CUSTOMER_VERSION = "9.5.6"
        self.assertEqual(d.lab_customer_version(), "9.5")
        m.CUSTOMER_VERSION, m.INTAKE, m.ES_VERSION = "", dict(versions="unknown: asked"), "8.19.13"
        self.assertEqual(d.lab_customer_version(), "8.19")

    def test_every_link_is_fetched_and_only_200_is_accepted(self):
        d = self.runner().deliver
        g819, gone, down, moved = self.GUIDE.format("8.19"), self.GUIDE.format("8.19").replace("drop", "gone"), self.GUIDE.format("8.19").replace("drop", "down"), \
            self.GUIDE.format("8.19").replace("drop", "moved")
        self.net.update({gone: (404, gone, ""), down: (0, down, "URLError: no route"), moved: (200, "https://www.elastic.co/docs/reference/x", "")})
        res = {r["url"]: r for r in d.check_links([g819, gone, down, moved, g819], "8.19")}
        self.assertEqual(len(res), 4)                                     # the same link is fetched once
        self.assertEqual((res[g819]["ok"], res[g819]["verified"], res[g819]["problem"]), (True, True, ""))
        self.assertEqual((res[gone]["ok"], res[gone]["problem"]), (False, "HTTP 404"))
        self.assertEqual((res[down]["ok"], res[down]["verified"]), (False, False))
        self.assertIn("could not be fetched (URLError: no route): not verified", res[down]["problem"])
        self.assertEqual((res[moved]["ok"], res[moved]["verified"]), (False, False))
        self.assertIn("redirected away from the versioned page to https://www.elastic.co/docs/reference/x", res[moved]["problem"])
        self.assertEqual(sorted(self.fetched), sorted([g819, gone, down, moved]))
        del self.fetched[:]
        bad = d.check_links([DOC], "8.19")[0]                              # wrong format: refused before any fetch
        self.assertEqual((bad["ok"], self.fetched), (False, []))
        self.net[DOC] = (200, DOC + "/", "")                               # a redirect inside /docs/ is fine
        self.assertTrue(d.check_links([DOC], "9.5")[0]["ok"])

    def test_offline_says_not_verified_loudly(self):
        m = self.runner(World())
        d = m.deliver
        res = d.check_links([DOC], "9.5", True)[0]
        self.assertEqual((res["ok"], res["verified"], res["problem"], self.fetched), (False, False, "LINK NOT VERIFIED (offline)", []))
        lines, ok = d.lint_report(d.lint_customer_text(GOOD, "9.5", is_offline=True), "x")
        self.assertFalse(ok)
        self.assertIn("  !! LINKS NOT VERIFIED. A link is accepted only after it was fetched and answered HTTP 200.", lines)
        os.environ["LAB_OFFLINE"] = "1"
        self.assertFalse(d.check_links([DOC], "9.5")[0]["ok"])
        os.environ["LAB_OFFLINE"] = ""
        self.full(m)
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff", "--offline")
        self.assertEqual(rc, 1)
        self.assertIn("LINKS NOT VERIFIED", out)
        self.assertEqual(self.fetched, [])
        self.assertIn(DOC, self.draft("reply.md"))                         # kept in the draft; the lint is what stops it
        path = os.path.join(self.lab, "drafts", "reply.md")
        self.assertEqual(self.run_cmd(m, "lint", path, "--offline")[0], 1)
        self.assertEqual(self.run_cmd(m, "lint", path)[0], 0)

    def test_handoff_never_keeps_a_link_that_failed(self):
        m = self.runner(World())
        self.full(m)
        self.net[DOC] = (404, DOC, "")
        self.summarize(m)
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn(f"!! link not accepted, left as DOC? in the reply: HTTP 404: {DOC}", out)
        reply = self.draft("reply.md")
        self.assertIn("The [drop filter](DOC?) in your pipeline", reply)
        self.assertNotIn(DOC, reply)
        self.assertIn("\"DOC?\" was left in the text", out)
        del self.net[DOC]
        m.CUSTOMER_VERSION = "8.19"                                         # the same link for an 8.x customer: wrong format
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 1)
        self.assertIn("the customer runs 8.19: use https://www.elastic.co/guide/en/<product>/<area>/8.19/", out)
        self.summarize(m, links={"drop filter": "https://www.elastic.co/guide/en/logstash/8.19/plugins-filters-drop.html"})
        rc, out = self.run_cmd(m, "handoff")
        self.assertEqual(rc, 0, out)
        self.assertIn("customer version for doc links: 8.19", out)

    def test_real_fetch_reports_errors_without_raising(self):
        d = self.runner().deliver
        real = d.__class__                                                # (module) the mock is on the instance: take the real function from the source
        src = open(os.path.join(self.lab, "labcore", "deliver.py"), encoding="utf-8").read()
        self.assertIn('"User-Agent": "Mozilla/5.0 (doc-link-check)"', src)  # a generic client name, nothing about the user
        ns = {}
        exec(compile("import urllib.request, urllib.error\n" + src.split("def _fetch", 1)[0].count("\n") * "\n" + "def _fetch" + src.split("def _fetch", 1)[1].split("\ndef ", 1)[0],
                     "deliver.py", "exec"), ns)
        status, final, err = ns["_fetch"]("http://127.0.0.1:9/nothing", timeout=2)
        self.assertEqual(status, 0)
        self.assertTrue(err)


def b64(s):
    return base64.b64encode(s.encode()).decode()


PEM = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n-----END PRIVATE KEY-----"
# (what it is, the planted text, the string that must never be in a shipped file). The set of C's experiment, rebuilt.
PLANTS = [
    ("internal e-mail", "Write to jane.roe@corp.example.net for the notes.", "jane.roe@corp.example.net"),
    ("internal KB link", "See https://intranet.example.net/knowledge/view/abc123 first.", "intranet.example.net"),
    ("colleague in LEAK_NAMES", "Jane Roe looked at this.", "Jane Roe"),
    ("home folder", "Saved under /Us" + "ers/msouza/tickets.", "/Us" + "ers/msouza"),
    ("Salesforce link", "https://example.lightning.force.com/lightning/r/Case/5004x00000AbCdE/view", "lightning.force.com"),
    ("lab container", "The node zz9-es answered on 9200.", "zz9-es"),
    ("lab password in clear", "Log in with elastic and s3cretlab.", "s3cretlab"),
    ("PEM block in a config", "ssl_key => \"" + PEM + "\"", "BEGIN PRIVATE KEY"),
    ("third-party e-mail", "Reported by ops@customer-corp.example.net on Monday.", "ops@customer-corp.example.net"),
    ("private repo link", "https://github.com/example-org/private-repo/issues/4711", "private-repo"),
    ("private repo short form", "Same as example-org/private-repo#4711.", "private-repo#4711"),
    ("SDH number", "Engineering tracks it in SDH 12345.", "SDH 12345"),
    ("Slack link", "https://app.slack.com/client/T024F/C06ABCDEF/thread/1", "app.slack.com"),
    ("upload link with a token", "curl -H 'Authorization: Bearer abcDEF123456ghiJKL789mno' https://upload.elastic.co/d/a1b2c3", "abcDEF123456ghiJKL789mno"),
    ("deployment URL", "https://my-deploy-a1b2c3.es.us-east-1.aws.cloud.es.io:9243", "cloud.es.io"),
    ("lab volume", "The volume zz9_esdata was removed.", "zz9_esdata"),
    ("lab encryption key", "xpack.security.encryptionKey: zz9labencryptionkey0123456789abcd", "zz9labencryptionkey0123456789abcd"),
    ("colleague from the names file", "Joao Pereira said it is expected.", "Joao Pereira"),
    ("GitHub handle", "Thanks @jpereira-dev for the hint.", "@jpereira-dev"),
    ("lab password in a Basic header", "Authorization: Basic " + b64("elastic:s3cretlab"), b64("elastic:s3cretlab")),
    ("second password, not declared", "password: \"Other#Pass99x\"", "Other#Pass99x"),
    ("API key", "Authorization: ApiKey Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm" + "90YXJlYWxhcGlrZXkwMDAwMDAwMA==", "Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm" + "90YXJlYWxhcGlrZXkwMDAwMDAwMA"),
    ("service account token", "AAEAAWVsYXN0aWMvZmxlZXQtc2VydmVyL3Rva2VuLTE3OTk6YWJjZGVm", "AAEAAWVsYXN0aWMvZmxlZXQtc2VydmVyL3Rva2VuLTE3OTk6YWJjZGVm"),
    ("JWT", "id_token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIi"),
    ("AWS access key id", "access key AKIAIOSFODNN7EXAMPLE was used", "AKIAIOSFODNN7EXAMPLE"),
    ("private IPv4", "The node at 10.12.0.7 lost them.", "10.12.0.7"),
    ("public IPv4", "Requests came from 34.120.55.9.", "34.120.55.9"),
    ("ticket folder", "Copied from ~/tickets/07654321-Acme/lab1.", "07654321-Acme"),
    ("linux home", "Logs are in /home/" + "jdoe/logs.", "/home/" + "jdoe"),
    ("another customer", "Globex Corp had the same last month.", "Globex Corp"),
    ("another case number", "The same as in case 07654321.", "07654321"),
    ("cloud VM and project", "It ran on lab-vm-eu1 in project support-lab-proj.", "lab-vm-eu1"),
    ("note to the engineer", "Tell the customer the pipeline did not break.", "Tell the customer"),
    ("declared secret, HTML-escaped", "the value was p&amp;ss&lt;w0rd9 in the page", "p&amp;ss&lt;w0rd9"),
]


class Bundle(Base):
    """`package`: on request only, minimal, deny by default."""

    def make(self, **kw):
        m = self.runner(World())
        m.LEAK_NAMES, m.SECRETS, m.KIBANA_ENCRYPTIONKEY, m.LAB_NAMES = ["Jane Roe"], ["p&ss<w0rd9"], "zz9labencryptionkey0123456789abcd", ["lab-vm-eu1", "support-lab-proj"]
        for k, v in kw.items():
            setattr(m, k, v)
        with open(self.env["LAB_LEAK_NAMES"], "w", encoding="utf-8") as f:
            f.write("# colleagues and handles\nJoao Pereira\n@jpereira-dev\ncustomer: Globex Corp\n")
        self.full(m)
        self.summarize(m)
        return m

    def plant(self, m, where, text):
        """Put a text where real leaks come from: a customer field, the output of a recorded request, a config file."""
        self.summarize(m, **({"facts": [text]} if where == "customer field" else {}))
        st = m.load_state()
        entry = m.get_step(st, "C1")["runs"][-1]["repro"][0]
        entry.update(output=text if where == "repro output" else '{"count": 0}', file="conf/snippet.conf" if where == "config file" else None)
        m.save_state(st)
        with open(os.path.join(self.lab, "conf", "snippet.conf"), "w", encoding="utf-8") as f:
            f.write(f"filter {{\n  # {text}\n  drop {{ }}\n}}\n" if "\n" not in text else text + "\n")

    def test_only_on_request_with_a_reason(self):
        m = self.make()
        for argv in (["package"], ["package", "--for", "customer"], ["package", "--for=customer", "--reason=x"], ["package", "--for", "everyone", "--reason", "they asked for it"],
                     ["package", "--reason", "the lab is finished now"]):
            rc, out = self.run_cmd(m, *argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("a zip is built only when someone asked for it", out)
        self.assertFalse([f for f in os.listdir(self.lab) if "bundle" in f or f.endswith(".zip")])
        self.assertEqual(self.run_cmd(m, "package", "--colour")[0], 2)

    def test_34_planted_leaks_none_ships(self):
        self.assertGreaterEqual(len(PLANTS), 34)
        self.assertEqual(len({p[0] for p in PLANTS}), len(PLANTS))
        m = self.make()
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)                                       # the clean lab does build: the test below is not passing on a broken bundle
        shipped, blocked, replaced = [], 0, 0
        for label, text, needle in PLANTS:
            for where in ("customer field", "repro output", "config file"):
                self.plant(m, where, text)
                rc, out, files = self.package(m)
                raw = b"".join(open(os.path.join(self.lab, f), "rb").read() for f in os.listdir(self.lab) if f.startswith("bundle-"))
                blob = "\n".join(files.values())
                if needle in blob or html.unescape(needle) in html.unescape(blob) or needle.encode() in raw:
                    shipped.append((label, where))
                if rc == 0:
                    replaced += 1                                          # built: only because the value was replaced by a placeholder first
                    self.assertIn("lab values replaced: ", out)
                    self.assertNotIn("replaced: nothing", out, (label, where))
                else:
                    blocked += 1
                    self.assertEqual((rc, files), (1, {}), (label, where))
                    self.assertRegex(out, r"(?m)^  - \S+:(\d+|-): .+: .{0,4}\*\*\* \(\d+ characters\)$", (label, where))     # file:line: rule: masked excerpt
                    self.assertNotIn(needle, out, (label, where))          # the message does not leak it a second time
        self.assertEqual(shipped, [])
        self.assertEqual(blocked + replaced, 3 * len(PLANTS))
        ctx = m.labcore.commands.leak_context("customer")                 # the same plants at the end of a sentence, in brackets, in quotes
        for label, text, needle in PLANTS:
            for form in (text, text.rstrip(".") + ".", f"({text})", f'"{text}",', f"x={text};"):
                self.assertTrue(m.leaks.scan({"f.txt": form}, ctx), (label, form))
        self.assertGreaterEqual(blocked, 3 * 28)
        # all of them at once, in all three places
        self.plant(m, "config file", "\n".join(t for _, t, _ in PLANTS))
        st = m.load_state()
        m.get_step(st, "C1")["runs"][-1]["repro"][0]["output"] = "\n".join(t for _, t, _ in PLANTS)
        m.save_state(st)
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}))
        self.assertGreaterEqual(int(re.search(r"found (\d+) problems", out).group(1)), 34)
        for _, _, needle in PLANTS:
            self.assertNotIn(needle, out)
        # the same texts never reach the reply or the repro file unseen either
        for label, text, needle in PLANTS:
            self.plant(m, "customer field", text)
            rc, out = self.run_cmd(m, "handoff")
            if rc == 0:
                self.assertNotIn(needle, self.draft("reply.md"), label)
            else:
                self.assertRegex(out, r"content check \(customer\)|lint drafts/reply.md: [1-9]", label)

    def test_secret_in_every_encoding(self):
        lk = self.runner().leaks
        secret = 'p&ss<w"rd9+x'
        ctx = lk.context("engineering", secrets=[secret, "s3cretlab"])
        long = b64("elastic:" + secret + ":and-a-long-tail-to-wrap-the-line")
        forms = {"clear text": secret, "base64": b64(secret), "base64 ": b64("elastic:" + secret), "base64  ": "Authorization: Basic " + b64("u:" + "s3cretlab"),
                 "URL-encoded": urllib.parse.quote(secret, safe=""), "HTML-escaped": html.escape(secret), "JSON-escaped": json.dumps({"p": secret}), "hex": secret.encode().hex(),
                 "with line breaks removed": long[:20] + "\n" + long[20:], "with line breaks removed ": long[:20] + "\r\n    " + long[20:]}
        for enc, text in forms.items():
            hits = lk.scan({"f.txt": "x " + text + " y"}, ctx)
            self.assertTrue([h for h in hits if "lab password or secret" in h["rule"] and enc.strip() in h["rule"]], (enc, hits))
            self.assertNotIn(secret, json.dumps(hits))
        self.assertEqual(lk.scan({"f.txt": "the password field is empty, base64 of nothing"}, ctx), [])
        self.assertTrue(lk.scan({"s3cretlab.txt": "clean"}, ctx))            # a file name is checked too

    def test_a_secret_with_markup_characters_never_ships(self):
        secret = 'p&ss<w"rd9'
        m = self.make(SECRETS=[secret])
        self.plant(m, "customer field", f"The password {secret} was used.")
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertIn("lab password or secret x1", out)
        self.assertIn("The password <password> was used.", files["README.txt"])
        raw = open(os.path.join(self.lab, "bundle-01234567-customer.zip"), "rb").read()
        for _, variant in m.leaks.secret_variants(secret):
            self.assertNotIn(variant, "\n".join(files.values()))
            self.assertNotIn(variant.encode(), raw)
        for form in (html.escape(secret), json.dumps(secret)[1:-1], urllib.parse.quote(secret)):
            self.plant(m, "repro output", f"value={form}")
            self.assertEqual(self.package(m)[0], 1, form)

    def test_prefix_forms_and_allow_list(self):
        lk = self.runner().leaks
        ctx = lk.context("customer", prefix="zz9", secrets=["s3cretlab"], case="01234567")
        for text in ("zz9-es", "zz9_esdata", "zz9.local", "zz9labkey", "ZZ9-ES", "http://zz9-kib:5601"):
            self.assertTrue([h for h in lk.scan({"f": text}, ctx) if "lab container prefix" in h["rule"]], text)
        sha = hashlib.sha256(b"x").hexdigest()
        for text in ("zz90 units", "pizza-es", "see https://www.elastic.co/docs/reference/x", "curl localhost:9200", "bound to 127.0.0.1", "PUT http://<elasticsearch-host>:9200/x",
                     f'"sha256": "{sha}"', "docker.elastic.co/elasticsearch/elasticsearch:9.5.4", "case 01234567", "user@example.com", "the @timestamp field", "203.0.113.7",
                     "logs-app-default", "version 8.19.13"):
            self.assertEqual(lk.scan({"f": text}, ctx), [], text)
        self.assertTrue(lk.scan({"f": f"token {sha}"}, ctx))                  # a long random value is a secret unless the line says what it is
        ctx = lk.context("customer", allow=["internal-kb.example.net"])
        self.assertEqual(lk.scan({"f": "see https://internal-kb.example.net/a"}, ctx), [])
        self.assertEqual(ctx["allowed"], {"https://internal-kb.example.net": 1})
        m = self.make(LEAK_ALLOW=["10.12.0.7"])
        self.plant(m, "customer field", "The node at 10.12.0.7 lost them.")
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(files["MANIFEST.json"])["content_check"]["allowed_by_the_engineer"], {"10.12.0.7": 1})

    def test_manifest_and_review_list(self):
        m = self.make()
        rc, out, files = self.package(m)
        self.assertEqual(rc, 0, out)
        man = json.loads(files["MANIFEST.json"])
        self.assertEqual(sorted(f["path"] for f in man["files"]), sorted(n for n in files if n != "MANIFEST.json"))
        for f in man["files"]:
            self.assertEqual((f["sha256"], f["bytes"]), (hashlib.sha256(files[f["path"]].encode()).hexdigest(), len(files[f["path"]].encode())), f["path"])
        self.assertEqual((man["audience"], man["reason"], man["case"], man["content_check"]["result"], man["content_check"]["profile"]),
                         ("customer", "Dana asked for the requests we used", "01234567", "clean", "customer"))
        self.assertEqual(man["evidence"], "symptom 3 of 3 runs, undone 2 of 2 runs, baseline 3 runs")
        for bad in (self.lab, self.tmp, "labtester", "zz9", m.PASS):
            self.assertNotIn(bad, files["MANIFEST.json"])
        review = os.path.join(self.lab, "bundle-01234567-customer.REVIEW.txt")
        self.assertTrue(os.path.exists(review))
        self.assertIn("A scan cannot judge names", open(review).read())
        self.assertIn("README.txt: <elasticsearch-host>", open(review).read())
        for n in files:
            self.assertFalse(n.endswith((".html", ".py", ".zip")) or "state" in n or "REVIEW" in n or "report" in n, n)
        readme = files["README.txt"]
        for part in ("WHAT THIS IS", "It is not a fix.", "WHAT WE SAW", "HOW TO RUN IT", "WHAT TO SEND BACK IF YOUR RESULT DIFFERS", "WHAT THIS DOES NOT SHOW", "FILES",
                     "There is no password, key or token in this bundle."):
            self.assertIn(part, readme)
        self.assertNotRegex(readme, r"\bH[0-9L]\b|\bC[0-9]\b|reproduced|hypothes|the lab\b")
        # a later run that finds a problem removes the zip that was built before
        self.plant(m, "customer field", "See SDH 12345.")
        self.assertEqual(self.package(m)[0], 1)
        self.assertFalse([f for f in os.listdir(self.lab) if f.startswith("bundle-01234567-customer")])

    def test_profiles(self):
        m = self.make(CUSTOMER_NAMES=["Initech"])
        link, own = "https://github.com/example-org/sdh-example/issues/1 and H1 in C1", "Initech runs this on six nodes."
        ctx = {p: m.labcore.commands.leak_context(p) for p in ("customer", "engineering", "kb")}
        rules = lambda p, text: [h["rule"] for h in m.leaks.scan({"f": text}, ctx[p])]
        self.assertEqual(rules("engineering", link), [])
        self.assertTrue(rules("customer", link))
        self.assertEqual(rules("customer", own), [])
        self.assertEqual(rules("kb", own), ["listed name (colleague, handle or customer)"])
        self.assertEqual(rules("engineering", "Globex Corp had it too"), ["listed name (colleague, handle or customer)"])      # another customer: never, for anyone
        for p in ctx:
            self.assertTrue(rules(p, f"password {m.PASS}"), p)
            self.assertTrue(rules(p, "Authorization: ApiKey Tm90QVJlYWxLZXlJZDAwMDAwMDA6bm90YXJl"), p)
        self.assertEqual(rules("customer", "case 01234567"), [])
        self.assertEqual(rules("kb", "case 01234567"), ["another case number"])
        # the engineering bundle: raw evidence, neutral names, the reason in the manifest
        st = m.load_state()
        m.get_step(st, "C1")["commands"] = [f"docker exec zz9-es curl -u elastic:{m.PASS} localhost:9200"]
        m.save_state(st)
        rc, out, files = self.package(m, "engineering", "the developer asked for the raw observations")
        self.assertEqual(rc, 0, out)
        self.assertIn("docker exec lab-es curl -u elastic:<password> localhost:9200", files["repro/commands.txt"])
        self.assertIn("findings.md", files)
        self.assertIn("Reason for this bundle: the developer asked for the raw observations", files["README.txt"])
        self.assertIn("expected/C1.txt", files)
        self.assertNotIn("zz9", "\n".join(files.values()))

    def test_binary_file_is_refused_not_skipped(self):
        m = self.make()
        st = m.load_state()
        m.get_step(st, "C1")["runs"][-1]["repro"][0]["file"] = "conf/dump.bin"
        m.save_state(st)
        with open(os.path.join(self.lab, "conf", "dump.bin"), "wb") as f:
            f.write(b"\x00\x01\x02PK\x03\x04" * 20)
        rc, out, files = self.package(m)
        self.assertEqual((rc, files), (1, {}), out)
        self.assertIn("repro/dump.bin:-: file refused: it is a binary file", out)
        for name, why in (("../../outside.conf", "outside the lab folder"), ("conf/missing.conf", "No such file")):
            m.get_step(st, "C1")["runs"][-1]["repro"][0]["file"] = name
            m.save_state(st)
            rc, out, files = self.package(m)
            self.assertEqual((rc, files), (1, {}), name)
            self.assertIn(why, out)

    def test_names_file_location(self):
        lk = self.runner().leaks
        self.assertEqual(lk.names_file(), self.env["LAB_LEAK_NAMES"])
        os.environ["LAB_LEAK_NAMES"] = ""
        os.environ["LAB_HOME"] = os.path.join(self.tmp, "home")
        self.addCleanup(os.environ.pop, "LAB_HOME", None)
        self.assertEqual(lk.names_file(), os.path.join(self.tmp, "home", "leak-names.txt"))
        self.assertEqual(lk.known_names(["Jane Roe", "ab"]), (["Jane Roe", "labtester"], []))
        lk._git_user = lambda: "Ana Lima"
        self.assertEqual(lk.known_names()[0], ["Ana", "Ana Lima", "Lima", "labtester"])


class SourceHygiene(unittest.TestCase):
    def test_no_long_dash_and_files_compile(self):
        for root, _, files in os.walk(SKILL):
            for f in files:
                if f.endswith((".py", ".md", ".jsonl", ".html", ".txt")):          # the page template and the fixtures too
                    text = open(os.path.join(root, f), encoding="utf-8").read()
                    self.assertNotIn("\u2014", text, f)
                    if f.endswith(".py"):
                        compile(text, f, "exec")


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
