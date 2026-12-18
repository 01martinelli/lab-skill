# Deliverables: what leaves a lab, and how it is checked

Read this when the user asks for a reply, a repro, findings for a KB or an escalation, or a zip. Nothing here runs by itself: every command is run on request, and nothing is ever sent, posted or uploaded by the lab.

## The three files of `handoff`

`python3 -I run_lab.py handoff` writes under `drafts/`:

| File | For | Built from |
|---|---|---|
| `reply.md` | the customer, through your reply workflow | only `write_summary(customer=...)`, the evidence tier, the versions read from the components, the run counts in words |
| `repro.txt` | the customer, as an attachment | only requests recorded with `s.repro(...)` in runs that count. Written only when there is more than one request or one long request; a single short request goes inline in the reply |
| `findings.md` | colleagues | the state: outcome, confirmed and ruled out (weak ones marked WEAK), open, "Facts for a KB", expected and actual, customer vs lab, limits, the notes for the reply |

`findings.md` feeds what comes next: a KB article starts from the block "Facts for a KB" (names, ids and case data must be rewritten as product behaviour), an engineering escalation uses the rest. The lab writes no KB draft and no escalation draft.

Exit code 0 only when `reply.md` was written, passes `lint` and the content check finds nothing. A reply or repro from an earlier state is renamed `*.stale`. `drafts` is the old name of `handoff`.

## The customer block

`summary`, `answer`, `limits`, `hold` and `next_steps` are lists of short lines (one string is taken as one line). `meta.answer` (the second argument of `write_summary`) is a note to the engineer and is never pasted anywhere a customer reads. Customer text comes only from:

```python
write_summary(st, summary, answer, limits, hold=[...], next_steps=[...], customer=dict(
    name="Dana",                       # the greeting
    verdict="one sentence, in the customer's terms",
    facts=["up to 3, with numbers"],
    try_this="the one thing to try",
    look_for="what to look at in the output",
    asks=[dict(ask="a question", why="what the answer will tell us", request="GET ...")],   # up to 2; used when the symptom did not appear
    not_tested="the one limit that matters to them",
    links={"drop processor": "<doc URL in the format of the customer's version>"}))          # the term must occur in the text
```

Write it to the customer: "you", "your pipeline", "our test". No lab words (see the list below). Settings in `run_lab.py`: `SIGNATURE` (or `LAB_SIGNATURE`) for the name under "Best regards,", `CUSTOMER_VERSION` when it is not the version in `INTAKE["versions"]`.

`s.repro(title, request, look_for, output=None, file=None)` records one request for the repro. Call it after the request ran: an entry is kept only when the step really sent that request through `es()`, `http()` or `sh()`. Write the request in Dev Tools form, without lab hosts or credentials. Record the clean-up requests too (`DELETE ...`): they go last.

## Evidence tiers, in customer wording

The runner's labels never appear in customer text. `handoff` turns them into a tier and refuses a customer block whose words are stronger than its tier.

| Tier | When | What the customer reads | Allowed words |
|---|---|---|---|
| reversal | "reproduced with reversal" | It happens with this one thing and stops when only that thing is undone, every time we tried | "is", "causes", "we reproduced" |
| repeated | strong, no confirmed reversal | It happened every time, and of the explanations we tested it is the only one that fits | "in every test", "the explanation that fits so far" |
| once | one survivor, seen once or with rivals open | We saw it, but not often enough or not alone. It is a lead | "in one test", "I have seen this once" |
| not_reproduced | `s.not_reproduced` | We could not make it happen. That says something about our test, not about your system. We need X, and here is what X will tell us | "I could not", "not yet" |
| none | failed control or environment, typed values, mixed runs, a step still running | nothing is written for a customer | - |

"confirmed", "reproduced", "causes", "the cause", "root cause", "proves" are accepted at tier reversal only.
A result with zero contrary runs is stated with its bound: n clean runs still leave room for a behaviour that happens in up to `1 - 0.05^(1/n)` of runs (95% upper bound): 3 runs 63%, 10 runs 26%, 30 runs 10%. The reply says it in plain words when no cause is claimed or the symptom did not appear; `findings.md` and the report carry the exact line.

Model openings (the first paragraph of `reply.md`):

- reversal: "<verdict> In our test on <versions> this happened three times out of three, and it stopped both times when I undid only that one change."
- repeated: "<verdict> In our test on <versions> this happened in every one of two runs, and of the explanations I tested it is the only one that fits. ... so please read it as the explanation that fits so far."
- once: "<verdict> I have seen this in one test on <versions> so far, ... so please treat it as a lead and not as an answer."
- not_reproduced: "<verdict> I ran it three times on <versions> and the problem did not appear. That does not rule anything out on your side. It means our test still differs from your system in something that matters."

## Words that never reach a customer

hypothesis, the control, reversal, scenario, refuted, survives, inconclusive, lab error, real components, "the lab does not prove", "the lab", "the customer", "close the case", "reproduced N times", "reproduced with reversal", "observed once", lab ids (H1, HL, HC, C0 ...), SDH and `sdh-*`, ETA, "enhancement request", "will be fixed". `lint` names the plain form for each.

## `lint <file>`

`python3 -I run_lab.py lint <file> [--version=9.5 | --version=8.19 | --serverless] [--offline]` checks any customer text, also the final one after your reply workflow. It runs from a lab folder (version from the lab, content check included) or from the skill's `templates/` folder (pass the version).

Errors: a long dash, an emoji, a colon or semicolon in prose (code, links and times are exempt), a bullet or numbered line, a header or bold text, more than 260 words or 5 paragraphs, a banned word, a left-over `DOC?`, `TODO` or `<placeholder>`, no greeting, no "Best regards," with a name, a first paragraph that opens with the process or a courtesy, a link used twice, no documentation link at all, any link problem below. Warnings: over 200 words, no next step, a snippet without what to look for.

## The documentation link rule

- Customer on 9.x or Serverless: `https://www.elastic.co/docs/...`
- Customer on 8.x or earlier: `https://www.elastic.co/guide/en/<product>/<area>/<version>/...` with the customer's version written out. `current` is never accepted.
- Only `https://www.elastic.co/` is accepted in customer text.
- Every link is fetched. It is accepted only on HTTP 200, and a versioned `/guide/` link that is redirected to `/docs/` is flagged: that page does not exist for the version.
- A link that fails in `handoff` becomes the visible slot `DOC?` in `reply.md`, so the draft cannot be sent as it is.
- Offline (`--offline` or `LAB_OFFLINE=1`) nothing is fetched and the result is an error that says LINKS NOT VERIFIED. Run `lint` online before the text is sent.

Only the documentation URL is sent in that request, with a generic client name.

## The zip, on request only

`python3 -I run_lab.py package --for customer|engineering --reason "<who asked and why>"`. Without both options it exits 2 and builds nothing. "The lab is finished" is not a reason.

| Audience | Contents | Refused when |
|---|---|---|
| customer | `README.txt` (what this is, what we saw, how to run it, what to send back, what it does not show), `repro/requests.txt`, `expected/stepN.*` (our output per request), a config file only when an `s.repro(file=...)` names it, `MANIFEST.json` | the tier is below repeated, the customer block has no verdict, or no request was recorded |
| engineering | `README.txt`, `findings.md`, `repro/commands.txt` (neutral names: `lab-es`), `repro/requests.txt`, `expected/<scenario>.txt` (raw observations), `MANIFEST.json` | no scenario ran |

Never inside: `report.html`, `run_lab.py`, `results/`, `conf/` as a whole, any credentials file, any binary file. `MANIFEST.json` lists every file with size, SHA-256 and source, the versions tested, the reason, and the result of the content check. `bundle-<case>-<audience>.REVIEW.txt` is written next to the zip, not inside: every host, e-mail, long number and capitalised name that is in the bundle. Read it before the user sends the zip; a scan cannot judge names.

## The content check

Deny by default. The lab's own known values are replaced first and counted in the output (`lab password or secret`, `lab host names`, `lab address`, `lab folder`); whatever is left is scanned, and one hit blocks the bundle. Each hit prints `file:line: rule: masked excerpt` (the first 4 characters and the length).

- Profiles: `customer` and `kb` block every e-mail, every URL host and host name that is not on the allow list, IP addresses, handles, internal references, notes to the engineer, evidence labels and lab ids. `engineering` keeps internal links and lab ids. Secrets, lab names, local paths, other case numbers and other customers block every profile. `kb` also blocks this customer's name and the case number.
- Allow list: `www.elastic.co`, `artifacts.elastic.co`, `docker.elastic.co`, `localhost`, `127.0.0.1`, `example.com`, `example.org`, the documentation IP ranges, `<placeholders>`.
- Secrets by value: `PASS`, `SECRETS` and every setting of `run_lab.py` whose name holds KEY, TOKEN, SECRET or PASSWORD, in every form: clear, base64 at any alignment (so inside a Basic header too), URL-encoded, HTML-escaped, JSON-escaped, hex, and wrapped over two lines.
- Secrets by shape: API keys, bearer and Basic headers, JWTs, service tokens, AWS key ids, key material, `password: value` pairs, long random strings.
- Lab identity: the container prefix in every form, every container, network, volume or VM name the lab registered (`LAB_NAMES` for the ones Docker does not know), the lab and ticket folders.
- Names: `LEAK_NAMES`, the OS and git user, and a persistent list at `LAB_LEAK_NAMES`, else `<LAB_HOME or ~/.config/elastic-lab>/leak-names.txt`: one name or handle per line, `#` for a comment, `customer: <name>` for another customer. `CUSTOMER_NAMES` adds this customer's name for the `kb` profile.
- `LEAK_ALLOW = ["a string you checked"]` in `run_lab.py` lets one value through; it is written into the manifest.

`render --share` writes `report_share.html`, the report for a colleague with the same replacements, checked with the `engineering` profile. It still holds what the lab saw of the customer's data: never for a customer.
