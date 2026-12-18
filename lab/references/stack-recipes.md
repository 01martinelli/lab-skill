# Stack recipes (Elastic Stack on Docker, kind and ECK, and what cannot be labbed)

The Docker recipes below are implemented in `templates/labcore/stack_helpers.py` (copied into each lab; `run_lab.py` sees it as `stack`). Use the helpers; this file is the reason behind each choice.
They worked in an earlier lab (9.5.4, Docker Desktop on macOS, 2026-11-04). Re-check anything that depends on the product version.
Tested: every helper with mocks in `tests/test_lab.py`; `start_elasticsearch`, `wait_elasticsearch`, `set_kibana_system_password` and `teardown` also against a real 9.5.6 node (2026-12-18). The Kibana, Fleet Server, Agent and Logstash helpers carry the commands of earlier labs but were not run against live containers in their helper form: check the first run.

## Before you start
- `python3 -I run_lab.py doctor` says in plain words what is missing: Docker not answering (if it asks for a sign-in, stop and ask the user; they cannot be asked mid-command), memory, disk, ports, architecture.
- `new` picks a free prefix (for example `l7`, network `l7-net`), free host ports and the lab's own random password (`conf/.lab-secret`). `status` shows the prefixes that are taken, registered or not.
- Host ports are published on `127.0.0.1` only, and a port that is in use is refused before `docker run`. The services speak HTTP without TLS, so they must not be reachable from the network.
- Never touch containers that do not start with your prefix. Other labs, Kubernetes node containers and the user's own stacks may run on the same Docker. The helpers enforce this: `stack.guard` refuses any other name, reserved words (`kind`, `nfs`, `k8s`, `lab` and others) cannot be a prefix, a lab cannot claim a prefix that already has containers, and `teardown` removes only `<prefix>-*` and `<prefix>-net`.
- Docker memory: about 2 GB for Elasticsearch, 1.5 GB for Kibana, 1 GB per Logstash, 0.5 GB for Fleet Server and each Agent.

## Images: the architecture of the Docker host
- `stack.host_arch()` asks Docker for its architecture (arm64 or amd64). An image that does not exist for it is refused before `docker run`, with a plain message: do not pull it hoping for emulation, the result would not be the customer's behaviour. `stack.require_arch(image)` checks the local image or the registry manifest; every `docker run` passes `--platform linux/<arch>`.
- Image names: `docker.elastic.co/{elasticsearch,kibana,logstash,elastic-agent}/<name>:<version>` (`stack.image_ref`). Check that a version exists with `docker manifest inspect <image>` before you promise it.
- When the customer runs an image that exists only for another architecture (some third-party or old images): read files out of it with `docker create` plus `docker cp`, build an image for your architecture for anything that must execute, and write the difference under "what the lab does not prove".

## Elasticsearch (single node): `stack.start_elasticsearch`, `stack.wait_elasticsearch`
`docker run -d --name <p>-es --network <net> -p 127.0.0.1:<port>:9200 -e discovery.type=single-node -e ELASTIC_PASSWORD=<pw> -e xpack.security.enabled=true -e xpack.security.http.ssl.enabled=false -e xpack.license.self_generated.type=trial -e ES_JAVA_OPTS='-Xms2g -Xmx2g' <image>`
- Trial license, because some features need Enterprise (for example the Logstash `elastic_integration` filter).
- Ready on `GET /_cluster/health?wait_for_status=yellow`. The wait returns the version read from the node.
- Set the `kibana_system` password before Kibana starts: `stack.set_kibana_system_password` (`POST /_security/user/kibana_system/_password`).

## Kibana: `stack.start_kibana`, `stack.wait_kibana`, `stack.kibana`
`-e ELASTICSEARCH_HOSTS=http://<p>-es:9200 -e ELASTICSEARCH_USERNAME=kibana_system -e ELASTICSEARCH_PASSWORD=<pw>` plus the three encryption keys (`XPACK_SECURITY_ENCRYPTIONKEY`, `XPACK_ENCRYPTEDSAVEDOBJECTS_ENCRYPTIONKEY`, `XPACK_REPORTING_ENCRYPTIONKEY`, 32+ characters, derived from the lab's own password).
- Kibana takes minutes: the wait prints a heartbeat line every 15 s. Give the step a `timeout` of 600 s or more and run it in the background (see the timeouts note in SKILL.md).
- Ready when `GET /api/status` reports `status.overall.level == available` (takes 1 to 3 minutes).
- Kibana API calls need `kbn-xsrf: true` and `elastic-api-version: 2023-10-31` (`stack.kibana` adds them).
- `POST /api/fleet/setup`, then install an integration with `POST /api/fleet/epm/packages/<name>/<version>` and body `{"force": true}`. The installed pipelines and templates are the real ones.

## Fleet Server and Elastic Agent (a real Agent, not a simulated input): `stack.fleet_prepare`, `stack.start_fleet_server`, `stack.wait_fleet_server`, `stack.agent_policy`, `stack.start_agent`, `stack.wait_agent`
- Fleet Server is an Elastic Agent container run with the Fleet Server environment variables (`FLEET_SERVER_ENABLE`, `FLEET_SERVER_ELASTICSEARCH_HOST`, `FLEET_SERVER_SERVICE_TOKEN`, `FLEET_SERVER_POLICY_ID`, `FLEET_SERVER_INSECURE_HTTP`, `FLEET_SERVER_HOST`), on a Fleet Server policy created through the Kibana Fleet API. Plain HTTP is accepted for a lab.
- `fleet_prepare` runs Fleet setup, registers the Fleet Server host URL, creates the policy (`has_fleet_server: true`) and a service token (`POST /api/fleet/service_tokens`).
- A second Agent container enrolls (`FLEET_ENROLL`, `FLEET_URL`, `FLEET_ENROLLMENT_TOKEN`, `FLEET_INSECURE`) to an agent policy that holds the integration. For a syslog-style integration, use a `tcp` input and send test lines with a small socket client.
- Test data: the integrations repository has per-package test logs under `packages/<pkg>/data_stream/<ds>/_dev/test/pipeline/`. Download them with `gh api ... -H "Accept: application/vnd.github.raw"`.
- Fleet accepted a Logstash output without TLS through the API in 9.5.4 (`ssl` is optional in the schema). If a version refuses, create a small CA and use TLS rather than dropping the real Agent.

## Logstash: `stack.start_logstash`, `stack.wait_logstash`, `stack.logstash_plugins`
- Mount one pipeline file per scenario: `-v <conf>:/usr/share/logstash/pipeline/logstash.conf:ro`, plus `-e XPACK_MONITORING_ENABLED=false -e LS_JAVA_OPTS='-Xms512m -Xmx1g'`.
- Start a different container per Logstash version when the customer's version is uncertain (for example 9.5.4 and 8.19.x against the same Elasticsearch): pass a different `suffix`.
- "Pipeline started" in the log is not enough: `wait_logstash` waits for the node API to report green and then about 10 more seconds (listeners and caches). Still verify that events arrive. In an earlier lab, events sent too early were lost.
- Read the plugin versions from the container (`bin/logstash-plugin list --verbose`) and write them in the report.

## Customer vs lab: `python3 -I run_lab.py fidelity <diagnostic folder>`
- Reads only these files of an extracted support diagnostic: `version.json`, `nodes.json`, `licenses.json`, `cluster_settings.json`, `pipelines.json`, `index_templates.json`, `component_templates.json`, `templates.json` (and `logstash_version.json`, `logstash_plugins.json` for a Logstash bundle). Stats files are never opened, and a file over 64 MB is skipped and named in the notes.
- Versions, license, Elasticsearch plugins, node count and cluster settings are always compared. Pipelines, templates, node settings and Logstash plugins are compared only when they match `FIDELITY_FOCUS`; the rest is counted. Definitions are compared by a digest, with creation and modification dates ignored.
- The file names come from the support diagnostics tool as known on 2026-12-18 and were tested on a synthetic bundle only. If a real bundle shows "not in the bundle" for a file that is there under another name, fix `DIAG_FILES` in `labcore/lab_tools.py`.

## Beyond Docker: kind and ECK
Use this when the case is about the operator itself (reconciliation, associations, upgrades, pod templates, volume claims). When the case is about the Stack and merely runs on ECK, the Docker recipes are faster and enough; say so under "what the lab does not prove".
1. Another kind cluster may already run on the same Docker with the default name. Never use it and never use the default name. Create your own, named with the lab prefix, and keep its kubeconfig inside the lab so the user's `~/.kube/config` and current context are not changed:
   `kind create cluster --name <p>-eck --kubeconfig <lab>/conf/kubeconfig` (the node image is multi-arch; the node container is `<p>-eck-control-plane`, so it matches the prefix rule).
2. Every `kubectl` and `helm` call carries `--kubeconfig <lab>/conf/kubeconfig`. A call without it goes to the user's own cluster.
3. Install the customer's ECK version with the two manifests from the official page "Install ECK using the YAML manifests" (https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/install-using-yaml-manifest-quickstart): `kubectl create -f https://download.elastic.co/downloads/eck/<eck version>/crds.yaml` and `kubectl apply -f https://download.elastic.co/downloads/eck/<eck version>/operator.yaml`. Copy the exact commands from the page for that version. Wait for `elastic-operator-0` in `elastic-system` to be Running.
4. Apply the customer's manifests (Elasticsearch, Kibana, Agent) with their versions, with resources reduced to fit: about 2 Gi memory per Elasticsearch node. Record the reduction as a difference. Read the versions from `kubectl get elasticsearch,kibana,agent -A` and the operator version from its pod image.
5. Reach a service with `kubectl port-forward` on a free local port; the runner's `http()` then works as with Docker.
6. Reliability rules are the same. Clean state per scenario means deleting and re-applying the resource (and its PVCs when data matters).
7. Teardown: `kind delete cluster --name <p>-eck --kubeconfig <lab>/conf/kubeconfig`, then `python3 -I run_lab.py teardown --yes` for anything left. The Docker network named `kind` is shared by every kind cluster: never remove it.
8. `conf/kubeconfig` holds cluster credentials. `package` never copies `conf/`: a file reaches a bundle only when `s.repro(file=...)` names it, and a kubeconfig, key or certificate store is refused.
Not tested in this skill yet: the steps above follow the official page and kind's documented flags, and no lab has run them through the runner. Treat the first ECK lab as the test of this recipe and correct it here.

## What cannot be labbed locally, and what to do instead
A local lab runs the Stack. It does not run the platform around it. Do not build a local "simulation" of these and present it as evidence:
- **Elastic Cloud Hosted platform behaviour**: plan changes and their steps, the proxy layer and routing, allocators and instance capacity (disk and memory accounting of an instance configuration), autoscaling decisions, the managed snapshot repository, traffic filters and private connectivity, platform-injected settings and the settings allowlist, deployment-level SSO, platform upgrades.
- **Serverless platform behaviour**: billing and consumption (ingest, retention, search and other billed units), autoscaling, project-level settings and limits, the managed data stream lifecycle, API restrictions that only exist there, and anything about the node layer (it is not exposed).
- **Scale and hardware effects**: production data volume, shard counts, multi-zone latency, real disk and network performance.

What to do instead:
1. Split the question. The part that is Stack behaviour (an ingest pipeline, a query, an Agent policy, a Logstash pipeline) can be labbed locally in the customer's version: do that, and write the platform part under "what the lab does not prove".
2. For the platform part, use sources and not a lab: the official docs, the deployment's own evidence (plan activity, deployment logs and metrics, the platform's own admin tooling when you have access), and existing KB articles. Then ask the platform team through an engineering escalation with that evidence.
3. A real ECH deployment or Serverless project is the only valid lab for platform behaviour. Never create one on your own: it costs money and needs the user's account. Ask the user; if they provide one, the method is the same (hypotheses, one change, reversal), `ES_URL` points to it, the Docker helpers and `teardown` do not apply, and the report says which project or deployment was used.
4. Reproduce on the customer's side when it is cheap and safe: give them one read-only check (the `customer_check` of HC) instead of guessing.

## Reliability rules for every scenario
1. Reset to a clean state: delete the data stream, restore any pipeline or template you changed, restore the Logstash conf (`stack.stop` then start again).
2. Give every event a unique marker per scenario (for example a session id of `scenario*1000+i`) so old documents are never mistaken for new ones.
3. Capture a counter before and after sending (for example `_nodes/stats/ingest` per pipeline) to prove WHERE something ran.
4. Check that all events arrived. If not, resend once and mark the step as repeated. Lost events are a lab problem, never a result.
5. Capture the component log lines that matter (`ERROR|WARN` plus the exact error string you expect), not the whole log (`stack.logs` with `grep`).
6. At the end, leave the lab running in the customer's arrangement. `status` lists it until `teardown --yes`.
