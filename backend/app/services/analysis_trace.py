from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StageEvent:
    name: str
    status: str
    started_at_ms: int
    finished_at_ms: int | None = None
    detail: str | None = None

    @property
    def duration_ms(self) -> int | None:
        if self.finished_at_ms is None:
            return None
        return max(0, self.finished_at_ms - self.started_at_ms)


@dataclass
class AnalysisTrace:
    analysis_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    stages: list[StageEvent] = field(default_factory=list)

    def start(self, name: str, detail: str | None = None) -> int:
        self.stages.append(StageEvent(
            name=name,
            status="running",
            started_at_ms=int(time.time() * 1000),
            detail=detail,
        ))
        return len(self.stages) - 1

    def finish(self, index: int, detail: str | None = None) -> None:
        item = self.stages[index]
        item.status = "completed"
        item.finished_at_ms = int(time.time() * 1000)
        if detail:
            item.detail = detail

    def fail(self, index: int, detail: str) -> None:
        item = self.stages[index]
        item.status = "failed"
        item.finished_at_ms = int(time.time() * 1000)
        item.detail = detail[:400]

    def public(self) -> dict[str, Any]:
        return {
            "analysis_id": self.analysis_id,
            "stages": [
                {
                    "name": s.name,
                    "status": s.status,
                    "duration_ms": s.duration_ms,
                    "detail": s.detail,
                }
                for s in self.stages
            ],
        }
