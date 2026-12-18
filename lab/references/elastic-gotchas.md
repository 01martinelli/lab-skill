# Facts verified in labs (re-verify when the version changes)

Everything below was observed in an earlier lab on Elasticsearch, Kibana, Fleet Server, Elastic Agent and Logstash 9.5.4 (and Logstash 8.19.12 with plugin 8.19.1) on 2026-11-04.
Treat these as leads for the next lab, not as truths. A lab result is evidence about one version and one arrangement.
This file is shipped with the skill and is read-only for a lab: `remember` writes to the vault of your case workspace (`vault/lab-gotchas.md`, `vault/lab-index.jsonl`), never here. A finding reaches this file only through a reviewed change, worded as product behaviour with version and date, without case number or customer.

## Logstash `elastic_integration` filter
- Needs an Enterprise license (a trial license works in a lab).
- It runs the integration ingest pipelines inside Logstash. It cannot build a pipeline that holds an unsupported processor such as `enrich`.
  The log shows `failed to create ingest pipeline <name> from pipeline configuration` and `No processor type exists with name [enrich]`.
- A child pipeline that fails to build and is called with `ignore_missing_pipeline: true` is skipped silently. The event still leaves marked `[@metadata][target_ingest_pipeline] = _none`,
  so Elasticsearch does not run the default pipeline: the parent pipeline counts 0 executions in `_nodes/stats/ingest`, while `.fleet_final_pipeline-1` still runs.
- If the top-level (parent) pipeline fails to load, the event gets the tag `_ingest_pipeline_failure` and no `_none`: Elasticsearch runs the whole default pipeline.
- An explicit `pipeline =>` in the Logstash `elasticsearch` output wins over `_none`.
  A conditional swap (`if [@metadata][target_ingest_pipeline] == "_none" { mutate { replace => { "[@metadata][target_ingest_pipeline]" => "<pipeline>" } } }`) sends the pipeline only when the filter succeeded.
- Without the filter, a fixed `pipeline =>` in the output replaces the data stream default pipeline: documents arrive unparsed unless the output pipeline calls the parent itself.
- Plugin 8.19.x against Elasticsearch 9.2 or later cannot create pipelines (new `created_date_millis` and `modified_date_millis` fields).

## Fleet and ingest pipelines
- `logs-<pkg>.<ds>@custom` runs after the default pipeline and before the final pipeline, and is called with `ignore_missing_pipeline: true`.
- `index.final_pipeline` set in an `@custom` component template is overridden: `.fleet_agent_id_verification-1` is last in `composed_of` and sets `.fleet_final_pipeline-1`.
  `PUT _data_stream/<ds>/_settings` rejects `index.final_pipeline` ("Cannot set the following settings on a data stream").
- `POST _index_template/_simulate_index/<index>` shows the effective default and final pipelines.
- The Logstash `elasticsearch` filter sorts by `@timestamp:desc` by default. Against an index with no `@timestamp` it fails with the tag `_elasticsearch_lookup_failure`. Set `sort` explicitly.
- A Painless condition `ctx.a?.x == ctx.b?.y` is true when both sides are missing. Add a null check (`ctx.a?.x != null && ...`).

## Where to look first when a pipeline "does nothing"
1. `GET _nodes/stats/ingest?filter_path=nodes.*.ingest.pipelines.<name>` before and after sending: did it run on Elasticsearch at all?
2. The component that may run it elsewhere (Logstash, a Beat, Agent): its log for the exact error string.
3. `_simulate` by name and nested: proves the definition, not the live path.
