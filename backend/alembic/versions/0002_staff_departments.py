"""Add departments, staff_profiles, doctor_schedules, staff_attendance, and appointments tables.

Revision ID: 0002_staff_departments
Revises: 0001_initial_foundation
Create Date: 2026-12-10 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_staff_departments"
down_revision: str | Sequence[str] | None = "0001_initial_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_TABLES = (
    "departments",
    "staff_profiles",
    "doctor_schedules",
    "staff_attendance",
    "appointments",
)


def upgrade() -> None:
    """Create staff, department, schedule, attendance, and appointment tables with RLS."""
    op.create_table(
        "departments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("head_doctor_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_departments_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_departments")),
        sa.UniqueConstraint("hospital_id", "code", name="uq_departments_hospital_code"),
        sa.UniqueConstraint("hospital_id", "name", name="uq_departments_hospital_name"),
    )
    op.create_index(
        op.f("ix_departments_hospital_id"), "departments", ["hospital_id"], unique=False
    )

    op.create_table(
        "staff_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("specialization", sa.String(length=150), nullable=True),
        sa.Column("license_number", sa.String(length=100), nullable=True),
        sa.Column("qualification", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("consultation_fee", sa.Integer(), nullable=True),
        sa.Column(
            "is_available",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'on_leave', 'inactive')",
            name=op.f("ck_staff_profiles_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_staff_profiles_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_staff_profiles_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_staff_profiles_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staff_profiles")),
    )
    op.create_index(
        op.f("ix_staff_profiles_department_id"),
        "staff_profiles",
        ["department_id"],
        unique=False,
    )
    op.create_index(
        "ix_staff_profiles_hospital_dept",
        "staff_profiles",
        ["hospital_id", "department_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_staff_profiles_hospital_id"),
        "staff_profiles",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        "ix_staff_profiles_hospital_role",
        "staff_profiles",
        ["hospital_id", "role"],
        unique=False,
    )
    op.create_index(op.f("ix_staff_profiles_user_id"), "staff_profiles", ["user_id"], unique=False)

    op.create_table(
        "doctor_schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("doctor_id", sa.Uuid(), nullable=False),
        sa.Column("day_of_week", sa.Integer(), nullable=True),
        sa.Column("schedule_date", sa.Date(), nullable=True),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column(
            "slot_duration_minutes",
            sa.Integer(),
            server_default=sa.text("30"),
            nullable=False,
        ),
        sa.Column(
            "is_available",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "is_recurring",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("override_reason", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "day_of_week IS NULL OR (day_of_week >= 0 AND day_of_week <= 6)",
            name=op.f("ck_doctor_schedules_day_of_week_valid"),
        ),
        sa.CheckConstraint(
            "slot_duration_minutes > 0",
            name=op.f("ck_doctor_schedules_slot_duration_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["doctor_id"],
            ["staff_profiles.id"],
            name=op.f("fk_doctor_schedules_doctor_id_staff_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_doctor_schedules_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_doctor_schedules")),
    )
    op.create_index(
        "ix_doctor_schedules_doctor_date",
        "doctor_schedules",
        ["doctor_id", "schedule_date"],
        unique=False,
    )
    op.create_index(
        "ix_doctor_schedules_doctor_day",
        "doctor_schedules",
        ["doctor_id", "day_of_week"],
        unique=False,
    )
    op.create_index(
        op.f("ix_doctor_schedules_doctor_id"),
        "doctor_schedules",
        ["doctor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_doctor_schedules_hospital_id"),
        "doctor_schedules",
        ["hospital_id"],
        unique=False,
    )

    op.create_table(
        "staff_attendance",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.Uuid(), nullable=False),
        sa.Column("shift_date", sa.Date(), nullable=False),
        sa.Column("shift_start", sa.Time(), nullable=False),
        sa.Column("shift_end", sa.Time(), nullable=False),
        sa.Column("shift_window", sa.String(length=64), nullable=False),
        sa.Column(
            "attendance_status",
            sa.String(length=32),
            server_default=sa.text("'scheduled'"),
            nullable=False,
        ),
        sa.Column("check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attendance_status IN ('scheduled', 'on_duty', 'checked_out', 'on_leave', 'absent')",
            name=op.f("ck_staff_attendance_attendance_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_staff_attendance_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["staff_id"],
            ["staff_profiles.id"],
            name=op.f("fk_staff_attendance_staff_id_staff_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staff_attendance")),
    )
    op.create_index(
        op.f("ix_staff_attendance_hospital_id"),
        "staff_attendance",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_staff_attendance_shift_date"),
        "staff_attendance",
        ["shift_date"],
        unique=False,
    )
    op.create_index(
        "ix_staff_attendance_staff_date",
        "staff_attendance",
        ["staff_id", "shift_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_staff_attendance_staff_id"),
        "staff_attendance",
        ["staff_id"],
        unique=False,
    )

    op.create_table(
        "appointments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("doctor_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("patient_name", sa.String(length=255), nullable=True),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'scheduled'"),
            nullable=False,
        ),
        sa.Column(
            "appointment_type",
            sa.String(length=32),
            server_default=sa.text("'routine'"),
            nullable=False,
        ),
        sa.Column(
            "is_emergency_override",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "reminder_sent",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN "
            "('scheduled', 'checked_in', 'in_progress', 'completed', 'cancelled', 'no_show')",
            name=op.f("ck_appointments_status_valid"),
        ),
        sa.CheckConstraint(
            "appointment_type IN ('routine', 'follow_up', 'emergency')",
            name=op.f("ck_appointments_appointment_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["doctor_id"],
            ["staff_profiles.id"],
            name=op.f("fk_appointments_doctor_id_staff_profiles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_appointments_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appointments")),
    )
    op.create_index(
        "ix_appointments_doctor_start",
        "appointments",
        ["doctor_id", "scheduled_start"],
        unique=False,
    )
    op.create_index(
        op.f("ix_appointments_doctor_id"),
        "appointments",
        ["doctor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_appointments_hospital_id"),
        "appointments",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        "ix_appointments_hospital_start",
        "appointments",
        ["hospital_id", "scheduled_start"],
        unique=False,
    )
    op.create_index(
        op.f("ix_appointments_patient_id"),
        "appointments",
        ["patient_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_appointments_scheduled_start"),
        "appointments",
        ["scheduled_start"],
        unique=False,
    )

    for table_name in _TENANT_TABLES:
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table_name}_tenant_isolation ON {table_name}
            USING (
                NULLIF(current_setting('app.current_hospital_id', true), '') IS NULL
                OR hospital_id::text = current_setting('app.current_hospital_id', true)
            )
            """
        )


def downgrade() -> None:
    """Drop staff, department, schedule, attendance, and appointment tables."""
    for table_name in reversed(_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")
        op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    op.drop_index(op.f("ix_appointments_scheduled_start"), table_name="appointments")
    op.drop_index(op.f("ix_appointments_patient_id"), table_name="appointments")
    op.drop_index("ix_appointments_hospital_start", table_name="appointments")
    op.drop_index(op.f("ix_appointments_hospital_id"), table_name="appointments")
    op.drop_index(op.f("ix_appointments_doctor_id"), table_name="appointments")
    op.drop_index("ix_appointments_doctor_start", table_name="appointments")
    op.drop_table("appointments")

    op.drop_index(op.f("ix_staff_attendance_staff_id"), table_name="staff_attendance")
    op.drop_index("ix_staff_attendance_staff_date", table_name="staff_attendance")
    op.drop_index(op.f("ix_staff_attendance_shift_date"), table_name="staff_attendance")
    op.drop_index(op.f("ix_staff_attendance_hospital_id"), table_name="staff_attendance")
    op.drop_table("staff_attendance")

    op.drop_index(op.f("ix_doctor_schedules_hospital_id"), table_name="doctor_schedules")
    op.drop_index(op.f("ix_doctor_schedules_doctor_id"), table_name="doctor_schedules")
    op.drop_index("ix_doctor_schedules_doctor_day", table_name="doctor_schedules")
    op.drop_index("ix_doctor_schedules_doctor_date", table_name="doctor_schedules")
    op.drop_table("doctor_schedules")

    op.drop_index(op.f("ix_staff_profiles_user_id"), table_name="staff_profiles")
    op.drop_index("ix_staff_profiles_hospital_role", table_name="staff_profiles")
    op.drop_index(op.f("ix_staff_profiles_hospital_id"), table_name="staff_profiles")
    op.drop_index("ix_staff_profiles_hospital_dept", table_name="staff_profiles")
    op.drop_index(op.f("ix_staff_profiles_department_id"), table_name="staff_profiles")
    op.drop_table("staff_profiles")

    op.drop_index(op.f("ix_departments_hospital_id"), table_name="departments")
    op.drop_table("departments")
