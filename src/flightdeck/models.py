"""Domain model shared by the hub, connectors, the API and external exporters.

Every source (a local Claude Code install, a cloud agent, a provider billing API,
an external exporter process) is normalised into the same few entities:

* ``Run``     — one agent session: state, phases, ETA, the models it uses.
* ``Event``   — an append-only feed entry ("mission control log").
* ``Usage``   — token/cost samples per provider, model and time bucket.
* ``Balance`` — prepaid balance or spend limit snapshot for a provider.
* ``Alert``   — derived by the hub; never sent by sources.

Sources send *patches* (``RunPatch``) inside an ``IngestBatch``; the hub merges
them into the stored ``Run``. This keeps connectors simple: each one sends only
what it knows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


class RunState(StrEnum):
    working = "working"  # the agent is doing something
    waiting = "waiting"  # blocked on the human: a permission prompt, a question
    review = "review"  # the turn or task is finished and awaits review / next prompt
    failed = "failed"
    done = "done"  # the session has ended


ACTIVE_STATES = frozenset({RunState.working, RunState.waiting, RunState.review})


class PhaseState(StrEnum):
    todo = "todo"
    active = "active"
    waiting = "waiting"
    done = "done"
    failed = "failed"


class Location(StrEnum):
    local = "local"
    cloud = "cloud"


class Phase(BaseModel):
    id: str
    name: str
    state: PhaseState = PhaseState.todo
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ModelUse(BaseModel):
    """Tokens one model consumed inside one run."""

    model: str
    provider: str | None = None
    role: str | None = None  # e.g. "orchestrator", "subagent", "reviewer"
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


class Run(BaseModel):
    id: str  # globally unique: "<source>:<native id>"
    source: str  # connector instance name, e.g. "claude_code"
    harness: str | None = None  # "Claude Code", "OpenCode", "Codex", ...
    harness_version: str | None = None
    title: str | None = None
    project: str | None = None
    location: Location = Location.local
    host: str | None = None
    cwd: str | None = None
    branch: str | None = None
    pid: int | None = None
    state: RunState = RunState.working
    message: str | None = None  # the current question, action or result line
    started_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    ended_at: datetime | None = None
    eta: datetime | None = None
    phases: list[Phase] = Field(default_factory=list)
    models: list[ModelUse] = Field(default_factory=list)
    cost_usd: float | None = None
    log_tail: list[str] = Field(default_factory=list)
    url: str | None = None  # deep link to open the session
    extra: dict[str, Any] = Field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return sum(m.total_tokens for m in self.models)

    @property
    def current_phase(self) -> Phase | None:
        for phase in self.phases:
            if phase.state != PhaseState.done:
                return phase
        return self.phases[-1] if self.phases else None


class RunPatch(BaseModel):
    """A partial update to a run. Unset fields are left untouched.

    ``phases`` and ``models`` replace the stored lists when given. For
    incremental phase changes use ``phase_ops``.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    source: str | None = None
    harness: str | None = None
    harness_version: str | None = None
    title: str | None = None
    project: str | None = None
    location: Location | None = None
    host: str | None = None
    cwd: str | None = None
    branch: str | None = None
    pid: int | None = None
    state: RunState | None = None
    message: str | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    ended_at: datetime | None = None
    eta: datetime | None = None
    phases: list[Phase] | None = None
    phase_ops: list[PhaseOp] | None = None
    models: list[ModelUse] | None = None
    cost_usd: float | None = None
    log_tail: list[str] | None = None
    url: str | None = None
    extra: dict[str, Any] | None = None


class PhaseOp(BaseModel):
    """Upsert one phase by id; appended if it does not exist yet."""

    id: str
    name: str | None = None
    state: PhaseState | None = None


class EventLevel(StrEnum):
    info = "info"
    success = "success"
    warning = "warning"
    error = "error"


class Event(BaseModel):
    ts: datetime = Field(default_factory=utcnow)
    source: str
    kind: str  # "run.started", "run.waiting", "usage.threshold", ...
    level: EventLevel = EventLevel.info
    text: str
    run_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class Usage(BaseModel):
    """Token usage of one model in one time bucket, as reported by a provider.

    The hub upserts on (provider, model, bucket_start, bucket_width, source).
    """

    provider: str
    model: str
    bucket_start: datetime
    bucket_width: str = "1h"  # "1m", "1h" or "1d"
    source: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    requests: int | None = None
    cost_usd: float | None = None


class Balance(BaseModel):
    provider: str
    source: str
    ts: datetime = Field(default_factory=utcnow)
    kind: str = "prepaid"  # "prepaid" balance or "limit" (a spend cap)
    amount: float  # remaining balance, or amount spent for kind="limit"
    limit: float | None = None
    currency: str = "USD"


class IngestBatch(BaseModel):
    """What a connector or an external exporter sends to the hub."""

    runs: list[RunPatch] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    usage: list[Usage] = Field(default_factory=list)
    balances: list[Balance] = Field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.runs or self.events or self.usage or self.balances)


class AlertLevel(StrEnum):
    caution = "caution"  # amber: needs your attention
    warning = "warning"  # red: something broke


class Alert(BaseModel):
    id: str
    level: AlertLevel
    title: str
    detail: str | None = None
    run_id: str | None = None
    provider: str | None = None
    since: datetime | None = None


RunPatch.model_rebuild()
