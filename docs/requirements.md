# Requirements: Query-Gateway MCP for the Open WebUI operations agent

- Status: draft v0.3 (2026-12-23). Decisions are collected in section 6a. Korean version for the project owner: `docs/requirements.ko.md`. Keep both in sync. Source: the project owner's brief (Appendix A), an internal planning document and reference research (sources kept in `docs/internal/`, not committed).
- Scope of this document: the custom MCP server that sits in front of the database MCP servers. The rest of the operations agent (k8s, Spark, Airflow, ...) is context only.

## 1. Goal

Let Open WebUI users ask operational questions in natural language (for example "Check the data loaded today"). The agent answers by querying Trino and Oracle **safely**:

- with the user's own permissions,
- with queries that are checked before they run (allowed operation, partition predicate, needed columns only, bounded result size),
- and with a retry loop driven by structured, fixable error feedback.

## 2. Context and phasing

| Phase | Scope |
|---|---|
| P0: Spike | Confirm how Open WebUI connects to MCP (native streamable HTTP or mcpo) and passes user identity; confirm how reliably tools are called in order (OQ-1, OQ-2) |
| P1: Read-only PoC | Trino and Oracle SELECT through the gateway: auth, authz, context tools, guard, limits/pagination, error contract, audit. 1–2 high-value scenarios |
| P2: Hardening | Plan-based checks (EXPLAIN), rate limits, metadata cache, evaluation set of 30–50 real questions |
| P3: Writes | INSERT/UPDATE/DELETE for permitted roles through propose → human approval → execute |
| P4: Expansion | Front k8s-mcp and spark-history-server-mcp with the same gateway patterns; templated per-service deployment (Helm) |

Start read-only and expand step by step (internal planning document).

## 3. Functional requirements

### FR-1 Authentication (existing identity system)
- FR-1.1 Authenticate every request through the production IdP: SSO via OIDC/OAuth2, or LDAP (directly or through an IdP such as Keycloak that federates LDAP). Verify tokens against the IdP's JWKS (RS256/ES256), including `iss`, `aud` and `exp`.
- FR-1.2 Extract the user id and groups from the verified token only. Never accept identity from tool arguments.
- FR-1.3 Missing or invalid token → 401. Valid token but group not permitted for the service endpoint → 403.
- FR-1.4 Open WebUI must forward the user's identity (required, decided 2026-12-23). Preferred: a verifiable IdP token (per-user OAuth 2.1 on the MCP connection, or SSO token forwarding). If identity arrives only as forwarded headers (`X-OpenWebUI-User-*`, `{{USER_ID}}`), those headers are trusted **only** on requests authenticated as coming from Open WebUI (shared secret or mTLS plus a network policy); otherwise they are rejected. The `X-OpenWebUI-Chat-Id` header is required for chat-scoped state (FR-9).
- FR-1.5 Keep token lifetimes short so revoked permissions take effect quickly. Never copy permissions into a store that can drift.

### FR-2 Authorization: per-user/group DB permissions
- FR-2.1 Map IdP groups → service → data role. Each role defines its allowed **operations** (SELECT, INSERT, UPDATE, DELETE, DDL), engines, catalogs/schemas and tables.
- FR-2.2 Filter the tool list per role. A role without write permission never sees write tools.
- FR-2.3 Classify each statement's operation by parsing it, not by matching strings. Reject any operation the role does not allow.
- FR-2.4 The database stays the final authority on row and column access. Permissions differ between people in the same group (D4), so **per-user delegation is mandatory**: Trino impersonation (`X-Trino-User` or equivalent) and Oracle proxy authentication (`GRANT CONNECT THROUGH`). Shared per-role accounts alone are not acceptable.
- FR-2.5 When a role's data scope is restricted, say so in tool output so the agent doesn't mistake filtered results for missing data.

### FR-3 Context tools (before the agent writes SQL)
- FR-3.1 `get_my_permissions`: the caller's services, role, allowed operations and limits.
- FR-3.2 `list_databases` / `list_schemas` and `list_tables` for the caller's service, with keyword search so the full schema is never dumped.
- FR-3.3 `describe_table`: columns and types, **partition keys**, indexes (Oracle), column comments, and semantic descriptions where available. Read only from metadata, never by scanning table data.
- FR-3.4 Cache metadata with a short TTL (5–10 minutes) and invalidate it when a check fails.

### FR-4 Query guard (checks on AI-generated SQL)
- FR-4.1 Parse the SQL with the engine's dialect. If it doesn't parse → reject. Allow a single statement only.
- FR-4.2 Block session or engine control statements (`SET SESSION`, `CALL`, `EXPLAIN ANALYZE`, ...).
- FR-4.3 Allow only tables that are registered for the service and role.
- FR-4.4 **Partition predicate required** on partitioned tables, and it must be bounded. Use the plan (`EXPLAIN (TYPE IO)` for Trino, `PARTITION_START/STOP` for Oracle) to catch open-ended ranges, and enforce a maximum range per table (for example 31 days).
- FR-4.5 **Column projection:** reject `SELECT *` on large or wide tables (configurable) and require explicit columns.
- FR-4.6 Reject Oracle full table scans above a table-size threshold.
- FR-4.7 Offer an optional `validate_query` dry run that returns the verdict and hints without executing.

### FR-5 Result size control
- FR-5.1 Enforce a hard row cap per role (default 1,000; the LLM sees 100 by default) and a byte cap. A larger `LIMIT` in the SQL never raises the cap.
- FR-5.2 Inject or tighten `LIMIT` / `FETCH FIRST` when it is missing or too large.
- FR-5.3 Pagination: `run_query` returns a `next_page` cursor; `fetch_page(cursor)` continues. Cursors are opaque, bound to the user and the query, expire, and are tamper-proof.
- FR-5.4 When output is truncated, say so explicitly ("showing 100 of N rows") and suggest an aggregation query instead.
- FR-5.5 Return compact output (CSV or a table rather than verbose JSON).

### FR-6 Backend MCP client (proxy)
- FR-6.1 After the guard passes, the gateway calls the matching backend MCP (trino-mcp, oracle-mcp) **as an MCP client** using its own service credentials.
- FR-6.2 Route to the backend by engine and service. Health-check the backends and report which are available.
- FR-6.3 Backend MCPs are reachable only from the gateway (network policy plus service authentication). Their dangerous tools are disabled in their own config (for example Oracle `-Dtools=read-query,explain-plan`).
- FR-6.4 Enforce a query timeout and a concurrency limit per service.

### FR-7 Error contract and retry loop
- FR-7.1 Every failure returns `{ok:false, error_code, source, db_error, message, hint, retryable, attempt, max_attempts}`.
- FR-7.2 Map backend MCP and DB errors (Trino partition-filter errors, `ORA-01031`/`ORA-41900`, syntax errors, timeouts) to gateway codes with a **hint that says how to fix the query**.
- FR-7.3 The **server enforces** the retry budget N (default 3), to prevent infinite retry loops. The budget is counted per chat (`X-OpenWebUI-Chat-Id`) and per user, with a cap on total failed `run_query` calls per chat and per time window. Past the limit, return the final non-retryable error `GW_RETRY_EXHAUSTED` and tell the agent to explain the failure to the user. The counters live in a store shared across replicas.
- FR-7.4 Permission denials are non-retryable, and the agent must not try to work around them.

### FR-8 Tool granularity
- FR-8.1 One tool per capability, each with a clear name and a short description written for the LLM. Don't use multi-mode tools.
- FR-8.2 Expose per-service endpoints (for example `/svc/<name>/mcp`) so each Open WebUI Workspace Model sees only its own tools.

### FR-9 Workflow ordering
- FR-9.1 Target flow: permissions → databases → tables → DDL/describe → agent generates SQL → guard → backend execution → success: answer from the results / failure: structured error → agent regenerates (≤ N attempts).
- FR-9.2 **Hybrid ordering (decided 2026-12-23).** Some steps are enforced by the server; the rest are guidance.
  - **Enforced (hard):** (a) authentication and authorization on every call; (b) `describe_table` must have been called in the same chat, within the metadata TTL, for every table that `run_query` / `validate_query` references, otherwise the call is rejected with `GW_CONTEXT_REQUIRED` and a hint naming the tables; (c) the guard always runs inside `run_query` and cannot be skipped; (d) the retry budget (FR-7.3).
- FR-9.3 **Guidance (soft):** `get_my_permissions` → `list_databases` → `list_tables`, and `validate_query` before `run_query`. These are suggested through tool descriptions, an MCP prompt, and the Workspace Model system prompt, and the agent may skip them when it already has the context.
- FR-9.4 Chat-scoped state (described tables, retry counters) is keyed by user and chat id. It must work with several replicas (shared store) and expire after a TTL.

### FR-10 Audit and observability
- FR-10.1 Record each call in an append-only audit log: time, user, groups, service, role, tool, arguments/SQL, verdict, error_code, rows, latency, backend.
- FR-10.2 Collect metrics for call counts, rejection rate by code, retries per question, and backend latency.
- FR-10.3 Rate-limit per user and per service.

### FR-11 Write operations (P3)
- FR-11.1 Writes are off by default and enabled per role.
- FR-11.2 Flow: `propose_change` (SQL, estimated affected rows) → human approval → `execute_change(approval_id)`. The execute call takes only the approval id, never SQL, and the id is single-use and expires.

### FR-12 Conversation and query logging (added 2026-12-23)
- FR-12.1 Record the user's question, the agent's answer, the generated queries and the query results. There are two sources, joined by `chat_id` / `message_id`:
  - **Gateway:** for each tool call, the SQL, verdict, error code, attempt number, row count, and the result according to the logging level.
  - **Open WebUI Filter Function:** runs inside Open WebUI. It captures the user's question (inlet) and the final answer (outlet) and sends them to the log store. An MCP server only receives tool calls, so the question text and the final answer are only available on the Open WebUI side.
- FR-12.2 The logging level is set per service and role:
  - `off`
  - `metadata`: who, when, which tools, error codes, row counts
  - `query` (default): metadata plus the question, SQL and the answer text
  - `full`: query plus a sample of the result (at most N rows, sensitive columns masked)
- FR-12.3 The answer is **not summarized**. The full answer text is stored in a `VARCHAR` column (D11), using PostgreSQL's unbounded `VARCHAR`, with sensitive data masked first.
- FR-12.4 Mask sensitive columns and personal data before storing. **Retention: 6 months** (D10), with a daily purge of expired rows. Only admins can read the logs.
- FR-12.5 Store these logs separately from the FR-10 audit log (which is security-grade and append-only), but link them by the same ids.
- FR-12.6 Uses: the evaluation set, human-reviewed "question → verified SQL" examples (semantic layer), and failure analysis.
- FR-12.7 Default store: PostgreSQL, in a schema separate from Open WebUI's own. Locally, use the PostgreSQL from docker compose.

## 4. Non-functional requirements

- NFR-1 Security: fail closed; no token passthrough; secrets only in a secret store or env; mask sensitive columns; treat DB content as untrusted (prompt injection).
- NFR-2 Defense in depth: engine-side limits stay on (Trino partition-filter-required, max scan bytes and execution time, resource groups; Oracle read-only accounts, profiles and Resource Manager).
- NFR-3 Statelessness: the gateway can scale horizontally. Shared state (rate limits, cursors, retry counters) goes in a shared store such as Redis when there is more than one replica.
- NFR-4 Performance: guard overhead stays well under backend query time. Starting values: 30–60 s query timeout, a pool of 5–10 per service, 2 replicas per service.
- NFR-5 Testability: unit tests without docker; integration tests against Trino and Oracle Free in docker compose; a scenario/eval set of real operator questions.
- NFR-6 Operability: pinned versions of Open WebUI and the backend MCPs; config per service through YAML plus Secrets; a template for replicating to other services.
- NFR-7 Licensing: record the license of each backend MCP and the Open WebUI branding terms before adopting them (internal planning document).

## 5. Example scenario: "Check the data loaded today"

1. `get_my_permissions` → service `svc_demo`, role `analyst`, SELECT only, Trino `iceberg.demo`.
2. `list_tables(keyword="load")` → candidate tables.
3. `describe_table("iceberg.demo.load_events")` → columns, partition key `dt`, comments.
4. The agent writes: `SELECT source_id, count(*) FROM iceberg.demo.load_events WHERE dt = DATE '2026-12-23' GROUP BY source_id`.
5. `run_query` → the guard passes (registered table, bounded `dt`, explicit columns, injected LIMIT) → trino-mcp → results (≤ cap) → the agent answers and cites the tool result.
6. Failure path: say the agent omitted `dt`. The gateway returns `GW_PARTITION_MISSING` with the hint "load_events requires a dt predicate, e.g. WHERE dt = DATE '2026-12-23'". The agent fixes the SQL and retries (attempt 2/3).

"Today" is computed in the service time zone.

## 6. Open questions

| Id | Question | Notes / options |
|---|---|---|
| OQ-1 | ~~Can the agent workflow be forced into a fixed tool order?~~ **Decided:** hybrid. Safety-critical steps are enforced by the server and the rest is guidance; the retry budget is enforced by the server (FR-7.3, FR-9.2). | The P0 spike still measures how well the chosen model follows the guidance. |
| OQ-2 | Open WebUI version and identity forwarding. **Decided:** use a commercially usable version, and forwarding the user's token and headers is required. **Decided (D1, D2):** latest version with branding kept, per-user OAuth 2.1. | Native MCP (streamable HTTP) needs v0.6.31 or later, which is after the v0.6.6 branding-clause license; ≤ v0.6.5 is plain BSD-3 but has no native MCP. MCP connections support per-user OAuth 2.1 and custom headers with `{{USER_ID}}`/`{{CHAT_ID}}` placeholders. OpenAPI tool servers can forward the user's SSO token. `ENABLE_FORWARD_USER_INFO_HEADERS` adds the `X-OpenWebUI-User-*` and `X-OpenWebUI-Chat-Id` headers. Verify all of this against the pinned version in P0. |
| OQ-3 | IdP, protocol and group claims | **Partly decided (D2, D3):** existing SSO plus LDAP, OAuth 2.1. The claim shape is unknown and stays configurable. |
| OQ-4 | Do per-user DB permissions differ within a group? | **Decided (D4):** yes. Per-user delegation is mandatory. |
| OQ-5 | Which backend MCP implementations and versions? | **Decided (D5):** txn2 for Trino. The owner assumed MIT for both. Checked 2026-12-23 against secondary sources, not yet against the LICENSE files: tuannvm/mcp-trino is MIT, but its GitHub repo returned 404 in 2026-12 (maintenance risk); txn2/mcp-trino is Apache-2.0 (keep the NOTICE); oracle/mcp (oracle-db-mcp-java-toolkit) is UPL-1.0. All three allow commercial use and modification. Confirm the LICENSE file at the pinned tag. |
| OQ-6 | Proxy (gateway is an MCP client of trino-mcp/oracle-mcp) or own executor (gateway talks to the DB through an internal executor)? | The brief prefers proxy. The proxy reuses the community MCPs, but they lack EXPLAIN-based checks, per-role accounts and identity propagation, and they have fixed timeouts and no pagination. The own executor gives full control, but we maintain the DB access code. Proposal: one `Backend` interface with both adapters; the P0 spike decides per engine. |
| OQ-7 | LLM hosting | **Decided (D6):** self-hosted local LLM, configured by endpoint, API key and model name. Tool-calling support is still to be verified. |
| OQ-8 | Language/stack confirmation | Proposed: Python 3.12, MCP Python SDK, sqlglot. |
| OQ-9 | Default limits | **Decided (D7):** 1,000 / 100 / 31 days / 3 |
| OQ-10 | Store and retention for the audit and conversation logs | **Decided (D10, D11):** PostgreSQL, 6 months, answers stored as VARCHAR. Security-team requirements will be added once known. |

## 6a. Decisions (2026-12-23)

| Id | Decision | Design impact |
|---|---|---|
| D1 | Open WebUI: **latest version, branding kept** | Native MCP (streamable HTTP, ≥ v0.6.31). Pin the version and keep an upgrade policy. |
| D2 | Auth: **existing security system + OAuth 2.1** | The gateway is an OAuth 2.1 resource server: it publishes protected-resource metadata and validates IdP tokens. The Open WebUI MCP connection uses per-user OAuth 2.1. |
| D3 | The IdP is an existing SSO plus a self-managed LDAP; details are unknown, so build first | Make authentication pluggable: OIDC issuer, JWKS, group-claim name and mapping are all config. Local tests use a stand-in IdP (for example Keycloak in dev mode) and don't reproduce the production permission model. |
| D4 | **Data visibility differs per person within a group** | Per-user delegation to the DB is mandatory: Trino impersonation and Oracle proxy authentication. |
| D5 | Trino backend MCP: **txn2/mcp-trino** | Apache-2.0 (keep the NOTICE). The reference research did not find impersonation in txn2's code, which may conflict with D4. Verify this first in P0. Fallbacks: extend txn2 as a Go library (it has a `QueryInterceptor` extension point), or use the own executor for Trino. |
| D6 | LLM: **self-hosted local LLM**, called with a configured endpoint, API key and model name | No data leaves the private network. Config keys: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, kept only in `.env` (gitignored) or a Secret. Evaluate tool-calling support and quality in P0. |
| D7 | Limits: 1,000 rows / 100 per page / 31 days max range / 3 retries | FR-4.4, FR-5, FR-7.3 |
| D8 | **Everything must be free** | No paid APIs or SaaS. CI runs within the free GitHub Actions allowance. No Claude-powered review in GitHub Actions (it would need a paid API key); post-merge verification is done by the local `verifier` agent. |
| D9 | Add conversation/query logging | FR-12 |
| D10 | Audit and conversation logs are **kept for 6 months** | FR-12.4; purge expired rows daily |
| D11 | Answers are stored **verbatim as `VARCHAR`**, not summarized | FR-12.3 |
| D12 | The repository **stays public** (to stay free) | Internal information lives only in `docs/internal/` (gitignored) and `.env`. A pre-commit hook blocks denylisted terms and secrets. Public docs use generic names only (`svc_demo`, ...). |

The Oracle toolkit's support for proxy authentication is unverified, so an own executor is the likely choice for Oracle.

## 7. References

- Internal planning document: the source is listed in `docs/internal/references.ko.md` (gitignored).
- Reference research (read-only): MCP gateway research notes from a public tech blog. The source is in `docs/internal/references.ko.md`. Key takeaways are generalized into `CLAUDE.md` ("Known pitfalls", "Design rules").
- MCP security best practices: https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices

## Appendix A: Original brief (verbatim, Korean)

> 현재 프로젝트에서 mcp를 개발할 예정이야. … OpenWebUI 활용 자연어 기반 운영 에이전트/ 그 중 trino, oracle 과 같은 db의 mcp 들의 앞단에서 권한, 쿼리 검사(ai가 만든 쿼리), ai가 쿼리를 만들기 앞서서 ddl 확인 후 생성(파티션을 조건절에 필수 포함, 필요한 테이블의 컬럼만 조회 등)을 진행하고 답변을 주는 과정에서 오류가 발생하면 해당 오류를 가지고 agent가 쿼리 재생성 하는 등의 워크플로우를 가져가게 할 mcp를 만들 예정이야.
>
> 1. 사용자(openwebui)의 계정이나 권한에 따라 사용할 수 있는 db 관련 권한을 분리할 것임 (select, insert, update, delete 등)
> 2. 한번에 조회할 수 있는 양을 제한(혹은 조절)할거임. (무조건 limit 몇까지만 조회라던지, pagination처리한다던지, 조회 가능한 쿼리를 함께 제공한다던지)
> 3. 기존 인증체계 (sso, ldap 과같은 기존 운영체계)를 적용하고자함
> 4. trino-mcp, oracle-mcp, k8s-mcp, spark-history-server-mcp 등의 mcp들을 활용하고자하는데, 현재는 db 관련인 trino, oracle 등의 mcp의 앞단에서 동작하는 custom mcp를 설계, 구성하고자함. 해당 custom mcp를 통한 권한 검증 이후, 가용 가능한 해당 뒷단 mcp server로 client로서 요청하는 구조를 생각함.
> 5. mcp로 만드는 tool은 기능단 단위 조각으로 나누어서 명확하게 활용할 수 있게 구성
> 6. agent의 workflow를 mcp의 특정 순서로 이어지게할 수 있는지 따로 확인 필요(예, 오늘 적재된 데이터 확인해줘. 해당 서비스 계정 권한 확인 -> 해당 서비스의 db 리스트 확인 -> 각 db의 테이블의 ddl 확인 -> describe 정보라던지 query 구성에 필요한 내용을 가지고 agent가 query생성 -> trino mcp로 query 요청 -> 결과 응답 -> 응답된 결과 받음 -> (성공시) 해당 결과를 기반으로 agent가 응답생성 / (실패시) 오류코드_해당 mcp라던지, db에서 응답된 오류코드나 query 재생성에 도움이 될 내용들을 응답 (-> agent가 해당응답을 가지고 query 재생성 시도(n회 지정 등)) 이런 흐름을 생각해봤어.
