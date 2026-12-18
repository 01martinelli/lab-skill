"""labcore.doctor: first-run checks, in plain words. Read-only: starts no container, pulls no image, writes no file.

Each check returns {check, level, found, fix}; level is OK, WARN or FAIL. No check may raise: an error becomes a line.
Tests replace `_which`, `_disk_free_gb`, `_python`, `_system` and stack._run / stack._port_free.
"""
import json, os, platform, shutil, sys

from . import SKILL_VERSION, core, stack_helpers as stack, lab_tools as tools
from .core import L

DEFAULT_PORTS = dict(es=19200, kibana=15601, fleet=18220, logstash=19600)


def _which(name):
    return shutil.which(name)


def _disk_free_gb(path):
    return shutil.disk_usage(path).free / 1e9


def _python():
    return sys.version_info[:3]


def _system():
    return platform.system()


def _row(check, level, found, fix=""):
    return {"check": check, "level": level, "found": str(found), "fix": fix}


def _docker_info():
    rc, out = stack.docker("info", "--format", "{{json .}}", timeout=30, check=False)
    if rc != 0:
        return None
    try:
        return json.loads(out.strip().splitlines()[0])
    except Exception:
        return None


def checks():
    rows = []
    v = _python()
    vs = ".".join(map(str, v))
    rows.append(_row("Python", "OK" if v >= (3, 9) else "WARN" if v >= (3, 8) else "FAIL", vs,
                     "" if v >= (3, 9) else f"Python {vs} is too old. Install Python 3.9 or newer; nothing else needs installing."))
    osn = _system()
    rows.append(_row("Operating system", "OK" if osn in ("Darwin", "Linux") else "FAIL", f"{osn} ({report_platform()})",
                     "" if osn in ("Darwin", "Linux") else "Run this inside WSL2 (Windows) or on macOS or Linux."))
    info = None
    if not _which("docker"):
        rows.append(_row("Docker CLI", "FAIL", "not found", "The `docker` command was not found. Install Docker Desktop or Docker Engine."))
    else:
        rows.append(_row("Docker CLI", "OK", "found"))
        try:
            info = _docker_info() if stack.docker_ok() else None
        except Exception:
            info = None
        if info is None:
            rows.append(_row("Docker answers", "FAIL", "no answer", "Docker is installed but does not answer. Start it. If it asks for a sign-in, sign in first."))
    if info is not None:
        engine = str(info.get("OperatingSystem") or "unknown engine")
        tested = any(w in engine for w in ("Docker Desktop",)) or osn == "Linux"
        rows.append(_row("Docker answers", "OK" if tested else "WARN", f"{engine}, server {info.get('ServerVersion', '?')}",
                         "" if tested else "This engine was not tested with the skill (Colima, Podman and remote contexts may behave differently)."))
        darch, parch = stack.ARCHS.get(str(info.get("Architecture", "")).lower()), stack.python_arch()
        if not darch:
            rows.append(_row("Architecture", "FAIL", info.get("Architecture") or "unknown", "Docker reports an architecture the Elastic images do not exist for (they exist for arm64 and amd64)."))
        else:
            rows.append(_row("Architecture", "OK" if darch == parch else "WARN", f"Docker {darch}, Python {parch}",
                             "" if darch == parch else "Python and Docker report different architectures; the lab uses Docker's. Images are checked against it."))
        gib = (info.get("MemTotal") or 0) / 2 ** 30
        rows.append(_row("Docker memory", "OK" if gib >= 7.5 else "WARN" if gib >= 5.5 else "FAIL", f"{gib:.1f} GiB",
                         "" if gib >= 7.5 else ("Enough for Elasticsearch and Kibana, not for Fleet Server, Agent and Logstash together." if gib >= 5.5 else
                                                f"Docker has {gib:.1f} GiB. A lab needs about 6. Raise it in the Docker settings (Colima: `colima start --memory 8`).")))
        ncpu = info.get("NCPU") or 0
        rows.append(_row("Docker CPUs", "OK" if ncpu >= 4 else "WARN" if ncpu >= 2 else "FAIL", ncpu, "" if ncpu >= 4 else "Give Docker 4 CPUs or more; Kibana and Fleet start slowly with fewer."))
    try:
        where = L.LAB if os.path.isdir(L.LAB) else os.path.expanduser("~")
        free = _disk_free_gb(where)
        rows.append(_row("Disk", "OK" if free >= 15 else "WARN" if free >= 8 else "FAIL", f"{free:.0f} GB free",
                         "" if free >= 15 else f"Only {free:.0f} GB free. The images of one stack version take about 5 GB. Remove images you no longer need."))
    except Exception as e:
        rows.append(_row("Disk", "WARN", f"not checked ({e})"))
    in_lab = not core.is_template()
    ports = dict(L.PORTS or {}) if in_lab and L.get("PORTS") else dict(DEFAULT_PORTS)
    mine = ""
    if info is not None and in_lab:
        try:
            stack.check_prefix(L.PREFIX)
            mine = stack.docker("ps", "--filter", f"name=^{L.PREFIX}-", "--format", "{{.Ports}}", timeout=30, check=False)[1]
        except Exception:
            mine = ""
    busy = []
    for name, port in ports.items():
        try:
            if not stack._port_free(port) and f":{port}->" not in mine:
                busy.append((name, port))
        except Exception:
            busy.append((name, port))
    if not busy:
        rows.append(_row("Free ports", "OK", ", ".join(f"{k} {v}" for k, v in ports.items()) + ("" if in_lab else " (defaults; `new` picks free ones for each lab)")))
    elif in_lab:
        tips = []
        for name, port in busy:
            try:
                tips.append(f"{name}={stack.free_port(port + 1, taken=set(ports.values()))}")
            except Exception:
                pass
        rows.append(_row("Free ports", "FAIL", "in use: " + ", ".join(f"{k} {v}" for k, v in busy),
                         "Another lab or a local stack holds them. Set free ports in PORTS in run_lab.py" + (f" (free now: {', '.join(tips)})" if tips else "") + "."))
    else:
        rows.append(_row("Free ports", "OK", "defaults in use: " + ", ".join(f"{k} {v}" for k, v in busy) + "; `new` picks free ones for each lab"))
    skill, inst = L.get("SKILL_DIR") or "", core.installed_version()
    if not skill:
        rows.append(_row("Skill folder", "WARN", "not found", core.skill_warning().lstrip("! ")))
    elif inst and inst != SKILL_VERSION:
        rows.append(_row("Skill folder", "WARN", f"{skill} (installed {inst}, this lab {SKILL_VERSION})",
                         "This lab keeps the copies it was created with; a lab is never upgraded in place. Create new labs with the installed version."))
    else:
        rows.append(_row("Skill folder", "OK", f"{skill} ({inst or SKILL_VERSION})"))
    reg = tools.registry_path()
    d = os.path.dirname(reg)
    while d and not os.path.isdir(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    rows.append(_row("Local state", "OK" if os.access(d, os.W_OK) else "FAIL", f"registry {reg}" + ("" if os.path.exists(reg) else " (created by the first lab)"),
                     "" if os.access(d, os.W_OK) else f"{d} is not writable. Set LAB_HOME to a folder you can write."))
    if in_lab:
        try:
            rows.append(_row("Vault", "OK", tools.vault_dir(L.LAB, skill) + " (lab memory; set LAB_VAULT to change it)"))
        except ValueError as e:
            rows.append(_row("Vault", "FAIL", "inside the skill folder", str(e)))
    if info is not None:
        try:
            names = stack.docker("ps", "-a", "--format", "{{.Names}}", timeout=30, check=False)[1].split()
            groups = sorted({n.split("-")[0] + "-" for n in names if "-" in n})
            rows.append(_row("Prefixes in use", "OK", ", ".join(groups) or "none", ""))
        except Exception:
            pass
    missing = [t for t in ("gh", "jq") if not _which(t)]
    rows.append(_row("Optional tools", "WARN" if missing else "OK", "missing: " + ", ".join(missing) if missing else "gh, jq found",
                     "gh reads engineering issues for reading.md, jq filters large attachments. A lab runs without them." if missing else ""))
    if osn == "Linux":
        try:
            with open("/proc/sys/vm/max_map_count") as f:
                mm = int(f.read().strip())
            rows.append(_row("vm.max_map_count", "OK" if mm >= 262144 else "WARN", mm, "" if mm >= 262144 else "Elasticsearch may refuse to start: `sudo sysctl -w vm.max_map_count=262144`."))
        except Exception:
            pass
    return rows


def report_platform():
    from . import report
    return report._platform()


def run(as_json=False):
    try:
        rows = checks()
    except Exception as e:      # a doctor that crashes helps nobody
        rows = [_row("doctor", "FAIL", f"{type(e).__name__}: {e}", "Report this with the output above.")]
    fails = sum(1 for r in rows if r["level"] == "FAIL")
    warns = sum(1 for r in rows if r["level"] == "WARN")
    verdict = f"not ready: {fails} problems" if fails else "ready with warnings" if warns else "ready"
    if as_json:
        print(json.dumps({"verdict": verdict, "skill_version": SKILL_VERSION, "checks": rows}, indent=1))
    else:
        for r in rows:
            print(f"{r['level']:<4} {r['check']}: {r['found']}" + (f"\n     -> {r['fix']}" if r["fix"] and r["level"] != "OK" else ""))
        print(verdict)
    return 1 if fails else 0
