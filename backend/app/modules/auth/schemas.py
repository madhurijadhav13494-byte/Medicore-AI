"""Pydantic schemas for multi-tenant provisioning, authentication, sessions, and audit logs."""

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.core.security import Role

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,98}[a-z0-9]$")


def _validate_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address format")
    return cleaned


class TenantCreate(BaseModel):
    """Request payload for provisioning an isolated hospital tenant."""

    name: str = Field(min_length=2, max_length=255)
    slug: str = Field(min_length=2, max_length=100)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    consent_policy_version: str = Field(default="1.0", min_length=1, max_length=64)
    data_retention_days: int = Field(default=2555, ge=1)
    admin_email: str | None = None
    admin_full_name: str | None = None
    admin_password: str | None = Field(default=None, min_length=8)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _SLUG_RE.match(cleaned):
            raise ValueError(
                "Slug must be lowercase alphanumeric with hyphens, 2-100 chars"
            )
        return cleaned

    @field_validator("admin_email")
    @classmethod
    def validate_admin_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_email(value)


class TenantResponse(BaseModel):
    """Provisioned hospital tenant metadata (isolated from patient PHI)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    status: str
    consent_policy_version: str
    data_retention_days: int
    timezone: str
    s3_prefix: str
    created_at: datetime
    initial_admin_id: uuid.UUID | None = None


class RegisterRequest(BaseModel):
    """User registration payload scoped to a hospital tenant."""

    hospital_id: str = Field(
        min_length=1,
        max_length=128,
        validation_alias=AliasChoices("hospital_id", "hospital_slug"),
    )
    email: str
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=255)
    role: Role = Role.PATIENT
    phone: str | None = Field(default=None, max_length=32)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class RegisterResponse(BaseModel):
    """Result of user registration prior to account verification."""

    user_id: uuid.UUID
    hospital_id: uuid.UUID
    email: str
    role: Role
    status: str
    is_verified: bool
    verification_token: str | None = None


class VerifyAccountRequest(BaseModel):
    """Payload to verify and activate a newly registered user account."""

    email: str
    verification_token: str = Field(min_length=6)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class VerifyAccountResponse(BaseModel):
    """Result of account verification."""

    user_id: uuid.UUID
    hospital_id: uuid.UUID
    is_verified: bool
    status: str


class LoginRequest(BaseModel):
    """Credentials for JWT login."""

    email: str
    password: str = Field(min_length=1)
    hospital_id: str | None = None
    device_metadata: dict[str, Any] | None = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class UserProfileResponse(BaseModel):
    """Authenticated user profile and granted RBAC permissions."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID | None = None
    email: str
    role: Role
    full_name: str
    phone: str | None = None
    is_verified: bool
    status: str
    permissions: list[str] = Field(default_factory=list)
    created_at: datetime


class TokenPairResponse(BaseModel):
    """JWT access and refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    session_id: uuid.UUID | None = None
    user: UserProfileResponse | None = None


class RefreshTokenRequest(BaseModel):
    """Refresh token rotation request."""

    refresh_token: str = Field(min_length=10)


class PasswordRecoveryRequest(BaseModel):
    """Initiate password recovery for an email address."""

    email: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class PasswordRecoveryConfirmRequest(BaseModel):
    """Complete password recovery with reset token and new password."""

    email: str
    reset_token: str = Field(min_length=6)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)


class PasswordRecoveryResponse(BaseModel):
    """Response for password recovery request or confirmation."""

    status: str
    message: str
    reset_token: str | None = None


class UserProfileUpdateRequest(BaseModel):
    """Update authenticated user's own profile or password."""

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class SessionResponse(BaseModel):
    """Active or revoked user authentication session."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    hospital_id: uuid.UUID | None = None
    device_metadata: dict[str, Any] | None = None
    expires_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime
    is_active: bool


class SessionListResponse(BaseModel):
    """List of user sessions."""

    sessions: list[SessionResponse]
    total: int


class AuditLogResponse(BaseModel):
    """Immutable audit log entry."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    actor_role: str | None = None
    action: str
    resource_type: str
    resource_id: uuid.UUID | None = None
    outcome: str
    details: dict[str, Any] | None = None
    occurred_at: datetime


class AuditLogListResponse(BaseModel):
    """Paginated list of audit log entries."""

    items: list[AuditLogResponse]
    total: int


class TenantCompliancePolicyResponse(BaseModel):
    """Hospital-level consent, data retention, and encryption compliance policy."""

    hospital_id: uuid.UUID
    hospital_name: str
    consent_policy_version: str
    data_retention_days: int
    encryption_in_transit: str = "TLS 1.2+"
    encryption_at_rest: str = "AES256"


class TenantCompliancePolicyUpdateRequest(BaseModel):
    """Update consent policy version or data retention period for a hospital tenant."""

    consent_policy_version: str | None = Field(default=None, min_length=1, max_length=64)
    data_retention_days: int | None = Field(default=None, ge=30, le=36500)


class DepartmentSummary(BaseModel):
    """Department staffing and active shift summary."""

    name: str
    head_count: int
    on_duty_count: int
    utilization_pct: int


class StaffShiftItem(BaseModel):
    """Staff member shift and attendance record."""

    user_id: uuid.UUID
    full_name: str
    email: str
    role: str
    department: str
    shift_window: str
    attendance_status: str


class DoctorWorkloadItem(BaseModel):
    """Clinician workload and encounter capacity summary."""

    user_id: uuid.UUID
    doctor_name: str
    department: str
    assigned_patients: int
    completed_encounters: int
    capacity_pct: int


class HospitalAdminOverviewResponse(BaseModel):
    """Hospital Admin dashboard payload for departments, shifts, workload, and compliance."""

    hospital_id: uuid.UUID
    hospital_name: str
    compliance: TenantCompliancePolicyResponse
    departments: list[DepartmentSummary]
    staff_shifts: list[StaffShiftItem]
    doctor_workload: list[DoctorWorkloadItem]
