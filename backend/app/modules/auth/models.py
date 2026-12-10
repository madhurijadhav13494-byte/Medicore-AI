"""SQLAlchemy ORM models for multi-tenant hospitals, users, sessions, and audit logs."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.security import Role
from app.db.base import Base


class HospitalStatus(StrEnum):
    """Lifecycle states for a hospital tenant."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


class UserStatus(StrEnum):
    """Account lifecycle states for a platform user."""

    PENDING_VERIFICATION = "pending_verification"
    ACTIVE = "active"
    LOCKED = "locked"
    DEACTIVATED = "deactivated"


class AuditOutcome(StrEnum):
    """Recorded outcomes for immutable audit trail entries."""

    SUCCESS = "success"
    DENIED = "denied"
    ERROR = "error"


_JSONB_TYPE = JSON().with_variant(JSONB(), "postgresql")
_VALID_HOSPITAL_STATUSES = ", ".join(f"'{s.value}'" for s in HospitalStatus)
_VALID_USER_STATUSES = ", ".join(f"'{s.value}'" for s in UserStatus)
_VALID_USER_ROLES = ", ".join(f"'{r.value}'" for r in Role)
_VALID_AUDIT_OUTCOMES = ", ".join(f"'{o.value}'" for o in AuditOutcome)


class Hospital(Base):
    """Independent hospital or healthcare organization tenant (HOSPITALS)."""

    __tablename__ = "hospitals"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_VALID_HOSPITAL_STATUSES})",
            name="status_valid",
        ),
        CheckConstraint(
            "data_retention_days > 0",
            name="data_retention_days_positive",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=HospitalStatus.ACTIVE.value,
        server_default=text(f"'{HospitalStatus.ACTIVE.value}'"),
    )
    consent_policy_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="1.0",
        server_default=text("'1.0'"),
    )
    data_retention_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=2555,
        server_default=text("2555"),
    )
    timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="UTC",
        server_default=text("'UTC'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    users: Mapped[list["User"]] = relationship(
        back_populates="hospital",
        cascade="all, delete-orphan",
    )
    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="hospital",
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="hospital",
    )


class User(Base):
    """Platform user account with RBAC role and tenant scoping (USERS)."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            f"role IN ({_VALID_USER_ROLES})",
            name="role_valid",
        ),
        CheckConstraint(
            f"status IN ({_VALID_USER_STATUSES})",
            name="status_valid",
        ),
        CheckConstraint(
            f"role = '{Role.SUPER_ADMIN.value}' OR hospital_id IS NOT NULL",
            name="hospital_id_required_for_tenant_roles",
        ),
        Index("ix_users_hospital_role", "hospital_id", "role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=UserStatus.PENDING_VERIFICATION.value,
        server_default=text(f"'{UserStatus.PENDING_VERIFICATION.value}'"),
    )
    password_reset_token_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_reset_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    hospital: Mapped[Hospital | None] = relationship(back_populates="users")
    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="actor_user",
    )


class UserSession(Base):
    """Authentication session with refresh token hash and revocation state (USER_SESSIONS)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_expires", "user_id", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    device_metadata: Mapped[dict[str, Any] | None] = mapped_column(_JSONB_TYPE, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="sessions")
    hospital: Mapped[Hospital | None] = relationship(back_populates="sessions")


class AuditLog(Base):
    """Immutable append-only audit trail for sensitive operations (AUDIT_LOGS)."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(
            f"outcome IN ({_VALID_AUDIT_OUTCOMES})",
            name="outcome_valid",
        ),
        Index("ix_audit_logs_hospital_occurred", "hospital_id", "occurred_at"),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    hospital_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(_JSONB_TYPE, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )

    hospital: Mapped[Hospital | None] = relationship(back_populates="audit_logs")
    actor_user: Mapped[User | None] = relationship(back_populates="audit_logs")
