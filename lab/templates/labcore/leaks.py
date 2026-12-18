"""labcore.leaks: the content check for everything that leaves the lab, and the on-request bundle (`package`).

The check denies by default. It does not look for a list of known bad strings: any e-mail, host, IP address,
token-shaped string, case number, path or lab name that is not on a short allow list is a hit, and a hit blocks.
A secret is matched by value in every encoding (raw, base64 at the three alignments, URL, HTML, JSON, hex), also
after HTML unescaping and with line breaks removed. Every hit names the file, the line, the rule and a masked
excerpt. What it cannot see (a name nobody listed, a host that looks like a word) goes to REVIEW.txt for a person.

Profiles: "customer" (everything), "engineering" (secrets, lab identity, other customers) and "kb" (customer, plus
the customer's own names and case number).

The bundle is built only from write_summary(customer=...), the requests recorded with s.repro() and their outputs.
Text written for the engineer (answer, summary, limits, checks, hypothesis text) cannot enter a customer bundle.
"""
import base64, datetime, getpass, hashlib, html, io, json, math, os, re, subprocess, urllib.parse, zipfile

RULES_VERSION = "2"
PROFILES = ("customer", "engineering", "kb")
ALLOW_HOSTS = ("www.elastic.co", "artifacts.elastic.co", "docker.elastic.co", "localhost", "127.0.0.1", "example.com", "example.org")
ALLOW_HANDLES = ("@timestamp", "@version", "@metadata")
PLACEHOLDER = re.compile(r"^(?:<.*|\*+|x{3,}|\.{3}|\$\{.*|%\{.*|\{\{.*|null|none|true|false|redacted|hidden|your[-_ ].*)$", re.I)
TLDS = "io|com|dev|net|org|cloud|co|internal|local|corp|lan"
LABELS = r"reproduced with reversal|reproduced \d+ times|observed once"
SECRET_FILE = re.compile(r"kubeconfig|\.(key|pem|p12|pfx|jks|keystore)$|^\.env|^\.lab-secret", re.I)
MAX_FILE_KB = 200


# ============================================================================ names that only a list can know
def names_file():
    """A persistent list of names that must not leave: colleagues, handles, customer names, one per line, `#` for a
    comment, `customer: <name>` for another customer (those block the engineering profile too). It lives with the
    registry, outside the skill and outside any case: LAB_LEAK_NAMES, else <LAB_HOME or ~/.config/elastic-lab>/leak-names.txt."""
    return os.environ.get("LAB_LEAK_NAMES") or os.path.join(os.environ.get("LAB_HOME") or os.path.expanduser("~/.config/elastic-lab"), "leak-names.txt")


def _git_user():
    try:
        p = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, timeout=5)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:      # noqa: BLE001
        return ""


def _os_user():
    try:
        return getpass.getuser()
    except Exception:      # noqa: BLE001
        return ""


def known_names(extra=()):
    """(names, other customers): LEAK_NAMES, the OS user, the git user name and the persistent list."""
    names, customers = [str(n).strip() for n in extra] + [_os_user()], []
    g = _git_user()
    names += [g] + (g.split() if len(g.split()) > 1 else [])
    try:
        with open(names_file(), encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line.lower().startswith("customer:"):
                    customers.append(line.split(":", 1)[1].strip())
                elif line:
                    names.append(line)
    except OSError:
        pass
    keep = lambda xs: sorted({x for x in xs if len(x) >= 3})
    return keep(names), keep(customers)


# ============================================================================ secrets by value, in every encoding
def secret_variants(secret):
    """[(encoding, text)] under which this secret can sit in a file. base64 is taken at the three byte alignments, so
    the secret is found inside any longer encoded value (`user:secret` in a Basic header) and when wrapped."""
    s = str(secret)
    b = s.encode("utf-8")
    out = {("clear text", s)}
    for off in range(3):
        enc = base64.b64encode(b"\0" * off + b).decode()
        core = enc[(off * 8 + 5) // 6:((off + len(b)) * 8) // 6]       # the characters that depend on the secret alone
        if len(core) >= 6:
            out.add(("base64", core))
            out.add(("base64", core.replace("+", "-").replace("/", "_")))
    for q in (urllib.parse.quote(s, safe=""), urllib.parse.quote_plus(s)):
        out.add(("URL-encoded", q))
    for h in (html.escape(s, quote=True), html.escape(s, quote=False), s.replace("&", "&#38;").replace("<", "&#60;")):
        out.add(("HTML-escaped", h))
    for j in (json.dumps(s)[1:-1], json.dumps(s, ensure_ascii=False)[1:-1], s.replace("<", "\\u003c").replace("&", "\\u0026")):
        out.add(("JSON-escaped", j))
    if len(b) >= 6:
        out.add(("hex", b.hex()))
    return sorted((k, v) for k, v in out if len(v) >= 4)


# ============================================================================ the rules
def _entropy(s):
    return -sum(s.count(c) / len(s) * math.log2(s.count(c) / len(s)) for c in set(s))


def _ip_ok(ip):
    a = [int(x) for x in ip.split(".")]
    return a[0] == 127 or ip == "0.0.0.0" or ip.startswith(("192.0.2.", "198.51.100.", "203.0.113.")) or a[0] == 0 or (a[0] == 255)


def _basic(v):
    try:
        return ":" in base64.b64decode(v + "=" * (-len(v) % 4), validate=True).decode("utf-8")
    except Exception:      # noqa: BLE001
        return False


def _tokenish(v):
    return not PLACEHOLDER.match(v) and len(v) >= 12 and (bool(re.search(r"\d", v)) or (v != v.lower() and v != v.upper()))


def _random(v, line):
    if PLACEHOLDER.match(v):
        return False
    if re.fullmatch(r"[0-9a-fA-F]+", v):
        return len(v) >= 32 and bool(re.search(r"\d", v)) and bool(re.search(r"[a-fA-F]", v)) and not re.search(r"sha-?\d+|md5|digest|checksum|hash", line, re.I)
    core = v.rstrip("=")
    return (bool(re.search(r"[a-z]", core)) and bool(re.search(r"[A-Z]", core)) and bool(re.search(r"\d", core)) and _entropy(core) >= 4.0
            and not re.search(r"sha-?\d+|digest|checksum", line, re.I))


def _kv(m):
    name, v = m.group(1).lower(), m.group(2)
    return not PLACEHOLDER.match(v) and len(v) >= (8 if name in ("token", "tokens") else 4)


def context(profile, prefix="", secrets=(), names=(), other_customers=(), registered=(), case="", lab_dir="", ids=(), customer_names=(), allow=()):
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}: use one of {', '.join(PROFILES)}")
    return dict(profile=profile, prefix=prefix, secrets=[str(s) for s in secrets if s and len(str(s)) >= 4], names=list(names), other_customers=list(other_customers),
                registered=[r for r in registered if r], case=str(case).strip(), lab_dir=lab_dir, ids=list(ids), customer_names=list(customer_names),
                allow=[str(a) for a in allow if a], allowed={})


def rules(ctx):
    """[(rule name, compiled pattern, check(match, line) or None, also on the text with line breaks removed)]."""
    full = ctx["profile"] in ("customer", "kb")
    word = lambda s: r"(?<![A-Za-z0-9])" + re.escape(s) + r"(?![A-Za-z0-9])"
    R = []
    add = lambda name, rx, check=None, joined=False, flags=0: R.append((name, re.compile(rx, flags), check, joined))
    # 1. addresses (customer and kb)
    if full:
        add("e-mail address", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", lambda m, l: not m.group(0).lower().endswith(("@example.com", "@example.org")))
        add("URL host not on the allow list", r"https?://(<[^>\s]*>|[^/\s:\"'<>)\]]+)", lambda m, l: not m.group(1).startswith("<") and m.group(1).lower() not in ALLOW_HOSTS, flags=re.I)
        add("host name not on the allow list", r"(?<![\w.@/-])(?:[a-z0-9-]+\.){2,}(?:" + TLDS + r")\b(?![\w-]|\.[\w-])", lambda m, l: m.group(0).lower() not in ALLOW_HOSTS, flags=re.I)
        add("IP address", r"(?<!\d)(?<!\d\.)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d|\.\d)", lambda m, l: not _ip_ok(m.group(0)))
        add("IPv6 address", r"(?<![\w:.])(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}(?![\w:])|(?<![\w:.])(?:[0-9a-f]{1,4}:){1,6}:[0-9a-f]{1,4}(?![\w:])",
            lambda m, l: m.group(0) != "::1" and ("::" in m.group(0) or bool(re.search(r"[a-f]", m.group(0), re.I))), flags=re.I)
        add("handle", r"(?<![\w.])@[A-Za-z][\w-]{2,}", lambda m, l: m.group(0) not in ALLOW_HANDLES)
    # 2. secrets by shape (every profile)
    add("API key or bearer token", r"\b(?:ApiKey|Bearer)\s+([A-Za-z0-9._~+/=-]{8,})", lambda m, l: _tokenish(m.group(1)), True)
    add("Basic auth header", r"\bBasic\s+([A-Za-z0-9+/]{8,}={0,2})", lambda m, l: _basic(m.group(1)) or _tokenish(m.group(1)), True)
    add("JWT", r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}", None, True)
    add("service token", r"AAEAA[A-Za-z0-9_+/=-]{20,}", None, True)
    add("AWS access key id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
    add("key material", r"-----BEGIN [A-Z0-9 ]+-----|client-key-data|client-certificate-data")
    add("password, secret, token or key with a value",
        r"\b([\w.-]*(?:password|passwd|secret|token|api[_-]?key|encryption[_-]?key|access[_-]?key))[\"']?\s*[=:]\s*[\"']?([^\s\"',;{}\[\]]{4,})", lambda m, l: _kv(m), flags=re.I)
    add("long random string (token shaped)", r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{24,}={0,2}(?![A-Za-z0-9+/_-])", lambda m, l: _random(m.group(0), l), True)
    # 3. secrets by value, every encoding (every profile)
    for sec in ctx["secrets"]:
        for enc, text in secret_variants(sec):
            add(f"lab password or secret ({enc})", re.escape(text), None, True)
    # 4. lab identity (every profile)
    if ctx["prefix"]:
        add("lab container prefix", r"(?<![A-Za-z0-9])" + re.escape(ctx["prefix"]) + r"(?:[-_.](?=[A-Za-z0-9])|lab)", None, False, re.I)
    for name in ctx["registered"]:
        add("name of a lab container, network, volume or VM", word(name), None, False, re.I)
    add("local path", r"(?<![\w.])~/|/(?:home|Users)/[A-Za-z0-9._-]+|/root/|/private/(?:tmp|var)/|/var/folders/|[A-Za-z]:\\+Users\\+|\.(?:claude|agents|cursor)/")
    for p in {ctx["lab_dir"], os.path.basename(os.path.dirname(os.path.dirname(ctx["lab_dir"]))) if os.path.basename(os.path.dirname(ctx["lab_dir"])) == "lab" else ""}:
        if p and len(p) >= 6:
            add("lab or ticket folder", re.escape(p))
    # 5. internal vocabulary (customer and kb), case numbers
    case_rx = r"(?<![A-Za-z0-9])0\d{7}(?![A-Za-z0-9])"
    own = ctx["case"]
    add("another case number", case_rx, lambda m, l: m.group(0) != own or ctx["profile"] == "kb")
    if own.strip("0") and not re.fullmatch(r"0\d{7}", own) and ctx["profile"] == "kb":
        add("case number", word(own))
    if full:
        add("internal reference", r"\bSDH\b|\bsdh-[a-z]+|\bSlack\b|\b[\w.-]+/[\w.-]+#\d+\b")
        add("note to the engineer, not customer text", r"engineering confirmation|\bask post\b|\btell the customer\b|\bthe customer\b|\bTODO\b", lambda m, l: True, False, re.I)
        add("evidence label", LABELS, None, False, re.I)
        for i in ctx["ids"]:
            add("lab id (hypothesis or scenario)", word(i))
    # 6. names
    listed = (ctx["names"] if full else []) + ctx["other_customers"] + (ctx["customer_names"] if ctx["profile"] == "kb" else [])
    for n in sorted({str(x).strip() for x in listed if len(str(x).strip()) >= 3}):
        add("listed name (colleague, handle or customer)", word(n), None, False, re.I)
    return R


def mask(s):
    """First 4 characters and the length: enough to find it, not enough to leak it again."""
    s = str(s)
    return f"{s[:4]}*** ({len(s)} characters)"


def scan(files, ctx):
    """files: {name: text}. Returns every hit as dict(file, line, rule, excerpt); an empty list means clean. Each file
    is read as it is, after HTML unescaping, and with line breaks removed (a wrapped secret). File names are checked too."""
    R, hits, seen = rules(ctx), [], set()

    def run(name, where, lines, only_joined=False):
        for i, line in lines:
            for rule, rx, check, joined in R:
                if only_joined and not joined:
                    continue
                if name == "MANIFEST.json" and ((rule.startswith("note to the engineer") and '"reason"' in line) or (rule.startswith("lab id") and '"source"' in line)):
                    continue      # the reason is the engineer's own sentence, and `source` names the scenario a file came from
                for m in rx.finditer(line):
                    if check and not check(m, line):
                        continue
                    found = m.group(0)
                    if any(a in found or found in a for a in ctx["allow"]):
                        ctx["allowed"][found] = ctx["allowed"].get(found, 0) + 1
                        continue
                    key = (name, rule, found)
                    if key not in seen:
                        seen.add(key)
                        hits.append(dict(file=name, line=i, rule=rule + where, excerpt=mask(found)))
    for name, text in files.items():
        run(name, " (in the file name)", [(0, name)])
        run(name, "", list(enumerate(text.splitlines(), 1)))
        un = html.unescape(text)
        if un != text:
            run(name, " (after HTML unescaping)", list(enumerate(un.splitlines(), 1)))
        run(name, " (with line breaks removed)", [(0, re.sub(r"[ \t]*\r?\n[ \t]*", "", text))], only_joined=True)
    return hits


def hit_lines(hits):
    return [f"{h['file']}:{h['line'] or '-'}: {h['rule']}: {h['excerpt']}" for h in hits]


# ============================================================================ replace what is known, and count it
PORT_HOSTS = dict(es="<elasticsearch-host>:9200", kibana="<kibana-host>:5601", fleet="<fleet-server-host>:8220", logstash="<logstash-host>:9600")


def sanitize(text, ctx, audience, counts, ports=None):
    """Replace the lab's own known values in the DATA, before anything is rendered: placeholders for a customer,
    neutral names that still run (lab-es) for engineering. Every replacement is counted in `counts` and printed, so
    nothing is hidden silently; the scan afterwards blocks whatever is left."""
    def sub(kind, rx, repl, s, flags=0):
        s, n = re.subn(rx, repl, s, flags=flags)
        if n:
            counts[kind] = counts.get(kind, 0) + n
        return s
    for sec in ctx["secrets"]:
        text = sub("lab password or secret", re.escape(sec), "<password>", text)
    if ctx["lab_dir"]:
        text = sub("lab folder", re.escape(ctx["lab_dir"]), "<lab-folder>", text)
    if ctx["prefix"]:
        text = sub("lab host names", r"(?<![A-Za-z0-9])" + re.escape(ctx["prefix"]) + r"-([a-z0-9][a-z0-9_-]*)", r"<\1-host>" if audience == "customer" else r"lab-\1", text)
    if audience == "customer":
        for role, port in (ports or {}).items():
            text = sub("lab address", r"(?:https?://)?(?:127\.0\.0\.1|localhost):" + str(port) + r"(?!\d)", PORT_HOSTS.get(role, f"<{role}-host>"), text)
    return text


def review_list(files):
    """What a scan cannot judge, for a person to read: every host name, e-mail, number of 6 or more digits and
    capitalised two-word name in the bundle, one per line with its file."""
    out = []
    for name, text in sorted(files.items()):
        found = set(re.findall(r"\b[\w.-]+@[\w.-]+\b|\b(?:[a-z0-9-]+\.)+(?:" + TLDS + r")\b|(?<![\w.])\d{6,}(?![\w.])|\b[A-Z][a-z]{2,} [A-Z][a-z]{2,}\b|<[a-z][a-z-]*-host>", text))
        out += [f"{name}: {x}" for x in sorted(found)]
    return out


# ============================================================================ the bundle (only on request, with a reason)
def _json_or_txt(text):
    try:
        json.loads(text)
        return "json"
    except ValueError:
        return "txt"


def build_bundle(lab_dir, st, ev, audience, reason, ctx, tier, info, entries, case, repro_text="", versions="", ports=None, findings=""):
    """Build <lab>/bundle-<case>-<audience>.zip and, next to it, bundle-<case>-<audience>.REVIEW.txt.
    Returns dict(zip, review, hits, replaced, refused, files). With a hit nothing is written (an older zip is removed)."""
    meta, c = st["meta"], st["meta"].get("customer") or {}
    base = os.path.join(lab_dir, f"bundle-{case}-{audience}")
    res = dict(zip=None, review=None, hits=[], replaced={}, refused="", files=[])
    steps = {s["id"]: s for s in st.get("steps", [])}
    today = datetime.date.today().isoformat()
    files, source, counts = {}, {}, {}

    def put(name, text, src):
        files[name], source[name] = sanitize(text, ctx, audience, counts, ports), src
    if audience == "customer":
        if tier not in ("reversal", "repeated"):
            res["refused"] = f"the evidence tier is \"{tier}\": nothing is strong enough to hand to a customer as a test to replay. Send the reply from `handoff` instead."
        elif not c.get("verdict"):
            res["refused"] = "write_summary(customer=dict(verdict=...)) is missing: it is the only source of customer text."
        elif not entries:
            res["refused"] = "no request was recorded with s.repro() in a run that counts: there is nothing tested to replay."
        if res["refused"]:
            return res
        runs = (f"We ran it {info['n']} times and undid the change {info['n_rev']} times, and the result was the same every time." if tier == "reversal"
                else f"We ran it {info['n']} times and the result was the same every time.")
        listing = []
        for i, e in enumerate([e for e in entries if e.get("output")], 1):
            name = f"expected/step{i}.{_json_or_txt(e['output'])}"
            put(name, e["output"].rstrip("\n") + "\n", f"s.repro output, scenario {e['scenario']}")
            listing.append(f"{name:<24} our output for: {e['title']}")
        readme = [f"Case {case} - test files you asked for", f"Built on {today}. Tested on {versions or 'the versions named in the case reply'}.", "",
                  "WHAT THIS IS", "The requests we used in our test, so you can run the same test yourself.",
                  "It is not a fix. The answer and the recommended change are in the case reply, and that reply is the reference.", "",
                  "WHAT WE SAW", " ".join([str(c["verdict"]).strip()] + [str(x).strip() for x in c.get("facts") or []]), runs, "",
                  "HOW TO RUN IT (Kibana Dev Tools, a test cluster)", "1. Open repro/requests.txt and run the requests in order.",
                  "2. After each request, compare your output with the \"What to look for\" line under it.",
                  "   The outputs from our test are in expected/, one file per step that has one.", "",
                  "WHAT TO SEND BACK IF YOUR RESULT DIFFERS", "The output of the step that differs, and the output of GET / from the same cluster (it shows the exact version).", "",
                  "WHAT THIS DOES NOT SHOW", str(c.get("not_tested") or "Anything outside the requests in repro/requests.txt.").strip(),
                  f"Only {versions} was tested." if versions else "", "",
                  "FILES", f"{'README.txt':<24} this file", f"{'repro/requests.txt':<24} {len(entries)} requests, in order, with what to look for after each"] + listing + [
                  f"{'MANIFEST.json':<24} every file with its size and SHA-256, the versions tested and the result of the content check", "",
                  "Host names, ports and credentials in these files are placeholders such as <elasticsearch-host>. Replace them with your own.",
                  "There is no password, key or token in this bundle."]
        put("README.txt", "\n".join(readme) + "\n", "write_summary(customer=...)")
        put("repro/requests.txt", repro_text, "s.repro, scenarios " + " ".join(dict.fromkeys(e["scenario"] for e in entries)))
    else:
        if not ev.get("outcome"):
            res["refused"] = "no scenario ran yet: there is no evidence to hand over."
            return res
        table = [f"  {sid}  {steps[sid].get('role') or '-':<9} {len([r for r in steps[sid].get('runs', []) if r.get('valid', True)])} valid runs  "
                 f"{steps[sid].get('change', '')} -> {steps[sid].get('seen', '')}" for sid in ev["scenarios"] if sid in steps and steps[sid].get("runs")]
        readme = [f"Case {case} - lab evidence for engineering", f"Built on {today}. Versions read from the running components: {versions or 'not recorded'}.", "",
                  "WHAT THIS IS", "The raw evidence of a local lab: what was run, what came back, and what the runner concluded.", f"Reason for this bundle: {reason}", "",
                  "OUTCOME", ev["outcome"], f"Evidence tier: {tier}.", "", "SCENARIOS"] + table + ["",
                  "HOW TO REPLAY", "repro/commands.txt holds the commands of every step, with neutral container names (lab-es, lab-kib ...).",
                  "repro/requests.txt, when present, holds the requests recorded for a replay, with what to look for.", "",
                  "FILES", "README.txt, findings.md (the fact sheet), repro/, expected/<scenario>.txt (raw observations, capped), MANIFEST.json", "",
                  "Lab passwords and keys are replaced by <password>. Customer data in the observations is as the lab saw it: do not forward this outside Elastic."]
        put("README.txt", "\n".join(readme) + "\n", "evaluate() and the steps")
        if findings:
            put("findings.md", findings, "drafts/findings.md")
        if repro_text:
            put("repro/requests.txt", repro_text, "s.repro")
        cmds = [f"# {s['id']} {s.get('title', '')}\n" + "\n".join(s.get("commands") or []) for s in st.get("steps", []) if s.get("commands")]
        if cmds:
            put("repro/commands.txt", "\n\n".join(cmds) + "\n", "s.cmd of every step")
        for sid in ev["scenarios"]:
            s = steps.get(sid)
            if s and s.get("runs"):
                body = [f"Scenario {sid}: {s.get('change', '')}", f"Observed: {s.get('seen', '')}", ""]
                body += [f"{'passed' if k['ok'] else 'FAILED'} - {k['label']}" + (f" [{k['detail']}]" if k.get("detail") else "") for k in s.get("checks", [])]
                body += [f"\n--- {o['label']}\n{o['text']}" for o in s.get("observed", [])]
                put(f"expected/{sid}.txt", ("\n".join(body) + "\n")[:40000], f"{sid}, last run")
    # config files named by a repro entry: text only, never credentials, never copied wholesale
    for e in entries:
        if not e.get("file"):
            continue
        p = os.path.normpath(os.path.join(lab_dir, e["file"]))
        name = "repro/" + os.path.basename(p)
        try:
            if not p.startswith(os.path.abspath(lab_dir) + os.sep) or SECRET_FILE.search(os.path.basename(p)):
                raise ValueError("it is outside the lab folder or a credentials file")
            if os.path.getsize(p) > MAX_FILE_KB * 1024:
                raise ValueError(f"it is larger than {MAX_FILE_KB} KB")
            with open(p, "rb") as f:
                raw = f.read()
            if b"\0" in raw:
                raise ValueError("it is a binary file")
            put(name, raw.decode("utf-8"), f"file named by s.repro, scenario {e['scenario']}")
        except UnicodeDecodeError:
            res["hits"].append(dict(file=name, line=0, rule="file refused: it is not text", excerpt=mask(e["file"])))
        except (OSError, ValueError) as err:
            res["hits"].append(dict(file=name, line=0, rule=f"file refused: {err}", excerpt=mask(e["file"])))
    hits = res["hits"] + scan(files, ctx)
    manifest = None
    if not hits:
        ev_line = (f"symptom {info['n']} of {info['n']} runs, undone {info['n_rev']} of {info['n_rev']} runs, baseline {info['n_ctrl']} runs" if tier == "reversal"
                   else f"{info['n']} runs with the same result, baseline {info['n_ctrl']} runs" if tier in ("repeated", "once") else tier)
        manifest = dict(case=case, audience=audience, reason=reason, built=today, tested_on=dict(meta.get("env") or {}), evidence=ev_line,
                        files=[dict(path=n, bytes=len(t.encode("utf-8")), sha256=hashlib.sha256(t.encode("utf-8")).hexdigest(), source=source[n]) for n, t in sorted(files.items())],
                        content_check=dict(rules=RULES_VERSION, profile=ctx["profile"], result="clean", replaced=dict(counts), allowed_by_the_engineer=dict(ctx["allowed"]),
                                           review_list=os.path.basename(base) + ".REVIEW.txt, next to the zip, not inside"))
        files["MANIFEST.json"] = json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"
        hits = scan({"MANIFEST.json": files["MANIFEST.json"]}, ctx)
    if not hits:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for n, t in sorted(files.items()):
                z.writestr(n, t)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:      # the check that counts: what is really in the zip
            back = {n: z.read(n).decode("utf-8", "replace") for n in z.namelist()}
        hits = scan(back, ctx)
        hits += [dict(file="(zip bytes)", line=0, rule="lab password or secret in the raw bytes of the zip", excerpt=mask(s)) for s in ctx["secrets"] if s.encode() in buf.getvalue()]
        if not hits:
            with open(base + ".zip", "wb") as f:
                f.write(buf.getvalue())
            with open(base + ".REVIEW.txt", "w", encoding="utf-8") as f:
                f.write("Read this list before you send the bundle. A scan cannot judge names: every host name, e-mail, long number and\n"
                        "capitalised two-word name that is in the bundle is below, with its file. Anything you do not recognise: open the file.\n\n"
                        + "\n".join(review_list(back) or ["(nothing of that kind was found)"]) + "\n")
            res.update(zip=base + ".zip", review=base + ".REVIEW.txt", replaced=counts, files=sorted(back))
            return res
    for old in (base + ".zip", base + ".REVIEW.txt"):
        if os.path.exists(old):
            os.remove(old)
    res.update(hits=hits, replaced=counts)
    return res
