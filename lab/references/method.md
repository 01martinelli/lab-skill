# The lab method, in full

Read this before a full-mode lab, or when a fast lab turns into a disputed cause. SKILL.md holds the short rules; this file holds the reasons. The runner enforces what it can see; the rest is yours.

## Why this shape

Write several competing explanations, design the scenario whose outcome would rule some of them out, run it, and repeat with what is left. One hypothesis tested alone tends to get confirmed, because any result can be read in its favor.
A prediction only counts if it could have failed, so the prediction and the result that would refute it are written before the run and stored in `results/state.json` with a timestamp.
A failed prediction can also mean the lab is wrong and not the hypothesis. That is why "the lab is wrong" (HL) is on the list, why the controls come first, and why a run with a lab error counts for no hypothesis.
The strongest evidence a lab can give is reversal: the symptom appears with one change and goes away when only that change is undone.
Left out on purpose: probability weights per hypothesis (invented numbers) and formal pre-registration beyond the timestamp. They add work and no certainty for a support case.

Not every lab is a rival-cause question. "Does the fix work", "does it happen in version X" and "the suspected change is not the cause" are honest labs with one hypothesis. Fast mode allows them and shows the missing method rules as warnings; give such a hypothesis `claims_cause=False` when there is no cause to revert.

## The rules

1. **Read before you build.** The case feed and attachments, the engineering issue (every comment), the customer's earlier cases, the source code of the component at the customer's version, and the official docs. `reading.md` holds facts apart from assumptions, the hypothesis matrix and a gap list that always covers the four intake fields (`INTAKE`: exact versions, trigger sequence, non-default config, platform).
2. **Competing hypotheses, up front.** Two to four explanations that the lab can tell apart, each naming a mechanism and tied to its source; every lead from `seed` and the knowledge base is a candidate. Two more are always listed in full mode: HL, the lab is wrong (setup, timing, lost events), and HC, the customer's setup differs from the lab in a way that matters. HC cannot be settled in the lab: give it one check the customer can run, and keep it under "what the lab does not prove".
3. **Prediction and refutation before the run.** `predicts` and `refutes_if` per scenario and hypothesis. Judge the run against that criterion and not a new one. A refuted hypothesis is a result, not an error. Do not edit a prediction after its scenario ran; add a scenario and say so.
4. **Only scenarios that discriminate.** If every hypothesis predicts the same outcome, the scenario teaches nothing: drop it, unless it is a control. The next scenario to run is the one where the surviving hypotheses disagree.
5. **One change at a time, against C0.** Split a compound change into two scenarios. When the customer's arrangement differs from C0 in many things, halve the differences (`bisect_changes`); if no single difference reproduces the symptom, test pairs.
6. **Controls first, then reversal.** C0 is the arrangement that should work, and its check must be shown to fail on a deliberately bad input (`s.negative_check`): a check that cannot fail proves nothing. Then the symptom. Then undo only that change, as its own step (`role="reversal"`, `reverts`). A control that fails means the lab is wrong: fix it before reading any other result.
7. **A lab error is not a result.** Clean state per scenario, declared with `s.reset("what was cleaned")`; unique event markers; wait until the components are ready; check that every event arrived. If not, resend once (the step is marked repeated); if it still fails, `s.invalid(...)`. Before you accept a refutation, rule out the lab first.
8. **Real components, same versions.** A real Elastic Agent, not a simulated input. A shortcut goes under "what the lab does not prove". When the customer's version is uncertain, test the plausible ones. Read each version from the running component (the `wait_*` helpers return it).
9. **Prove where it ran.** Take a counter before and after (`counter_delta`, for example `_nodes/stats/ingest`) and capture the exact error string from the component that did the work. The runner records every call a step makes (`es`, `http`, `sh`, the stack helpers) and what you declare with `s.evidence(source, data)`. A scenario without one, or a lab where every scenario got the same data, concludes nothing.
10. **Evidence label on every conclusion.** Not tested, observed once, reproduced N times, reproduced with reversal. N counts independent runs: a run that declared its clean state. Running a step again without `s.reset` is the same state read twice and counts once. "Reproduced with reversal" needs the determinism check: C0 and the symptom 3 independent runs each with the same outcome, the reversal 2 (a judgment call, not from a paper); mixed runs mean inconclusive. For a symptom that comes and goes, measure the rate in C0 and choose the number of runs with `repeat` and `bound`: "0 of n" is always reported with its 95% upper limit (0 of 10 still allows 26%). How each label is worded for a customer: `references/deliverables.md`.
11. **Say what contradicts.** If the lab overturns the engineering conclusion, an earlier lab or something already told to the customer, say it plainly and explain the cause.
12. **Know when to stop.** Settled: one hypothesis survives and its reversal is confirmed; or one survives that names no cause (`claims_cause=False`) and its rivals are refuted; or every hypothesis is refuted, which is a negative result: the cause is not on the list, go back to the reading. A survivor that claims a cause without its reversal is "the only one tested that fits", never "the cause". If the planned scenarios and one extra round do not get there, declare the lab inconclusive and say what would tell the open hypotheses apart. No symptom, when no hypothesis predicted that, is missing information first (intake, HC): `s.not_reproduced()` and ask the customer.

## What the runner checks, and what it cannot

- Checks: the plan has the required fields; predictions are on disk before the run and edits are flagged; a control without a passed negative check is downgraded; invalid, interrupted and failed runs count for nothing; a failed environment step blocks its scenarios; a scenario without a real call concludes nothing; labels count independent runs.
- Cannot check: that the hypotheses are the right ones, that a prediction really follows from its hypothesis, that `s.reset` was honest, that the lab matches the customer. `plan ok` means the form is complete, not that the design is good. For a disputed cause, ask a second reviewer (a person or a critique skill) to review the matrix.

## Fixed differences from a customer

Every Docker lab has HTTP without TLS, a trial license, a single Elasticsearch node, small data and local disks. Write the ones that could matter under "what the lab does not prove".
