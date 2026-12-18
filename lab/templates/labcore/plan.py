"""labcore.plan: the plan check. It checks that the plan has the required fields; it cannot check that the design is good.

Two kinds of finding:
- errors, in every mode: mechanical problems that make a run meaningless (template placeholders left, a step with no
  function, a prediction for a hypothesis that does not exist, a bad or taken prefix, no control first).
- method rules (two rival hypotheses, discriminating scenarios, one change per scenario, a reversal per cause, a control
  whose check can fail, intake, sources): errors in full mode, warnings in fast mode. Warnings never block a step; they
  are printed by `plan` and shown in the report.
"""
import inspect, json, re

from . import stack_helpers as stack, lab_tools as tools
from .core import L, INTAKE_LABELS, is_scenario, mode


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def plan_report(config=True, source=True):
    """Returns (errors, warnings) as plain sentences. No Docker, no network.
    config=False skips PREFIX, CASE and TITLE; source=False skips reading the step functions (both for the demo)."""
    E, W = [], []
    M = E if mode() == "full" else W          # where a method rule goes
    HYP, DEFS, ORDER, FUNCS, INTAKE = L.HYPOTHESES, L.STEP_DEFS, L.STEP_ORDER, L.STEP_FUNCS, L.INTAKE
    todo = lambda v: "TODO" in json.dumps(v, default=str)
    if config:
        try:
            stack.check_prefix(L.PREFIX)
            other = tools.registry_prefix_owner(L.PREFIX, L.LAB)
            if other:
                E.append(f"PREFIX {L.PREFIX!r} is already used by another lab that is still registered: {other}. Pick a free prefix (see `status`).")
        except ValueError as e:
            E.append(f"PREFIX: {e}")
        if todo(L.TITLE):
            E.append("TITLE is still the template placeholder.")
        if not str(L.CASE).strip("0 "):
            M.append("CASE is still the template placeholder (a lab without a case cannot be remembered).")
    for k, label in INTAKE_LABELS.items():
        if todo(INTAKE.get(k, "TODO")) or not str(INTAKE.get(k, "")).strip():
            M.append(f"INTAKE[{k!r}]: write {label}, or 'unknown: <what was asked>'. Missing intake is the usual reason a symptom does not reproduce.")
    for hid, h in HYP.items():
        if todo(h):
            E.append(f"{hid}: placeholder text (TODO) is still there.")
        if not str(h.get("source", "")).strip():
            M.append(f"{hid}: no `source`. Tie it to the case, code, docs, a KB or an earlier lab (see the seed command).")
        if h.get("kind") == "external" and not h.get("customer_check"):
            M.append(f"{hid}: an external hypothesis needs `customer_check`, one thing the customer can run or send.")
    rivals = [hid for hid, h in HYP.items() if h.get("kind") != "external" and hid != "HL"]
    if "HL" not in HYP:
        M.append('HL ("the lab is wrong") is missing from HYPOTHESES.')
    if len(rivals) < 2:
        M.append("Fewer than two competing hypotheses: one hypothesis tested alone tends to get confirmed. Write a rival.")
    for sid in ORDER:
        if sid not in DEFS:
            E.append(f"{sid}: in STEP_ORDER but not in STEP_DEFS.")
        elif source and sid not in FUNCS:
            E.append(f"{sid}: no step function in STEP_FUNCS.")
    scen = [sid for sid in ORDER if is_scenario(DEFS.get(sid) or {})]
    if not scen:
        E.append("No scenario is planned.")
    elif DEFS[scen[0]].get("role") != "control":
        E.append(f"{scen[0]}: the first scenario must be a control (role='control'): controls come first.")
    for sid in scen:
        d = DEFS[sid]
        pred, ref, role = d.get("predicts") or {}, d.get("refutes_if") or {}, d.get("role", "")
        if todo(d):
            E.append(f"{sid}: placeholder text (TODO) is still there.")
        for hid in sorted(set(pred) | set(ref)):
            if hid not in HYP:
                E.append(f"{sid}: {hid} is not in HYPOTHESES.")
            if not str(pred.get(hid, "")).strip():
                M.append(f"{sid}: {hid} has no `predicts` (what we see if it is true).")
            if not str(ref.get(hid, "")).strip():
                M.append(f"{sid}: {hid} has no `refutes_if` (the observation that would refute it).")
        if not pred and (HYP or mode() == "full"):
            M.append(f"{sid}: no hypothesis predicts anything here (missing predicts and refutes_if).")
        if role == "control":
            if not str(d.get("negative_check", "")).strip():
                M.append(f"{sid}: a control with no check that can fail. Write `negative_check`: the bad input the check must catch.")
            if d.get("changes"):
                E.append(f"{sid}: a control changes nothing, but `changes` lists {d['changes']}.")
            continue
        if role == "reversal":
            target = d.get("reverts")
            if target not in scen or scen.index(target) >= scen.index(sid):
                E.append(f"{sid}: a reversal must name an earlier scenario in `reverts`.")
            elif d.get("changes") and d["changes"] != DEFS[target].get("changes"):
                M.append(f"{sid}: a reversal undoes exactly the change of {target}; its `changes` differ.")
        else:
            ch = d.get("changes")
            if not isinstance(ch, (list, tuple)) or not ch:
                M.append(f"{sid}: list the ONE variable that differs from the control in `changes`.")
            elif len(ch) > 1:
                M.append(f"{sid}: compound change ({', '.join(map(str, ch))}): more than one variable differs. Split it into one scenario per variable.")
            if d.get("base") and d["base"] not in scen:
                E.append(f"{sid}: `base` must be another scenario.")
        said = {_norm(v) for hid, v in pred.items() if (HYP.get(hid) or {}).get("kind") != "external"}
        if pred and len(said) < 2:
            M.append(f"{sid}: not discriminating. Every hypothesis predicts the same here (or only one predicts): drop it, or write what a rival predicts.")
    reversals = [sid for sid in scen if DEFS[sid].get("role") == "reversal" and DEFS[sid].get("reverts") in DEFS]
    for hid in rivals:
        if HYP[hid].get("claims_cause", True) and not any(
                hid in (DEFS[r].get("predicts") or {}) and hid in (DEFS[DEFS[r]["reverts"]].get("predicts") or {}) for r in reversals):
            M.append(f"{hid}: claims a cause but no reversal step tests it. Add a scenario with role='reversal' and `reverts`, "
                     f"with a prediction for {hid} in both, or set claims_cause=False.")
    if source:
        for sid in scen:
            try:
                src = inspect.getsource(FUNCS[sid])
            except Exception:
                continue
            if re.search(r"\.(negative_check|check|judge_by)\(\s*f?(\"[^\"]*\"|'[^']*')\s*,\s*(True|False)\s*[,)]", src):
                M.append(f"{sid}: the step function passes a literal True or False to check() or judge_by(). Pass the measured value: a check that cannot fail proves nothing.")
            if re.search(r"#\s*TODO|[\"']TODO", src):
                E.append(f"{sid}: the step function still has TODO placeholders.")
            if DEFS[sid].get("role") == "control" and "negative_check(" not in src:
                M.append(f"{sid}: the step function never calls s.negative_check(...), so the control cannot show that its check can fail.")
    return E, W


def check_plan(config=True, source=True):
    """The problems that block a run in the current mode (empty: steps may run). Warnings: see plan_report()."""
    return plan_report(config, source)[0]
