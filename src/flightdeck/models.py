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
from typing import Any, Literal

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
    duration_seconds: float | None = None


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


class PanelTone(StrEnum):
    neutral = "neutral"
    ok = "ok"
    caution = "caution"
    warning = "warning"


class PanelMetric(BaseModel):
    label: str
    value: str
    tone: PanelTone = PanelTone.neutral
    hint: str | None = None


class ChecklistItem(BaseModel):
    id: str
    text: str
    done: bool = False
    detail: str | None = None


class ChartPoint(BaseModel):
    label: str
    value: float
    tone: PanelTone = PanelTone.neutral


class PanelChart(BaseModel):
    id: str
    title: str
    kind: Literal["bar", "sparkline", "progress"] = "bar"
    unit: str | None = None
    points: list[ChartPoint] = Field(default_factory=list)


class ArtifactRef(BaseModel):
    id: str
    label: str
    kind: Literal["url", "file"] = "file"
    target: str
    media_type: str | None = None


class DialogPrompt(BaseModel):
    id: str
    prompt: str
    kind: Literal["confirm", "choice", "text"] = "choice"
    options: list[str] = Field(default_factory=list)
    placeholder: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    answer: str | None = None
    answered_at: datetime | None = None
    dismissed_at: datetime | None = None
    dismissed_reason: str | None = None


class SubagentRun(BaseModel):
    id: str
    agent_type: str = "subagent"
    description: str | None = None
    state: Literal["running", "done", "failed"] = "running"
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    duration_seconds: float | None = None


class RunPanel(BaseModel):
    summary: str | None = None
    metrics: list[PanelMetric] = Field(default_factory=list)
    checklist: list[ChecklistItem] = Field(default_factory=list)
    charts: list[PanelChart] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    subagents: list[SubagentRun] = Field(default_factory=list)
    dialog: DialogPrompt | None = None


class PanelPatch(BaseModel):
    """Partial update to a run's panel. Omitted fields are left untouched."""

    model_config = ConfigDict(extra="forbid")

    summary: str | None = None
    metrics: list[PanelMetric] | None = None
    checklist: list[ChecklistItem] | None = None
    charts: list[PanelChart] | None = None
    artifacts: list[ArtifactRef] | None = None
    artifact_ops: list[ArtifactRef] | None = None
    subagents: list[SubagentRun] | None = None
    subagent_ops: list[SubagentRun] | None = None
    dialog: DialogPrompt | None = None


class DirectiveKind(StrEnum):
    request_status = "request_status"
    reply = "reply"
    note = "note"


class DirectiveStatus(StrEnum):
    pending = "pending"
    delivered = "delivered"
    answered = "answered"
    expired = "expired"


class Directive(BaseModel):
    id: str
    run_id: str
    kind: DirectiveKind
    text: str
    dialog_id: str | None = None
    status: DirectiveStatus = DirectiveStatus.pending
    created_at: datetime = Field(default_factory=utcnow)
    delivered_at: datetime | None = None
    expires_at: datetime | None = None


class Run(BaseModel):
    id: str  # globally unique: "<source>:<native id>"
    source: str  # connector instance name, e.g. "claude_code"
    harness: str | None = None  # "Claude Code", "Antigravity", "OpenCode", "Codex", ...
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
    panel: RunPanel | None = None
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
    panel: PanelPatch | None = None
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


class QuotaWindow(BaseModel):
    """Remaining subscription or rolling rate-limit snapshot (e.g. Claude 5h/7d/Fable, Gemini)."""

    id: str  # globally unique: "<source>:<bucket_key>", e.g. "claude_code:five_hour"
    provider: str  # "anthropic", "google", "openai", ...
    source: str  # connector instance name, e.g. "claude_code", "antigravity"
    label: str  # display name, e.g. "Claude 5h", "Claude Fable", "Gemini Weekly"
    window: str  # short pill tag: "5h", "7d", "Fable", "Credits", ...
    scope: str | None = None  # optional model scope: "fable", "opus", "sonnet", ...
    remaining_pct: float | None = None  # 0..100
    used_pct: float | None = None  # 0..100
    remaining_amount: float | None = None  # optional non-percentage balance (e.g. AI Credits)
    limit_amount: float | None = None
    unit: str | None = None  # e.g. "credits", "req/day"
    resets_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utcnow)
    is_estimated: bool = False


class IngestBatch(BaseModel):
    """What a connector or an external exporter sends to the hub."""

    runs: list[RunPatch] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    usage: list[Usage] = Field(default_factory=list)
    balances: list[Balance] = Field(default_factory=list)
    quotas: list[QuotaWindow] = Field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.runs or self.events or self.usage or self.balances or self.quotas)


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
