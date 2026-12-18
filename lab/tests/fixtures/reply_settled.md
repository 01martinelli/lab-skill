<!-- Lint fixture, not for sending. Synthetic customer and names. -->

Hi Dana,

The drop processor at the end of your my-app-audit pipeline is discarding these events. Its condition keeps an event only when user.name matches one of your patterns, and the user in your sample line, batch_loader, matches none of them. I ran your pipeline with that line on Elasticsearch 9.5.6 three times and it was never indexed, then removed only the drop and it was indexed every time.

The [drop processor](https://www.elastic.co/docs/reference/ingest-processor/drop-processor) discards a document without raising an error. In our tests the bulk request still returned success and Elasticsearch logged nothing, so no component before it can report the loss.

To see which users are affected without losing data, replace the drop with an [append processor](https://www.elastic.co/docs/reference/ingest-processor/append-processor) that uses the same if condition.

{
  "append": {
    "field": "tags",
    "value": ["would_drop"],
    "if": "<the same if script from your drop processor>"
  }
}

After a few minutes, filter on the tag would_drop in Discover and look at the user.name values. Then add those users to the patterns, or tell me if the condition was meant to work the other way around. We sent the events straight to Elasticsearch in the test and not through Elastic Agent, so please try this on one pipeline first.

Best regards,
Sam
