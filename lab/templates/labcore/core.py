"""labcore.core: the lab's config view (L), state file (atomic, locked, merged), Step, helpers and the evaluation.

State safety:
- Every save takes results/.lock, re-reads results/state.json, merges (three-way against what this process last
  saw), writes a temp file and renames it. Two processes can run different steps and neither loses a run.
- A running step records its pid and start time. When that process is gone (killed, tool timeout), the next command
  marks the step "interrupted": an invalid run that counts for no hypothesis.
"""
import base64, contextlib, copy, datetime, hashlib, json, math, os, re, secrets, shutil, signal, subprocess, time, urllib.error, urllib.request

from . import SKILL_VERSION, STATE_SCHEMA, stack_helpers as stack, lab_tools as tools

try:
    import fcntl
except ImportError:      # no file locking on this platform: single process use only
    fcntl = None


# ============================================================================ the lab's config, read at call time
class _Lab:
    """Attribute view of the lab's run_lab.py globals: L.PREFIX is whatever that file holds right now."""

    def __init__(self):
        object.__setattr__(self, "_g", {})

    def __getattr__(self, k):
        try:
            return self._g[k]
        except KeyError:
            raise AttributeError(k)

    def __setattr__(self, k, v):
        self._g[k] = v

    def get(self, k, default=None):
        return self._g.get(k, default)


L = _Lab()
_FORCE_FULL = [False]     # set by --full for one invocation

DEFAULTS = dict(
    MODE="fast", CASE="0000000", PREFIX="lab", ES_VERSION="0.0.0", PORTS={}, LS_API_URL="", TITLE="TODO: the question this lab answers",
    DIAGRAM_SVG="", TEARDOWN="python3 -I run_lab.py teardown --yes", FIDELITY_FOCUS=[], LEAK_NAMES=[], SECRETS=[],
    # Deliverables (references/deliverables.md): the name under "Best regards,", the customer's version when INTAKE does not
    # give it (decides the doc link format), strings the leak check may let through (each one is written into the manifest),
    # other names this lab created (VMs, cloud projects, kind clusters) and the customer's own names (kept out of KB text).
    SIGNATURE="", CUSTOMER_VERSION="", LEAK_ALLOW=[], LAB_NAMES=[], CUSTOMER_NAMES=[],
    INTAKE={}, HYPOTHESES={}, STEP_DEFS={}, STEP_ORDER=[], STEP_FUNCS={}, SKILL_DIR_HINT="",
    STEP_TIMEOUT=900,     # seconds one step may take before it is stopped and recorded as failed; per step: STEP_DEFS[id]["timeout"]
    # Determinism check before the "symptom plus reversal" label: the control and the symptom scenario need MIN_RUNS
    # independent runs each with the same outcome, and the reversal MIN_CYCLES. The numbers 3 and 2 are a judgment call,
    # not taken from a paper.
    MIN_RUNS=3, MIN_CYCLES=2)
INTAKE_LABELS = dict(versions="the exact version of each component", trigger="the trigger and its order of events",
                     config="the non-default configuration", platform="the platform")
SKILL_HOMES = ("~/.agents/skills/lab", "~/.claude/skills/lab", "~/.cursor/skills/lab")


def attach(g):
    object.__setattr__(L, "_g", g)
    lab = os.path.dirname(os.path.abspath(g["__file__"]))
    for k, v in DEFAULTS.items():
        g.setdefault(k, copy.deepcopy(v))
    g.setdefault("LAB", lab)
    g.setdefault("RESULTS", os.path.join(lab, "results"))
    g.setdefault("CONF", os.path.join(lab, "conf"))
    g.setdefault("DATA", os.path.join(lab, "data"))
    g.setdefault("STATE_FILE", os.path.join(lab, "results", "state.json"))
    g.setdefault("REPORT_FILE", os.path.join(lab, "report.html"))      # one stable location per lab: the same URL is reused
    g.setdefault("ES_PORT", (g["PORTS"] or {}).get("es", 19200))
    g.setdefault("ES_URL", f"http://127.0.0.1:{g['ES_PORT']}")
    g.setdefault("INTAKE_LABELS", INTAKE_LABELS)
    g.setdefault("SKILL_DIR", resolve_skill_dir())
    g.setdefault("PASS", lab_secret())


def mode():
    return "full" if _FORCE_FULL[0] or str(L.get("MODE", "fast")).lower() == "full" else "fast"


def net():
    return L.get("NET") or f"{L.PREFIX}-net"


def is_template():
    """True when this run_lab.py is the template inside the skill folder. Nothing is ever written there."""
    return os.path.isfile(os.path.join(os.path.dirname(L.LAB), "SKILL.md"))


def skill_candidates():
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))    # <skill>/templates/labcore/core.py
    return [here, L.get("SKILL_DIR_HINT") or ""] + [os.path.expanduser(p) for p in SKILL_HOMES]


def resolve_skill_dir():
    """The installed skill folder, or "" when there is none. Order: LAB_SKILL_DIR, the folder this file runs from when it
    is the skill itself, the path stamped into run_lab.py by `new`, then the usual install locations of the agent hosts.
    A lab works without it; only `seed` (the shipped gotchas) and the version comparison need it."""
    env = os.environ.get("LAB_SKILL_DIR")
    if env:
        return env if os.path.isdir(env) else ""
    return next((c for c in skill_candidates() if c and os.path.isfile(os.path.join(c, "SKILL.md"))), "")


def skill_warning():
    if L.get("SKILL_DIR"):
        return ""
    return ("!! the lab skill folder was not found (looked at LAB_SKILL_DIR, " + ", ".join(SKILL_HOMES) + "). The shipped gotchas are not "
            "searched and the version is not compared. Set LAB_SKILL_DIR to the folder that holds SKILL.md.")


def installed_version():
    try:
        with open(os.path.join(L.get("SKILL_DIR") or "", "SKILL.md"), encoding="utf-8") as f:
            m = re.search(r"^version:\s*([0-9][^\s]*)", f.read(2000), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def lab_secret(create=True):
    """The lab's own random password, kept in conf/.lab-secret (never in the skill, never in a package). It is made the
    first time a lab folder is used, so no two labs and no two people share one."""
    path = os.path.join(L.CONF, ".lab-secret")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        pass
    if not create or is_template():
        return ""
    pw = secrets.token_hex(12)
    os.makedirs(L.CONF, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pw + "\n")
    return pw


T = dict(      # engine wording only; the report's words are in report_ui.html (table L) and report.py
    bound="0 contrary results in {n} independent {runs}: a contrary rate of up to {pct}% is not ruled out (95% upper bound)",
    lbl_none="not tested", lbl_once="observed once", lbl_n="reproduced {n} times", lbl_rev="reproduced with reversal",
    reread="{k} runs of {sid} count as {n}: a run is independent only when the step declared its clean state with s.reset(...)",
    no_negative="No check was shown to fail on a bad input (s.negative_check): this control proves nothing yet.")


# ============================================================================ state
def now():
    return datetime.datetime.now().strftime("%H:%M:%S")


def stamp():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def is_scenario(d):
    return str(d.get("group", "")).lower().startswith("scen")


def get_step(st, sid):
    return next((s for s in st["steps"] if s["id"] == sid), None)


def _empty():
    return {"meta": {"title": L.TITLE, "env": {}, "running": False, "current": None, "summary": [], "answer": [], "limits": []}, "steps": []}


@contextlib.contextmanager
def _locked():
    """Exclusive lock for load-merge-save, held for milliseconds. Without fcntl there is no lock (one process only)."""
    os.makedirs(L.RESULTS, exist_ok=True)
    if fcntl is None:
        yield
        return
    with open(os.path.join(L.RESULTS, ".lock"), "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _read_disk():
    """(state or None, note). A damaged state.json (a crash cut it) falls back to state.json.bak, with a plain note."""
    if not os.path.exists(L.STATE_FILE):
        return None, ""
    try:
        return _read(L.STATE_FILE), ""
    except (ValueError, OSError) as e:
        bak = L.STATE_FILE + ".bak"
        try:
            return _read(bak), f"!! results/{os.path.basename(L.STATE_FILE)} is damaged ({type(e).__name__}); using the backup taken before the last step run"
        except (ValueError, OSError):
            raise SystemExit(f"{L.STATE_FILE} cannot be read ({type(e).__name__}: {e}) and there is no usable backup. It was probably cut by a crash. "
                             "Move the file away and run `python3 -I run_lab.py render`: the lab starts with an empty state and the steps must run again.")


def load_state():
    disk, note = _read_disk()
    if note:
        print(note, flush=True)
    st = disk or _empty()
    st["_base"] = copy.deepcopy({k: v for k, v in st.items() if k != "_base"}) if disk else None
    return st


def backup_state():
    try:
        if os.path.exists(L.STATE_FILE):
            _read(L.STATE_FILE)
            shutil.copyfile(L.STATE_FILE, L.STATE_FILE + ".bak")
    except (ValueError, OSError):
        pass


def _three(base, ours, disk, key):
    """One key of a three-way merge: our value when we changed it since `base`, else what is on disk."""
    if key in ours and ours.get(key) != (base or {}).get(key):
        return ours[key]
    return disk[key] if key in disk else ours.get(key)


def _merge(st, disk):
    """Bring what other processes wrote since we last read into `st`, keeping what this process changed. Step dicts
    that are ours keep their identity (a Step object holds one)."""
    base = st.get("_base") or {}
    b_steps = {s["id"]: s for s in base.get("steps", [])}
    o_steps = {s["id"]: s for s in st["steps"]}
    d_steps = {s["id"]: s for s in disk.get("steps", [])}
    steps = []
    for sid in list(o_steps) + [x for x in d_steps if x not in o_steps]:
        o, d, b = o_steps.get(sid), d_steps.get(sid), b_steps.get(sid)
        if o is not None and (d is None or o != b):
            if d is not None and d != b and len(d.get("runs", [])) > len((b or {}).get("runs", [])):     # both sides ran it: keep both sets of runs
                o["runs"] = d.get("runs", []) + o.get("runs", [])[len((b or {}).get("runs", [])):]
            steps.append(o)
        else:
            steps.append(d)
    st["steps"] = steps
    o_meta, d_meta, b_meta = st["meta"], disk.get("meta", {}), base.get("meta", {})
    env = {k: _three(b_meta.get("env"), o_meta.get("env", {}), d_meta.get("env", {}), k) for k in list(d_meta.get("env", {})) + list(o_meta.get("env", {}))}
    merged = {k: _three(b_meta, o_meta, d_meta, k) for k in list(d_meta) + [k for k in o_meta if k not in d_meta]}
    merged["env"] = env
    o_meta.clear()
    o_meta.update(merged)
    for k in set(disk) | set(st):
        if k not in ("meta", "steps", "_base"):
            v = _three(base, st, disk, k)
            if v is not None:
                st[k] = v


def sync_plan(st):
    """Copy the hypotheses and the per-scenario predictions into the state, so results/state.json holds what was predicted
    and when. The first registration time is kept. If a text changes after the scenario already ran, it is flagged."""
    st["meta"]["hypotheses"], st["meta"]["intake"], st["meta"]["mode"] = L.HYPOTHESES, L.INTAKE, mode()
    plan = st.setdefault("plan", {})
    for sid in L.STEP_ORDER:
        d = L.STEP_DEFS.get(sid) or {}
        if not is_scenario(d):
            continue
        new = {"predicts": d.get("predicts") or {}, "refutes_if": d.get("refutes_if") or {}}
        p = plan.get(sid)
        if p is None:
            plan[sid] = dict(new, registered=stamp())
        elif {k: p.get(k) for k in new} != new:
            if (get_step(st, sid) or {}).get("runs"):
                p["edited_after_run"] = True
            p.update(new)


def save_state(st):
    """Merge with the file, write atomically (temp file, then rename) under the lock, then rewrite report.html."""
    with _locked():
        if "_base" in st:          # loaded with load_state(): merge; a state built by hand (the demo) replaces the file
            disk, _ = _read_disk()
            if disk:
                _merge(st, disk)
        order = L.STEP_ORDER
        st["steps"].sort(key=lambda x: order.index(x["id"]) if x["id"] in order else 999)
        sync_plan(st)
        running = [s["id"] for s in st["steps"] if s.get("status") == "running"]
        mine = _CUR[0]["id"] if _CUR[0] else None
        st["meta"].update(running=bool(running), current=mine if mine in running else (running[0] if running else None),
                          updated=stamp(), updated_ts=round(time.time(), 1), skill_version=SKILL_VERSION, schema=STATE_SCHEMA)
        out = {k: v for k, v in st.items() if k != "_base"}
        tmp = f"{L.STATE_FILE}.tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, L.STATE_FILE)
        st["_base"] = copy.deepcopy(out)
    from . import report
    report.render(st)


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def fail_step(st, s, text, status="failed", observed=None):
    """Close a step that did not finish by itself. The run is invalid: it counts for no hypothesis."""
    if observed:
        s.setdefault("observed", []).append({"label": "EXCEPTION", "text": str(observed)[:2000]})
    s["status"], s["verdict"] = status, {"level": "fail", "text": str(text)[:400]}
    s["valid"], s["invalid_reason"], s["ended"] = False, str(text)[:300], now()
    s["seconds"] = round(time.time() - s["started_ts"], 1) if s.get("started_ts") else None
    s.setdefault("runs", []).append({"at": s["ended"], "valid": False, "level": "fail", "result": None, "seconds": s["seconds"],
                                     "judgements": {}, "interrupted": status == "interrupted"})
    if _CUR[0] is s:
        _CUR[0] = None
    save_state(st)


def mark_interrupted(st):
    """Steps left "running" by a process that is gone (killed, or cut by a tool timeout) become "interrupted".
    Returns one plain line per step. A step that another live process is running is left alone."""
    notes = []
    for s in st["steps"]:
        if s.get("status") != "running" or s is _CUR[0]:
            continue
        pid, late = s.get("pid"), time.time() > (s.get("deadline") or 0) + 60
        if pid == os.getpid() or not pid_alive(pid) or (s.get("deadline") and late):
            why = (f"the process that ran it (pid {pid}, started {s.get('started')}) is gone: killed, or cut by a tool timeout"
                   if not late or pid == os.getpid() or not pid_alive(pid) else f"it passed its time limit and pid {pid} never finished it")
            fail_step(st, s, f"Interrupted: {why}. This run counts for nothing; run the step again.", status="interrupted")
            notes.append(f"!! step {s['id']} was left running and is now marked interrupted: {why}. Run it again.")
    return notes


# ============================================================================ evidence trace
_CUR = [None]     # the step dict that is running in this process


def note_call(kind, what, status, data):
    """Record that the running step really called something: a component over HTTP, a shell command, Docker, or a
    source the step declared with s.evidence(). The data is kept as a digest: a conclusion needs at least one such
    observation, and the data must not be the same in every scenario."""
    s = _CUR[0]
    if s is None:
        return
    text = data if isinstance(data, str) else json.dumps(data, sort_keys=True, default=str)
    what, pw = str(what), str(L.get("PASS") or "")
    if len(pw) >= 4:
        what = what.replace(pw, "<hidden>")
    real = not (kind == "http" and status == 0)       # a refused connection is not an observation of a component
    if real:
        s["n_calls"] = s.get("n_calls", 0) + 1
        s["digest"] = hashlib.sha1((s.get("digest", "") + text).encode("utf-8", "replace")).hexdigest()[:16]
    calls = s.setdefault("calls", [])
    if len(calls) < 40:
        calls.append({"kind": kind, "what": what[:160], "status": status})
    called = s.setdefault("called", [])            # what s.repro() checks: only a request this step really ran can be recorded
    key = _call_key(kind, what)
    if real and key and key not in called and len(called) < 400:
        called.append(key)


def _call_key(kind, what):
    """"GET idx/_count" for an HTTP call (no host, no query string, no leading slash), a digest for a shell command."""
    if kind == "http":
        m = re.match(r"\s*([A-Z]+)\s+(?:https?://[^/\s]+)?/?([^\s?]*)", what)
        return f"{m.group(1)} {m.group(2).rstrip('/')}" if m else ""
    if kind == "sh":
        return "sh " + hashlib.sha1(what.strip().encode("utf-8", "replace")).hexdigest()[:16]
    return ""


stack._trace = note_call


class Step:
    """One step. Collects commands, observations and checks, and saves after every call."""

    def __init__(self, st, sid):
        self.st = st
        d = L.STEP_DEFS[sid]
        s = get_step(st, sid)
        if s is None:
            s = {"id": sid}
            st["steps"].append(s)
        self.t0 = time.time()
        limit = d.get("timeout") or L.get("STEP_TIMEOUT") or 900
        s.update({"group": d["group"], "title": d["title"], "what": d["what"], "role": d.get("role", ""), "reverts": d.get("reverts"),
                  "simple": d.get("simple", d["title"]), "change": d.get("change", ""), "status": "running", "commands": [],
                  "observed": [], "checks": [], "verdict": None, "started": now(), "ended": None, "repeated": False, "result": None,
                  "seen": "", "judgements": {}, "valid": True, "invalid_reason": "", "seconds": None, "reproduced": True, "rates": [],
                  "pid": os.getpid(), "started_ts": self.t0, "deadline": self.t0 + limit, "calls": [], "n_calls": 0, "digest": "", "reset": "",
                  "called": [], "repro": [], "expect": d.get("expect", "")})
        s.setdefault("runs", [])   # one entry per finished run of this step: replication is counted from here
        s["run_no"] = len(s["runs"]) + 1
        self.s = s
        _CUR[0] = s
        save_state(st)

    def cmd(self, text):
        self.s["commands"].append(text)
        save_state(self.st)

    def obs(self, label, text):
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False, indent=1)
        self.s["observed"].append({"label": label, "text": text[:6000] + ("\n... (cut)" if len(text) > 6000 else "")})
        save_state(self.st)

    def evidence(self, source, data):
        """Declare a real observation that did not go through es(), http(), sh() or the stack helpers (a file read from
        a container volume, a socket you wrote to). source: what was read or called. data: the raw thing that came back.
        Also shown under "Observed". A value typed into the step is not evidence."""
        note_call("evidence", source, "declared", data)
        self.obs(str(source), data)

    def reset(self, what):
        """Declare the clean state this run started from (the index deleted, the container recreated, a new marker).
        Only runs that declare it count as independent: without it, running a step again is a re-read, not a replication."""
        self.s["reset"] = str(what)[:300]
        save_state(self.st)

    def check(self, label, ok, detail=""):
        self.s["checks"].append({"label": label, "ok": bool(ok), "detail": str(detail)[:600]})
        save_state(self.st)
        return ok

    def negative_check(self, label, caught, detail=""):
        """The control's proof that its check can fail: send a deliberately bad input and pass True only if the check
        reported it as bad. A control without one passed negative check ends as "attention", and nothing is settled."""
        self.s["checks"].append({"label": label, "ok": caught is True, "detail": str(detail)[:600], "negative": True})
        save_state(self.st)
        return caught is True

    def saw(self, text):
        """One plain line with what was observed (shown as "Observed"). Facts only, no interpretation."""
        self.s["seen"] = str(text)[:300]
        save_state(self.st)

    def judge(self, hid, outcome, note=""):
        """Compare the observation with what hypothesis `hid` predicted for this scenario.
        outcome: "fits" (the prediction held) | "refutes" (the refutation criterion was met) | "unclear".
        Use the criterion written in STEP_DEFS, not a new one. Prefer judge_by(), which decides from a measured boolean."""
        if outcome not in ("fits", "refutes", "unclear"):
            raise ValueError("outcome must be fits, refutes or unclear")
        self.s["judgements"][hid] = {"outcome": outcome, "note": str(note)[:300]}
        save_state(self.st)

    def judge_by(self, hid, prediction_held, note=""):
        """prediction_held: True -> fits, False -> refutes, None -> unclear."""
        self.judge(hid, {True: "fits", False: "refutes"}.get(prediction_held, "unclear"), note)

    def invalid(self, reason):
        """The run failed because of the lab (lost events, component not ready, wrong setup). It then counts for no
        hypothesis. Fix the lab and run the step again."""
        self.s["valid"], self.s["invalid_reason"] = False, str(reason)[:300]
        save_state(self.st)

    def not_reproduced(self, note=""):
        """The symptom did not appear and NO hypothesis predicted that. It is missing information first (INTAKE, HC), not
        a refutation: this run counts for no hypothesis and the lab reads as inconclusive. Do not call it when a
        hypothesis predicted "no symptom" (the change is not the cause): judge that run normally."""
        self.s["reproduced"], self.s["invalid_reason"] = False, str(note)[:300]
        save_state(self.st)

    def repro(self, title, request, look_for, output=None, file=None):
        """Record one request of this scenario for the customer's repro (drafts/repro.txt, the bundle). Call it AFTER the
        request ran: only a request this step really sent through es(), http() or sh() is kept, so "tested" is true by
        construction. request: Dev Tools form, "PUT _ingest/pipeline/x" then the body on the next lines, or the exact
        sh() command. look_for: the one field or line that tells the customer which case they are in (mandatory).
        output: what came back in the lab, trimmed to the fields named in look_for. file: a config file under the lab
        folder that the customer needs with it. Write it for the customer: no lab host, port, credential or container."""
        request, look_for = str(request).strip(), str(look_for).strip()
        if not request or not look_for:
            raise ValueError("s.repro needs the request and what to look for in its output")
        first = request.splitlines()[0].strip()
        m = re.match(r"(GET|PUT|POST|DELETE|HEAD|PATCH)\s+(\S+)", first)
        key = _call_key("http", first) if m else _call_key("sh", request)
        if output is not None and not isinstance(output, str):
            output = json.dumps(output, ensure_ascii=False, indent=1)
        self.s["repro"].append({"title": str(title)[:200], "request": request[:4000], "look_for": look_for[:600], "output": (output or "")[:4000],
                                "file": file, "method": m.group(1) if m else "", "executed": key in self.s.get("called", [])})
        save_state(self.st)
        return self.s["repro"][-1]["executed"]

    def rate(self, label, k, n, target=None):
        """Record "k of n" with what it can and cannot show (see rate_line). Shown with the scenario."""
        self.s["rates"].append(f"{label}: {rate_line(k, n, target)}")
        save_state(self.st)

    def done(self, level, text, result=None):
        """level: ok | warn | fail. result: True/False/None, what was measured (kept in the state, not shown as a badge)."""
        if self.s.get("reproduced") is False:
            self.s["judgements"] = {}
        if self.s.get("role") == "control" and level == "ok" and not any(c.get("negative") and c["ok"] for c in self.s["checks"]):
            level, text = "warn", f"{text} {T['no_negative']}"
        self.s.update(status="done" if level != "fail" else "failed", verdict={"level": level, "text": text}, result=result, ended=now(),
                      seconds=round(time.time() - self.t0, 1))
        self.s["runs"].append({"at": self.s["ended"], "valid": self.s["valid"], "level": level, "result": result, "seconds": self.s["seconds"],
                               "reproduced": self.s.get("reproduced", True), "reset": bool(self.s.get("reset")),
                               "calls": self.s.get("n_calls", 0), "digest": self.s.get("digest", ""),
                               "repro": list(self.s.get("repro") or []) if self.s["valid"] else [],
                               "judgements": {h: j["outcome"] for h, j in self.s["judgements"].items()}})
        if _CUR[0] is self.s:
            _CUR[0] = None
        save_state(self.st)

    def verdict_from_checks(self, ok_text, warn_text, result=None):
        ok = all(c["ok"] for c in self.s["checks"])
        self.done("ok" if ok else "warn", ok_text if ok else warn_text, result)


# ============================================================================ helpers
def sh(cmd, timeout=600, check=False):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    out = (p.stdout or "") + (p.stderr or "")
    note_call("sh", cmd, p.returncode, out)
    if check and p.returncode != 0:
        raise RuntimeError(f"cmd failed ({p.returncode}): {cmd}\n{p.stdout}\n{p.stderr}")
    return p.returncode, out


def http(method, url, body=None, headers=None, timeout=60, auth=True):
    """(status, parsed JSON or {"raw": text}). Status 0: the connection failed. auth=True sends the lab's own password,
    so a call that reaches another lab's node by mistake is answered 401 and changes nothing there."""
    h = {"Content-Type": "application/json"}
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(f"elastic:{L.PASS}".encode()).decode()
    h.update(headers or {})
    data = None if body is None else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=timeout) as r:
            txt, code = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        txt, code = e.read().decode("utf-8", "replace"), e.code
    except Exception as e:  # connection refused etc.
        note_call("http", f"{method} {url}", 0, str(e))
        return 0, {"error": str(e)}
    note_call("http", f"{method} {url}", code, txt)
    try:
        return code, json.loads(txt) if txt else {}
    except Exception:
        return code, {"raw": txt}


def es(method, path, body=None, **kw):
    return http(method, L.ES_URL + path, body, **kw)


def wait_for(desc, fn, timeout=300, interval=3):
    """Poll fn until it returns something truthy; a heartbeat line is printed every 15 s. Raises TimeoutError.
    Never send events before the components are ready."""
    return stack.wait_for(desc, fn, timeout=timeout, interval=interval)


def counter_delta(read_counts, names, action):
    """Run action() and return the change in a counter set. Example: Elasticsearch ingest pipeline execution counts
    (GET _nodes/stats/ingest) before and after sending events, to prove WHERE a pipeline ran."""
    before = read_counts(names)
    action()
    after = read_counts(names)
    return {n: after[n] - before[n] for n in names}


def docker_logs(name, since_iso, grep=None, maxlines=60):
    stack.guard(L.PREFIX, name)
    _, out = sh(f"docker logs --since {since_iso} {name} 2>&1")
    lines = [l for l in out.split("\n") if not grep or re.search(grep, l)]
    return "\n".join(lines[-maxlines:])


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def send_and_verify(step, send, count, expected, resend=None, timeout=150):
    """Send events and wait until `count()` reaches `expected`. If events do not arrive, resend ONCE and mark the step as
    repeated. Lost events are a lab problem, never a result. Returns True if everything arrived."""
    send()
    try:
        wait_for("events indexed", lambda: (count() or 0) >= expected, timeout=timeout)
        return True
    except TimeoutError:
        step.obs("ATTENTION: events did not arrive in time", f"{count()} of {expected}; resending once (recorded as repeated)")
        step.s["repeated"] = True
        (resend or send)()
        try:
            wait_for("events indexed (2nd try)", lambda: (count() or 0) >= expected, timeout=timeout)
            return True
        except TimeoutError:
            return False


def zero_bound(n, conf=0.95):
    """Upper limit of the true rate when something happened 0 times in n independent runs: 1 - (1 - conf)^(1/n).
    0 of 10 still allows 26%, 0 of 30 allows 10%. Runs must be independent (clean state each)."""
    return 1.0 if n < 1 else 1 - (1 - conf) ** (1.0 / n)


def bound_line(n):
    """The zero-failures line: what "it never went the other way in n independent runs" still allows (95% upper bound)."""
    return T["bound"].format(n=n, runs="run" if n == 1 else "runs", pct=round(100 * zero_bound(n)))


def runs_needed(rate, conf=0.95):
    """Runs needed so that 0 occurrences rules out `rate` (the same n gives a `conf` chance to see it at least once):
    ln(1 - conf) / ln(1 - rate). 30% needs 9 runs, 10% needs 29, 5% needs 59. None when the rate is 0 or unknown."""
    if not rate or rate <= 0:
        return None
    return 1 if rate >= 1 else math.ceil(math.log(1 - conf) / math.log(1 - rate) - 1e-9)


def rate_line(k, n, target=None):
    """One plain line for "k of n runs". target: the rate to compare with, as a fraction: the rate measured in C0 (or in
    the symptom scenario, when a fix is judged on "never failed"), or the rate the customer reports."""
    if n < 1:
        return "0 runs: nothing measured"
    need = runs_needed(target if target else k / n)
    if k == 0:
        line = f"0 of {n} runs: a true rate of up to {zero_bound(n):.0%} is not ruled out (95%)"
        if need:
            line += f"; to rule out a rate of {target:.0%} it takes {need} clean runs" + (" (not reached)" if need > n else "")
        return line
    return f"{k} of {n} runs ({k / n:.0%}); at {(target if target else k / n):.0%}, {need} runs give a 95% chance to see it at least once"


def repeat(n, attempt, step=None, label="symptom", target=None):
    """For a symptom that does not happen every time. Run attempt() n times (each from a clean state) and return how many
    returned True. Prints what the count can show (rate_line) and records it on `step` when given. Measure the rate in C0
    first and pass it as `target` to the other arrangements; choose n with runs_needed(), never judge on one run. When that
    n is not affordable, say so under "what the lab does not prove"."""
    k = sum(1 for _ in range(n) if attempt())
    print(f"   {label}: {rate_line(k, n, target)}", flush=True)
    if step is not None:
        step.rate(label, k, n, target)
    return k


def bisect_changes(changes, symptom_with):
    """Find which ONE of many differences causes the symptom, in about log2(n) runs instead of n.
    changes: list of differences between C0 and the failing arrangement. symptom_with(subset) applies only that subset on
    top of C0 (clean state) and returns True if the symptom appears. Assumes a single cause: returns None when that does
    not hold (symptom absent with everything applied, or it needs two changes together), then test combinations by hand."""
    if not changes or not symptom_with(changes):
        return None
    cand = list(changes)
    while len(cand) > 1:
        half = cand[:len(cand) // 2]
        if symptom_with(half):
            cand = half
        elif symptom_with(cand[len(cand) // 2:]):
            cand = cand[len(cand) // 2:]
        else:
            return None
    return cand[0]


CUSTOMER_KEYS = ("name", "verdict", "facts", "try_this", "look_for", "asks", "not_tested", "links")


def write_summary(st, summary, answer, limits, hold=None, next_steps=None, customer=None):
    """Call after the last scenario. summary: the short answer for the engineer. answer: what it changes for the reply
    (notes to the engineer: never pasted into customer text). limits: what the lab does not prove. hold: what must not
    be told to the customer yet. next_steps: the next step in the lab.
    summary, answer, limits, hold and next_steps are lists of short lines; a single string is accepted and becomes one line
    (the report walks these as lists: a bare string used to be drawn one letter per line).
    customer: the ONLY source of customer text (`handoff`, `package`), written to the customer in their own terms, with
    no lab words: dict(name="Dana", verdict="one sentence", facts=[up to 3, with numbers], try_this="the one thing to
    try", look_for="what to look at in the output", asks=[up to 2 of dict(ask=, why=, request=)], not_tested="one limit",
    links={"drop processor": "<doc URL in the format of the customer's version>"}). See references/deliverables.md."""
    if customer is not None:
        bad = [k for k in customer if k not in CUSTOMER_KEYS]
        if bad or not isinstance(customer, dict):
            raise ValueError(f"write_summary(customer=...): unknown field {', '.join(map(str, bad))}; use {', '.join(CUSTOMER_KEYS)}")
        if len(customer.get("facts") or []) > 3 or len(customer.get("asks") or []) > 2:
            raise ValueError("write_summary(customer=...): at most 3 facts and 2 asks; a reply that needs more is not ready")
        st["meta"]["customer"] = customer
    def lines(v):
        return [v] if isinstance(v, str) else list(v or [])
    st["meta"].update(summary=lines(summary), answer=lines(answer), limits=lines(limits), hold=lines(hold), next_steps=lines(next_steps), teardown=L.TEARDOWN)
    save_state(st)


# ============================================================================ evaluation (matrix, status, evidence label)
def _independent(runs):
    """How many of these runs count as independent: each run that declared a clean state (s.reset) is one; all runs
    without it are together one observation (the same state was read again)."""
    return sum(1 for r in runs if r.get("reset")) + (1 if any(not r.get("reset") for r in runs) else 0)


def evaluate(st):
    """Turn the runs into: a cell per (scenario, hypothesis), a status and an evidence label per hypothesis, and the
    lab outcome. Rules, the same in fast and full mode unless said:
    - A run marked invalid or interrupted, or any run while a control has failed, counts for no hypothesis.
    - Nothing is refuted or confirmed before a control scenario has passed. A failed Environment step, a scenario with
      no real observation (no traced call, no s.evidence) or the same data in every scenario: nothing is concluded.
    - refuted: a valid run met the refutation criterion. survives: at least one prediction held and none was refuted.
    - Evidence label: counts INDEPENDENT runs (s.reset) of the same scenario with the same outcome; "with reversal"
      needs a reversal scenario that fits, the scenario it reverts fitting too, and the determinism check: MIN_RUNS
      independent same-outcome runs of the control and of the reverted scenario, MIN_CYCLES of the reversal.
    - A symptom that did not reproduce (s.not_reproduced) settles nothing: every lab hypothesis stays inconclusive.
    - A survivor that claims a cause, without its own reversal, is only "the only one tested that fits".
      A survivor with claims_cause=False (the change is unrelated, the fix works) needs no reversal.
    - Settled: exactly one lab hypothesis survives, with a confirmed reversal (full mode: with the determinism check;
      fast mode: a reversal seen once is enough, and the outcome says the thresholds are not met), or with
      claims_cause=False. Every hypothesis refuted is a settled negative result."""
    full = mode() == "full"
    MIN_RUNS, MIN_CYCLES = L.MIN_RUNS, L.MIN_CYCLES
    hyps = st["meta"].get("hypotheses") or {}
    plan = st.get("plan") or {}
    steps = {s["id"]: s for s in st["steps"]}
    scen = [sid for sid in L.STEP_ORDER if sid in plan]
    env_failed = [sid for sid in L.STEP_ORDER if sid in steps and not is_scenario(L.STEP_DEFS.get(sid) or {})
                  and steps[sid].get("status") in ("failed", "interrupted")]
    controls = [steps[sid] for sid in scen if sid in steps and steps[sid].get("role") == "control" and steps[sid].get("runs")]
    control_failed = any(not c.get("valid", True) or (c.get("verdict") or {}).get("level") != "ok" for c in controls)
    control_ok = bool(controls) and not control_failed
    cells, counts, rereads = {}, {}, []
    for sid in scen:
        s, p = steps.get(sid), plan[sid]
        all_valid = [r for r in (s or {}).get("runs", []) if r.get("valid", True)]
        if len(all_valid) > _independent(all_valid) and all_valid:
            rereads.append(T["reread"].format(k=len(all_valid), sid=sid, n=_independent(all_valid)))
        for hid in hyps:
            if hid not in p["predicts"] and hid not in p["refutes_if"]:
                cells[(sid, hid)] = None
                continue
            valid_runs = [r for r in all_valid if hid in r.get("judgements", {})]
            kinds = [r["judgements"][hid] for r in valid_runs]
            if not s or not s.get("runs"):
                state = "pending"
            elif not s.get("valid", True) or (control_failed and s.get("role") != "control"):
                state = "lab_error"
            elif s.get("reproduced") is False:
                state = "not_reproduced"
            elif not kinds:
                state = "unclear"
            elif "fits" in kinds and "refutes" in kinds:
                state = "mixed"
            else:
                state = kinds[-1]
            cells[(sid, hid)] = state
            counts[(sid, hid)] = {k: _independent([r for r in valid_runs if r["judgements"][hid] == k]) for k in ("fits", "refutes")}
    # real observations: every scenario that carries a judgement needs at least one traced call or declared evidence
    judged = [sid for sid in scen if any(r.get("valid", True) and r.get("judgements") for r in steps.get(sid, {}).get("runs", []))]
    no_evidence = [sid for sid in judged if not any(r.get("valid", True) and r.get("calls") for r in steps[sid]["runs"])]
    last_digest = {sid: next((r.get("digest") for r in reversed(steps[sid]["runs"]) if r.get("valid", True) and r.get("calls")), None) for sid in judged}
    seen_digests = [d for d in last_digest.values() if d]
    constant = len(seen_digests) >= 2 and len(set(seen_digests)) == 1
    evidence_ok = not no_evidence and not constant and not env_failed
    out = {}
    mixed_s = sorted({sid for (sid, _), v in cells.items() if v == "mixed"})
    not_rep = [sid for sid in scen if steps.get(sid, {}).get("runs") and steps[sid].get("reproduced") is False and steps[sid].get("valid", True)]
    c_runs = min([_independent(c["runs"][len(c["runs"]) - next((i for i, r in enumerate(reversed(c["runs"])) if not r.get("valid", True) or r.get("level") != "ok"),
                                                                 len(c["runs"])):]) for c in controls] or [0])   # independent ok runs of the control since its last failure
    for hid, h in hyps.items():
        mine = {sid: cells[(sid, hid)] for sid in scen if cells.get((sid, hid))}
        if h.get("kind") == "external":
            out[hid] = {"status": "external", "label": T["lbl_none"], "strong": False}
            continue
        settled = control_ok or all(steps.get(sid, {}).get("role") == "control" for sid in mine)
        if not_rep:
            status, kind = "inconclusive", "fits"
        elif "refutes" in mine.values() and settled:
            status, kind = "refuted", "refutes"
        elif "fits" in mine.values() and settled and not any(v in ("mixed", "lab_error") for v in mine.values()):
            status, kind = "survives", "fits"
        else:
            status, kind = "inconclusive", "fits"
        ns = [counts[(sid, hid)][kind] for sid, v in mine.items() if v == kind]
        n = max(ns or [0])
        claims = h.get("claims_cause", True)
        pairs = [(steps[sid]["reverts"], sid) for sid, v in mine.items() if status == "survives" and v == "fits"
                 and steps.get(sid, {}).get("role") == "reversal" and mine.get(steps[sid].get("reverts")) == "fits"]
        reversal = evidence_ok and any(c_runs >= MIN_RUNS and counts[(a, hid)]["fits"] >= MIN_RUNS and counts[(b, hid)]["fits"] >= MIN_CYCLES
                                       and a not in mixed_s and b not in mixed_s for a, b in pairs)
        determinism = "; ".join(f"independent runs: control {c_runs} ({MIN_RUNS} needed), {a} {counts[(a, hid)]['fits']} ({MIN_RUNS} needed), "
                                f"{b} {counts[(b, hid)]['fits']} ({MIN_CYCLES} needed)" for a, b in pairs)
        label = T["lbl_rev"] if reversal else T["lbl_n"].format(n=n) if n >= 2 else T["lbl_once"] if n == 1 else T["lbl_none"]
        out[hid] = {"status": status, "label": label, "reversal": reversal, "strong": evidence_ok and status != "inconclusive" and (reversal or n >= 2),
                    "n": n, "bound_n": min(ns) if ns and status != "inconclusive" else 0, "pairs": pairs,
                    "reversal_seen": bool(pairs), "determinism": determinism, "claims_cause": claims,
                    "elimination": status == "survives" and not reversal and claims,
                    "bound": bound_line(min(ns)) if ns and status != "inconclusive" else ""}
    intake = st["meta"].get("intake") or {}
    missing = [INTAKE_LABELS[k] for k in INTAKE_LABELS if not str(intake.get(k, "")).strip() or re.match(r"\s*(unknown|todo)", str(intake.get(k)), re.I)]
    lab = [h for h in out if out[h]["status"] != "external"]
    alive = [h for h in lab if out[h]["status"] == "survives"]
    open_ = [h for h in lab if out[h]["status"] == "inconclusive"]
    refuted = [h for h in lab if out[h]["status"] == "refuted"]
    ref_txt = ", ".join(f"{h} ({out[h]['label']})" for h in refuted)
    fast_note = "" if full else " Fast mode: the replication thresholds of full mode are not met, so word it as seen in the lab, not as proven."
    one = alive[0] if len(alive) == 1 and not open_ else None
    e = out[one] if one else {}
    if not any(steps.get(sid, {}).get("runs") for sid in scen):
        outcome = ""
    elif env_failed:
        outcome = (f"An environment step failed ({', '.join(env_failed)}): the lab is not what the plan describes. Fix it and run the "
                   "scenarios again; nothing below counts yet.")
    elif control_failed:
        outcome = "A control failed: the lab itself is the problem. Fix it and run the scenarios again; nothing below counts yet."
    elif no_evidence:
        outcome = (f"No conclusion: {', '.join(no_evidence)} recorded no real observation (no call to a component through es(), http(), sh(), "
                   "docker_logs() or the stack helpers, and no s.evidence(source, data)). A value typed into a step proves nothing.")
    elif constant:
        outcome = ("No conclusion: every scenario recorded exactly the same data, so nothing that was measured changed between them. "
                   "Measure the thing the scenarios are supposed to change.")
    elif not lab:
        outcome = "Observations only: no hypothesis is written, so nothing is concluded. The scenario table holds what was seen."
    elif not_rep:
        outcome = (f"Did not reproduce ({', '.join(not_rep)}). That is missing information first, not a refutation: nothing is concluded for any "
                   "hypothesis until the intake is complete" + (f" (unknown: {', '.join(missing)})" if missing else "") + " and the customer has run the HC check.")
    elif mixed_s:
        outcome = (f"Inconclusive: runs of the same scenario disagree ({', '.join(mixed_s)}), so the behaviour is not deterministic here. "
                   "Measure rates with repeat() and report them with their bound; the reversal shortcut does not apply.")
    elif one and e["reversal"]:
        outcome = (f"Settled: {one} is the only hypothesis tested that survives, and reverting the change removed the symptom "
                   f"every time ({e['determinism']}).")
    elif one and not e["claims_cause"] and (e["strong"] or not full):
        outcome = (f"Settled: {one} is the only hypothesis tested that survives ({e['label']}). It names no cause to revert, so no reversal applies."
                   + (f" Refuted: {ref_txt}." if refuted else "") + ("" if e["strong"] else fast_note))
    elif one and not e["claims_cause"]:
        outcome = (f"Not settled yet: {one} fits and its rivals are refuted, but it was seen in one independent run only. Run its scenarios "
                   "again from a clean state (s.reset) before you state it.")
    elif one and e["reversal_seen"] and not full:
        outcome = (f"Settled (fast mode): {one} is the only hypothesis tested that survives, and the symptom went away when only that change "
                   f"was undone ({e['determinism']}).{fast_note}")
    elif one and e["reversal_seen"]:
        outcome = (f"Not settled yet: {one} is the only one tested that fits and its reversal was seen, but determinism is not shown "
                   f"({e['determinism']}). Run the control and the symptom scenario {MIN_RUNS} times each and the reversal {MIN_CYCLES} times.")
    elif one:
        outcome = (f"Not settled yet: {one} is the only one tested that fits, which does not make it the cause. "
                   "Its reversal is not confirmed: run the reversal scenario.")
    elif not alive and not open_ and (all(out[h]["strong"] for h in lab) or not full):
        outcome = (f"Settled, negative result: every hypothesis tested is refuted: {ref_txt}. None of them is the cause here. "
                   "The real cause is not on the list; go back to the reading." + ("" if all(out[h]["strong"] for h in lab) else fast_note))
    elif not alive and not open_:
        outcome = ("Inconclusive: every hypothesis was refuted, but not every refutation was replicated. Repeat those scenarios from a clean "
                   "state; if they hold, the real cause is not on the list: go back to the reading.")
    else:
        outcome = ("Open: " + ", ".join(alive + open_) + " are not told apart yet. Add a scenario where they predict different things, or declare the lab inconclusive.")
    return {"cells": cells, "hyp": out, "outcome": outcome, "scenarios": scen, "not_reproduced": not_rep, "intake_missing": missing,
            "settled": outcome.startswith("Settled"), "evidence_ok": evidence_ok, "no_evidence": no_evidence, "constant": constant,
            "env_failed": env_failed, "control_failed": control_failed, "control_runs": c_runs, "mixed": mixed_s,
            "counts": {f"{sid}:{hid}": c for (sid, hid), c in counts.items()}, "rereads": rereads, "mode": mode()}
