#!/usr/bin/env python3
"""Stack helpers for the lab runner (skill: lab). Elastic Stack on Docker: start, wait until ready, stop, read versions.

Part of labcore, copied into each lab; run_lab.py sees it as `stack`. The rationale for every choice is in
references/stack-recipes.md. Standard library only.

Safety rules, enforced here and not left to the caller:
- A container is only created, stopped or removed when its name starts with "<prefix>-". Anything else raises.
  Whatever else runs on the same Docker (other labs, Kubernetes nodes, your own stacks) is never touched.
- Images must exist for the architecture of the Docker host. An image for another architecture is refused before
  `docker run`, with a plain message, and every `docker run` passes `--platform`.
- Host ports are published on 127.0.0.1 only, and a port that is already in use is refused before `docker run`.
- Versions are read from the running component, never typed.
- Long waits print a heartbeat line every HEARTBEAT seconds, so a silent wait is never mistaken for a hang.

Tested with mocks in tests/test_lab.py. Tests replace `_run`, `_http`, `_sleep` and `_port_free`.
"""
import base64, hashlib, json, platform, re, socket, subprocess, time, urllib.error, urllib.request

REGISTRY = "docker.elastic.co"
IMAGES = {"elasticsearch": "elasticsearch/elasticsearch", "kibana": "kibana/kibana", "logstash": "logstash/logstash",
          "logstash-oss": "logstash/logstash-oss", "agent": "elastic-agent/elastic-agent"}
# Names that commonly belong to other work on the same Docker, or that are too generic to be a safe prefix.
RESERVED_PREFIXES = ("kind", "nfs", "k8s", "kube", "minikube", "docker", "control", "worker", "lab", "test", "elastic")
PREFIX_RE = re.compile(r"^[a-z][a-z0-9]{1,11}$")
KIBANA_HEADERS = {"kbn-xsrf": "true", "elastic-api-version": "2023-10-31"}
BIND = "127.0.0.1"        # lab ports are reachable from this host only, never from the network
HEARTBEAT = 15            # seconds between "still waiting" lines
_trace = None             # set by the runner: _trace(kind, what, status, data) records a real call on the running step


# ---------------------------------------------------------------- low level (replaced by mocks in the tests)
def _run(args, timeout=600):
    """Run a command given as a list (no shell). Returns (return code, stdout + stderr)."""
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _http(method, url, body=None, headers=None, user=None, password=None, timeout=30):
    """Returns (status, parsed JSON or {"raw": text}). Status 0 means the connection failed."""
    h = {"Content-Type": "application/json"}
    if user:
        h["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    h.update(headers or {})
    data = None if body is None else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=timeout) as r:
            txt, code = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        txt, code = e.read().decode("utf-8", "replace"), e.code
    except Exception as e:
        return 0, {"error": str(e)}
    try:
        return code, json.loads(txt) if txt else {}
    except Exception:
        return code, {"raw": txt}


def _sleep(seconds):
    time.sleep(seconds)


def _say(text):
    print(text, flush=True)


def _port_free(port):
    """True when nothing listens on 127.0.0.1:port. SO_REUSEADDR: closed connections of a container that was just
    removed must not make its own port look busy; a live listener still does."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((BIND, int(port)))
            return True
        except OSError:
            return False


def free_port(start, taken=(), span=400):
    """First port from `start` upwards that is free on this host and not in `taken`."""
    for p in range(int(start), int(start) + span):
        if p not in taken and _port_free(p):
            return p
    raise RuntimeError(f"no free port between {start} and {start + span}")


def _req(method, url, *a, **k):
    """_http plus the trace: every real answer from a component is recorded on the running step."""
    code, r = _http(method, url, *a, **k)
    if _trace:
        _trace("http", f"{method} {url}", code, r)
    return code, r


# ---------------------------------------------------------------- prefix safety
def check_prefix(prefix):
    """A prefix is 2 to 12 characters, lowercase letter first, then letters or digits, and not a reserved word."""
    if not isinstance(prefix, str) or not PREFIX_RE.match(prefix):
        raise ValueError(f"bad prefix {prefix!r}: use a lowercase letter then letters or digits, 2 to 12 characters (example: l6)")
    if prefix in RESERVED_PREFIXES or any(prefix.startswith(r) for r in ("kind", "nfs", "k8s", "kube")):
        raise ValueError(f"prefix {prefix!r} is reserved: it could match containers of other work on this machine")
    return prefix


def cname(prefix, suffix):
    """Container name "<prefix>-<suffix>"."""
    check_prefix(prefix)
    if not re.match(r"^[a-z0-9][a-z0-9_.-]*$", str(suffix)):
        raise ValueError(f"bad container suffix {suffix!r}")
    return f"{prefix}-{suffix}"


def owns(prefix, container):
    return isinstance(container, str) and container.startswith(check_prefix(prefix) + "-")


def guard(prefix, container):
    """Raise unless the container belongs to this lab. Called before every stop, remove and exec."""
    if not owns(prefix, container):
        raise PermissionError(f"refused: container {container!r} does not start with {prefix + '-'!r} and is not part of this lab")
    return container


# ---------------------------------------------------------------- docker basics
def docker(*args, timeout=600, check=True):
    rc, out = _run(["docker"] + [str(a) for a in args], timeout=timeout)
    if _trace and args and args[0] in ("exec", "logs", "cp", "run"):
        _trace("docker", " ".join(str(a) for a in args[:3]), rc, out)
    if check and rc != 0:
        why = "\n".join(l for l in out.strip().splitlines() if not re.fullmatch(r"[0-9a-f]{64}", l.strip()))   # the reason, not the container id
        raise RuntimeError(f"docker {' '.join(str(a) for a in args[:3])} ... failed ({rc}): {why[-500:]}")
    return rc, out


def docker_ok():
    """True when `docker ps` answers. If it does not (not started, or it asks for a sign-in), stop and ask the user."""
    try:
        return docker("ps", "-q", timeout=30, check=False)[0] == 0
    except Exception:
        return False


ARCHS = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}
_arch = []


def python_arch():
    return ARCHS.get(platform.machine().lower(), platform.machine().lower())


def host_arch():
    """Architecture of the Docker host (arm64 or amd64), asked from Docker itself: Python can run under emulation and
    Docker can be remote. Falls back to what Python reports when Docker does not say."""
    if not _arch:
        try:
            rc, out = docker("version", "--format", "{{.Server.Arch}}", timeout=30, check=False)
            got = ARCHS.get(out.strip().splitlines()[-1].lower()) if rc == 0 and out.strip() else None
        except Exception:
            got = None
        _arch.append(got or python_arch())
    return _arch[0]


def image_ref(component, version):
    if component not in IMAGES:
        raise ValueError(f"unknown component {component!r}; known: {', '.join(sorted(IMAGES))}")
    return f"{REGISTRY}/{IMAGES[component]}:{version}"


def image_archs(image):
    """Architectures the image exists for. Looks at the local image first, then at the registry manifest."""
    rc, out = docker("image", "inspect", "--format", "{{.Architecture}}", image, timeout=60, check=False)
    if rc == 0 and out.strip():
        return [out.strip().splitlines()[0]]
    rc, out = docker("manifest", "inspect", image, timeout=120, check=False)
    if rc != 0:
        return []
    try:
        m = json.loads(out)
    except Exception:
        return []
    archs = [x.get("platform", {}).get("architecture") for x in m.get("manifests", [])]
    if m.get("architecture"):
        archs.append(m["architecture"])
    return sorted({a for a in archs if a and a != "unknown"})


def require_arch(image, arch=None):
    """Refuse an image that does not exist for the architecture of the Docker host: do not pull it hoping for
    emulation, the result would not be the customer's behaviour. To read files out of such an image use
    `docker create` + `docker cp`, never `docker run`."""
    arch = arch or host_arch()
    archs = image_archs(image)
    if not archs:
        raise RuntimeError(f"image not found: {image}. Check the version with `docker manifest inspect {image}`.")
    if arch not in archs:
        raise RuntimeError(f"image {image} exists only for {', '.join(archs)}, not for {arch} (the architecture of this Docker host): "
                           "it cannot run on this machine")
    return image


def containers(prefix, running_only=False):
    """Names of this lab's containers. Docker's name filter is a substring match, so the list is filtered again here."""
    check_prefix(prefix)
    args = ["ps", "--filter", f"name=^{prefix}-", "--format", "{{.Names}}\t{{.Status}}"]
    if not running_only:
        args.insert(1, "-a")
    _, out = docker(*args, timeout=60)
    rows = [l.split("\t") for l in out.splitlines() if l.strip()]
    return [(r[0], r[1] if len(r) > 1 else "") for r in rows if owns(prefix, r[0])]


def network(prefix):
    return cname(prefix, "net")


def ensure_network(prefix):
    net = network(prefix)
    if docker("network", "inspect", net, timeout=60, check=False)[0] != 0:
        docker("network", "create", net, timeout=60)
    return net


def start(prefix, suffix, image, ports=None, env=None, volumes=None, args=None):
    """Start one container of this lab. Returns (name, command line with secrets masked, for the report).
    ports: {host port: container port}, published on 127.0.0.1 only. env: {name: value}. volumes: {host path: container path}.
    A container with the same name must be stopped first: every scenario starts from a clean state.
    A host port that is already in use is refused here, before Docker is asked: it belongs to another lab or stack."""
    name = cname(prefix, suffix)
    require_arch(image)
    if any(n == name for n, _ in containers(prefix)):
        raise RuntimeError(f"container {name} already exists: call stop({prefix!r}, {suffix!r}) first")
    busy = [hp for hp in (ports or {}) if not _port_free(hp)]
    for _ in range(10):                      # a port of a container that was just removed is released a moment later
        if not busy:
            break
        _sleep(0.5)
        busy = [hp for hp in busy if not _port_free(hp)]
    if busy:
        raise RuntimeError(f"host port {', '.join(map(str, busy))} is already in use (another lab or a local stack). Nothing was started. "
                           "Set a free port in PORTS in run_lab.py; `python3 -I run_lab.py doctor` suggests one.")
    net = ensure_network(prefix)          # only after every refusal above: a refused start leaves nothing behind
    cmd = ["run", "-d", "--name", name, "--network", net, "--platform", f"linux/{host_arch()}"]
    for hp, cp in (ports or {}).items():
        cmd += ["-p", f"{BIND}:{hp}:{cp}"]
    for k, v in (env or {}).items():
        cmd += ["-e", f"{k}={v}"]
    for hp, cp in (volumes or {}).items():
        cmd += ["-v", f"{hp}:{cp}"]
    cmd += [image] + list(args or [])
    try:
        docker(*cmd)
    except RuntimeError:
        docker("rm", "-f", "-v", guard(prefix, name), timeout=120, check=False)     # do not leave a half-created container behind
        raise
    shown = " ".join(re.sub(r"(?i)^(\w*(PASSWORD|TOKEN|KEY)\w*)=.*$", r"\1=<hidden>", c) for c in cmd)
    return name, "docker " + shown


def stop(prefix, suffix):
    """Remove one container of this lab (and nothing else)."""
    name = guard(prefix, cname(prefix, suffix))
    docker("rm", "-f", "-v", name, timeout=120, check=False)
    return name


def logs(prefix, suffix, since=None, grep=None, maxlines=60):
    name = guard(prefix, cname(prefix, suffix))
    args = ["logs"] + (["--since", since] if since else []) + [name]
    _, out = docker(*args, timeout=120, check=False)
    lines = [l for l in out.split("\n") if not grep or re.search(grep, l)]
    return "\n".join(lines[-maxlines:])


def teardown(prefix, dry_run=False):
    """Remove every container whose name starts with "<prefix>-" and the network "<prefix>-net". Nothing else.
    Returns the names. With dry_run=True nothing is removed."""
    names = [n for n, _ in containers(prefix)]
    if dry_run:
        return names
    for n in names:
        docker("rm", "-f", "-v", guard(prefix, n), timeout=120, check=False)
    docker("network", "rm", network(prefix), timeout=60, check=False)
    return names


def wait_for(desc, fn, timeout=300, interval=3):
    """Poll fn until it returns something truthy. Raises TimeoutError. Prints a heartbeat line every HEARTBEAT seconds:
    Kibana and Fleet take minutes, and a wait without output looks like a hang."""
    t0, last = time.time(), None
    beat = t0
    while True:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:
            last = e
        t = time.time()
        if t - t0 >= timeout:
            raise TimeoutError(f"timeout waiting for: {desc} (last: {str(last)[:300]})")
        if t - beat >= HEARTBEAT:
            beat = t
            _say(f"   ... still waiting for {desc}: {int(t - t0)} s of {int(timeout)} s (last answer: {str(last)[:80]})")
        _sleep(interval)


# ---------------------------------------------------------------- Elasticsearch
def start_elasticsearch(prefix, version, port, password, heap="2g", suffix="es", env=None):
    """Single node, security on, HTTP without TLS on 127.0.0.1, trial license (some features need Enterprise).
    `password` is the lab's own random password (PASS in run_lab.py), never a shared default."""
    e = {"discovery.type": "single-node", "ELASTIC_PASSWORD": password, "xpack.security.enabled": "true",
         "xpack.security.http.ssl.enabled": "false", "xpack.license.self_generated.type": "trial",
         "ES_JAVA_OPTS": f"-Xms{heap} -Xmx{heap}"}
    e.update(env or {})
    return start(prefix, suffix, image_ref("elasticsearch", version), ports={port: 9200}, env=e)


def wait_elasticsearch(url, password, timeout=300):
    """Ready when cluster health is at least yellow. Returns the version read from the node."""
    wait_for("elasticsearch health yellow",
             lambda: _req("GET", url + "/_cluster/health?wait_for_status=yellow&timeout=5s", user="elastic", password=password)[0] == 200,
             timeout=timeout)
    return version("elasticsearch", url=url, password=password)


def set_kibana_system_password(es_url, password, kibana_password=None):
    code, r = _req("POST", es_url + "/_security/user/kibana_system/_password", {"password": kibana_password or password},
                    user="elastic", password=password)
    if code != 200:
        raise RuntimeError(f"could not set the kibana_system password ({code}): {str(r)[:300]}")


# ---------------------------------------------------------------- Kibana and Fleet
def start_kibana(prefix, version, port, password, suffix="kib", es_suffix="es", env=None):
    """Needs the kibana_system password set first (set_kibana_system_password). The three encryption keys are lab-only and differ per lab."""
    key = hashlib.sha256(f"{prefix}:{password}:kibana".encode()).hexdigest()[:40]      # per lab, derived from its own password
    e = {"ELASTICSEARCH_HOSTS": f"http://{cname(prefix, es_suffix)}:9200", "ELASTICSEARCH_USERNAME": "kibana_system",
         "ELASTICSEARCH_PASSWORD": password, "XPACK_SECURITY_ENCRYPTIONKEY": key,
         "XPACK_ENCRYPTEDSAVEDOBJECTS_ENCRYPTIONKEY": key, "XPACK_REPORTING_ENCRYPTIONKEY": key}
    e.update(env or {})
    return start(prefix, suffix, image_ref("kibana", version), ports={port: 5601}, env=e)


def kibana(method, kibana_url, path, password, body=None, timeout=60):
    return _req(method, kibana_url + path, body, headers=KIBANA_HEADERS, user="elastic", password=password, timeout=timeout)


def wait_kibana(kibana_url, password, timeout=420):
    """Ready when /api/status reports overall level "available" (1 to 3 minutes). Returns the version."""
    wait_for("kibana available",
             lambda: kibana("GET", kibana_url, "/api/status", password, timeout=10)[1].get("status", {}).get("overall", {}).get("level") == "available",
             timeout=timeout, interval=5)
    return version("kibana", url=kibana_url, password=password)


def fleet_prepare(kibana_url, password, fleet_server_url, policy_name="fleet-server"):
    """Fleet setup, the Fleet Server host, a Fleet Server policy and a service token.
    fleet_server_url is the URL the Agents use inside the Docker network, for example http://<prefix>-fleet:8220.
    Returns {"policy_id", "service_token", "host_id"}."""
    def must(code, r, what):
        if code != 200:
            raise RuntimeError(f"{what} failed ({code}): {str(r)[:300]}")
        return r
    must(*kibana("POST", kibana_url, "/api/fleet/setup", password, timeout=300), what="fleet setup")
    host = must(*kibana("POST", kibana_url, "/api/fleet/fleet_server_hosts", password,
                        {"name": policy_name, "host_urls": [fleet_server_url], "is_default": True}), what="fleet server host")
    pol = must(*kibana("POST", kibana_url, "/api/fleet/agent_policies", password,
                       {"name": policy_name, "namespace": "default", "has_fleet_server": True, "monitoring_enabled": []}), what="fleet server policy")
    tok = must(*kibana("POST", kibana_url, "/api/fleet/service_tokens", password, {}), what="service token")
    return {"policy_id": pol["item"]["id"], "service_token": tok["value"], "host_id": host["item"]["id"]}


def start_fleet_server(prefix, version, port, service_token, policy_id, suffix="fleet", es_suffix="es", env=None):
    """Fleet Server is an Elastic Agent container with the Fleet Server variables. Plain HTTP, enough for a lab."""
    e = {"FLEET_SERVER_ENABLE": "1", "FLEET_SERVER_ELASTICSEARCH_HOST": f"http://{cname(prefix, es_suffix)}:9200",
         "FLEET_SERVER_SERVICE_TOKEN": service_token, "FLEET_SERVER_POLICY_ID": policy_id,
         "FLEET_SERVER_INSECURE_HTTP": "1", "FLEET_SERVER_HOST": "0.0.0.0"}
    e.update(env or {})
    return start(prefix, suffix, image_ref("agent", version), ports={port: 8220}, env=e)


def wait_fleet_server(fleet_url, timeout=300):
    """Ready when GET /api/status on the Fleet Server port answers HEALTHY."""
    return wait_for("fleet server healthy",
                    lambda: str(_req("GET", fleet_url + "/api/status", timeout=10)[1].get("status", "")).upper() == "HEALTHY",
                    timeout=timeout, interval=5)


def agent_policy(kibana_url, password, name):
    """Create an agent policy and its enrollment token. Returns {"policy_id", "enrollment_token"}."""
    code, r = kibana("POST", kibana_url, "/api/fleet/agent_policies", password, {"name": name, "namespace": "default", "monitoring_enabled": []})
    if code != 200:
        raise RuntimeError(f"agent policy failed ({code}): {str(r)[:300]}")
    pid = r["item"]["id"]
    code, r = kibana("POST", kibana_url, "/api/fleet/enrollment_api_keys", password, {"policy_id": pid, "name": f"key-{name}"})
    if code != 200:
        raise RuntimeError(f"enrollment token failed ({code}): {str(r)[:300]}")
    return {"policy_id": pid, "enrollment_token": r["item"]["api_key"]}


def start_agent(prefix, version, enrollment_token, suffix="agent", fleet_suffix="fleet", ports=None, env=None):
    """A real Elastic Agent that enrolls into Fleet. Never replace it with a simulated input."""
    e = {"FLEET_ENROLL": "1", "FLEET_URL": f"http://{cname(prefix, fleet_suffix)}:8220",
         "FLEET_ENROLLMENT_TOKEN": enrollment_token, "FLEET_INSECURE": "1"}
    e.update(env or {})
    return start(prefix, suffix, image_ref("agent", version), ports=ports, env=e)


def wait_agent(kibana_url, password, policy_id, timeout=300):
    """Ready when Fleet lists an agent of this policy as online. Returns that agent's record."""
    def online():
        _, r = kibana("GET", kibana_url, f"/api/fleet/agents?perPage=50&kuery=policy_id:%22{policy_id}%22", password, timeout=20)
        return next((a for a in r.get("items", r.get("list", [])) if a.get("status") == "online"), None)
    return wait_for("agent online in Fleet", online, timeout=timeout, interval=5)


# ---------------------------------------------------------------- Logstash
def start_logstash(prefix, version, conf_file, api_port, suffix="ls", ports=None, heap="1g", oss=False, env=None):
    """One pipeline file per scenario, mounted read-only. api_port maps the node API (9600), used to know it is ready."""
    e = {"XPACK_MONITORING_ENABLED": "false", "LS_JAVA_OPTS": f"-Xms512m -Xmx{heap}"}
    e.update(env or {})
    p = {api_port: 9600}
    p.update(ports or {})
    return start(prefix, suffix, image_ref("logstash-oss" if oss else "logstash", version), ports=p, env=e,
                 volumes={conf_file: "/usr/share/logstash/pipeline/logstash.conf:ro"})


def wait_logstash(api_url, timeout=300, settle=10):
    """Ready when the node API reports status green, plus `settle` seconds: "pipeline started" is not enough, events sent
    too early were lost in an earlier lab (listeners and caches). Still verify that the events arrive."""
    wait_for("logstash api green", lambda: _req("GET", api_url + "/", timeout=10)[1].get("status") == "green", timeout=timeout, interval=5)
    _sleep(settle)
    return version("logstash", url=api_url)


def logstash_plugins(prefix, suffix="ls", grep=None):
    """Plugin versions read from the container (`bin/logstash-plugin list --verbose`). Write them in the report."""
    name = guard(prefix, cname(prefix, suffix))
    _, out = docker("exec", name, "bin/logstash-plugin", "list", "--verbose", timeout=300, check=False)
    return [l.strip() for l in out.splitlines() if l.strip() and (not grep or re.search(grep, l))]


# ---------------------------------------------------------------- versions, read from the running component
def version(component, url=None, password=None, prefix=None, suffix=None):
    """elasticsearch, kibana, logstash: by URL. agent (and Fleet Server): by container, pass prefix and suffix."""
    if component == "elasticsearch":
        v = _req("GET", url + "/", user="elastic", password=password)[1].get("version", {}).get("number")
    elif component == "kibana":
        v = kibana("GET", url, "/api/status", password)[1].get("version", {}).get("number")
    elif component == "logstash":
        v = _req("GET", url + "/")[1].get("version")
    elif component == "agent":
        name = guard(prefix, cname(prefix, suffix))
        _, out = docker("exec", name, "elastic-agent", "version", timeout=60, check=False)
        m = re.search(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?", out)
        v = m.group(0) if m else None
    else:
        raise ValueError(f"unknown component {component!r}")
    if not v:
        raise RuntimeError(f"could not read the {component} version from the running component")
    return v
