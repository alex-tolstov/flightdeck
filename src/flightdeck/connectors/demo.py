"""Fake but lively data, for frontend work and screenshots. Never enable it next
to real sources: its runs and usage look real."""

from __future__ import annotations

import random
from datetime import timedelta

from flightdeck.connectors.base import Connector
from flightdeck.models import (
    Balance,
    IngestBatch,
    Location,
    ModelUse,
    Phase,
    PhaseState,
    QuotaWindow,
    RunPatch,
    RunState,
    Usage,
    utcnow,
)

_RUNS = [
    ("pg-to-clickhouse", "Claude Code", Location.local, RunState.waiting,
     "Confirm DROP of the old partition events_2025_q3?",
     ["Analyse schema", "ClickHouse DDL", "Move partitions", "Verify data", "Report"], 2,
     [("claude-opus-5-5", "anthropic", "orchestrator"), ("claude-sonnet-5-5", "anthropic",
                                                          "subagent")]),
    ("vpn-tool", "OpenCode", Location.local, RunState.waiting,
     "Allow terraform apply for eu-north-1?",
     ["Plan infrastructure", "terraform plan", "terraform apply", "Smoke test"], 2,
     [("kimi-k2", "moonshot", "main")]),
    ("astro-nightstars", "Claude Code", Location.cloud, RunState.failed,
     "Tests failed: 2 of 48 in ephemeris.spec.ts",
     ["Refactor ephemeris", "Update API", "Tests", "PR"], 2,
     [("claude-sonnet-5-5", "anthropic", "main")]),
    ("cv-tailoring", "Claude Code", Location.local, RunState.working,
     "Building the PDF preview",
     ["PdfPreview component", "PDF build", "Tests"], 1,
     [("claude-sonnet-5-5", "anthropic", "main"), ("claude-haiku-5-5", "anthropic", "reviewer")]),
    ("career-intel", "OpenCode", Location.cloud, RunState.working,
     "Parsing vacancies: 34 of 120",
     ["Collect vacancies", "Normalise", "Score against profile"], 0,
     [("kimi-k2", "moonshot", "main"), ("claude-haiku-5-5", "anthropic", "scoring")]),
    ("lambda-cost", "Claude Code", Location.local, RunState.review,
     "Done: report and 3 changed files",
     ["Collect metrics", "Analyse cold starts", "Config changes", "Report"], 4,
     [("claude-opus-5-5", "anthropic", "main")]),
]


class DemoConnector(Connector):
    type = "demo"
    default_interval = 3.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._tick = 0
        self._rng = random.Random(7)
        self._tokens: dict[str, list[int]] = {}

    async def poll(self) -> IngestBatch:
        now = utcnow()
        self._tick += 1
        batch = IngestBatch()
        for i, (name, harness, loc, state, msg, phase_names, current, models) in enumerate(_RUNS):
            run_id = f"{self.name}:{name}"
            if state == RunState.working:
                current = min(current + self._tick // 20, len(phase_names) - 1)
            phases = []
            for n, pname in enumerate(phase_names):
                if n < current:
                    pstate = PhaseState.done
                elif n == current:
                    pstate = {RunState.waiting: PhaseState.waiting,
                              RunState.failed: PhaseState.failed,
                              RunState.review: PhaseState.done}.get(state, PhaseState.active)
                else:
                    pstate = PhaseState.todo
                phases.append(Phase(id=str(n), name=pname, state=pstate,
                                    started_at=now - timedelta(minutes=(len(phase_names) - n) * 7)
                                    if pstate != PhaseState.todo else None))
            grow = state == RunState.working
            counters = self._tokens.setdefault(name, [self._rng.randint(200, 900) * 1000
                                                      for _ in models])
            if grow:
                counters[:] = [c + self._rng.randint(2_000, 9_000) for c in counters]
            uses = [ModelUse(model=m, provider=p, role=r, input_tokens=int(c * 0.8),
                             output_tokens=int(c * 0.2))
                    for (m, p, r), c in zip(models, counters, strict=True)]
            batch.runs.append(RunPatch(
                id=run_id, source=self.name, harness=harness, title=name, project=name,
                location=loc, host="demo-host" if loc == Location.local else "cloud",
                cwd=f"~/code/{name}", branch="main", state=state, message=msg,
                started_at=now - timedelta(minutes=20 + i * 9), phases=phases, models=uses,
                eta=now + timedelta(minutes=9 + i * 6) if grow else None,
                log_tail=[f"$ step {current + 1}", msg], updated_at=now,
            ))
        hour = now.replace(minute=0, second=0, microsecond=0)
        for model, provider, base in (("claude-opus-5-5", "anthropic", 2_300_000),
                                      ("claude-sonnet-5-5", "anthropic", 1_500_000),
                                      ("claude-haiku-5-5", "anthropic", 300_000),
                                      ("kimi-k2", "moonshot", 1_600_000)):
            for days_ago in range(7):
                day = hour.replace(hour=0) - timedelta(days=days_ago)
                jitter = random.Random(f"{model}:{days_ago}").random()
                growth = 1 + self._tick / 500 if days_ago == 0 else 1
                total = int(base * (0.4 + jitter) * growth)
                batch.usage.append(Usage(provider=provider, model=model, bucket_start=day,
                                         bucket_width="1d", source=self.name,
                                         input_tokens=int(total * 0.8),
                                         output_tokens=int(total * 0.2)))
        batch.balances = [
            Balance(provider="anthropic", source=self.name, kind="limit", amount=640, limit=1000),
            Balance(provider="moonshot", source=self.name, kind="prepaid", amount=38.4),
        ]
        batch.quotas = [
            QuotaWindow(
                id=f"{self.name}:claude_5h", provider="anthropic", source=self.name,
                label="Claude 5h", window="5h", remaining_pct=74.0, used_pct=26.0,
                resets_at=now + timedelta(hours=2, minutes=14), updated_at=now,
            ),
            QuotaWindow(
                id=f"{self.name}:claude_7d", provider="anthropic", source=self.name,
                label="Claude Weekly", window="7d", remaining_pct=61.0, used_pct=39.0,
                resets_at=now + timedelta(days=3, hours=4), updated_at=now,
            ),
            QuotaWindow(
                id=f"{self.name}:claude_fable", provider="anthropic", source=self.name,
                label="Claude Fable", window="Fable", scope="fable",
                remaining_pct=88.0, used_pct=12.0,
                resets_at=now + timedelta(days=3, hours=4), updated_at=now,
            ),
            QuotaWindow(
                id=f"{self.name}:gemini_5h", provider="google", source=self.name,
                label="Gemini 5h", window="5h", remaining_pct=91.0, used_pct=9.0,
                resets_at=now + timedelta(hours=3, minutes=48), updated_at=now,
            ),
            QuotaWindow(
                id=f"{self.name}:gemini_7d", provider="google", source=self.name,
                label="Gemini Weekly", window="7d", remaining_pct=46.0, used_pct=54.0,
                resets_at=now + timedelta(days=4, hours=11), updated_at=now,
            ),
        ]
        return batch
