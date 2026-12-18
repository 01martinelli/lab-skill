<!-- Lint fixture, not for sending. Synthetic customer and names. -->

Hi Dana,

I could not make the events disappear in our test yet. I loaded the pipeline you sent on Elasticsearch 9.5.6 and sent your sample line through it five times, and it was indexed every time with no error. That does not clear the pipeline. It means our test still differs from your cluster in something that matters.

Two things would close that gap. The first is one raw line from an event that is missing, because the line you sent is one that works. The second is the ingest section of the [node stats API](https://www.elastic.co/docs/api/elasticsearch/operation/operation-nodes-stats), taken twice about a minute apart while events are being lost.

GET _nodes/stats/ingest?filter_path=nodes.*.ingest.pipelines

In both outputs, look at the count value under my-app-audit. If it goes up while the number of documents in the data stream does not, the pipeline is receiving the events and discarding them, and I will know where to look next. If it stays flat, the events are not reaching that pipeline and we should look at the Agent side instead.

Please also confirm the exact Elasticsearch version, since I assumed 9.5.6 from your first message.

Best regards,
Sam
