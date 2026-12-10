"""Tenancy primitives shared by every service."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import IntEnum, StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    KNOWLEDGE_MANAGER = "knowledge_manager"
    EDITOR = "editor"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class Classification(IntEnum):
    """Ordered disclosure classification; a questionnaire's disclosure level caps a run."""

    PUBLIC = 0
    NDA = 1
    INTERNAL = 2
    RESTRICTED = 3

    @classmethod
    def parse(cls, value: str) -> Classification:
        return cls[value.upper()]


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Who is acting, in which tenant. Built once per request/job and passed down explicitly."""

    tenant_id: uuid.UUID
    user_id: uuid.UUID | None
    role: Role

    def has_any(self, *roles: Role) -> bool:
        return self.role in roles
