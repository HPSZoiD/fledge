from pydantic import BaseModel, Field
from typing import Optional


class WorkerConfig(BaseModel):
    name: str
    base_url: str = "https://api.groq.com/openai/v1"
    api_key: str
    model: str
    max_concurrency: int = 5


class PromptResult(BaseModel):
    prompt: str
    response: str
    model: str
    worker_id: int
    latency: float
    error: Optional[str] = None
