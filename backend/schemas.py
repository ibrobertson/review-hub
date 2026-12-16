"""Pydantic request schemas for ReviewSTUDIO backend routes."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ProjectUpsert(BaseModel):
    slug: str
    name: str
    description: str = ""
    departments: list[dict[str, Any]] | None = None


class ProjectPatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    storage_quota_mb: int | None = None
    owner_user_id: int | None = None


class QuestionIn(BaseModel):
    q: str
    options: list[str] = Field(default_factory=list)
    proposal: int = -1


class ReviewUpdate(BaseModel):
    status: str | None = None
    title: str | None = None
    dept: str | None = None
    agent: str | None = None
    work_order: str | None = None
    thread_key: str | None = None
    round_label: str | None = None
    note: str | None = None
    branch: str | None = None
    pr_url: str | None = None


class AnswerItem(BaseModel):
    q_index: int
    question: str = ""
    answer: str = ""
    is_proposal: bool = False
    pow_wow: bool = False
    comment: str = ""


class FeedbackIn(BaseModel):
    answers: list[AnswerItem] = Field(default_factory=list)
    general_comment: str = ""
    decision: str = "answered"  # approved | changes_requested | answered | pow_wow
    author_name: str = ""


class RedlineIn(BaseModel):
    media_id: int | None = None
    media_filename: str = ""
    kind: str = "image_redline"  # image_redline | video_frame_redline | video_comments | audio_comments | model3d_redline
    timestamp_sec: float | None = None
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    overall_comment: str = ""
    frame_data_url: str | None = None
    author_name: str = ""


class RedlineUpdateIn(BaseModel):
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    overall_comment: str = ""
    timestamp_sec: float | None = None
    frame_data_url: str | None = None


class DecisionAnswerIn(BaseModel):
    answer: str = ""
    comment: str = ""
    pow_wow: bool = False
    resolve: bool = False


class TicketCreate(BaseModel):
    project_slug: str
    title: str
    type: str = "task"
    area: str = "unsure"
    priority: str = "soon"
    milestone: str = "producer decides"
    details: str = ""
    review_id: str = ""
    media_filename: str = ""
    attachment_data_url: str | None = None
    author_name: str = ""


class TicketUpdate(BaseModel):
    title: str | None = None
    details: str | None = None
    type: str | None = None
    status: str | None = None
    filed_as: str | None = None
    priority: str | None = None
    area: str | None = None
    milestone: str | None = None


class BoardPublishIn(BaseModel):
    name: str | None = None
    departments: list[dict[str, Any]] | None = None
    board: dict[str, Any]
    roadmap_html: str = ""
    filed_tickets: list[dict[str, Any]] = Field(default_factory=list)


class InboxAckIn(BaseModel):
    feedback_ids: list[int] = Field(default_factory=list)
    redline_ids: list[int] = Field(default_factory=list)
    decision_ids: list[int] = Field(default_factory=list)
    ticket_ids: list[str] = Field(default_factory=list)
    reply_ids: list[int] = Field(default_factory=list)
    collected_by: str = "producer"


class SetupOwnerIn(BaseModel):
    username: str
    display_name: str = ""
    password: str


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class ShareSessionIn(BaseModel):
    token: str


class GrantIn(BaseModel):
    scope_type: str  # 'project' | 'dept' | 'thread' | 'review'
    project_slug: str = ""
    scope_value: str
    permission: str = "commenter"


class CreateUserIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    can_create_projects: bool = False
    grants: list[GrantIn] = Field(default_factory=list)


class UpdateUserIn(BaseModel):
    display_name: str | None = None
    active: bool | None = None
    password: str | None = None
    can_create_projects: bool | None = None


class CreateShareIn(BaseModel):
    label: str = ""
    scope_type: str  # 'project' | 'thread' | 'review'
    project_slug: str = ""
    scope_value: str
    permission: str = "commenter"  # 'viewer' | 'commenter'
    expires_in_days: int | None = None


class CreateApiKeyIn(BaseModel):
    name: str = "Agent Key"
    project_slug: str = ""
    # None = never expires
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
