"""labcore.deliver: what a lab hands to people (the `handoff` and `lint` commands).

Three small files under <lab>/drafts/, nothing is ever sent:
- reply.md     a draft e-mail for the customer, built ONLY from write_summary(customer=...), the evidence tier, the
               versions read from the lab and the run counts. Never from meta.answer, limits, hypothesis or step text.
- repro.txt    only when the tested repro is more than one request: the requests recorded with s.repro() in runs that
               count, each followed by what to look for. Recorded, never typed.
- findings.md  one internal fact sheet. A KB article starts from its "Facts for a KB" block, an engineering escalation from the rest.

Evidence becomes customer wording through one table (TIERS): what was done and how many times, never the label.
`lint` holds the style rules of a customer text and the doc link rule: the link format follows the customer's version,
and every link is fetched; a link that was not verified is never accepted.
"""
import datetime, json, os, re, urllib.error, urllib.request

from . import lab_tools as tools
from .core import L, INTAKE_LABELS, bound_line, zero_bound

# ============================================================================ evidence tiers, in customer wording
# tier: (what the customer reads, the verbs that are allowed). The runner's label never appears in customer text.
TIERS = {
    "reversal": ("It happens with this one thing and stops when only that thing is undone, every time we tried.", '"is", "causes", "we reproduced"'),
    "repeated": ("It happened every time, and of the explanations we tested it is the only one that fits. We have not yet shown that it stops "
                 "when the change is undone.", '"in every test", "the explanation that fits so far"'),
    "once": ("We saw it, but not often enough or not alone. It is a lead.", '"in one test", "I have seen this once"'),
    "not_reproduced": ("We could not make it happen. That says something about our test, not about your system. We need X, and here is "
                       "what X will tell us.", '"I could not", "not yet"'),
}
CAUSE_WORDS = re.compile(r"\b(confirmed|reproduced|causes|caused|the cause|root cause|proves|proven|proved)\b", re.I)     # tier "reversal" only
# word or pattern -> the plain form to use instead
BANNED = [      # (pattern, the plain form, case matters)
    (r"\bhypothes[ei]s\b", "explanation", 0), (r"\bthe control\b|\bcontrol (?:run|scenario|step|arrangement)s?\b", "the arrangement that works", 0),
    (r"\breversal\b", "when we undo only that change", 0), (r"\bscenarios?\b", "test", 0), (r"\brefuted?\b|\bsurvives?\b", "ruled out, fits", 0),
    (r"\binconclusive\b", "not settled yet", 0), (r"\blab error\b", "our test was wrong", 0), (r"\breal components\b", "name the components", 0),
    (r"\bthe lab does not prove\b", "we did not test", 0), (r"\b(?:the|a|our|this) lab\b", "our test", 0), (r"\bthe customer(?:'s)?\b", "you, your", 0),
    (r"\bclose the case\b", "leave closing to the customer", 0), (r"\breproduced (?:with reversal|\d+ times)\b|\bobserved once\b", "say what was done and how often", 0),
    (r"(?<![A-Za-z0-9])(?:H[0-9]|HL|HC|C[0-9])(?![A-Za-z0-9])", "no lab ids", 1), (r"\bSDH\b|\bsdh-[a-z]+", "no internal references", 1),
    (r"\bETA\b", "no promise of a date", 1), (r"\benhancement request\b|\bwill be fixed\b|\bwe will fix\b", "no promise of a fix or an enhancement", 0),
]
PROCESS_OPENERS = re.compile(r"^(we|i) (built|set up|created|reproduced this in)|^thank you for|^thanks for|^i hope", re.I)
NEXT_STEP = re.compile(r"\?|\bplease\b|\bcould you\b|\bcan you\b|\b(replace|run|add|remove|check|send|try|set|change|upgrade|confirm|filter|look at)\b", re.I)
INTAKE_QUESTIONS = dict(
    versions="Could you confirm the exact version of each component involved?",
    trigger="Could you describe what triggers the problem and in which order things happen?",
    config="Could you send the configuration of the components involved where it differs from the defaults?",
    platform="Could you tell me where this runs, for example Elastic Cloud, ECK or self-managed, and on which operating system?")
NUM = "zero one two three four five six seven eight nine ten eleven twelve".split()
WORDS_MAX, WORDS_WARN, PARAGRAPHS_MAX, INLINE_LINES = 260, 200, 5, 15


def num(n):
    return NUM[n] if 0 <= n < len(NUM) else str(n)


def times(n):
    return {1: "once", 2: "twice"}.get(n, f"{num(n)} times")


def plain_bound(n):
    """The zero-failures bound for a customer: what "it did not happen in n attempts" still leaves room for (95% upper bound)."""
    return (f"It did not happen in {num(n)} {'attempt' if n == 1 else 'attempts'}, which still leaves room for something that happens "
            f"up to about {round(100 * zero_bound(n))}% of the time.")


def versions_text(st):
    env = st["meta"].get("env") or {}
    return " and ".join(f"{k} {v}" for k, v in env.items())


def evidence_tier(st, ev):
    """(tier, hypothesis id or "", info). tier: reversal | repeated | once | not_reproduced | none.
    "none" means there is nothing to hand to anyone yet; info["why"] says it. HL and external hypotheses never carry a tier."""
    steps = {s["id"]: s for s in st.get("steps", [])}
    info = dict(why="", n=0, n_rev=0, n_ctrl=ev.get("control_runs", 0), negative=False, claims_cause=True, open=[])
    if st["meta"].get("running"):
        return "none", "", dict(info, why="a step is still running")
    if not ev.get("outcome"):
        return "none", "", dict(info, why="no scenario ran yet")
    if ev.get("env_failed") or ev.get("control_failed") or not ev.get("evidence_ok", True) or ev.get("mixed"):
        return "none", "", dict(info, why=ev["outcome"])
    if ev.get("not_reproduced"):
        runs = [r for sid in ev["not_reproduced"] for r in steps[sid].get("runs", []) if r.get("valid", True)]
        return "not_reproduced", "", dict(info, n=len(runs))
    lab = [h for h, e in ev["hyp"].items() if e["status"] != "external" and h not in tools.INTERNAL_HYPOTHESES]
    alive = [h for h in lab if ev["hyp"][h]["status"] == "survives"]
    open_ = [h for h in lab if ev["hyp"][h]["status"] == "inconclusive"]
    if any(ev["hyp"][h]["status"] == "survives" for h in tools.INTERNAL_HYPOTHESES if h in ev["hyp"]):
        return "none", "", dict(info, why="the explanation that fits is that the lab itself is wrong")
    if len(alive) == 1:
        hid, e = alive[0], ev["hyp"][alive[0]]
        info.update(n=e.get("n", 0), claims_cause=e.get("claims_cause", True), open=open_, undone_seen=bool(e.get("pairs")))
        if e.get("reversal"):
            a, b = e["pairs"][0]
            info.update(n=ev["counts"][f"{a}:{hid}"]["fits"], n_rev=ev["counts"][f"{b}:{hid}"]["fits"])
        return ("reversal" if e.get("reversal") else "repeated" if e.get("strong") and not open_ else "once"), hid, info
    if lab and not alive and not open_:
        ns = [ev["hyp"][h].get("n", 0) for h in lab]
        info.update(n=min(ns), negative=True, claims_cause=False)
        return ("repeated" if all(ev["hyp"][h].get("strong") for h in lab) else "once"), "", info
    return "none", "", dict(info, why=ev["outcome"])


# ============================================================================ the repro (recorded, never typed)
def repro_entries(st, ev, hid=""):
    """The requests recorded with s.repro(), in scenario order, from the last run that counts of each scenario that
    fits the answer. Left out, with a note: a request that the step did not really send, an invalid run, a scenario
    that did not fit. Returns (entries, notes)."""
    steps = {s["id"]: s for s in st.get("steps", [])}
    out, notes, seen = [], [], set()
    for sid in ev["scenarios"]:
        s = steps.get(sid)
        runs = [r for r in (s or {}).get("runs", []) if r.get("repro")]
        if not runs:
            continue
        r = runs[-1]
        cell = ev["cells"].get((sid, hid)) if hid else None
        fits = r.get("valid", True) and r.get("reproduced", True) and r.get("level") == "ok" and s.get("valid", True) and (
            s.get("role") == "control" or cell == "fits" or (not hid and "refutes" in r.get("judgements", {}).values()))
        if not fits or ev.get("control_failed"):
            notes.append(f"{sid}: its recorded requests are left out (the run did not count or did not fit the answer)")
            continue
        for e in r["repro"]:
            if not e.get("executed"):
                notes.append(f"{sid}: left out, the step never sent this request through es(), http() or sh(): {e['request'].splitlines()[0][:80]}")
            elif e["request"] not in seen:
                seen.add(e["request"])
                out.append(dict(e, scenario=sid))
    return out, notes


def build_repro(st, ev, case, hid="", not_tested="", as_file=False):
    """(text of repro.txt or "", the single request for the e-mail or "", entries, notes). One short request goes inline
    in the reply; more than one, or a long one, becomes the file. Clean-up requests go last."""
    entries, notes = repro_entries(st, ev, hid)
    if not entries:
        return "", "", [], notes
    if not as_file and len(entries) == 1 and len(entries[0]["request"].splitlines()) <= INLINE_LINES:
        return "", entries[0]["request"], entries, notes
    body = [e for e in entries if e.get("method") != "DELETE"]
    clean = [e for e in entries if e.get("method") == "DELETE"]
    v = versions_text(st)
    out = [f"# Case {case} - the requests from our test, in order",
           "# Run them in Kibana Dev Tools on a test cluster. Every request below was sent in our test" + (f" on {v}." if v else "."), ""]
    for i, e in enumerate(body, 1):
        out += [f"# {i}. {e['title']}", e["request"], "", "# What to look for: " + e["look_for"].replace("\n", "\n# "), ""]
    if clean:
        out += [f"# {len(body) + 1}. Clean up"] + [e["request"] for e in clean] + [""]
    elif any(e.get("method") in ("PUT", "POST") for e in body):
        out += ["# Clean up: no clean-up request was recorded in our test. Use a test cluster, and remove what the requests above created.", ""]
        notes.append("repro.txt has no clean-up step: record the DELETE requests with s.repro() in the scenario that sends them")
    if not_tested:
        out.append("# Not tested here: " + not_tested)
    return "\n".join(out).rstrip("\n") + "\n", "", entries, notes


# ============================================================================ the reply
def _link_terms(text, links, used):
    """Put each documentation link on the first mention of its term, once. Terms that never occur are returned."""
    for term, url in (links or {}).items():
        if term in used:
            continue
        m = re.search(r"(?<![\[\w])" + re.escape(term) + r"(?![\w\]])", text, re.I)
        if m:
            text = text[:m.start()] + f"[{m.group(0)}]({url})" + text[m.end():]
            used.add(term)
    return text


def build_reply(st, ev, tier, hid, info, snippet="", signature="", link_ok=None):
    """(text or "", problems). Built only from meta.customer, the tier, the versions and the run counts in words.
    link_ok: {url: True | False}; a link that failed its check becomes the visible slot DOC?, so it cannot be sent."""
    meta = st["meta"]
    c = meta.get("customer") or {}
    problems = []
    need = [] if tier == "not_reproduced" else ["verdict", "try_this", "look_for"]
    missing = [k for k in need if not str(c.get(k) or "").strip()]
    if tier == "none":
        return "", [f"no reply: {info['why']}"]
    if missing:
        return "", ["no reply was written: write_summary(customer=dict(...)) is missing " + ", ".join(missing)
                    + ". It is the only source of customer text (meta.answer is a note to the engineer and is never pasted)."]
    fields = [str(c.get("verdict") or "")] + [str(x) for x in c.get("facts") or []] + [str(c.get("try_this") or "")]
    if tier != "reversal":
        bad = sorted({m.group(0).lower() for f in fields for m in CAUSE_WORDS.finditer(f)})
        if bad:
            return "", [f"no reply was written: the evidence tier is \"{tier}\" and the customer block says {', '.join(repr(b) for b in bad)}. "
                        f"Allowed at this tier: {TIERS[tier][1]}. Reword it, or run what is missing."]
    v = versions_text(st) or "<the versions tested>"
    n, verdict = info["n"], str(c.get("verdict") or "I could not make the problem happen in our test yet.").strip()
    undone = "both times" if info["n_rev"] == 2 else "all " + num(info["n_rev"]) + " times"
    tests = "one test" if n <= 1 else num(n) + " tests"
    if tier == "reversal":
        p1 = f"{verdict} In our test on {v} this happened {num(n)} times out of {num(n)}, and it stopped {undone} when I undid only that one change."
    elif tier == "repeated" and info["claims_cause"]:
        p1 = (f"{verdict} In our test on {v} this happened in every one of {num(n)} runs, and of the explanations I tested it is the only one that fits. "
              + ("It also stopped when I undid the change, but I have not repeated that enough to call it settled, " if info.get("undone_seen") else
                 "I have not yet shown that it stops when the change is undone, ") + "so please read it as the explanation that fits so far.")
    elif tier == "repeated":
        p1 = f"{verdict} In our test on {v} the result was the same in every one of {num(n)} runs. {plain_bound(n)}"
    elif tier == "once":
        p1 = (f"{verdict} I have seen this in {tests} on {v} so far"
              + (", and I have not ruled out the other explanations yet" if info["open"] else ", and I have not repeated it enough yet")
              + ", so please treat it as a lead and not as an answer.")
    else:
        p1 = (f"{verdict} I ran it {times(max(n, 1))} on {v} and the problem did not appear. That does not rule anything out on your side. "
              f"It means our test still differs from your system in something that matters. {plain_bound(max(n, 1))}")
    paras, code = [p1], ""
    if tier == "not_reproduced":
        asks = [a if isinstance(a, dict) else dict(ask=str(a)) for a in c.get("asks") or []]
        asks += [dict(ask=h["customer_check"]) for h in (meta.get("hypotheses") or {}).values() if h.get("kind") == "external" and h.get("customer_check")]
        asks += [dict(ask=INTAKE_QUESTIONS[k]) for k in INTAKE_LABELS if INTAKE_LABELS[k] in (ev.get("intake_missing") or [])]
        if len(asks) > 2:
            problems.append("not asked in this draft (two asks at most): " + " | ".join(a["ask"] for a in asks[2:]))
        asks = asks[:2]
        if not asks:
            return "", ["no reply was written: nothing to ask. Give write_summary(customer=dict(asks=[dict(ask=..., why=...)])) the one or two things that would close the gap."]
        lead = "One thing would close that gap." if len(asks) == 1 else "Two things would close that gap."
        paras.append(" ".join([lead] + [" ".join(x for x in (str(a.get("ask") or "").strip(), str(a.get("why") or "").strip()) if x) for a in asks]))
        code = next((str(a["request"]).strip() for a in asks if a.get("request")), "")
        if c.get("look_for"):
            paras.append(str(c["look_for"]).strip())
    else:
        if c.get("facts"):
            paras.append(" ".join(str(x).strip() for x in c["facts"]))
        paras.append(str(c["try_this"]).strip())
        code = snippet
        paras.append(" ".join(x for x in (str(c["look_for"]).strip(), str(c.get("not_tested") or "").strip()) if x))
    used, linked = set(), []
    links = {t: (u if (link_ok or {}).get(u, True) else "DOC?") for t, u in (c.get("links") or {}).items()}
    for p in paras:
        linked.append(_link_terms(p, links, used))
    lost = [t for t in links if t not in used]
    if lost:
        problems.append("a link was given for a term that is not in the text: " + ", ".join(lost))
    out = [f"Hi {str(c.get('name') or '<name>').strip()},", ""]
    for i, p in enumerate(linked):
        out += [p, ""]
        if code and i == (1 if tier == "not_reproduced" else len(linked) - 2):
            out += [code, ""]
    out += ["Best regards,", signature or "<your name>"]
    return "\n".join(out) + "\n", problems


# ============================================================================ findings.md (internal)
def _scen_lines(st, ev, hid, want):
    steps = {s["id"]: s for s in st.get("steps", [])}
    out = []
    for sid in ev["scenarios"]:                     # each scenario once per block
        s = steps.get(sid)
        if not s or ev["cells"].get((sid, hid)) != want:
            continue
        n = len([r for r in s.get("runs", []) if r.get("valid", True)])
        out.append(f"  - {sid} ({s.get('role') or 'scenario'}, {n} valid {'run' if n == 1 else 'runs'}): {s.get('change', '')} -> {s.get('seen', '')}")
        out += [f"      check {'passed' if c['ok'] else 'FAILED'}: {c['label']}" + (f" [{c['detail']}]" if c.get("detail") else "") for c in s.get("checks", [])]
    return out


def build_findings(st, ev, case, tier, hid, info, entries=()):
    """The one internal fact sheet. Blocks: Outcome, Confirmed and ruled out, Open, Facts for a KB, Expected and actual,
    Customer vs lab, Limits. Weak conclusions are listed and marked; nothing here is worded for a customer."""
    meta, hyps = st["meta"], st["meta"].get("hypotheses") or {}
    steps = {s["id"]: s for s in st.get("steps", [])}
    v = versions_text(st) or "versions not recorded"
    out = [f"# Lab findings - case {case}", "", f"Internal. Built from results/state.json on {datetime.date.today().isoformat()}. Nothing was sent or posted by the lab.",
           "Next: a KB article starts from \"Facts for a KB\"; the rest is for an engineering escalation.", "",
           f"Question: {meta.get('title', '')}", f"Versions (read from the running components): {v}", f"Mode: {ev.get('mode')}", "",
           "## Outcome", ev.get("outcome") or "No scenario ran.",
           f"Evidence tier for customer wording: {tier}" + (f" ({TIERS[tier][0]})" if tier in TIERS else f" ({info.get('why', '')})"), ""]
    for hid2, e in ev["hyp"].items():
        if e.get("bound"):
            out.append(f"- {hid2}: {e['bound']}")
    if tier == "not_reproduced":
        out.append(f"- not reproduced in {info['n']} valid runs: {bound_line(max(info['n'], 1)).split(': ', 1)[1]}")
    out += ["", "## Confirmed and ruled out"]
    any_line = False
    for hid2, e in ev["hyp"].items():
        if e["status"] not in ("survives", "refuted"):
            continue
        any_line = True
        word = "Ruled out" if e["status"] == "refuted" else "The only explanation tested that fits (not shown to be the cause)" if e.get("elimination") else "Confirmed"
        weak = "" if e.get("strong") else " - WEAK: not strong enough to state as fact"
        out.append(f"- {hid2}: {word} ({e['label']}){weak}: {hyps.get(hid2, {}).get('text', '')}")
        out += _scen_lines(st, ev, hid2, "fits" if e["status"] == "survives" else "refutes")
    if not any_line:
        out.append("- nothing")
    out += ["", "## Open"]
    opens = [f"- {h}: {hyps.get(h, {}).get('text', '')} ({'needs a customer check: ' + str(hyps.get(h, {}).get('customer_check') or '-') if e['status'] == 'external' else 'not decided, ' + e['label']})"
             for h, e in ev["hyp"].items() if e["status"] in ("inconclusive", "external")]
    out += opens or ["- nothing"]
    if ev.get("intake_missing"):
        out.append("- not confirmed by the customer: " + ", ".join(ev["intake_missing"]))
    out += ["", "## Facts for a KB"]
    strong = tools.strong_conclusions(st, ev, customer_facing=True)
    if not strong:
        out.append("- none: no conclusion is strong enough to publish yet.")
    for c in strong:
        mark = " [not publishable as the cause: the reversal is not confirmed]" if c["elimination"] else ""
        strings = [ck["detail"] for s in c["scenarios"] for ck in steps[s["id"]].get("checks", []) if ck.get("detail")]
        head = "Behaviour" if c["status"] == "survives" else "Ruled out, this does NOT happen"
        out.append(f"- {head}: {c['text']}{mark}")
        out.append(f"  Version: {v}. Verified: {c['label']} ({', '.join(s['id'] + ' x' + str(s['runs']) for s in c['scenarios'])}).")
        if strings:
            out.append("  Exact strings seen: " + " | ".join(dict.fromkeys(strings)))
        out.append("  Not tested: " + (" ".join(str(x) for x in meta.get("limits") or []) or "nothing recorded"))
    out += ["", "## Expected and actual"]
    for sid in ev["scenarios"]:
        s = steps.get(sid)
        if s and s.get("runs") and s.get("role") in ("symptom", "reversal", "fix"):
            out.append(f"- {sid} ({s['role']}): changed: {s.get('change', '')} Expected: {s.get('expect') or 'see the predictions in report.html'} Actual: {s.get('seen', '')}")
    if entries:
        out += ["", "Requests the lab sent (recorded with s.repro):"] + [f"  [{e['scenario']}] {e['request'].splitlines()[0]}  -> look for: {e['look_for']}" for e in entries]
    fid = st.get("fidelity") or {}
    if fid.get("rows"):
        diff = [r for r in fid["rows"] if r["state"] in ("different", "customer_only", "lab_only")]
        out += ["", f"## Customer vs lab ({fid.get('source', '')}): {len(diff)} differences"] + [f"- {r['key']}: customer {r['customer']} / lab {r['lab']}" for r in diff[:30]]
    out += ["", "## Limits"] + ([f"- {x}" for x in meta.get("limits") or []] or ["- none recorded"])
    if meta.get("answer"):
        out += ["", "## Notes for the reply (engineer's notes, not customer text)"] + [f"- {x}" for x in meta["answer"]]
    return "\n".join(out) + "\n"


# ============================================================================ doc links: format by version, then an HTTP check
GUIDE_RX = re.compile(r"^https://www\.elastic\.co/guide/en/[a-z0-9-]+(?:/[a-z0-9-]+)*?/([0-9]+\.[0-9x]+|current|master|main)/\S+$")
DOCS_PREFIX = "https://www.elastic.co/docs/"
URL_RX = re.compile(r"https?://[^\s)>\]\"']+")


def customer_version(text):
    """"serverless", or "8.19" style major.minor, or "" when the text names no version."""
    text = str(text or "")
    if re.search(r"serverless", text, re.I):
        return "serverless"
    m = re.search(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?:\.\d+)?(?![\d.])", text)
    return f"{m.group(1)}.{m.group(2)}" if m and m.group(1) != "0" else ""


def lab_customer_version():
    """The customer's version for the link rule: CUSTOMER_VERSION, else INTAKE["versions"], else ES_VERSION."""
    intake = L.get("INTAKE") or {}
    if L.get("CUSTOMER_VERSION"):
        return customer_version(L.get("CUSTOMER_VERSION"))
    if re.search("serverless", f"{intake.get('versions', '')} {intake.get('platform', '')}", re.I):
        return "serverless"
    return customer_version(intake.get("versions")) or customer_version(L.get("ES_VERSION"))


def link_format_problem(url, version):
    """"" when the URL has the format for this customer version, else the reason. 9.x and Serverless: /docs/.
    8.x and earlier: /guide/en/<product>/<area>/<version>/ with the customer's version written out, never "current"."""
    if not url.startswith("https://www.elastic.co/"):
        return "not an official documentation link (only https://www.elastic.co/... is allowed in a customer text)"
    if not version:
        return ""
    old = version != "serverless" and int(version.split(".")[0]) <= 8
    g = GUIDE_RX.match(url)
    if not old:
        return "" if url.startswith(DOCS_PREFIX) else (f"the customer runs {version}: use {DOCS_PREFIX}... (a /guide/ link is for 8.x and earlier)")
    if url.startswith(DOCS_PREFIX):
        return f"the customer runs {version}: use https://www.elastic.co/guide/en/<product>/<area>/{version}/... (/docs/ describes 9.x and Serverless)"
    if not g:
        return f"not a versioned /guide/ link: use https://www.elastic.co/guide/en/<product>/<area>/{version}/..."
    if g.group(1) in ("current", "master", "main"):
        return f"\"{g.group(1)}\" is not a version: write the customer's version, /{version}/"
    if g.group(1) != version:
        return f"the link is for {g.group(1)} and the customer runs {version}"
    return ""


def _fetch(url, timeout=20):
    """(status, final URL after redirects, error text). Replaced by a mock in the tests. Only the documentation URL is sent."""
    req = urllib.request.Request(url.split("#")[0], headers={"User-Agent": "Mozilla/5.0 (doc-link-check)", "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.geturl(), ""
    except urllib.error.HTTPError as e:
        return e.code, url, ""
    except Exception as e:      # noqa: BLE001  (no network, DNS, TLS, timeout)
        return 0, url, f"{type(e).__name__}: {e}"


def offline():
    return bool(os.environ.get("LAB_OFFLINE"))


def check_links(urls, version, is_offline=None):
    """One result per URL: dict(url, ok, verified, problem). ok needs the right format for the version AND a fetch that
    ends in HTTP 200; a versioned /guide/ link that is redirected to /docs/ is flagged (that page no longer exists for
    the version). Offline nothing is fetched and nothing is ok: verified=False on every link."""
    is_offline = offline() if is_offline is None else is_offline
    out = []
    for url in dict.fromkeys(urls):
        problem = link_format_problem(url, version)
        verified = False
        if not problem and not is_offline:
            status, final, err = _fetch(url)
            verified = status == 200
            if err or status == 0:
                problem = f"could not be fetched ({err or 'no answer'}): not verified"
            elif status != 200:
                problem = f"HTTP {status}"
            elif "/guide/" in url and "/guide/" not in final:
                problem, verified = f"redirected away from the versioned page to {final}: that page does not exist for this version", False
        elif not problem:
            problem = "LINK NOT VERIFIED (offline)"
        out.append(dict(url=url, ok=not problem, verified=verified, problem=problem))
    return out


# ============================================================================ lint for customer text
def _is_code(line, in_fence):
    s = line.strip()
    return in_fence or line.startswith(("    ", "\t", "  ")) or s[:1] in "{}[]" or bool(re.match(r"^(GET|PUT|POST|DELETE|HEAD|PATCH) \S+$", s)) or s.startswith("curl ")


def split_text(text):
    """(prose lines, code lines) of a customer text. A leading <!-- note --> is dropped. Code: fenced blocks, indented
    lines, JSON lines, Dev Tools request lines."""
    text = re.sub(r"\A\s*<!--.*?-->\s*", "", text, flags=re.S)
    prose, code, fence = [], [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fence = not fence
            continue
        (code if line.strip() and _is_code(line, fence) else prose).append(line)
    return prose, code


def lint_customer_text(text, version="", tier="", links=True, is_offline=None, checked=None):
    """The style rules of a customer reply, checked by code. Returns [dict(level="error"|"warn", rule, text)].
    version: the customer's version ("9.5", "8.19", "serverless") for the link format; "" skips only the format rule
    and says so. links=False skips the HTTP check (never use it for a text that will be sent)."""
    out = []
    add = lambda rule, msg, level="error": out.append(dict(level=level, rule=rule, text=msg))
    prose_lines, code = split_text(text)
    prose = "\n".join(prose_lines)
    urls = URL_RX.findall(prose) + [u for u in re.findall(r"\]\(([^)\s]+)\)", prose) if not u.startswith("http")]
    bare = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", prose)          # link text stays, the URL goes
    bare = URL_RX.sub("", bare)
    if re.search("[\u2014\u2013]", text):
        add("long dash", "a long dash is in the text: use \"-\" or rewrite the sentence")
    if re.search("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", text):
        add("emoji", "an emoji or symbol is in the text")
    no_time = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", "", bare)
    for ch, name in ((":", "colon"), (";", "semicolon")):
        lines = [l.strip() for l in no_time.splitlines() if ch in l]
        if lines:
            add(name, f"{len(lines)} {name}s in the prose (none allowed outside code, links and times), first: \"{lines[0][:70]}\"")
    if re.search(r"^\s*(?:[-*\u2022]|\d+[.)])\s+\S", bare, re.M):
        add("list", "a bullet or numbered line: write it as prose")
    if re.search(r"^\s*#{1,6}\s|\*\*[^*\n]+\*\*|__[^_\n]+__", bare, re.M):
        add("header or bold", "a header or bold text: a reply is plain prose")
    paras = [p for p in re.split(r"\n\s*\n", bare) if p.strip()]
    body = [p for p in paras if not re.match(r"\s*(hi|hello|dear)\b[^\n]{0,40},\s*$", p.strip(), re.I) and not p.strip().lower().startswith("best regards")]
    words = len(re.findall(r"\b[\w'.-]+\b", bare))
    if words > WORDS_MAX:
        add("length", f"{words} words (limit {WORDS_MAX})")
    elif words > WORDS_WARN:
        add("length", f"{words} words: over {WORDS_WARN}, check that every sentence earns its place", "warn")
    if len(body) > PARAGRAPHS_MAX:
        add("paragraphs", f"{len(body)} paragraphs (limit {PARAGRAPHS_MAX})")
    for pat, plain, cased in BANNED:
        m = re.search(pat, bare, 0 if cased else re.I)
        if m:
            add("banned word", f"\"{m.group(0)}\" is not for a customer: {plain}")
    for m in re.finditer(r"DOC\?|\bTODO\b|<[a-z][a-z .'-]*>", prose):
        add("left over", f"\"{m.group(0)}\" was left in the text")
    # sign-off and reader test
    tail = [l.strip() for l in prose_lines if l.strip()]
    i = next((k for k, l in enumerate(tail) if l.lower().startswith("best regards")), None)
    if i is None:
        add("sign-off", "no \"Best regards,\" line")
    elif i + 1 >= len(tail) or tail[i + 1].startswith("<"):
        add("sign-off", "no name under \"Best regards,\"")
    if not tail or not re.match(r"(hi|hello|dear)\b", tail[0], re.I):
        add("reader test", "no greeting on the first line")
    if body and PROCESS_OPENERS.search(body[0].strip()):
        add("reader test", "the first paragraph opens with the process or a courtesy: lead with the answer")
    if not NEXT_STEP.search(bare):
        add("reader test", "no next step: the reader cannot tell what to do now", "warn")
    if code and not re.search(r"\b(look|compare|expect|should|shows?|see|filter|check|holds?|returns?|response|output)\b", bare, re.I):
        add("reader test", "a snippet without what to look for in its output", "warn")
    # links
    counts = {u: urls.count(u) for u in urls}
    for u, n in counts.items():
        if n > 1:
            add("link", f"used {n} times, once is enough: {u}")
    real = [u for u in counts if u.startswith("http")]
    if not real:
        add("link", "no documentation link at all: embed the official page on the technical term it explains")
    if real and not version:
        add("link", "the customer's version is not known, so the link format was not checked: pass --version=9.5, --version=8.19 or --serverless", "warn")
    if links:
        known = {r["url"]: r for r in checked or []}
        res = [known[u] for u in real if u in known] + check_links([u for u in real if u not in known], version, is_offline)
        for r in res:
            if not r["ok"]:
                add("link", f"{r['problem']}: {r['url']}")
        if real and not any(r["verified"] for r in res) and all("offline" in r["problem"] for r in res if not r["ok"]):
            add("link", "LINKS NOT VERIFIED: offline mode, no link was fetched. Do not send this text until `lint` has run online.")
    else:
        for u in real:
            p = link_format_problem(u, version)
            if p:
                add("link", f"{p}: {u}")
    return out


def lint_report(problems, name="text"):
    """Lines to print, and True when there is no error."""
    errors = [p for p in problems if p["level"] == "error"]
    lines = [f"lint {name}: " + ("ok" if not problems else f"{len(errors)} problems, {len(problems) - len(errors)} warnings")]
    lines += [f"  {'!!' if p['level'] == 'error' else ' ~'} {p['rule']}: {p['text']}" for p in problems]
    if any("NOT VERIFIED" in p["text"] for p in problems):
        lines.append("  !! LINKS NOT VERIFIED. A link is accepted only after it was fetched and answered HTTP 200.")
    return lines, not errors


def write_files(lab_dir, files):
    out = os.path.join(lab_dir, "drafts")
    os.makedirs(out, exist_ok=True)
    paths = []
    for name, text in files.items():
        paths.append(os.path.join(out, name))
        with open(paths[-1], "w", encoding="utf-8") as f:
            f.write(text)
    return paths
