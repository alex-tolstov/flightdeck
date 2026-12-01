# Architecture

```
 sources                connectors              hub                      clients
 ───────                ──────────              ───                      ───────
 ~/.claude/projects ──► claude_code (pull) ─┐
 Claude Code hooks  ──► claude_code (push) ─┤
 Anthropic Admin API ─► anthropic   (pull) ─┼─► IngestBatch ─► merge ─► store ─► REST  ─► web UI
 Moonshot API       ──► moonshot    (pull) ─┤                    │                SSE   ─► phone
 any agent (MCP/HTTP) ► /api/report        ─┤                    └► alerts
 any exporter       ──► /api/ingest        ─┘
```

## The model

Every source is normalised into four entities (`src/flightdeck/models.py`):

* **Run**: one agent session. State, message, phases, ETA, models with tokens,
  process details, log tail. Its id is `<source>:<native id>`.
* **Event**: the append-only feed.
* **Usage**: tokens and cost per provider, model and time bucket, upserted on
  `(provider, model, bucket_start, bucket_width, source)`.
* **Balance**: the latest prepaid balance or spend-limit snapshot per provider.

**Alerts** are derived on read from runs, balances and connector health; they
are never stored.

Sources send **patches**, not whole runs: each connector sends only what it
knows, and the hub merges (`merge.py`). The Claude Code transcript scanner
knows tokens and the branch; the hooks know the state; an agent's
`report_progress` call knows the plan. All three update the same run.

Rules the merge follows:

* Unset fields are left alone; `phases` and `models` replace the stored list;
  `phase_ops` change phases one at a time.
* `updated_at` never moves backwards, because sources lag each other.
* A state change emits a feed event. A source discovering an old idle session
  does not.

## Usage from several sources

The same tokens can be seen twice: once by Anthropic's billing API and once in
local Claude Code transcripts. The hub never sums across sources; the usage
summary groups by provider, then by source, and the UI picks which to show.
When one source reports both hourly and daily buckets, only the finest is used.

## Storage

SQLAlchemy 2 (async). Runs are JSON documents with a few indexed columns, so
the run shape can evolve without migrations while the project is young. SQLite
for local use, PostgreSQL when hosted. Schema migrations (Alembic) will be
added once the schema settles; today the schema is created on start.

## Deployment shapes

1. **All local** (default): the hub reads `~/.claude/projects` directly and
   binds to 127.0.0.1.
2. **Hub hosted, sources local**: run the hub on a server with an
   `ingest_token`; on each machine with agents, run an exporter that pushes
   `IngestBatch` JSON to `/api/ingest`. Claude Code hooks can point at the
   hosted hub directly.

The planned exporter is `flightdeck serve` with only local connectors and a
`forward_to` URL; it is not written yet.

## Not done yet

See [roadmap.md](roadmap.md).
