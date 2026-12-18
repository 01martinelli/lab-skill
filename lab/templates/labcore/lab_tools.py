#!/usr/bin/env python3
"""Lab tools for the lab runner (skill: lab): registry of labs, fidelity table (customer diagnostic vs lab),
strong conclusions, and memory of past labs (the vault). What leaves the lab is in deliver.py and leaks.py.

Part of labcore, copied into each lab; run_lab.py sees it as `tools`. Standard library only. Nothing here sends or
uploads anything, and nothing here ever writes into the skill folder.
Every function takes plain data (the state dict, the result of evaluate()) so it can be tested without Docker.
"""
import contextlib, datetime, fnmatch, hashlib, json, os, re

try:
    import fcntl
except ImportError:
    fcntl = None

INTERNAL_HYPOTHESES = ("HL",)          # about the lab itself: never in a customer text
MAX_JSON_MB = 64                       # a diagnostic file larger than this is skipped and reported, never loaded blindly


def today():
    return datetime.date.today().isoformat()


# ============================================================================ registry of labs
# Machine state, so it lives OUTSIDE the skill folder and outside any case folder: ~/.config/elastic-lab/registry.json.
# LAB_HOME overrides the folder, LAB_REGISTRY the file (tests). It holds prefixes, ports, lab paths and dates, no titles.
def registry_path():
    home = os.environ.get("LAB_HOME") or os.path.expanduser("~/.config/elastic-lab")
    return os.environ.get("LAB_REGISTRY") or os.path.join(home, "registry.json")


def registry_load():
    try:
        with open(registry_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"labs": {}}


@contextlib.contextmanager
def _file_lock(path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if fcntl is None:
        yield
        return
    with open(path + ".lock", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _write_atomic(path, text):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def registry_update(lab_dir, **fields):
    """Read, change and write under a lock, with a rename at the end: two labs starting at once both get recorded."""
    with _file_lock(registry_path()):
        reg = registry_load()
        e = reg.setdefault("labs", {}).setdefault(lab_dir, {"created": today()})
        e.update(fields, updated=today())
        _write_atomic(registry_path(), json.dumps(reg, ensure_ascii=False, indent=1))
    return e


def registry_prefix_owner(prefix, lab_dir):
    """Path of ANOTHER lab that is registered with the same prefix and was not torn down, or None."""
    for path, e in registry_load().get("labs", {}).items():
        if path != lab_dir and e.get("prefix") == prefix and not e.get("torn_down"):
            return path
    return None


# ============================================================================ fidelity: customer diagnostic vs lab
NOISY = ("node_setting", "pipeline", "index_template", "component_template", "legacy_template", "logstash_plugin")   # shown only when in focus
VOLATILE_KEYS = ("created_date", "created_date_millis", "modified_date", "modified_date_millis")


def _find(folder, name):
    for root, _, files in os.walk(folder):
        if name in files:
            return os.path.join(root, name)
    return None


def _load_json(folder, name, notes):
    path = _find(folder, name)
    if not path:
        notes.append(f"{name}: not in the bundle")
        return None
    mb = os.path.getsize(path) / 1e6
    if mb > MAX_JSON_MB:
        notes.append(f"{name}: skipped, {mb:.0f} MB is over the {MAX_JSON_MB} MB limit (extract the fields with jq)")
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except Exception as e:
        notes.append(f"{name}: could not be parsed ({type(e).__name__})")
        return None


def _flat(d, pre=""):
    out = {}
    for k, v in (d or {}).items():
        key = f"{pre}.{k}" if pre else str(k)
        if isinstance(v, dict):
            out.update(_flat(v, key))
        else:
            out[key] = v if isinstance(v, str) else json.dumps(v, sort_keys=True)
    return out


def _digest(obj):
    if isinstance(obj, dict):
        obj = {k: v for k, v in obj.items() if k not in VOLATILE_KEYS}
    return "definition " + hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:10]


def _es_facts(get, notes):
    """`get(kind)` returns the parsed JSON for one kind, or None. The same code reads a bundle and a live cluster."""
    f = {}
    v = get("version") or {}
    if v.get("version", {}).get("number"):
        f["version:elasticsearch"] = v["version"]["number"]
    nodes = (get("nodes") or {}).get("nodes") or {}
    if nodes:
        vers = sorted({n.get("version", "?") for n in nodes.values()})
        f["version:elasticsearch nodes"] = ", ".join(vers) + (" (mixed)" if len(vers) > 1 else "")
        f["topology:nodes"] = str(len(nodes))
        for n in nodes.values():
            for p in n.get("plugins") or []:
                f[f"plugin:{p.get('name')}"] = str(p.get("version", "?"))
            for k, val in _flat(n.get("settings")).items():
                f.setdefault(f"node_setting:{k}", val)
    lic = (get("license") or {}).get("license") or {}
    if lic.get("type"):
        f["license:type"] = f"{lic['type']} ({lic.get('status', '?')})"
    cs = get("cluster_settings") or {}
    for scope in ("persistent", "transient"):
        for k, val in _flat(cs.get(scope)).items():
            f[f"setting:{k}"] = val
    for name, body in (get("pipelines") or {}).items():
        if isinstance(body, dict):
            f[f"pipeline:{name}"] = f"{_digest(body)}, {len(body.get('processors') or [])} processors"
    for t in (get("index_templates") or {}).get("index_templates") or []:
        f[f"index_template:{t.get('name')}"] = _digest(t.get("index_template"))
    for t in (get("component_templates") or {}).get("component_templates") or []:
        f[f"component_template:{t.get('name')}"] = _digest(t.get("component_template"))
    for name, body in (get("legacy_templates") or {}).items():
        if isinstance(body, dict):
            f[f"legacy_template:{name}"] = _digest(body)
    return f


DIAG_FILES = {"version": "version.json", "nodes": "nodes.json", "license": "licenses.json", "cluster_settings": "cluster_settings.json",
              "pipelines": "pipelines.json", "index_templates": "index_templates.json", "component_templates": "component_templates.json",
              "legacy_templates": "templates.json"}
LIVE_PATHS = {"version": "/", "nodes": "/_nodes?filter_path=nodes.*.version,nodes.*.plugins.name,nodes.*.plugins.version,nodes.*.settings",
              "license": "/_license", "cluster_settings": "/_cluster/settings", "pipelines": "/_ingest/pipeline",
              "index_templates": "/_index_template", "component_templates": "/_component_template", "legacy_templates": "/_template"}


def read_diagnostic(folder):
    """Facts from an Elastic support diagnostic folder (Elasticsearch, plus Logstash when its files are there).
    Returns (facts, notes). Only the files in DIAG_FILES are opened; stats files are never read."""
    notes, facts = [], {}
    has_ls = bool(_find(folder, "logstash_version.json"))
    if _find(folder, "version.json") or not has_ls:
        facts = _es_facts(lambda kind: _load_json(folder, DIAG_FILES[kind], notes), notes)
    if has_ls:
        ls = _load_json(folder, "logstash_version.json", notes) or {}
        if ls.get("version"):
            facts["version:logstash"] = ls["version"]
        for p in (_load_json(folder, "logstash_plugins.json", notes) or {}).get("plugins") or []:
            facts[f"logstash_plugin:{p.get('name')}"] = str(p.get("version", "?"))
    if not facts:
        notes.append("no known diagnostic file was found in this folder")
    return facts, notes


def read_live(es_get, logstash_get=None):
    """The same facts from the running lab. es_get(path) and logstash_get(path) return (status, json).
    Returns (facts, notes)."""
    notes = []

    def get(kind):
        code, r = es_get(LIVE_PATHS[kind])
        if code != 200:
            notes.append(f"lab: GET {LIVE_PATHS[kind].split('?')[0]} answered {code}")
            return None
        return r
    facts = _es_facts(get, notes)
    if logstash_get:
        code, r = logstash_get("/")
        if code == 200 and r.get("version"):
            facts["version:logstash"] = r["version"]
        code, r = logstash_get("/_node/plugins")
        for p in (r.get("plugins") or []) if code == 200 else []:
            facts[f"logstash_plugin:{p.get('name')}"] = str(p.get("version", "?"))
    return facts, notes


def fidelity_rows(customer, lab, focus=()):
    """Rows {key, customer, lab, state}: state is same | different | customer_only | lab_only.
    Versions, license, Elasticsearch plugins and cluster settings are always compared. Node settings, pipelines, templates
    and Logstash plugins are many
    and mostly irrelevant, so they are compared only when the key matches one of the `focus` globs
    (for example "pipeline:logs-nginx*", "node_setting:ingest.*"); the rest is counted in one summary row per kind."""
    rows, skipped = [], {}
    for key in sorted(set(customer) | set(lab)):
        kind = key.split(":", 1)[0]
        if kind in NOISY and not any(fnmatch.fnmatch(key, g) or fnmatch.fnmatch(key.split(":", 1)[1], g) for g in focus):
            c = skipped.setdefault(kind, [0, 0])
            c[0] += key in customer
            c[1] += key in lab
            continue
        a, b = customer.get(key), lab.get(key)
        state = "same" if a == b else "customer_only" if b is None else "lab_only" if a is None else "different"
        rows.append({"key": key, "customer": a if a is not None else "-", "lab": b if b is not None else "-", "state": state})
    for kind, (nc, nl) in sorted(skipped.items()):
        rows.append({"key": f"{kind}: not compared (not in focus)", "customer": f"{nc} defined", "lab": f"{nl} defined", "state": "not_compared"})
    return rows


def fidelity_counts(rows):
    return {s: sum(1 for r in rows if r["state"] == s) for s in ("same", "different", "customer_only", "lab_only", "not_compared")}


# ============================================================================ strong conclusions (what may be stated as fact)
def strong_conclusions(st, ev, customer_facing=False):
    """Hypotheses whose evidence label is strong ("reproduced N times" or "reproduced with reversal"), with the scenarios
    that back them. Everything weaker is left out. customer_facing=True also leaves out HL (it is about the lab)."""
    hyps = st["meta"].get("hypotheses") or {}
    steps = {s["id"]: s for s in st.get("steps", [])}
    out = []
    for hid, e in ev["hyp"].items():
        if not e.get("strong") or e["status"] not in ("survives", "refuted"):
            continue
        if customer_facing and hid in INTERNAL_HYPOTHESES:
            continue
        want = "fits" if e["status"] == "survives" else "refutes"
        scen = [{"id": sid, "role": steps[sid].get("role", ""), "change": steps[sid].get("change", ""), "seen": steps[sid].get("seen", ""),
                 "runs": len([r for r in steps[sid].get("runs", []) if r.get("valid", True)])}
                for sid in ev["scenarios"] if ev["cells"].get((sid, hid)) == want and sid in steps]
        out.append({"id": hid, "text": hyps.get(hid, {}).get("text", ""), "status": e["status"], "label": e["label"], "scenarios": scen,
                    "elimination": bool(e.get("elimination"))})
    return out


def verdict_word(c):
    """A survivor whose own reversal is not confirmed is only the one explanation tested that fits, never "the cause"."""
    return "Ruled out" if c["status"] == "refuted" else "The only explanation tested that fits" if c.get("elimination") else "Confirmed"


def weak_count(st, ev):
    return sum(1 for e in ev["hyp"].values() if e["status"] != "external" and not e.get("strong"))


def _env_line(st):
    return ", ".join(f"{k} {v}" for k, v in (st["meta"].get("env") or {}).items()) or "versions not recorded"


def _scen_lines(c):
    return [f"  - {s['id']} ({s['role'] or 'scenario'}): {s['change']} -> {s['seen']}" + (f" ({s['runs']} runs)" if s["runs"] > 1 else "") for s in c["scenarios"]]


# ============================================================================ memory of past labs (the vault)
# What a lab learned is case-derived, so it is kept in the case workspace, never in the skill folder (which is shared,
# version-controlled and replaced on every update). The shipped references/elastic-gotchas.md is read-only here: a
# finding reaches it only through a reviewed change, reworded as product behaviour.
def vault_dir(lab_dir, skill_dir=""):
    """The vault of the case workspace. Order: LAB_VAULT; an existing `vault/` in a parent folder of the lab (up to four
    levels up); else `{case-workspace}/vault` for a lab at {case-folder}/lab/labN, or `vault/` next to the lab folder.
    Raises when the result would be inside the skill folder."""
    lab_dir = os.path.abspath(lab_dir)
    path = os.environ.get("LAB_VAULT")
    if not path:
        up = [lab_dir]
        for _ in range(4):
            up.append(os.path.dirname(up[-1]))
        path = next((os.path.join(d, "vault") for d in up[1:] if os.path.isdir(os.path.join(d, "vault"))), None)
    if not path:
        in_case = os.path.basename(os.path.dirname(lab_dir)) == "lab"
        path = os.path.join(up[3] if in_case else up[1], "vault")
    path = os.path.abspath(path)
    if skill_dir and os.path.commonpath([path, os.path.abspath(skill_dir)]) == os.path.abspath(skill_dir):
        raise ValueError(f"refused: the vault {path} would be inside the skill folder. Set LAB_VAULT to a folder in your case workspace.")
    return path


def index_path(vault):
    return os.path.join(vault, "lab-index.jsonl")


def gotchas_path(vault):
    return os.path.join(vault, "lab-gotchas.md")


def index_load(vault):
    try:
        with open(index_path(vault), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _gotcha_lines(path, source):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            head = ""
            for line in f:
                line = line.strip()
                if line.startswith("#"):
                    head = line.lstrip("# ")
                elif line and not line.startswith("<!--"):
                    out.append((f"{source}, {head}" if head else source, line.lstrip("- ")))
    except (FileNotFoundError, NotADirectoryError):
        pass
    return out


def seed_candidates(vault, words, skill_dir="", limit=20):
    """Leads for the hypothesis list: entries of the vault's lab-index.jsonl, lines of the vault's lab-gotchas.md and
    lines of the skill's shipped references/elastic-gotchas.md that contain any of the keywords (case ignored), best
    match first. Returns [{"source", "text"}]. Each is a lead to re-verify."""
    words = [w.lower() for w in words if w.strip()]
    hits = []
    score = lambda text: sum(1 for w in words if w in text.lower())
    for r in index_load(vault) if vault else []:
        n = score(json.dumps(r, ensure_ascii=False))
        for kind in ("confirmed", "ruled_out"):
            hits += [(n, f"lab-index, case {r.get('case')}, {r.get('date')}, {kind.replace('_', ' ')}", x) for x in r.get(kind) or [] if n]
        if n and not (r.get("confirmed") or r.get("ruled_out")):
            hits.append((n, f"lab-index, case {r.get('case')}, {r.get('date')}, no strong conclusion", f"{r.get('question')}: {r.get('outcome')}"))
    lines = (_gotcha_lines(gotchas_path(vault), "vault gotchas") if vault else []) + \
            (_gotcha_lines(os.path.join(skill_dir, "references", "elastic-gotchas.md"), "gotchas") if skill_dir else [])
    hits += [(score(text), source, text) for source, text in lines if score(text)]
    hits.sort(key=lambda h: -h[0])
    return [{"source": s, "text": x} for _, s, x in hits[:limit]]


def remember(st, ev, vault, case, lab_dir):
    """Add this lab to <vault>/lab-index.jsonl (always) and its strong conclusions to <vault>/lab-gotchas.md (only
    strong evidence; HL is left out). Running it again replaces this lab's entry and block. The entry names the lab by
    case and folder name, never by its absolute path. Returns (index entry, number of behaviours written)."""
    every = strong_conclusions(st, ev, customer_facing=True)
    versions = dict(st["meta"].get("env") or {})
    name = os.path.basename(os.path.abspath(lab_dir))
    entry = {"case": case, "date": today(), "question": st["meta"].get("title", ""), "outcome": ev.get("outcome", ""), "versions": versions,
             "confirmed": [c["text"] for c in every if c["status"] == "survives"], "ruled_out": [c["text"] for c in every if c["status"] == "refuted"],
             "open": weak_count(st, ev), "lab": name}
    with _file_lock(index_path(vault)):
        rows = [r for r in index_load(vault) if (r.get("case"), r.get("lab")) != (case, name)] + [entry]
        _write_atomic(index_path(vault), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        if not every:
            return entry, 0
        tag = f"lab:{case}:{name}"
        block = [f"<!-- {tag} start -->", f"## Case {case}, {name} ({today()}; {_env_line(st)})"]
        for c in every:
            block.append(f"- {verdict_word(c)} ({c['label']}): {c['text']}")
            block += _scen_lines(c)
        block.append(f"<!-- {tag} end -->")
        try:
            with open(gotchas_path(vault), encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            text = "# Behaviours verified in labs of this workspace (leads: re-verify when the version changes)\n"
        text = re.sub(r"\n*<!-- " + re.escape(tag) + r" start -->.*?<!-- " + re.escape(tag) + r" end -->\n?", "\n", text, flags=re.S)
        _write_atomic(gotchas_path(vault), text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n")
    return entry, len(every)
