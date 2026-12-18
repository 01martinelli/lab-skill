# Brief template for a lab agent

Use for a long lab (Fleet, Agent, many scenarios) run by a background agent. Fill the <angles>. A fresh agent knows only this brief: point it at files, do not paste them. Choose the model and effort in the Agent tool call.
Track progress through the lab folder (`report.html`, `results/state.json`, `python3 -I run_lab.py status`), not through the agent's transcript.
Cost: split it. A strong model for "Phase 1 only", then a cheaper one for "Phase 2 only, starting from the existing `reading.md`", and interpret in the main session.

---

Build a lab that reproduces support case <number> with technical rigor. Write in English; no emojis; use "-" and never the long dash.
Nothing may be sent to a customer or posted anywhere: you only read, run things locally and write files under `{case-folder}/lab/labN/`.
Set `LAB_NO_OPEN=1` for every command: the main session opens the report.

## Context (verify it yourself, do not trust this summary)
<2 or 3 sentences: symptom, versions, what engineering concluded, what is disputed or unknown. Earlier lab, if any: <path>; read it and doubt it.>

## Phase 1 - Read before you build
Read `<skill-dir>/SKILL.md` (Core Rules, Timeouts) and `<skill-dir>/references/method.md`. Then read the case: `ai/case_analysis.md` and `ai/research.md` when they exist, else the case feed and attachments (filter big files with jq or python), the engineering issue with every comment (`gh issue view <n> --repo <org/repo> --json title,body,state,labels,comments`), the component source at the customer's version, the official docs.
Write `reading.md` (short; facts apart from assumptions) ending with:
- HYPOTHESES: the explanations a lab can tell apart, each with its source, including leads from `python3 -I run_lab.py seed <words>`; plus HL (the lab is wrong) and HC (the customer's setup differs; one check the customer can run).
- The MATRIX: one row per scenario (control, symptom, reversal, then variants), the ONE change versus the control, and per hypothesis what it predicts and what would refute it.
- GAPS: the four intake fields (versions, trigger sequence, non-default config, platform) and these open questions: <list>.
Return the matrix in your answer when the brief says "Phase 1 only".

## Phase 2 - Build and run
The lab folder already exists (created with `new`): <path>, prefix `<p>-`, mode <fast|full>. Do not touch any container outside this prefix: <what else runs on this Docker>.
`run_lab.py` is the only file to read and edit; its header lists every helper. Do not read `labcore/`. Copy the matrix into `HYPOTHESES` and `STEP_DEFS`, write the step functions, then `python3 -I run_lab.py plan` (fix every error; do not use `--force-plan` or `--adopt-prefix`) and `python3 -I run_lab.py render` before the first scenario.
Build with the `stack` helpers, never raw `docker rm` or `docker stop`. Environment steps take minutes: run them in the background or with a 600 s tool timeout, set `timeout=` in `STEP_DEFS`, and check the exit code of every command (1: a step failed or was refused; 2: unknown command or step). After a failure read `status`, fix, run the step again.
<If there is a diagnostic: after Elasticsearch is up run `python3 -I run_lab.py fidelity <folder>` with FIDELITY_FOCUS = <globs>.>
In every scenario: `s.reset(...)` after cleaning, unique markers, wait until ready, verify arrival (`send_and_verify`), measure through `es`/`http`/`sh` (never a typed value), `s.saw`, `s.judge_by` against the written criterion; in the control `s.negative_check`. Lab at fault: `s.invalid(...)`. No symptom that nobody predicted: `s.not_reproduced()`. After each request the customer could replay, `s.repro(title, request, look_for, output)` in Dev Tools form (no lab host, no credential), clean-up requests included.
Order: <control; symptom with one change; reversal; repeat from a clean state until the labels are strong (full mode: 3, 3, 2); then only scenarios that still discriminate>. Stop when the outcome line says settled, or after the plan plus one extra round: then it is inconclusive.
Do not run `handoff`, `package`, `remember`, `open` or `teardown`, and do not edit `labcore/` (the report page is `labcore/report_ui.html`): the main session does that. Leave the lab running and no orphan containers.

## Return (short)
1. Paths of `report.html` and `reading.md`, and the output of `python3 -I run_lab.py status`.
2. At most 10 lines: the outcome line; which hypothesis survives and its evidence label (without a confirmed reversal it is "the only one tested that fits"); which were refuted and by which scenario; the plan warnings that limit the result; what is open.
3. Anything you could not do, and why. Anything that contradicts engineering or an earlier reply, stated plainly.
