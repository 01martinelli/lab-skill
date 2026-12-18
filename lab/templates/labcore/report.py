"""labcore.report: report.html (one file per lab, always at the same path) and opening it in the browser.

The page itself is the static file report_ui.html next to this module (markup, style, wording of every state). Here
there is only data: view_model() turns the state and evaluate() into one plain dict, and write_report() puts that
dict into the page and into results/state.js, which an open page polls while a step runs. No markup is built here.

Opening rules (the page updates by itself while a step runs, so one tab is enough):
- Only the first real step of a lab, or the explicit `open` command, may open a browser. `render`, `demo` and the tests
  never do. LAB_NO_OPEN=1 disables it everywhere.
- macOS: look for a tab that already shows this report (Google Chrome, then Safari) and reload that tab; a new tab is
  opened only when there is none. Linux and WSL cannot reuse a tab, so the once-per-lab marker decides.
"""
import json, os, pathlib, platform, re, shutil, subprocess, sys, time

from . import SKILL_VERSION, lab_tools as tools
from .core import L, INTAKE_LABELS, evaluate, get_step, is_scenario, now, sync_plan, zero_bound

UI_FILE = "report_ui.html"
MARK = "{{LAB_STATE_JSON}}"
STALE_AFTER_S = 300
EXPECT = dict(control="It works, and the check catches a bad input sent on purpose.", symptom="The customer's symptom appears.",
              reversal="The symptom goes away again.")
FID_KEYS = dict(version="{} version", plugin="Plugin {}", license="License {}", setting="Cluster setting {}", node_setting="Node setting {}",
                pipeline="Pipeline {}", index_template="Index template {}", component_template="Component template {}",
                legacy_template="Legacy template {}", logstash_plugin="Logstash plugin {}", topology="Number of {}")
INTAKE_SHORT = dict(versions="Versions", trigger="Trigger", config="Configuration", platform="Platform")


# ============================================================================ view model (data only)
def dur(seconds):
    if seconds is None:
        return ""
    seconds = int(round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60} s"


def total_seconds(st):
    return sum((r.get("seconds") or 0) for s in st["steps"] for r in s.get("runs", []))


def _runs(n):
    return f"{n} run" if n == 1 else f"{n} runs"


def _fid_key(key):
    kind, _, name = str(key).partition(":")
    if kind in FID_KEYS and name and "not compared" not in key:
        return FID_KEYS[kind].format(name[:1].upper() + name[1:] if kind in ("version", "topology") else name).replace("License type", "License")
    return key


def _run_marks(s, lab_error):
    out = []
    for r in s.get("runs") or []:
        out.append("err" if not r.get("valid", True) or lab_error else "void" if r.get("reproduced") is False else "ok" if r.get("level") == "ok" else "bad")
    return out


def _step_state(s, d, control_failed):
    """running | pending | lab_error | not_reproduced | pass | attention | fail, from what the engine recorded."""
    if not s or (not s.get("runs") and s.get("status") != "running"):
        return "pending"
    if s.get("status") == "running":
        return "running"
    if not is_scenario(d):
        return "pass" if s.get("status") == "done" and (s.get("verdict") or {}).get("level") != "fail" else "failed"
    if s.get("status") == "interrupted" or not s.get("valid", True):
        return "lab_error"
    if control_failed:
        return "failed" if s.get("role") == "control" else "lab_error"
    if s.get("reproduced") is False:
        return "not_reproduced"
    return {"ok": "pass", "warn": "attention"}.get((s.get("verdict") or {}).get("level"), "fail")


def _evidence(hid, e, ev, cells, fid_diff):
    """The evidence label in plain words. No new judgment: only what evaluate() decided, with its counts."""
    n, st = e.get("n", 0), e["status"]
    if st == "external":
        return "Cannot be tested in the lab." + (f" The comparison below found {fid_diff} differences between the customer's setup and the lab." if fid_diff is not None else "")
    if st == "inconclusive":
        if ev["not_reproduced"]:
            return "Not reproduced: the symptom did not appear, so this explanation was not tested. A run without the symptom speaks neither for nor against it."
        if "lab_error" in cells:
            return "Not decided: the runs that would speak for or against it do not count (lab problem)."
        if "mixed" in cells:
            return "Not decided: runs of the same scenario disagree."
        if any(c in ("fits", "refutes") for c in cells):
            return "Not decided yet: a result exists, but the control has not passed, so it does not count."
        return "Not tested yet." if all(c == "pending" for c in cells) else "Not decided: no run gave a clear result."
    if e.get("reversal"):
        a, b = e["pairs"][0]
        na, nb = ev["counts"][f"{a}:{hid}"]["fits"], ev["counts"][f"{b}:{hid}"]["fits"]
        return f"Seen in {na} of {_runs(na)}. Undoing the change removed the symptom in {nb} of {_runs(nb)}."
    word = "Fits" if st == "survives" else "Ruled out"
    text = f"{word} in {n} independent runs." if n >= 2 else ("Observed once. Not repeated yet." if st == "survives" else "Observed once: one run speaks against it. Not repeated yet.")
    if e.get("elimination"):
        text += " It is the only one tested that fits; not shown to be the cause" + (" (the undo step ran, but not often enough)." if e.get("reversal_seen") else " (no undo step has confirmed it).")
    return text


def view_model(st, ev=None):
    """Everything report_ui.html shows, as one JSON-safe dict. The shape is the contract with the page (PORT-PLAN, section 4)."""
    ev = ev or evaluate(st)
    meta, plan = st["meta"], st.get("plan") or {}
    steps = {s["id"]: s for s in st["steps"]}
    hyp_defs = meta.get("hypotheses") or {}
    order = [sid for sid in L.STEP_ORDER if sid in L.STEP_DEFS]
    running = bool(meta.get("running"))
    lab_error = bool(ev.get("env_failed") or ev.get("control_failed"))
    any_run = any(steps.get(sid, {}).get("runs") for sid in ev["scenarios"])
    lab = [h for h, e in ev["hyp"].items() if e["status"] != "external"]
    alive = [h for h in lab if ev["hyp"][h]["status"] == "survives"]
    one = ev["hyp"][alive[0]] if len(alive) == 1 else {}
    negative = ev["settled"] and not alive
    fid = st.get("fidelity") or {}
    fid_diff = sum(1 for r in fid.get("rows") or [] if r["state"] in ("different", "customer_only", "lab_only")) if fid.get("rows") else None
    strong = tools.strong_conclusions(st, ev, customer_facing=True)

    # ---- verdict
    if lab_error:
        state = "lab_error"
    elif running:
        state = "running"
    elif not any_run:
        state = "waiting"
    elif ev["not_reproduced"] or ev["mixed"] or not ev["evidence_ok"]:
        state = "inconclusive"
    elif negative:
        state = "negative"
    elif ev["settled"]:
        state = "settled"
    else:
        state = "open"
    fast_gap = ev["settled"] and "Fast mode" in ev["outcome"] or ev["outcome"].startswith("Settled (fast mode)")
    if state == "settled" and one.get("reversal"):
        level = "high"
    elif state in ("settled", "negative"):
        level = "medium" if fast_gap or not all(ev["hyp"][h]["strong"] for h in lab) else "high"
    elif state == "open" and one:
        level = "medium" if one.get("reversal_seen") else "low"
    else:
        level = "none"
    c_runs = ev.get("control_runs", 0)
    if one and one.get("pairs"):
        a, b = one["pairs"][0]
        na, nb = ev["counts"][f"{a}:{alive[0]}"]["fits"], ev["counts"][f"{b}:{alive[0]}"]["fits"]
        conf = (f"The symptom appeared in {na} of {_runs(na)} and went away in {nb} of {_runs(nb)} when the change was undone. "
                f"The control worked in {_runs(c_runs)}." + ("" if one.get("reversal") else
                f" That is fewer than the {L.MIN_RUNS}, {L.MIN_RUNS} and {L.MIN_CYCLES} independent runs that show it is repeatable."))
    elif one:
        conf = f"{alive[0]} fits in {_runs(one.get('n', 0))} and the control worked in {_runs(c_runs)}." + (
            " No undo step has confirmed it, so it is not shown to be the cause." if one.get("elimination") else "")
    elif state == "negative":
        conf = "Every explanation on the list was ruled out. The real cause is not on the list."
    elif state == "lab_error":
        conf = "Results do not count while the lab itself is at fault."
    elif state == "running":
        conf = "The lab is still running. Nothing is strong enough to tell the customer."
    else:
        conf = "Nothing is confirmed and nothing is ruled out" + (", except that the lab itself works." if c_runs and not lab_error else ".")
    default = dict(
        settled=[hyp_defs.get(alive[0], {}).get("text", "")] if alive else [],
        negative=["None of the explanations tested is the cause here. The cause is not on the list: go back to the reading."],
        open=["No firm answer yet. The explanations that are left have not been told apart."],
        inconclusive=["The lab did not answer the question." + (" The symptom did not appear, so no explanation was tested." if ev["not_reproduced"] else "")],
        lab_error=["The lab itself has a problem" + (f" (environment step {', '.join(ev['env_failed'])} failed)" if ev.get("env_failed") else " (a control failed)")
                   + ". Fix it and run the scenarios again. Nothing below counts yet."],
        running=["No answer yet. The lab is running."], waiting=["Nothing has run yet. The plan is below."])
    cust = meta.get("customer") or {}
    notes = [str(x) for x in meta.get("answer") or []]
    can_tell = bool(strong) and state in ("settled", "negative", "open")
    said = [str(x) for x in [cust.get("verdict")] + list(cust.get("facts") or []) + [cust.get("try_this")] if x] if can_tell else []
    weak = state == "open" and not can_tell          # a survivor that is not strong yet: what was drafted for the reply must wait
    missing = list(ev.get("intake_missing") or [])
    ask = ([h["customer_check"] for h in hyp_defs.values() if h.get("kind") == "external" and h.get("customer_check")] if state not in ("settled", "waiting") else [])
    ask += [(a.get("ask") if isinstance(a, dict) else str(a)) for a in cust.get("asks") or [] if state != "settled"]
    ask += [f"Not confirmed yet: {x}." for x in missing]
    if state == "lab_error":
        ask = []                                      # nothing to ask a customer while the lab itself is at fault
    sofar = []
    if running:
        ctrl = [steps[sid] for sid in ev["scenarios"] if steps.get(sid, {}).get("role") == "control" and steps[sid].get("runs")]
        if ctrl and not lab_error:
            sofar.append(f"The lab works: the control passed in {_runs(c_runs)}" + (f" ({ctrl[0].get('seen')})." if ctrl[0].get("seen") else "."))
        for h in lab:
            e = ev["hyp"][h]
            if e["status"] in ("survives", "refuted"):
                sofar.append(f"{h} {'fits so far' if e['status'] == 'survives' else 'is ruled out'} ({e['label']}): {hyp_defs[h].get('text', '')}")
    verdict = dict(state=state, note="fast mode: seen, but not repeated as often as full mode asks" if fast_gap else "",
                   headline=[str(x) for x in meta.get("summary") or []] or default[state], outcome=ev["outcome"],
                   confidence=dict(level=level, text=conf), sofar=sofar, tell=said or (notes if can_tell else []), ask=ask,
                   hold=[str(x) for x in meta.get("hold") or []] + (notes if weak else []), notes=notes if (said or not (can_tell or weak)) else [],
                   next=[str(x) for x in meta.get("next_steps") or []] or (
                       [f"Fix {', '.join(ev.get('env_failed') or []) or 'the control'}, run it again, then run the scenarios again from a clean state."] if state == "lab_error" else []))

    # ---- status strip
    ctrl_runs = [r for sid in ev["scenarios"] if steps.get(sid, {}).get("role") == "control" for r in steps[sid].get("runs", [])]
    all_runs = [r for s in st["steps"] for r in s.get("runs", [])]
    lost = sum(1 for r in all_runs if not r.get("valid", True))
    neg_ok = any(c.get("negative") and c["ok"] for sid in ev["scenarios"] if steps.get(sid, {}).get("role") == "control" for c in steps[sid].get("checks", []))
    if lab_error:
        health = dict(level="bad", text=("An environment step failed" if ev.get("env_failed") else "A control failed") + ". Results do not count until it is fixed and run again.")
    elif not ctrl_runs:
        health = dict(level="unknown", text="Not known yet: the control has not run.")
    elif lost or not neg_ok:
        health = dict(level="warn", text=f"The control worked in {_runs(c_runs)}."
                      + (f" {_runs(lost)[0].upper() + _runs(lost)[1:]} did not count because of a lab problem." if lost else "")
                      + ("" if neg_ok else " No check has been shown to fail on a bad input yet, so the control proves nothing."))
    else:
        health = dict(level="ok", text=f"OK. The control worked in {_runs(c_runs)} and its check caught a bad input sent on purpose. No run was lost to a lab problem.")
    cur = get_step(st, meta["current"]) if meta.get("current") else None
    done_n = sum(1 for s in st["steps"] if s.get("status") in ("done", "failed", "interrupted"))

    # ---- hypotheses
    hyps = []
    for hid, hd in hyp_defs.items():
        e = ev["hyp"].get(hid) or {"status": "inconclusive"}
        cells = [ev["cells"].get((sid, hid)) for sid in ev["scenarios"] if ev["cells"].get((sid, hid))]
        want = {"survives": "fits", "refuted": "refutes"}.get(e["status"])
        why = ""
        for sid in ev["scenarios"] if want else []:
            if ev["cells"].get((sid, hid)) == want and sid in steps:
                j = (steps[sid].get("judgements") or {}).get(hid) or {}
                why = j.get("note") or (f"{sid}: {steps[sid].get('seen')}" if steps[sid].get("seen") else "")
                if why:
                    break
        status = e["status"] if e["status"] != "inconclusive" or any(c != "pending" for c in cells) or ev["not_reproduced"] else "untested"
        hyps.append(dict(id=hid, text=hd.get("text", ""), status=status, evidence=_evidence(hid, e, ev, cells, fid_diff), why=why,
                         reply=None if e["status"] == "external" else bool(e.get("strong")), customer_check=hd.get("customer_check", "") if e["status"] == "external" else ""))

    # ---- timeline
    out_steps, strip = [], []
    for sid in order:
        d, s = L.STEP_DEFS[sid], steps.get(sid) or {}
        scen = is_scenario(d)
        state_s = _step_state(s, d, ev.get("control_failed"))
        strip.append(dict(id=sid, state=state_s))
        v = s.get("verdict") or {}
        marks = _run_marks(s, state_s == "lab_error" and s.get("valid", True) and s.get("status") != "interrupted") if scen else []
        role = s.get("role") or d.get("role") or ""
        notes = []
        if not scen:
            pass
        elif s.get("runs") and (not s.get("valid", True) or s.get("status") == "interrupted"):
            notes.append(f"This run does not count (lab problem): {s.get('invalid_reason') or v.get('text', '')}")
        elif state_s == "lab_error":
            notes.append("This run does not count: " + ("an environment step failed." if ev.get("env_failed") else "a control failed, so the lab itself is in doubt."))
        if state_s == "not_reproduced" and s.get("invalid_reason"):
            notes.append(s["invalid_reason"])
        if s.get("repeated"):
            notes.append("Events were lost and sent again once in this step.")
        if (plan.get(sid) or {}).get("edited_after_run"):
            notes.append("A prediction of this scenario was edited after its first run.")
        notes += [str(x) for x in s.get("rates") or []]
        err, void, okn = marks.count("err"), marks.count("void"), marks.count("ok")
        check_text = ""
        if void:
            check_text = f"{0 if s.get('reproduced') is False else okn} of {_runs(len(marks) - err)} showed the symptom."
        elif err and marks:
            check_text = (f"{okn} of {len(marks) - err} valid runs as expected. " if len(marks) > err else "") + f"{_runs(err)[0].upper() + _runs(err)[1:]} did not count."
        p = plan.get(sid) or {}
        hy = [dict(id=h, predicted=(p.get("predicts") or {}).get(h, ""), refuted_if=(p.get("refutes_if") or {}).get(h, ""),
                   outcome=ev["cells"].get((sid, h)) or "pending", note=((s.get("judgements") or {}).get(h) or {}).get("note", ""))
              for h in hyp_defs if h in (p.get("predicts") or {}) or h in (p.get("refutes_if") or {})]
        need = (L.MIN_RUNS if role == "control" or any(x.get("reverts") == sid for x in L.STEP_DEFS.values()) else L.MIN_CYCLES if role == "reversal" else 1) if scen else 0
        out_steps.append(dict(
            id=sid, kind="scenario" if scen else "setup", role=role, title=re.sub(rf"^{re.escape(sid)}\s*-\s*", "", str(s.get("title") or d.get("title") or sid)),
            change=s.get("change") or d.get("change") or "", expected=d.get("expect") or EXPECT.get(role) or d.get("what") or "",
            observed=s.get("seen") or v.get("text") or "", result_text=v.get("text") or "", state=state_s, runs=marks, runs_needed=need if ev["mode"] == "full" or not scen else 1,
            seconds=round(sum((r.get("seconds") or 0) for r in s.get("runs", [])), 1) if s.get("runs") else None, check_text=check_text, notes=notes, hyp=hy,
            checks=[dict(ok=bool(c.get("ok")), label=str(c.get("label")), detail=str(c.get("detail") or ""), negative=bool(c.get("negative"))) for c in s.get("checks", [])],
            commands=[str(c) for c in s.get("commands", [])], raw=[dict(label=str(o.get("label")), text=str(o.get("text"))) for o in s.get("observed", [])],
            repro=len(s.get("repro") or [])))
    status = dict(done=done_n, total=len(order), lab_seconds=round(total_seconds(st), 1), health=health, steps=strip,
                  current=dict(id=cur["id"], title=str(cur.get("simple") or cur.get("title") or cur["id"]), run=cur.get("run_no") or len(cur.get("runs", [])) + 1,
                               of=max(next((x["runs_needed"] for x in out_steps if x["id"] == cur["id"]), 1), cur.get("run_no") or 1),
                               started_ts=cur.get("started_ts") or meta.get("updated_ts") or time.time(), deadline_ts=cur.get("deadline")) if running and cur else None)

    # ---- the rest
    intake = meta.get("intake") or {}
    known = lambda v: bool(str(v or "").strip()) and not re.match(r"\s*(unknown|todo)", str(v), re.I)
    limits = [str(x) for x in meta.get("limits") or []]
    if missing:
        limits.append(f"Not confirmed by the customer yet: {', '.join(missing)}. A result that depends on it is not proven.")
    bn = min([e["bound_n"] for e in ev["hyp"].values() if e.get("bound_n")] or [0])
    if bn:
        limits.append(f"{_runs(bn)[0].upper() + _runs(bn)[1:]} without a contrary result cannot rule out a behaviour that happens only sometimes: "
                      f"one that shows in up to {round(100 * zero_bound(bn))}% of runs would still pass unseen (95% upper bound).")
    env = dict(meta.get("env") or {})
    return dict(
        v=1, skill_version=SKILL_VERSION, case=str(L.CASE) if str(L.CASE).strip("0 ") else "", title=meta.get("title") or L.TITLE, mode=ev["mode"],
        updated=meta.get("updated") or "", updated_ts=meta.get("updated_ts") or 0, running=running, stale_after_s=STALE_AFTER_S,
        plan_problems=list(meta.get("plan_problems") or []), plan_override=bool(meta.get("plan_override")),
        warnings=list(meta.get("plan_warnings") or []) + list(ev.get("rereads") or []),
        teardown=meta.get("teardown") or L.TEARDOWN, env=env, diagram=L.get("DIAGRAM_SVG") or "", verdict=verdict, status=status, hypotheses=hyps, steps=out_steps,
        fidelity=dict(source=fid.get("source", ""), at=fid.get("at", ""), notes=list(fid.get("notes") or []),
                      rows=[dict(key=_fid_key(r["key"]), customer=str(r["customer"]), lab=str(r["lab"]), state=r["state"], note=r.get("note", "")) for r in fid.get("rows") or []]),
        intake=[dict(label=INTAKE_SHORT.get(k, k), known=known(intake.get(k)), value=str(intake.get(k) or "nothing written")) for k in INTAKE_LABELS],
        limits=limits)


# ============================================================================ writing the page
def _atomic(path, text):
    tmp = f"{path}.tmp{os.getpid()}"            # an open page never reads a half-written file
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def ui_template():
    """report_ui.html from the lab's own labcore/ (copied by `new`), else from the installed skill. None when missing."""
    for folder in (os.path.dirname(os.path.abspath(__file__)), os.path.join(L.get("SKILL_DIR") or "", "templates", "labcore")):
        try:
            with open(os.path.join(folder, UI_FILE), encoding="utf-8") as f:
                text = f.read()
            if MARK in text:
                return text
        except OSError:
            pass
    return None


def write_report(vm, report_file, state_js):
    """Put the view model into report.html (self-contained) and into results/state.js (what a running page polls with a
    script tag: fetch() of a file is blocked in browsers, a script tag is not). Never raises: a lab must not fail
    because of its report."""
    try:
        blob = json.dumps(vm, ensure_ascii=False).replace("<", "\\u003c")     # a "</script>" inside a log line cannot end the data block
        tpl = ui_template()
        if tpl is None:
            print(f"!! {UI_FILE} was not found next to labcore/report.py: a minimal report was written instead. Copy the file from the skill's templates/labcore/.", flush=True)
            esc = lambda x: str(x).replace("&", "&amp;").replace("<", "&lt;")
            tpl = ("<!doctype html>\n<meta charset=\"utf-8\"><title>" + esc(vm.get("title")) + "</title>\n<h1>" + esc(vm.get("title")) + "</h1>\n<p>"
                   + esc(" ".join(vm["verdict"]["headline"])) + "</p>\n<p>" + esc(vm["verdict"]["outcome"]) + "</p>\n<pre>"
                   + esc(json.dumps(vm, ensure_ascii=False, indent=1)) + "</pre>\n")
        if state_js:
            os.makedirs(os.path.dirname(state_js), exist_ok=True)
            _atomic(state_js, f"__LAB_STATE__({blob});\n")
        _atomic(report_file, tpl.replace(MARK, blob, 1))
    except Exception as e:      # noqa: BLE001
        print(f"!! the report could not be written ({type(e).__name__}: {e}). The state is safe in results/state.json.", flush=True)


def render(st):
    sync_plan(st)
    write_report(view_model(st, evaluate(st)), L.REPORT_FILE, os.path.join(L.RESULTS, "state.js"))


# ============================================================================ open the report (one tab per lab)
def _platform():
    """darwin | wsl | linux | other."""
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/version", encoding="utf-8") as f:
                return "wsl" if "microsoft" in f.read().lower() else "linux"
        except OSError:
            return "linux"
    return "other"


def _exec(args, timeout=30):
    """Run a command given as a list. Returns (return code, output). Replaced by mocks in the tests."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return 1, f"{type(e).__name__}: {e}"


def _which(name):
    return shutil.which(name)


def report_url():
    return pathlib.Path(L.REPORT_FILE).resolve().as_uri()


def opener():
    """The command that opens a file in the default browser on this platform, or None on a host without one."""
    plat = _platform()
    names = {"darwin": ["open"], "wsl": ["wslview", "explorer.exe", "xdg-open"], "linux": ["xdg-open"]}.get(plat, [])
    return next((n for n in names if _which(n)), None)


_CHROME = '''if application "Google Chrome" is running then
 tell application "Google Chrome"
  repeat with w in windows
   set i to 0
   repeat with t in tabs of w
    set i to i + 1
    if URL of t starts with "%s" then
     tell t to reload
     set active tab index of w to i
     set index of w to 1
     activate
     return "reused"
    end if
   end repeat
  end repeat
 end tell
 return "none"
end if
return "not running"'''
_SAFARI = '''if application "Safari" is running then
 tell application "Safari"
  repeat with w in windows
   repeat with t in tabs of w
    if URL of t starts with "%s" then
     set URL of t to "%s"
     set current tab of w to t
     set index of w to 1
     activate
     return "reused"
    end if
   end repeat
  end repeat
 end tell
 return "none"
end if
return "not running"'''


def reuse_tab(url):
    """macOS only: find a browser tab that already shows this report (Google Chrome first, then Safari), reload it and
    bring it to the front. Returns "reused", "none" (no such tab) or "error: ..." (osascript missing or not allowed)."""
    u = url.replace("\\", "\\\\").replace('"', '\\"')
    for script in (_CHROME % u, _SAFARI % (u, u)):
        rc, out = _exec(["osascript", "-e", script], timeout=20)
        if rc != 0:
            return "error: " + out.strip()[:200]
        if out.strip() == "reused":
            return "reused"
    return "none"


def open_report(force=False):
    """Show report.html in the browser without piling up tabs. Called by the first real step of a lab (force=False:
    once per lab, marker results/.report_opened) and by the `open` command (force=True). Never raises: a failure is
    printed with the manual command. Prints `report opened:`, `report tab reloaded:` or `!! could not open`."""
    path, mark = L.REPORT_FILE, os.path.join(L.RESULTS, ".report_opened")
    try:
        if os.environ.get("LAB_NO_OPEN"):      # tests, scripted checks, background agents: never touch a browser
            print(f"report not opened (LAB_NO_OPEN is set): {path}")
            if not os.path.exists(mark):
                print("!! report NOT opened yet: the user is not looking at it. Run: python3 -I run_lab.py open (without LAB_NO_OPEN)")
            return 0
        if os.path.exists(mark) and not force:
            return 0
        if not os.path.exists(path):
            render(_load())

        def marked(text):
            os.makedirs(L.RESULTS, exist_ok=True)
            with open(mark, "w") as f:
                f.write(now())
            print(text)
            return 0
        cmd, plat = opener(), _platform()
        manual = f'{cmd or "open"} "{path}"'
        note = ""
        if plat == "darwin":
            got = reuse_tab(report_url())
            if got == "reused":
                return marked(f"report tab reloaded: {path}")
            if got.startswith("error"):
                note = f" (the existing tab could not be looked up: {got[7:]})"
        if not cmd:
            print(f"!! could not open the report automatically (no browser opener on this host). Open it yourself: {path}")
            return 1
        rc, out = _exec([cmd, path])
        if rc != 0:
            print(f"!! could not open the report automatically ({out.strip()[:200]}). Run: {manual}")
            return 1
        return marked(f"report opened: {path}{note}")
    except Exception as e:
        print(f"!! could not open the report automatically ({e}). Open it yourself: {path}")
        return 1


def _load():
    from .core import load_state
    return load_state()
