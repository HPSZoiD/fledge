from __future__ import annotations
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional
from datetime import datetime, timezone


class RunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    STOPPED = "stopped"


class SessionState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    STOPPED = "stopped"
    COMPLETED = "completed"


@dataclass
class APIConfig:
    api_id: str
    base_url: str
    api_key: str
    model: str
    max_tokens: int = 1024
    temperature: float = 0.0
    timeout: float = 60.0

    @property
    def normalized_model(self) -> str:
        return self.model.strip().lower()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PromptItem:
    index: int
    text: str


@dataclass
class DistillationConfig:
    session_id: str
    prompts: list[PromptItem] = field(default_factory=list)
    apis: list[APIConfig] = field(default_factory=list)
    max_concurrency: int = 4
    max_retries: int = 4
    backoff_base: float = 0.5
    backoff_cap: float = 30.0


@dataclass
class PromptRecord:
    record_id: Optional[int]
    session_id: str
    api_id: str
    model: str
    prompt_index: int
    prompt_text: str
    response_text: str
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str
    latency_ms: int
    status: str
    error: Optional[str]
    created_at: str


@dataclass
class SessionRecord:
    session_id: str
    name: str
    state: str
    config_json: str
    created_at: str
    updated_at: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
