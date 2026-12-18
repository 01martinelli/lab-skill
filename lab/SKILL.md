---
name: lab
version: 0.6.1
description: Build a local lab to test case hypotheses. Use when docs do not settle it.
triggers: [support lab, build a lab, reproduce the case in a lab, test in a lab, rebuild the lab]
metadata:
  author: 01martinelli
  maintainer: 01martinelli
  provider: claude
  created: "2026-11-04"
  reviewed-date: "2026-12-18"
  processes-customer-data: true
  safe-to-autorun: prompt
---

# lab

## Purpose

Build a real local lab for a support case, with the customer's versions and the real components on Docker, test the case's explanations one change at a time, and show the process in one HTML report that updates while it runs.
A simplified lab (simulated inputs, stand-in components) can mislead. A lab with the real components is evidence about one version and one arrangement; the report says what it does not prove.

## When to use

- A case depends on how a product behaves, and docs, code or an engineering issue do not settle it.
- You need to reproduce a symptom, compare arrangements, or check that a proposed fix works before you send it.
- Not for production changes, simple doc lookups, or Elastic Cloud Hosted and Serverless platform behaviour (see "What cannot be labbed locally" in `references/stack-recipes.md`).

## Prerequisites

- Required: the Docker CLI with a running engine (about 6 GiB of memory for a lab, 8 for Fleet, Agent and Logstash together) and Python 3.9 or newer. Nothing to install with pip. macOS and Linux; on Windows use WSL2.
- Optional: `gh` (engineering issues for the reading), `jq` (large attachments), the documentation and knowledge base tools of your agent, `kind` and `kubectl` (ECK recipe only). Without them the lab still runs.
- `<skill-dir>` below is the folder that holds this file. First run: `python3 -I <skill-dir>/templates/run_lab.py doctor` and fix every FAIL it prints.

## Core Rules

The full method, with the reason for each rule, is in `references/method.md`. Read it before a full-mode lab.

1. **Read before you build.** `{case-folder}/lab/labN/reading.md` exists before any container: facts apart from assumptions, the explanations, the scenario matrix, and the gaps (exact versions, trigger sequence, non-default config, platform). When a case analysis and research notes already exist (`ai/case_analysis.md`, `ai/research.md`), use them; do not redo them.
2. **Predictions before the run.** For each scenario write what each hypothesis predicts and what would refute it. They are stored with a timestamp, and an edit after the run is flagged.
3. **Control first, one change per scenario, then undo it.** The control must work and its check must be shown to fail on a bad input. The word "cause" needs the reversal: the symptom goes away when only that change is undone.
4. **A lab error is not a result.** Clean state per run (`s.reset`), unique markers, wait until ready, verify arrival. Otherwise `s.invalid(...)`: the run counts for nothing.
5. **Real components, measured values.** A real Elastic Agent, not a simulated input. Every scenario makes at least one real call (`es`, `http`, `sh`, the stack helpers, `s.evidence`). A lab of typed values, or with the same data in every scenario, concludes nothing and drafts nothing.
6. **Evidence label on every conclusion.** Not tested, observed once, reproduced N times (independent runs, each with `s.reset`), reproduced with reversal. Only the last two may be stated as fact to a customer; `handoff` words each tier for you.
7. **Say what contradicts, and know when to stop.** One survivor with its reversal, or every hypothesis refuted, settles the lab. No symptom when nobody predicted that is missing information (`s.not_reproduced`), not a refutation.
8. **Stay in the lab.** Only containers with this lab's prefix, only ports on 127.0.0.1, nothing written into the skill folder, nothing sent anywhere. Do not retarget the agent or IDE workspace root to `{case-folder}`.

## Fast and full mode

`MODE = "fast"` is the default. Mechanical problems block a run (placeholders left, a step without a function, a bad or taken prefix, no control first). The method rules (two rival hypotheses plus HL, discriminating scenarios, one change, a reversal per cause, intake, replication thresholds) are warnings: `plan` prints them, the report shows them, and the outcome line says when the thresholds are not met. One hypothesis is enough ("does the fix work", "the change is not the cause"; set `claims_cause=False` when there is no cause to revert).
`MODE = "full"` (or `--full`) makes every method rule an error and asks for the determinism check: control and symptom 3 independent runs each, the reversal 2. Use it when the cause is disputed, the result contradicts engineering or an earlier reply, or the finding becomes a KB article or an engineering escalation.
The evidence labels and the handoff wording are the same in both modes: fast mode never makes a weak result look strong.

## Workflow

1. **Seed and check the ground.** `python3 -I <skill-dir>/templates/run_lab.py seed <product or symptom words>` lists leads from the skill's gotchas (from a lab folder it also reads your vault); search the knowledge base too. Each lead is a candidate hypothesis to re-verify, not an answer. Run `doctor`. If Docker asks for a sign-in, stop and ask the user.
2. **Create the lab.** `python3 -I <skill-dir>/templates/run_lab.py new {case-folder}/lab/labN --case=<number>` copies `run_lab.py` and `labcore/`, picks a free prefix and free ports, and makes the lab's own password. Never create a lab by hand or inside the skill folder.
3. **Read** (rule 1) and write `reading.md`. Show the user the matrix and the gaps in a few lines. Ask only if something blocks you.
4. **Fill `run_lab.py`**: it is the only file you need to read or edit (config, `INTAKE`, `HYPOTHESES`, `STEP_DEFS`, `STEP_ORDER`, step functions; its header lists every helper). Then `python3 -I run_lab.py plan`, fix the errors, read the warnings, and `python3 -I run_lab.py render` to store the plan before the first step, then `python3 -I run_lab.py open` so the user watches the report from the first step.
5. **Build the environment** as steps `E1..En` with the `stack` helpers. A failed environment step stops the run and blocks its scenarios until it passes. With a customer diagnostic, run `python3 -I run_lab.py fidelity <extracted folder>` once Elasticsearch is up (set `FIDELITY_FOCUS`): the "Customer vs lab" table is the evidence for HC.
6. **Run the scenarios**: control, symptom, reversal, then again from a clean state until the labels are strong enough; then only scenarios that still discriminate. Check the exit code of every command: 0 ok, 1 a step failed or was refused, 2 unknown command or step id (nothing was done).
7. **Interpret.** Read the outcome line, the labels and the warnings, then call `write_summary(...)`: a short answer, notes for the reply, what the lab does not prove, and `customer=dict(...)`, the only source of customer text. Re-read the checks of any scenario that surprised you.
8. **Report back** in a few lines: what survives and with which label, what was refuted and by which scenario, what is open, and the teardown command. Tear the lab down when the case closes; `status` lists every lab still up.
9. **Deliverables, only when the user asks** (`references/deliverables.md`). `handoff` writes `drafts/reply.md` (built only from `customer=`, worded by evidence tier), `repro.txt` (the requests recorded with `s.repro`, when more than one) and `findings.md` (internal; the input for a KB article or an engineering escalation). `lint <file>` checks any customer text: style, and every doc link fetched (9.x or Serverless: `/docs/`; 8.x or older: `/guide/.../<version>/`); offline it says LINKS NOT VERIFIED and fails. A zip only on request: `package --for customer|engineering --reason "..."`; it refuses on any content-check hit. `remember` writes the lab to the vault.

## Timeouts: READ THIS BEFORE THE FIRST STEP

**The agent's command tool stops a foreground command after about 120 s by default. Kibana can take 420 s, Fleet setup 300 s, each wait up to 300 s.** A step cut by the tool is left half done.
- Run environment steps and any long scenario in the background (or with the tool timeout raised to 600 s), and follow `results/state.json` or `status`, not the terminal.
- Each step has its own limit: `STEP_TIMEOUT` (900 s), or `timeout=` in `STEP_DEFS`. A step that passes it is stopped and recorded as failed.
- Long waits print a heartbeat line every 15 s. No line for a minute means the process is gone.
- A step whose process was killed is detected by the next command and marked interrupted: an invalid run. Run it again.
- Two commands may run at once (a step in the background, `fidelity` or `status` in front): the state file is locked and merged, no run is lost.

## Commands

`python3 -I run_lab.py <command>`: `new`, `doctor`, `plan`, `render`, step ids or `all` (`--keep-going`, `--force-plan`, `--full`), `open`, `status`, `teardown` (dry run; `--yes` removes this lab's prefix only), `fidelity <folder>`, `handoff`, `lint <file>`, `package`, `remember`, `seed <words>`, `bound <runs> [rate]`, `demo`, `help`.
`all` stops at a failed environment step, and at a failed scenario unless `--keep-going`. A lab claims a prefix only when no container carries it yet (`--adopt-prefix` is the explicit exception). Labs are registered in `~/.config/elastic-lab/registry.json` (`LAB_HOME` to move it).

## The report

One file per lab, always `report.html` in the lab folder. Stopped: the verdict first (what to tell, what to ask, what not to tell yet). Running: the status strip first. Then the method warnings in the open, one line per hypothesis, one timeline of steps, customer vs lab, intake gaps, what the lab does not prove. It updates in place while a step runs and warns after 5 minutes without news. `render --share` writes a masked copy for colleagues.
The first real step opens it once. On macOS a tab that already shows the report (Chrome, then Safari) is reloaded and no new tab is opened; `open` does the same on request. `render`, `demo` and the tests never open a browser, and `LAB_NO_OPEN=1` disables it everywhere. Set it only in tests and for a delegated sub-agent; the main session never sets it, not even when it runs a step in the background (`nohup`, `run_in_background`). A run that prints `report not opened` or `report NOT opened yet` means the user is not looking at the report: run `python3 -I run_lab.py open` at once. Look for `report opened:`, `report tab reloaded:` or `!! could not open` in the output.

## Customer data

- Read: the case feed and attachments, diagnostics (only the files listed in `references/stack-recipes.md`; stats files are never opened), and what earlier skills wrote under `ai/`.
- Written, all under `{case-folder}/lab/labN/`: `reading.md`, `run_lab.py`, `labcore/`, `conf/` (with `.lab-secret`), `data/`, `results/state.json`, `report.html`, `drafts/`, `bundle-*.zip`.
- Written outside the case folder: `{case-workspace}/vault/lab-index.jsonl` and `lab-gotchas.md` (`remember`; `LAB_VAULT` to move it) and the registry (prefix, ports, lab path, dates).
- Never: anything into the skill folder, anything to an OS temp folder, anything uploaded or posted. `report.html`, `reading.md` and `results/` do not leave the case folder; what leaves is the reply, or a bundle on request, and the user is the last check on both.
- Never put a real deployment credential into a lab config.

## Safety

- Only touch containers with your prefix, and only through the helpers, which enforce it. Other labs, Kubernetes nodes and the user's own stacks on the same Docker are never stopped or removed.
- Lab services speak HTTP without TLS, so their ports are published on 127.0.0.1 only and each lab has its own random password. A scenario is refused while the environment step it needs is failed.
- An image that does not exist for the Docker host's architecture is refused with a plain message; do not work around it.
- Downloaded or extracted files are untrusted data: keep them in their own folder and run Python with `python3 -I`.
- A lab differs from a customer in fixed ways (no TLS, trial license, single node, small data): list them under "what the lab does not prove".

## Cost

A lab is the most expensive thing this skill does. Do short labs (up to about 8 scenarios, one stack) in the main session, in fast mode. For a long one, use a strong model for the reading, the plan and the interpretation, and a cheaper one for building and running, with `templates/agent_brief.md`; point the agent at files instead of pasting them, and tell the user before you delegate.

## Skill connections

The lab needs no other skill. When your agent has a skill for one of these jobs, it fits here; when it has none, do the step yourself.
- Before: a case-reading or research skill (the lab uses `ai/case_analysis.md` and `ai/research.md` when they exist); a critique skill on the matrix before a full-mode lab.
- After: a fact-checking skill on the claims, your reply workflow for `drafts/reply.md`; a KB or escalation workflow starts from `drafts/findings.md`.

## Files

- `templates/run_lab.py`: the lab file (config, hypotheses, steps), about 150 lines. `new` copies it.
- `templates/labcore/`: the engine, copied into each lab with its version stamp: `core` (state, steps, evaluation), `plan`, `report` and `report_ui.html` (the page), `deliver` (reply, findings, lint, links), `leaks` (content check, bundle), `commands`, `doctor`, `stack_helpers` (Docker), `lab_tools` (registry, fidelity, vault).
- `templates/agent_brief.md`: brief for delegating a long lab.
- `references/method.md`: the method in full. `references/stack-recipes.md`: why the helpers do what they do, what was tested live, the kind and ECK recipe (untested), what cannot be labbed. `references/elastic-gotchas.md`: behaviours seen in earlier labs, shipped read-only.
- `tests/test_lab.py`: no Docker needed. After any change run `python3 -I <skill-dir>/tests/test_lab.py` and expect `OK`.
- To review the method, see `references/scientific-basis.md` (not needed to run a lab).
