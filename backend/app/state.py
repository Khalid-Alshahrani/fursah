"""Typed state shared by the single-agent discovery workflow."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field


class WorkflowState(BaseModel):
    request_id: str
    user_profile: dict[str, Any] = Field(default_factory=dict)
    query: str
    filters: dict[str, Any] = Field(default_factory=dict)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    eligibility: dict[str, Any] = Field(default_factory=dict)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    retry_count: int = 0
    current_step: str = "request_understanding"
    route: str = "primary"
    reference_time: datetime
    status: str | None = None
    errors: list[str] = Field(default_factory=list)
