"""labcore: the engine behind a lab's run_lab.py (skill: lab). You do not need to read this folder to write a lab:
the names it gives you are listed at the top of run_lab.py.

Why a COPY in every lab folder, and not an import from the installed skill: a lab must keep working, with the same
behaviour, after the skill is upgraded, moved or removed, and it must run with `python3 -I` from any agent host.
An installed skill folder is replaced by its installer, so importing from it would change a lab between two runs of
the same scenario. The copy carries SKILL_VERSION; `status` and `doctor` say when it differs from the installed skill.
A lab that already ran is never upgraded in place.

Modules: core (state, Step, evaluation, helpers), plan (plan check), report (the view model of report.html, open in
the browser) with report_ui.html (the page itself, static), deliver (reply, repro, findings, lint, doc links), leaks
(content check, bundle), commands (command line, scaffold), doctor (first-run checks), stack_helpers (Docker),
lab_tools (registry, fidelity, vault memory). Standard library only.
"""
SKILL_VERSION = "0.6.0"
STATE_SCHEMA = 2

from . import stack_helpers, lab_tools, core, plan, report, deliver, leaks, commands, doctor  # noqa: E402

API = ("Step es http sh wait_for counter_delta docker_logs utc_now_iso send_and_verify zero_bound runs_needed rate_line "
       "repeat bisect_changes write_summary load_state save_state get_step sync_plan evaluate is_scenario now mode").split()


def bind(g):
    """Connect this engine to one lab: `g` is the globals() of its run_lab.py. The config stays in that file and is
    read from it at call time, so there is one source of truth. Names the lab did not define get a default, and the
    API (Step, es, stack, main ...) is added to `g` so that step functions can call it directly."""
    core.attach(g)
    for name in API:
        g.setdefault(name, getattr(core, name))
    g.setdefault("check_plan", plan.check_plan)
    g.setdefault("plan_report", plan.plan_report)
    g.setdefault("render", report.render)
    g.setdefault("open_report", report.open_report)
    g.setdefault("run_fidelity", commands.run_fidelity)
    g.setdefault("main", commands.main)
    g.setdefault("stack", stack_helpers)
    g.setdefault("tools", lab_tools)
    g.setdefault("deliver", deliver)
    g.setdefault("leaks", leaks)
    g.setdefault("labcore", __import__("sys").modules[__name__])
    return core.L
