# System Design: GenWizard Mainframe Agentic, Deployed and Serving Customers

A plausible production design. It extends what the repository already has toward a
multi-client production service. AWS is the reference cloud because the repo already uses
Bedrock, Cognito, S3 and ECR. Azure and GCP equivalents are listed at the end.

**How to read the tags**
- **[EXISTS]** present in the repository.
- **[PROPOSED]** what I'd add for production. Say "I'd add" or "the target design is", not "we have".
- Every number in section 11 is an illustrative assumption, not a measurement.

---

## 1. Requirements the design must meet

**Functional**
- Clients upload mainframe source (ZIP) and run discovery and forward-engineering agents.
- Clients ask questions in a chat UI and get answers grounded in the knowledge graph.
- Human approvals (architect, product owner) gate the forward-engineering pipeline.

**Non-functional**

| Concern | Target (assumed) |
|---|---|
| Runs | Long: minutes to hours per batch, so asynchronous |
| Chat latency | First answer in under 10 s for tool queries, under 20 s for text-to-Cypher |
| Availability | 99.5% for API and chat, batch tolerates restarts |
| Isolation | One client's code and graph never visible to another |
| Data residency | Source code stays in the client's chosen region and the private network |
| Auditability | Every artifact traceable to a run, model, prompt version and approver |
| Cost | Visible per client and per agent, with budgets and alarms |

---

## 2. Architecture overview

![diagram](see the Mermaid artifact "Deployed System Design (AWS reference)")

Request paths:
1. **Run an agent:** UI, then API, then queue, then worker, then MCP, then Neo4j. Results go to S3 and the graph.
2. **Chat question:** UI, then chat service, then MCP (read-only), then Neo4j. Bedrock writes the answer.
3. **Approval:** UI, then API, then Neo4j `ApprovalRequest` node. The coordinator reads it on its next pass.

---

## 3. Components, and why each was chosen

### 3.1 Edge and identity

| Piece | What it does | Why this choice | Alternative |
|---|---|---|---|
| **Route 53 + CloudFront** | DNS and CDN | Caches the static UI near users, terminates TLS, one entry point | Azure Front Door, Cloud CDN |
| **ConvUI on S3 + CloudFront** | Serves the React/Vite build | A static SPA needs no server. Cheaper and more resilient than running nginx in a container. The existing nginx image **[EXISTS]** remains a fallback for non-AWS clouds | nginx container on ECS |
| **AWS WAF** | Blocks bad traffic, rate limits per client IP/key | Protects an expensive LLM-backed API from abuse, which would also cost money | Cloud Armor, Azure WAF |
| **Cognito** **[EXISTS]** | OAuth2 login, JWT, groups for roles | Already in the code (`/auth/callback`). Groups map to roles such as Architect and ProductOwner used by the approval gates **[EXISTS]** | Entra ID, Okta |
| **ALB** | Routes by path to API and chat services | Layer-7 routing, health checks, native ECS integration, JWT validation rules | API Gateway |

Why ALB and not API Gateway: requests are few but large (ZIP uploads) and long; API Gateway has
payload and timeout limits that fight this. Uploads should go straight to S3 via presigned URL **[PROPOSED]**.

### 3.2 Compute

| Piece | Role | Why |
|---|---|---|
| **ECS on Fargate, API service** | FastAPI app. Validates input, creates a run record, returns `run_id`, serves status and results | Containers already exist **[EXISTS]**. Fargate removes node management for a small team. Autoscale on CPU and request count |
| **ECS Fargate, chat analyzer service** | Runs the conversational LangGraph (`agent_dis_analyzer`) | Separate from batch so a heavy batch can never slow chat. Its IAM role and DB user are **read-only** |
| **ECS Fargate, MCP DB service** | The FastMCP server (`mcp-database-services`) **[EXISTS]** | The only component that holds database credentials. Internal-only, token authenticated, scaled independently |
| **SQS queues** | `llm-jobs`, `cpu-jobs`, plus a dead-letter queue | Decouples request from execution so a crash or deploy never loses a job. Visibility timeout gives retries. DLQ captures poison jobs for review. Queue depth is the autoscaling signal |
| **LLM worker pool** | Runs LangGraph agents that call Bedrock | I/O bound, so many concurrent runs per task. A semaphore caps concurrent model calls to stay under rate limits **[EXISTS pattern]** |
| **CPU worker pool** | Java 21 compilation, Semgrep, PMD, Gitleaks, Snyk, OWASP, equivalence comparisons | CPU and disk heavy and needs extra tooling in the image **[EXISTS: tools in the hardening agent]**. Separate pool means different size, image and scaling |

Why two worker pools: the profiles differ. LLM jobs wait on the network and need little CPU. Scanner jobs
saturate CPU. Mixing them wastes money or causes starvation.

Why not Lambda: runs last minutes to hours, bundles JDK and scanners, and hold open LangGraph state. Fargate fits better.

Why not EKS: it is the right answer at larger scale or if the client already runs Kubernetes. For a
small team the operational cost isn't justified yet. State this trade-off openly.

**Orchestration across agents.** The External Coordinator **[EXISTS]** stays a deterministic LangGraph
that decides the next agent from graph state. It enqueues the next job rather than calling it directly.
If the pipeline needs visual retries and long waits for human approval at scale, AWS Step Functions is a
reasonable wrapper **[PROPOSED, optional]**.

### 3.3 Data tier

| Piece | Holds | Why |
|---|---|---|
| **Neo4j** (managed AuraDB on AWS, or self-managed in the VPC for strict clients) | Knowledge graph, `Document.embedding` vector index (1024 dims, cosine), `ApprovalRequest`, `ExecutionPlan`, `GoldenRecord` | The domain is relationships, and vectors sit beside the entities so a similarity hit expands along edges in one query **[EXISTS]**. Managed service gives backups and patching. Self-managed when the client forbids SaaS |
| **Per-tenant Neo4j database** | Isolation | The code already takes a graph/database name (`GRAPH_NAME`) **[EXISTS]**. One database per client gives hard isolation and easy deletion at contract end |
| **RDS PostgreSQL** | Run registry (run id, client, agent, status, timings), usage and cost rows, audit log. Also the target database for DB2-equivalence checks | Operational metadata needs transactions and reporting joins, not graph traversal. The repo already uses Postgres (`psycopg2`) for equivalence **[EXISTS]** |
| **ElastiCache Redis** | LangGraph checkpoints and the `DecisionLedger` cache | Redis is already in the stack **[EXISTS]**. A shared checkpointer replaces in-process `MemorySaver` **[PROPOSED]**, which is required once there is more than one replica |
| **S3** | Uploaded ZIPs, generated artifacts (Excel, ZIP, HTML wiki), prompts, `agents_configuration.json`, `agents_onboarded.yaml` | The code already reads and writes these through `BUCKET_SOURCE=AWS` **[EXISTS]**. Per-tenant prefixes, SSE-KMS keys per tenant, versioning for prompt rollback, lifecycle rules for retention |

Why keep run metadata out of Neo4j: dashboards, billing and audit queries are tabular. Putting them in
the graph would mix operational noise into the knowledge model that agents rely on.

### 3.4 Model access

| Piece | Why |
|---|---|
| **Amazon Bedrock (Claude, plus an embedding model) through a VPC endpoint** | Code never leaves the AWS network, no public egress for prompts **[EXISTS: `AWSLLM` uses ChatBedrock]**. Billing and quotas in the same account. The provider factory lets a client choose Azure OpenAI or Vertex instead **[EXISTS]** |
| **Quota management** | Request increases ahead of onboarding. Use cross-region inference or provisioned throughput for predictable batch windows **[PROPOSED]** |
| **Guardrails** | Optional Bedrock Guardrails for PII filtering on chat answers **[PROPOSED]** |
| **Model pinning** | Pin model IDs and test a new version in staging before switching, because behaviour differs between versions |

### 3.5 Secrets and configuration

- **Secrets Manager + KMS:** database credentials, MCP tokens, provider keys. The repo has a secret-manager factory **[EXISTS]**. Tasks read secrets at start through their IAM role, not environment variables baked into images. The Terraform `env_vars` map in the current repo is marked sensitive but still lives in tfvars, so move it **[PROPOSED]**.
- **Config:** `LLM_PROVIDER`, `BUCKET_SOURCE`, `KNOWLEDGE_BASE`, `GRAPH_DB_TYPE` select the stack at runtime **[EXISTS]**. Prompt files and the agent registry are editable through `/prompts` and `/agent-config` **[EXISTS]**. In production, writes should require an admin role and create an S3 object version so every change is reversible **[PROPOSED]**.

### 3.6 Networking and security

- VPC across three availability zones. Services and data in private subnets. Only the ALB is public.
- Security groups allow only the needed paths: ALB to API/chat, API/workers to MCP, MCP to Neo4j.
- **VPC endpoints (PrivateLink)** for S3, Bedrock, Secrets Manager, ECR, CloudWatch, so traffic never crosses the internet.
- **IAM task roles** per service: the chat service gets read-only access, workers get S3 prefix access for the current tenant, MCP alone can reach Neo4j.
- **CloudTrail and GuardDuty** for audit and threat detection.
- Security headers and CORS already exist in the app **[EXISTS]**.
- Container scanning with Trivy in CI **[EXISTS]**, image signing and ECR scan on push **[PROPOSED]**.

### 3.7 Multi-tenancy

| Layer | Isolation |
|---|---|
| Identity | Cognito groups carry `tenant_id` and role claims |
| API | Every request resolves a tenant from the JWT and rejects cross-tenant ids |
| Graph | Database per tenant, MCP chooses it from the validated tenant context, never from a client-supplied value |
| Storage | S3 prefix and KMS key per tenant |
| Cost | Cost allocation tags and a `tenant_id` column on every usage record |
| Noisy neighbour | Per-tenant queue concurrency limit and model-call semaphore |

### 3.8 Observability

| Piece | Why |
|---|---|
| **Structured JSON logs to CloudWatch** | Searchable. Every line carries `run_id`, `tenant_id`, `agent`, `node`, `model`, `prompt_version` **[PROPOSED]** |
| **OpenTelemetry (ADOT) traces** | One span per LangGraph node, so a slow or failing node in a 20-step run is obvious. LangSmith is an option for prompt-level debugging, but check client data policy before sending prompts to a SaaS |
| **CloudWatch metrics and alarms** | Queue depth, oldest message age, task restarts, error rate, p95 latency, Bedrock throttles |
| **Token and cost metrics** | `TokenTracker` output **[EXISTS]** emitted as custom metrics, converted to dollars by a price table, reconciled with the Bedrock invoice |
| **Quality metrics** | Reviewer rounds, schema failures, Java compile rate, equivalence pass rate, SME edit rate, approval SLA breaches **[PROPOSED]**, stored in Postgres and graphed in Grafana |
| **Alerting** | Page for outages and stuck queues. Ticket for quality or cost drift against each agent's own baseline |

Detailed alerting rules and the malfunction-detection approach were covered in the earlier answer.

### 3.9 Delivery and infrastructure as code

- **Azure DevOps pipeline** **[EXISTS]** builds per-cloud images, pushes to ECR **[EXISTS]**, runs Trivy **[EXISTS]**, and semantic-release tags versions **[EXISTS]**.
- **Terraform** **[EXISTS for Cloud Run, PROPOSED for AWS]** with remote state and per-environment workspaces. Modules for VPC, ECS service, queue, data tier.
- **CodeDeploy blue/green or canary** on ECS **[PROPOSED]**, with automatic rollback on alarm.
- **Release gate:** an evaluation set must pass in staging before promotion **[PROPOSED]**.
- **Environments:** dev, staging (production-shaped, synthetic data), prod. Per-client production tenants share infrastructure unless the contract requires a dedicated stack.

---

## 4. Walk-through: running an agent end to end

1. User uploads a ZIP using a presigned S3 URL, then calls `POST /runs` with agent and options.
2. API checks the JWT, tenant and role, writes a `run` row (status `QUEUED`) to Postgres, and sends a message to SQS.
3. A worker picks the message, loads the checkpoint from Redis if this is a retry, and runs the LangGraph.
4. Nodes read and write the graph through MCP. Model calls go to Bedrock through the semaphore. Repeat decisions come from the `DecisionLedger`.
5. The reflection loop reviews output and caps at 2 to 3 rounds.
6. Results go to S3. `HAS_<DOCTYPE>` nodes are written to the tenant's graph.
7. The worker updates the run row (`SUCCEEDED` or `FAILED`), records tokens and cost, and emits metrics and traces.
8. The UI polls `GET /runs/{id}` or receives a notification, then offers the download.
9. Failures retry with backoff. After the retry limit the message goes to the DLQ and an alarm fires.

## 5. Walk-through: a chat question

1. UI sends the question with `session_id` and the user's JWT to the chat service.
2. The tool selector (LLM) picks an artifact tool, such as business rules for a program, or falls to the semantic path.
3. Semantic path: embed the question, vector search the index (top 5, score at least 0.75), expand to parent nodes, add the live graph schema, generate Cypher, run it with a read-only user.
4. The respondent writes the answer in the user's language, from the returned rows only.
5. Checkpoint state is stored in Redis under the session id.
6. Token streaming to the UI over Server-Sent Events **[PROPOSED]**.

## 6. Approval gates in production

- Gate objects (`ApprovalRequest`) are graph nodes with role, SLA and status **[EXISTS]**.
- The UI lists pending approvals for the signed-in user's role. Approve or reject calls the API, which updates the node and writes an audit row.
- Notifications (SNS email or Slack) at 50% and 75% of the SLA window and escalation on breach **[EXISTS as logic, delivery channel PROPOSED]**.
- The coordinator is idempotent: re-running it never creates duplicate gates.

## 7. Failure modes and how the design handles them

| Failure | Behaviour |
|---|---|
| Worker crashes mid-run | SQS redelivers after the visibility timeout. Redis checkpoint resumes from the last node. Graph writes are idempotent (MERGE keyed by program and doc type) |
| Bedrock throttling | Semaphore limits concurrency, tenacity backoff retries, queue absorbs the backlog, alarm on sustained 429s |
| Neo4j unavailable | MCP returns errors, jobs retry then DLQ. Readiness probe fails so new traffic waits. Restore from backup if needed |
| Bad prompt release | Roll back the S3 object version, no redeploy. Evaluation gate should have caught it first |
| Poison input (corrupt ZIP, unsupported dialect) | Fails fast with a clear error, lands in DLQ with context, never blocks the queue |
| Runaway loop or cost | Iteration caps, per-run token cap, per-tenant budget alarm |
| Region outage | Restore into a second region from cross-region S3 replication and Neo4j backups. Recovery time is hours, not seconds, which is acceptable for batch |

## 8. Scaling

- API and chat: scale on CPU and request count.
- Workers: scale on `ApproximateAgeOfOldestMessage` and queue depth, with a maximum per tenant.
- Neo4j: scale up the instance first, read replicas for chat if it becomes read-heavy.
- Bedrock: the usual limit is tokens per minute. Request quota, spread batch windows, use smaller models for review and classification.
- The monolith splits naturally by agent group (discovery, forward engineering, hardening) because the registry already maps each agent to a module.

## 9. Cost drivers and controls

1. **Model tokens** are the largest cost. Controls: decision cache, graph-targeted context, deterministic nodes instead of LLM nodes, smaller models for review, caps and budgets.
2. **Neo4j** (instance size, backups). Controls: right-size, one cluster with per-tenant databases.
3. **Fargate workers.** Controls: scale to zero between batches for CPU workers, Spot capacity for retry-safe jobs.
4. **NAT and data transfer.** Controls: VPC endpoints.
5. **S3 retention.** Controls: lifecycle rules.

Chargeback: tag every resource and every usage row with `tenant_id`, then report cost per client and per program.

## 10. Why this design instead of the alternatives

| Choice | Alternative | Reason for this choice |
|---|---|---|
| Queue plus workers | Run agents inside API requests (today) | Runs last minutes to hours. Requests time out and a deploy kills them |
| Fargate | EKS | Small team, fewer moving parts. Move to EKS if scale or client mandates demand it |
| Neo4j with vector index | Separate vector DB | One system, vectors expand along relationships, nothing to sync |
| Postgres for run metadata | Store in the graph | Reporting and billing queries are tabular, and agents depend on a clean graph schema |
| Deterministic coordinator | LLM supervisor | Reproducible, cheap, explainable, matches known dependency order |
| MCP service in front of Neo4j | Agents hold DB credentials | One place for credentials, auth, auditing and backend swaps |
| Separate chat service | Share the batch API | Isolation of latency and permissions |
| PrivateLink to Bedrock | Public endpoint | Source code never leaves the private network |

## 11. Illustrative sizing (assumptions)

Assume 5 clients, 2,000 programs per client per batch, 6 document types per program.

- About 60,000 LLM generation jobs per full run across all clients, each with up to 3 reviewer rounds.
- If a batch window is 24 hours, that is about 0.7 jobs per second on average, so roughly 20 to 40 concurrent LLM workers' slots with a model-call semaphore, not hundreds.
- API: 2 tasks baseline, 10 maximum. Chat: 2 to 4 tasks. MCP: 2 to 4 tasks.
- Neo4j: one mid-size instance with per-tenant databases, scaled up before scaling out.

Replace these with measured values from a pilot before quoting them.

## 12. Azure and GCP equivalents

| AWS | Azure | GCP |
|---|---|---|
| CloudFront, WAF | Front Door, WAF | Cloud CDN, Cloud Armor |
| Cognito | Entra ID (B2C) | Identity Platform |
| ECS Fargate | Container Apps | Cloud Run **[EXISTS: Terraform]** |
| SQS | Service Bus | Pub/Sub |
| ECR | ACR **[EXISTS]** | Artifact Registry **[EXISTS]** |
| S3 | Blob Storage **[EXISTS]** | GCS **[EXISTS]** |
| ElastiCache | Azure Cache for Redis | Memorystore |
| RDS PostgreSQL | Azure Database for PostgreSQL | Cloud SQL |
| Bedrock | Azure OpenAI **[EXISTS]** | Vertex AI **[EXISTS]** |
| Secrets Manager | Key Vault **[EXISTS]** | Secret Manager **[EXISTS]** |
| CloudWatch, ADOT | Azure Monitor, App Insights | Cloud Monitoring, Cloud Trace |
| CodeDeploy | Container Apps revisions | Cloud Run revisions with traffic split |

## 13. Likely interviewer questions on this design

- **Why a queue between API and workers?** Durable, retryable, and gives a scaling signal. Without it a deploy loses in-flight work.
- **How do you stop one client from starving others?** Per-tenant concurrency limits on queue consumers and per-tenant model-call semaphores.
- **How do you guarantee tenant isolation?** Tenant resolved from the JWT, never from client input. Separate graph database, S3 prefix and KMS key. Cross-tenant tests in CI.
- **Where is the single point of failure?** Neo4j and the model provider. Mitigations: backups with tested restore, multi-AZ, provider factory for failover to another model family, queue buffering.
- **How do you roll back a bad prompt?** Prompts are versioned S3 objects, so restore the previous version. No redeploy.
- **How would you migrate from the current setup?** Step by step: remove `--reload` and add probes, add the queue and move one agent behind it, add a shared checkpointer, add `run_id` logging, add the evaluation gate, then move tenants over.
