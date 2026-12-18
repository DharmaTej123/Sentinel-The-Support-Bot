# Observability Samples and an Agent-Failure Investigation

Sample CloudWatch metrics, OpenTelemetry traces and logs, and a worked incident for the
deployed GenWizard platform.

## 0. Read this first: what is real and what is invented

| Item | Status |
|---|---|
| Reviewer logic (`review_count` starts at 1, cap `max_retries = 2`, decision by substring "approve", forced store with " APPROVED." appended at the cap) | **Real.** Read from `agent_data_lineage/nodes/subgraph_node_reviewer.py` |
| Fail-open default to `store` for an unknown decision (`decision_node.py`) | **Real** |
| Log messages such as `Reviewer Response ...`, `Decision: regenerate , Review count: 1` | **Real** message formats from that file |
| `TokenTracker`, `DecisionLedger`, retry wrappers, semaphores, S3-backed editable prompts | **Real** in the repo |
| CloudWatch EMF metrics, OpenTelemetry spans, per-prompt-version dimension, DLQ and alarms | **Proposed.** Not in the repo. Describe as "the observability layer I'd add" |
| Every number, ID, timestamp, tenant, bucket, model ID and quota below | **Synthetic.** Illustrative, internally consistent, not measured |
| The incident itself | **Fictional.** It is built on a real weakness in the code |

Pricing used for cost: 3 USD per million input tokens and 15 USD per million output tokens. This is an
assumption for the arithmetic, not a quote. The model ID is a placeholder.

---

## 1. Telemetry design

**Correlation key.** Every log line, metric record and span carries `run_id`, `tenant_id`, `agent`,
`program`, `document_type` and the prompt version of each role (generator, reviewer, regenerator).

**Three signal types**
| Signal | Where it goes | Used for |
|---|---|---|
| Metrics (CloudWatch, written as Embedded Metric Format log lines) | CloudWatch Metrics | Alarms, dashboards, trends |
| Traces (OpenTelemetry, OTLP to the ADOT collector, then X-Ray or Tempo) | Trace backend | "Which step, in which run, was slow or wrong" |
| Logs (existing Python logger, shipped by the collector with trace context) | CloudWatch Logs | Raw evidence, such as the reviewer's text |

**Cardinality rule.** Metric dimensions are limited to `Tenant`, `Agent`, `PromptVersion` and `Environment`.
`run_id` and `program` go in logs and spans only. Putting them in metric dimensions creates millions of
metric streams and a large bill.

---

## 2. Sample CloudWatch data

### 2.1 Embedded Metric Format record (one per completed run)

Emitted by the worker as a single JSON log line. CloudWatch turns it into metrics automatically.
This is the degraded run from section 4 (program `CUSTUPD1`).

```json
{
  "_aws": {
    "Timestamp": 1793673766892,
    "CloudWatchMetrics": [
      {
        "Namespace": "GenWizard/Agents",
        "Dimensions": [["Tenant", "Agent", "PromptVersion"], ["Agent"]],
        "Metrics": [
          {"Name": "InputTokens", "Unit": "Count"},
          {"Name": "OutputTokens", "Unit": "Count"},
          {"Name": "EstimatedCostUSD", "Unit": "None"},
          {"Name": "RunDurationSeconds", "Unit": "Seconds"},
          {"Name": "ParagraphsReviewed", "Unit": "Count"},
          {"Name": "Regenerations", "Unit": "Count"},
          {"Name": "ReviewCapHits", "Unit": "Count"},
          {"Name": "LedgerCacheHits", "Unit": "Count"}
        ]
      }
    ]
  },
  "Tenant": "acme-bank",
  "Agent": "agent_data_lineage",
  "PromptVersion": "reviewer_dl@v8",
  "InputTokens": 30170,
  "OutputTokens": 7672,
  "EstimatedCostUSD": 0.2056,
  "RunDurationSeconds": 97.412,
  "ParagraphsReviewed": 6,
  "Regenerations": 6,
  "ReviewCapHits": 6,
  "LedgerCacheHits": 0,
  "run_id": "run_20261103_0e41a7",
  "trace_id": "9f2c6a1d0e8b47f3b5a4c7d2e1f06b38",
  "program": "CUSTUPD1",
  "status": "SUCCEEDED"
}
```

The healthy comparison run (`ACCTBAL2`, prompt `reviewer_dl@v7`) emitted: `InputTokens 20070`,
`OutputTokens 5672`, `EstimatedCostUSD 0.1453`, `RunDurationSeconds 69.804`, `ParagraphsReviewed 6`,
`Regenerations 1`, `ReviewCapHits 0`.

### 2.2 Custom metrics, hourly, `agent_data_lineage`, tenant `acme-bank`

Monday is the normal night. Tuesday is the incident night. The nightly batch is 1,800 programs.
Prompt `reviewer_dl@v8` went live on a subset of workers at about 01:30 UTC Tuesday and was fully rolled
back by 04:19.

| Hour (UTC) | Programs done | Bedrock calls | Tokens / program | USD / program | Regenerations / paragraph | Review cap hits | p95 run time (s) | Bedrock throttles |
|---|---|---|---|---|---|---|---|---|
| Mon 02-03 (baseline) | 196 | 3,861 | 27.9k | 0.157 | 0.31 | 0.4% | 118 | 3 |
| Tue 02-03 | 241 | 6,097 | 34.6k | 0.191 | 0.77 | 66.8% | 168 | 74 |
| Tue 03-04 | 236 | 5,970 | 34.5k | 0.190 | 0.77 | 67.0% | 171 | 203 |
| Tue 04-05 (fix at 04:12, restart done 04:19) | 224 | 5,107 | 29.5k | 0.165 | 0.42 | 16.3% | 138 | 39 |
| Tue 05-06 | 255 | 5,024 | 27.9k | 0.157 | 0.31 | 0.5% | 120 | 2 |

Split by the `PromptVersion` dimension, from 02:00 to 03:55:

| PromptVersion | Runs | Avg tokens / run | Avg USD / run | Regenerations / paragraph | Review cap hits |
|---|---|---|---|---|---|
| reviewer_dl@v7 | 158 | 27.9k | 0.157 | 0.31 | 0.4% |
| reviewer_dl@v8 | 319 | 37.8k | 0.206 | 1.00 | 100% |

### 2.3 AWS service metrics, 5-minute periods, 03:30 to 03:55 UTC on Tuesday

Bedrock invocation latency stays flat, which shows the provider was healthy. The rise in throttles shows
the workers were sending more requests than the account quota allows (assumed 100 requests per minute
for this model).

| Time | Bedrock Invocations | InvocationLatency p95 (ms) | InvocationThrottles | worker-llm CPU % | worker-llm memory % | SQS llm-jobs visible | DLQ visible |
|---|---|---|---|---|---|---|---|
| 03:30 | 509 | 6,240 | 14 | 24 | 54 | 1,352 | 0 |
| 03:35 | 521 | 6,310 | 19 | 26 | 54 | 1,331 | 0 |
| 03:40 | 514 | 6,180 | 22 | 25 | 55 | 1,309 | 0 |
| 03:45 | 528 | 6,290 | 37 | 27 | 55 | 1,288 | 0 |
| 03:50 | 531 | 6,330 | 58 | 27 | 55 | 1,266 | 4 |
| 03:55 | 526 | 6,260 | 61 | 26 | 56 | 1,245 | 9 |

Other services during the same window: API 5xx rate 0; MCP `query_rows` p95 44 ms (usual 41 ms); Neo4j
CPU 31%; no CodeDeploy deployment in the previous 24 hours.

### 2.4 Alarm definitions

```json
[
  {
    "AlarmName": "genwizard-prod-cost-per-program-anomaly-data-lineage",
    "Severity": "ticket",
    "Metrics": [
      {"Id": "cost", "Label": "avg cost", "ReturnData": true,
       "MetricStat": {"Metric": {"Namespace": "GenWizard/Agents", "MetricName": "EstimatedCostUSD",
                      "Dimensions": [{"Name": "Agent", "Value": "agent_data_lineage"}]},
                      "Period": 300, "Stat": "Average"}},
      {"Id": "band", "Expression": "ANOMALY_DETECTION_BAND(cost, 3)"}
    ],
    "ComparisonOperator": "GreaterThanUpperThreshold",
    "ThresholdMetricId": "band",
    "EvaluationPeriods": 4, "DatapointsToAlarm": 3
  },
  {
    "AlarmName": "genwizard-prod-review-cap-hit-rate-high",
    "Severity": "ticket",
    "Metrics": [
      {"Id": "caps", "ReturnData": false,
       "MetricStat": {"Metric": {"Namespace": "GenWizard/Agents", "MetricName": "ReviewCapHits"},
                      "Period": 300, "Stat": "Sum"}},
      {"Id": "paras", "ReturnData": false,
       "MetricStat": {"Metric": {"Namespace": "GenWizard/Agents", "MetricName": "ParagraphsReviewed"},
                      "Period": 300, "Stat": "Sum"}},
      {"Id": "rate", "Expression": "caps / paras", "ReturnData": true}
    ],
    "ComparisonOperator": "GreaterThanThreshold", "Threshold": 0.10,
    "EvaluationPeriods": 3, "DatapointsToAlarm": 3,
    "Note": "This alarm did NOT exist on the night of the incident. It was added afterwards."
  },
  {
    "AlarmName": "genwizard-prod-llm-jobs-dlq-not-empty",
    "Severity": "page",
    "Namespace": "AWS/SQS", "MetricName": "ApproximateNumberOfMessagesVisible",
    "Dimensions": [{"Name": "QueueName", "Value": "genwizard-prod-llm-jobs-dlq"}],
    "Statistic": "Maximum", "Period": 300,
    "ComparisonOperator": "GreaterThanThreshold", "Threshold": 0,
    "EvaluationPeriods": 1
  },
  {
    "AlarmName": "genwizard-prod-bedrock-throttles-high",
    "Severity": "warn",
    "Namespace": "AWS/Bedrock", "MetricName": "InvocationThrottles",
    "Statistic": "Sum", "Period": 300,
    "ComparisonOperator": "GreaterThanOrEqualToThreshold", "Threshold": 50,
    "EvaluationPeriods": 2, "DatapointsToAlarm": 2
  }
]
```

### 2.5 CloudWatch Logs Insights queries used later

Tokens and cost by agent:
```
fields @timestamp
| filter ispresent(Agent)
| stats count(*) as runs, avg(EstimatedCostUSD) as avg_cost, sum(InputTokens + OutputTokens) as tokens by Agent
| sort tokens desc
```

Split one agent by prompt version:
```
filter Agent = "agent_data_lineage"
| stats count(*) as runs,
        avg(EstimatedCostUSD) as avg_cost,
        sum(ReviewCapHits) / sum(ParagraphsReviewed) as cap_rate
  by PromptVersion
```

---

## 3. Sample OpenTelemetry data

### 3.1 Resource attributes (identical on every signal from one worker task)

```json
{
  "service.name": "genwizard-worker-llm",
  "service.version": "1.0.1",
  "service.instance.id": "ecs-task-8f3a21c7d94b",
  "deployment.environment": "prod",
  "cloud.provider": "aws",
  "cloud.platform": "aws_ecs",
  "cloud.region": "us-east-1",
  "aws.ecs.cluster.name": "genwizard-prod",
  "aws.ecs.task.id": "8f3a21c7d94b4e5aa1c0f2b7d3e69a14"
}
```

### 3.2 Trace waterfall: healthy run (prompt `reviewer_dl@v7`)

`trace_id 3b9d1e7a4c5f4b2e8a60d1f7c92e4a15`, program `ACCTBAL2`, started 02:41:07.112 UTC, total 69.8 s.

| Offset (s) | Duration (s) | Span | Notes |
|---|---|---|---|
| 0.000 | 69.804 | `agent.run` (root) | 6 paragraphs, 1 regeneration, 0 cap hits |
| 0.006 | 1.868 | `node.CodeExtractorNode` | MCP `llm_extract` 1.78 s |
| 1.874 | 0.287 | `node.CodeChunkingNode` | 3 chunks |
| 2.161 | 18.379 | `node.ProcessingNode` | 3 Bedrock calls, about 6 s each |
| 20.540 | 7.363 | `node.ConsolidationNode` | 1 Bedrock call |
| 27.903 | 37.9 | `subgraph.review` | 6 paragraphs |
| 27.910 | 3.84 | paragraph 1 `generator` | Bedrock: 640 in, 410 out |
| 31.752 | 1.51 | paragraph 1 `reviewer` | 910 in, 62 out. Text: "APPROVE - ..." Decision: store |
| ... | 5.4 each | paragraphs 2 to 5 and 6, same pattern | One paragraph (3) regenerated once |
| 65.8 | 4.0 | `node.AddToGraphDBNode` | MCP `dl_llm_insert` 3.9 s |

### 3.3 Trace waterfall: degraded run (prompt `reviewer_dl@v8`)

`trace_id 9f2c6a1d0e8b47f3b5a4c7d2e1f06b38`, program `CUSTUPD1`, started 02:41:09.480 UTC, total 97.4 s.
The program is the same size as `ACCTBAL2`. Everything before the review stage is identical.

| Offset (s) | Duration (s) | Span | Notes |
|---|---|---|---|
| 0.000 | 97.412 | `agent.run` (root) | 6 paragraphs, **6 regenerations, 6 cap hits** |
| 0.006 | 1.868 | `node.CodeExtractorNode` | same as healthy |
| 1.874 | 0.287 | `node.CodeChunkingNode` | same |
| 2.161 | 18.379 | `node.ProcessingNode` | same |
| 20.540 | 7.363 | `node.ConsolidationNode` | same |
| 27.903 | 65.4 | `subgraph.review` | 6 paragraphs at about 10.9 s |
| 27.910 | 3.84 | paragraph 1 `generator` | 640 in, 410 out |
| 31.752 | 1.51 | paragraph 1 `reviewer` round 1 | 910 in, **34 out**. Text is JSON. `review.decision = regenerate` |
| 33.265 | 4.02 | paragraph 1 `regenerator` | 1,090 in, 402 out. Nothing was wrong, so this rewrites good output |
| 37.290 | 1.47 | paragraph 1 `reviewer` round 2 | 930 in, 36 out. Cap reached, **forced store** |
| ... | 10.9 each | paragraphs 2 to 6, same pattern | |
| 93.3 | 4.1 | `node.AddToGraphDBNode` | |

Differences that matter: reviewer output drops from about 62 tokens to 34, every paragraph gets a
regeneration, and every paragraph ends in a forced approval.

### 3.4 OTLP spans (JSON) for the degraded trace

Three representative spans. Attribute names starting `gen_ai.` follow the OpenTelemetry GenAI semantic
conventions. Those conventions are still marked experimental and some names have changed between
versions, so check them against the version you install.

```json
{
  "resourceSpans": [
    {
      "resource": { "attributes": [
        {"key": "service.name", "value": {"stringValue": "genwizard-worker-llm"}},
        {"key": "service.version", "value": {"stringValue": "1.0.1"}},
        {"key": "deployment.environment", "value": {"stringValue": "prod"}},
        {"key": "aws.ecs.task.id", "value": {"stringValue": "8f3a21c7d94b4e5aa1c0f2b7d3e69a14"}}
      ]},
      "scopeSpans": [
        {
          "scope": {"name": "genwizard.langgraph", "version": "1.0.1"},
          "spans": [
            {
              "traceId": "9f2c6a1d0e8b47f3b5a4c7d2e1f06b38",
              "spanId": "a1f4c2d6e8b03579",
              "name": "agent.run",
              "kind": 1,
              "startTimeUnixNano": "1793673669480000000",
              "endTimeUnixNano": "1793673766892000000",
              "attributes": [
                {"key": "genwizard.run_id", "value": {"stringValue": "run_20261103_0e41a7"}},
                {"key": "genwizard.tenant_id", "value": {"stringValue": "acme-bank"}},
                {"key": "genwizard.agent", "value": {"stringValue": "agent_data_lineage"}},
                {"key": "genwizard.program", "value": {"stringValue": "CUSTUPD1"}},
                {"key": "genwizard.document_type", "value": {"stringValue": "DATA_LINEAGE"}},
                {"key": "genwizard.prompt.reviewer", "value": {"stringValue": "reviewer_dl@v8"}},
                {"key": "genwizard.prompt.reviewer.s3_version_id", "value": {"stringValue": "Zr7Wm1pXo4EaB6cQhT2yKdNv9LsGf3Uj"}},
                {"key": "genwizard.paragraphs_reviewed", "value": {"intValue": "6"}},
                {"key": "genwizard.regenerations", "value": {"intValue": "6"}},
                {"key": "genwizard.review_cap_hits", "value": {"intValue": "6"}},
                {"key": "genwizard.tokens.input", "value": {"intValue": "30170"}},
                {"key": "genwizard.tokens.output", "value": {"intValue": "7672"}},
                {"key": "genwizard.cost_usd_estimate", "value": {"doubleValue": 0.2056}}
              ],
              "status": {"code": 1}
            },
            {
              "traceId": "9f2c6a1d0e8b47f3b5a4c7d2e1f06b38",
              "spanId": "5d2e9b7c1a04f836",
              "parentSpanId": "e07a4d9c3b61f258",
              "name": "node.ReviewerNode",
              "kind": 1,
              "startTimeUnixNano": "1793673701232000000",
              "endTimeUnixNano": "1793673702742000000",
              "attributes": [
                {"key": "genwizard.paragraph", "value": {"stringValue": "2000-UPDATE-BALANCE"}},
                {"key": "genwizard.review.round", "value": {"intValue": "1"}},
                {"key": "genwizard.review.max_rounds", "value": {"intValue": "2"}},
                {"key": "genwizard.review.approve_marker_found", "value": {"boolValue": false}},
                {"key": "genwizard.review.decision", "value": {"stringValue": "regenerate"}},
                {"key": "genwizard.review.response_preview", "value": {"stringValue": "{\"verdict\":\"PASS\",\"issues\":[]}"}}
              ],
              "events": [
                {
                  "timeUnixNano": "1793673702741000000",
                  "name": "review.decision",
                  "attributes": [
                    {"key": "decision", "value": {"stringValue": "regenerate"}},
                    {"key": "reason", "value": {"stringValue": "approve marker not found in reviewer response"}}
                  ]
                }
              ],
              "status": {"code": 1}
            },
            {
              "traceId": "9f2c6a1d0e8b47f3b5a4c7d2e1f06b38",
              "spanId": "c83b1f6a92e5d704",
              "parentSpanId": "5d2e9b7c1a04f836",
              "name": "chat us.anthropic.claude-sonnet-4-20250514-v1:0",
              "kind": 3,
              "startTimeUnixNano": "1793673701240000000",
              "endTimeUnixNano": "1793673702700000000",
              "attributes": [
                {"key": "gen_ai.system", "value": {"stringValue": "aws.bedrock"}},
                {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                {"key": "gen_ai.request.model", "value": {"stringValue": "us.anthropic.claude-sonnet-4-20250514-v1:0"}},
                {"key": "gen_ai.request.temperature", "value": {"doubleValue": 0.1}},
                {"key": "gen_ai.request.max_tokens", "value": {"intValue": "2048"}},
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "910"}},
                {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "34"}},
                {"key": "gen_ai.response.finish_reasons", "value": {"arrayValue": {"values": [{"stringValue": "end_turn"}]}}},
                {"key": "genwizard.attempt", "value": {"intValue": "1"}},
                {"key": "genwizard.semaphore_wait_ms", "value": {"intValue": "212"}}
              ],
              "status": {"code": 1}
            }
          ]
        }
      ]
    }
  ]
}
```

### 3.5 OpenTelemetry log records (one JSON object per line)

Field names follow the OpenTelemetry log data model. The `Body` text uses the real message formats from
`subgraph_node_reviewer.py`; the existing logger output is shipped by the collector with the trace
context attached. Severity numbers: DEBUG 5, INFO 9, WARN 13, ERROR 17.

```json
{"Timestamp":"2026-11-03T02:41:09.481Z","SeverityText":"INFO","SeverityNumber":9,"Body":"agent run started","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"a1f4c2d6e8b03579","Resource":{"service.name":"genwizard-worker-llm","service.version":"1.0.1","service.instance.id":"ecs-task-8f3a21c7d94b"},"Attributes":{"genwizard.run_id":"run_20261103_0e41a7","genwizard.tenant_id":"acme-bank","genwizard.agent":"agent_data_lineage","genwizard.program":"CUSTUPD1","genwizard.prompt.generator":"gen_dl@v3","genwizard.prompt.reviewer":"reviewer_dl@v8","genwizard.prompt.regenerator":"regen_dl@v3"}}
{"Timestamp":"2026-11-03T02:41:11.281Z","SeverityText":"INFO","SeverityNumber":9,"Body":"MCP tool call completed","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"b2c5d1e7f9a40386","Attributes":{"mcp.tool":"llm_extract","mcp.duration_ms":1780,"genwizard.run_id":"run_20261103_0e41a7"}}
{"Timestamp":"2026-11-03T02:41:41.233Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Reviewer started for: CUSTUPD1 - 2000-UPDATE-BALANCE","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"5d2e9b7c1a04f836","Attributes":{"genwizard.run_id":"run_20261103_0e41a7"}}
{"Timestamp":"2026-11-03T02:41:41.234Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Current review_count: 1 / 2","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"5d2e9b7c1a04f836","Attributes":{"genwizard.run_id":"run_20261103_0e41a7"}}
{"Timestamp":"2026-11-03T02:41:42.741Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Reviewer Response CUSTUPD1 , 2000-UPDATE-BALANCE :{\"verdict\":\"PASS\",\"issues\":[]}","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"5d2e9b7c1a04f836","Attributes":{"genwizard.run_id":"run_20261103_0e41a7"}}
{"Timestamp":"2026-11-03T02:41:42.742Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Decision: regenerate , Review count: 1","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"5d2e9b7c1a04f836","Attributes":{"genwizard.run_id":"run_20261103_0e41a7","genwizard.prompt.reviewer":"reviewer_dl@v8"}}
{"Timestamp":"2026-11-03T02:41:46.768Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Current review_count: 2 / 2","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"7a1d3f9b5c2e8046","Attributes":{"genwizard.run_id":"run_20261103_0e41a7"}}
{"Timestamp":"2026-11-03T02:41:48.237Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Decision: store , Review count: 2","TraceId":"9f2c6a1d0e8b47f3b5a4c7d2e1f06b38","SpanId":"7a1d3f9b5c2e8046","Attributes":{"genwizard.run_id":"run_20261103_0e41a7","genwizard.prompt.reviewer":"reviewer_dl@v8"}}
{"Timestamp":"2026-11-03T02:41:40.373Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Reviewer Response ACCTBAL2 , 1000-INIT-ACCOUNT :APPROVE - lineage entries match the source paragraph.","TraceId":"3b9d1e7a4c5f4b2e8a60d1f7c92e4a15","SpanId":"6e3c2a8d1f7b5904","Attributes":{"genwizard.run_id":"run_20261103_0d9f12","genwizard.prompt.reviewer":"reviewer_dl@v7"}}
{"Timestamp":"2026-11-03T02:41:40.374Z","SeverityText":"INFO","SeverityNumber":9,"Body":"Content approved by reviewer.","TraceId":"3b9d1e7a4c5f4b2e8a60d1f7c92e4a15","SpanId":"6e3c2a8d1f7b5904","Attributes":{"genwizard.run_id":"run_20261103_0d9f12"}}
{"Timestamp":"2026-11-03T03:47:18.640Z","SeverityText":"WARN","SeverityNumber":13,"Body":"Bedrock invocation throttled, retrying with backoff","TraceId":"d41a7e92b6c84f10a39e5c07b8d2f614","SpanId":"f19b6d3a8c2e4075","Attributes":{"error.type":"ThrottlingException","retry.attempt":2,"retry.wait_ms":2000,"genwizard.program":"PAYRLL07","genwizard.run_id":"run_20261103_0f2b88"}}
{"Timestamp":"2026-11-03T03:49:52.117Z","SeverityText":"ERROR","SeverityNumber":17,"Body":"Bedrock invocation failed after retries; job returned to queue","TraceId":"d41a7e92b6c84f10a39e5c07b8d2f614","SpanId":"f19b6d3a8c2e4075","Attributes":{"error.type":"ThrottlingException","retry.attempts":3,"sqs.receive_count":3,"genwizard.program":"PAYRLL07","genwizard.run_id":"run_20261103_0f2b88"}}
```

---

## 4. Incident: silent quality and cost regression in the data-lineage agent

### 4.1 Summary

On the night of 2026-11-03 the nightly batch for tenant `acme-bank` (1,800 programs, data lineage)
showed rising cost, Bedrock throttling and nine jobs in the dead-letter queue. No agent crashed. The
cause was an edited reviewer prompt that changed the reply format, combined with a substring check in the
reviewer node. Every paragraph on affected workers was regenerated for no reason and then force-approved.

### 4.2 Impact

| Area | Effect |
|---|---|
| Programs affected | 371 programs processed with `reviewer_dl@v8` before rollback |
| Output quality | In an SME sample of 25 affected artifacts, 4 had at least one changed lineage edge compared with a clean rerun. The SME judged 2 of those 4 wrong |
| Cost | Extra tokens about 18 USD (371 x 0.049). Reprocessing about 58 USD (371 x 0.157). Small money, real quality risk |
| Operations | 9 jobs in the DLQ, 1 page, batch finished about 2 hours late |
| Customer | No deliverable had been sent yet. The batch output is reviewed by the client the next morning |

### 4.3 Timeline (UTC)

| Time | Event |
|---|---|
| Mon 11-02 16:41 | An admin saves a new `reviewer_data_lineage.md` through `POST /prompts`. S3 version `Zr7W...`, labelled `reviewer_dl@v8`. Reason: make the reviewer return JSON for a new dashboard. No deployment and no evaluation run |
| Tue 11-03 01:30 | Autoscaling grows `worker-llm` from 6 to 12 tasks for the nightly batch. The 8 new tasks load prompts fresh and get v8. The 4 older tasks keep v7 cached in memory. The fleet is now mixed |
| 02:00 | Batch starts. 1,800 jobs enter the `llm-jobs` queue |
| 02:40 | `cost-per-program-anomaly-data-lineage` fires. It is ticket severity, goes to a Slack channel, and is read as "batch night, expected" |
| 03:47 | `bedrock-throttles-high` fires (warn) |
| 03:51 | `llm-jobs-dlq-not-empty` fires (page). On-call starts investigating |
| 04:12 | Root cause confirmed. Prompt rolled back in S3 |
| 04:19 | Rolling restart of `worker-llm` finishes. All tasks now on v7 |
| 04:35 | Metrics back to baseline |
| 05:30 to 07:58 | Affected programs and the 9 DLQ jobs reprocessed |

### 4.4 Investigation, step by step

**Step 1. Is it the platform or one agent? (03:55)**
The DLQ page points at job failures. First check the shared infrastructure.

- API 5xx rate: 0.
- ECS `worker-llm`: CPU 26%, memory 56%, no task restarts.
- MCP `query_rows` p95 44 ms against a usual 41 ms. Neo4j CPU 31%.
- Bedrock `InvocationLatency` p95 about 6.3 s, flat for the last hour.
- No CodeDeploy deployment in 24 hours.

Conclusion: the platform is healthy. The provider is not slow. Failures are `ThrottlingException`.

**Step 2. Why are we throttled? (04:00)**
Throttles mean we are sending more requests than the quota. Compare with Monday.

- Monday 02:00 to 03:00: 3,861 Bedrock calls, about 64 per minute, 3 throttles.
- Tuesday 02:00 to 03:00: 6,097 calls, about 102 per minute, 74 throttles.

Throttling is a symptom, not the cause. The batch has the same 1,800 programs of similar size, and a
tenant mix identical to Monday. So the question becomes: why does each program need more calls?
(The extra tasks from autoscaling raise concurrency, but concurrency is capped by the per-task
semaphore, so that alone would not raise calls per program.)

**Step 3. Which agent? (04:02)**
```
fields @timestamp
| filter ispresent(Agent)
| stats count(*) as runs, avg(EstimatedCostUSD) as avg_cost, sum(InputTokens + OutputTokens) as tokens by Agent
| sort tokens desc
```

| Agent | Runs | Avg cost (USD) | Tokens | vs yesterday |
|---|---|---|---|---|
| agent_data_lineage | 477 | 0.190 | 16.5M | **+21% cost per run** |
| agent_dis_document_generation | 38 | 0.412 | 2.1M | flat |
| agent_dis_program_level_br | 21 | 0.298 | 1.0M | flat |

Only `agent_data_lineage` moved. Other agents in the same fleet are unchanged, which rules out the
model, the provider, `common/` code and the shared infrastructure.

**Step 4. Is it all runs of that agent, or some? (04:04)**
The average cost rose by only 21%, which is too small if every run were affected. That suggests a mix.
Split by the prompt-version dimension.

```
filter Agent = "agent_data_lineage"
| stats count(*) as runs, avg(EstimatedCostUSD) as avg_cost, sum(ReviewCapHits)/sum(ParagraphsReviewed) as cap_rate by PromptVersion
```

| PromptVersion | Runs | Avg cost | Cap rate |
|---|---|---|---|
| reviewer_dl@v7 | 158 | 0.157 | 0.004 |
| reviewer_dl@v8 | 319 | 0.206 | **1.000** |

Two findings: a second prompt version exists in the fleet, and for v8 every single paragraph hit the
review cap. A cap rate of exactly 100% is not noise.

**Step 5. What is a "cap hit"? Open a trace. (04:07)**
Filter for a v8 run and open it (trace `9f2c6a1d...`, section 3.3). Every paragraph shows:
reviewer round 1 → `regenerate` → regenerator → reviewer round 2 → forced `store`. The reviewer output
is 34 tokens, where the healthy trace shows about 62. The span attribute
`genwizard.review.approve_marker_found = false` is set on round 1 of every paragraph.

**Step 6. Why does a good paragraph not get approved? (04:09)**
Read the reviewer's raw reply from the log line (these are the existing log lines, now correlated by `TraceId`):

```
Reviewer Response CUSTUPD1 , 2000-UPDATE-BALANCE :{"verdict":"PASS","issues":[]}
Decision: regenerate , Review count: 1
```

The reviewer said PASS in JSON. The v7 prompt produced text like "APPROVE - lineage entries match...".
Reading `subgraph_node_reviewer.py`:

```python
if review_count >= max_retries:
    if "APPROVE".lower() not in reviewer_response.lower():
        reviewer_response += " APPROVED.\n"
    decision = "store"
elif "APPROVE".lower() in reviewer_response.lower():
    decision = "store"
else:
    decision = "regenerate"
```

The node looks for the substring "approve". The JSON reply does not contain it, so round 1 always sends
the paragraph to the regenerator. On round 2 the cap forces a store and appends " APPROVED." to the
reviewer text. Result: two extra Bedrock calls per paragraph, a rewrite of output that was already
correct, and a review record that claims an approval the reviewer never gave.

**Step 7. What changed? (04:11)**
```
aws s3api list-object-versions --bucket genwizard-prod-config \
  --prefix prompts/reviewer_data_lineage.md \
  --query 'Versions[].{VersionId:VersionId,LastModified:LastModified,IsLatest:IsLatest}'
```
```
[
  {"VersionId": "Zr7Wm1pXo4EaB6cQhT2yKdNv9LsGf3Uj", "LastModified": "2026-11-02T16:41:22+00:00", "IsLatest": true},
  {"VersionId": "q3Hk9xT1mZ_2LdPaVb8cYwNn0RfUe5Js", "LastModified": "2026-10-21T09:14:05+00:00", "IsLatest": false}
]
```
The prompt was edited at 16:41 on Monday, matching the `genwizard.prompt.reviewer.s3_version_id` on the
bad traces. It only took effect on workers that started after the edit, which explains why only part of
the fleet was affected and why the average cost looked like a modest rise.

**Step 8. Why did this cause throttling and DLQ jobs?**
v8 runs make 28 Bedrock calls per program against 19.7 for v7. With 8 of 12 tasks on v8, the fleet sent
about 102 calls per minute against an assumed quota of 100. Bursts hit the limit, the 3-attempt retry
wrapper gave up on some calls, and SQS moved jobs to the DLQ after the third receive. Nine jobs ended
there. The throttle alarm was a downstream effect of the prompt change.

**Root cause (one sentence):** a runtime prompt edit changed the reviewer's reply format, and the
reviewer node decides approval by searching for the substring "approve", so every paragraph was
regenerated unnecessarily and then force-approved at the cap.

### 4.5 Fix

**Immediate (04:12 to 04:35), restores service**
1. Restore the previous prompt version by copying the old S3 version over the current one:
   ```
   aws s3api copy-object --bucket genwizard-prod-config \
     --key prompts/reviewer_data_lineage.md \
     --copy-source "genwizard-prod-config/prompts/reviewer_data_lineage.md?versionId=q3Hk9xT1mZ_2LdPaVb8cYwNn0RfUe5Js"
   ```
2. Restart workers so every task reloads prompts (each process caches its own copy):
   ```
   aws ecs update-service --cluster genwizard-prod --service worker-llm --force-new-deployment
   ```
   In-flight jobs are safe: unfinished messages become visible again after the visibility timeout and
   graph writes are idempotent.
3. Verify against the baseline: cap-hit rate 16% in the 04:00 hour (partial), 0.5% by 05:00; cost per
   program 0.157 USD; Bedrock throttles 2 per hour; DLQ stops growing.

**Data repair (05:30 to 07:58)**
1. List affected work: `PromptVersion = "reviewer_dl@v8"` gives 371 programs, plus the 9 DLQ jobs.
2. Requeue them with a throttled consumer so the rerun does not breach the Bedrock quota. Writes use
   MERGE keyed by program and document type, so reruns overwrite and do not duplicate nodes.
3. Spot-check with an SME on 10 of the reprocessed artifacts.

**Permanent fixes (follow-up work)**

| # | Change | Why |
|---|---|---|
| 1 | Parse the reviewer reply as structured output (a verdict enum) and fail closed when parsing fails | Removes the string-match dependency |
| 2 | When the cap is hit, mark the artifact `needs_human_review` and emit a metric. Stop appending " APPROVED." | A forced approval must not look like a real one |
| 3 | Pin a reply-format contract in the prompt file header and test it | Prompt authors can see what the code expects |
| 4 | Route prompt edits through a PR with an evaluation run, or a canary on 10% of runs | Runtime-editable prompts are useful but bypassed every gate |
| 5 | Tag every prompt with a version and publish it on logs, spans and metric dimensions | This is what let us split the fleet in minutes |
| 6 | Alarm on `ReviewCapHits / ParagraphsReviewed > 10%` and make cost anomalies page-level during batch windows | The cost alarm fired 71 minutes before anyone looked |
| 7 | Re-check prompt versions on a short timer, or on each job start | One consistent fleet, no mixed behaviour |
| 8 | Unit tests for the reviewer parser using both old and new reply formats | Regression guard |

Sketch of fix 1 and 2 (illustrative, not the repo code):

```python
class ReviewVerdict(BaseModel):
    verdict: Literal["PASS", "REVISE"]
    issues: list[str] = []

def decide(review_count: int, max_rounds: int, raw: str) -> tuple[str, str]:
    try:
        parsed = ReviewVerdict.model_validate_json(raw)
    except ValidationError:
        metrics.increment("ReviewerParseFailures")
        raise ReviewerFormatError(raw[:200])      # fail closed, visible, alertable
    if parsed.verdict == "PASS":
        return "store", "approved"
    if review_count >= max_rounds:
        metrics.increment("ReviewCapHits")
        return "store", "needs_human_review"      # honest status, not a fake approval
    return "regenerate", "revise"
```

### 4.6 A second weakness this exposed

The substring test also works in the wrong direction. A reviewer reply such as "Not approved: field
CUST-BAL is missing" contains "approve" and would be treated as approval at any round. The same
substring logic is a false-approval risk in the current code, not only a false-rejection one. The
structured verdict fix removes both.

### 4.7 Lessons for the postmortem

1. Quality failures here were silent. The signals that worked were cost per program, calls per program
   and the review cap rate, not error counts.
2. A dimension for prompt version turned a multi-hour hunt into a two-query split.
3. Traces answer "which step", logs answer "what did the model say". Both were needed.
4. The throttle and DLQ alarms were downstream symptoms. Treating them as the cause would have led to
   raising quotas, which would have hidden the problem and kept the bad output.
5. Editing prompts at runtime is a feature for speed and a risk for control. Give it the same gate as
   a code change, or limit its blast radius with canaries.

---

## 5. How to use this in an interview

**60-second version of the story**
"Our nightly lineage batch started throttling on Bedrock and a few jobs landed in the dead-letter queue.
Nothing had crashed. I checked the platform first and ruled it out: no errors, normal latency, no deploy.
Then I compared cost by agent and only the data-lineage agent had moved. Splitting that agent by prompt
version showed a second reviewer prompt version in the fleet with a 100% review-cap rate. A trace showed
every paragraph being regenerated and force-approved. The reviewer had started answering in JSON, and the
node approves by searching for the word 'approve'. We restored the old prompt version in S3, restarted the
workers, reprocessed 371 programs, and then replaced the string match with a structured verdict, added an
alarm on cap-hit rate, and put prompt edits behind an evaluation gate."

**Be ready to say**
- The instrumentation (EMF metrics, OpenTelemetry spans, prompt-version dimension, DLQ alarms) is what I'd
  build for production. The repo today has logging, `TokenTracker` and the review loop.
- The incident is a constructed scenario built on a real code weakness. Say "here is how I'd handle it",
  or "a scenario I worked through", unless you genuinely lived something similar.
- Dollar figures, model ID, quota and timings are illustrative.
