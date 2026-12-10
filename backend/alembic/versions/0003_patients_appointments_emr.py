"""Add patients, medical_documents, EMR, and appointment recurrence/status updates.

Revision ID: 0003_patients_appointments_emr
Revises: 0002_staff_departments
Create Date: 2026-12-10 19:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_patients_appointments_emr"
down_revision: str | Sequence[str] | None = "0002_staff_departments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_TABLES = (
    "patients",
    "medical_documents",
    "medical_records",
    "medical_record_versions",
    "prescriptions",
)

_JSON_VARIANT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Create patient, document, and EMR tables, and add appointment recurrence/conflict indexes."""
    op.create_table(
        "patients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("patient_number", sa.String(length=64), nullable=False),
        sa.Column("mrn", sa.String(length=64), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("date_of_birth", sa.String(length=32), nullable=False),
        sa.Column("gender", sa.String(length=32), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("blood_group", sa.String(length=16), nullable=True),
        sa.Column("emergency_contact_name", sa.String(length=255), nullable=True),
        sa.Column("emergency_contact_phone", sa.String(length=32), nullable=True),
        sa.Column("emergency_contact_relation", sa.String(length=64), nullable=True),
        sa.Column(
            "allergies",
            _JSON_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "medications",
            _JSON_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "existing_conditions",
            _JSON_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "previous_visits",
            _JSON_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), nullable=True),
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
            name=op.f("fk_patients_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_patients")),
        sa.UniqueConstraint(
            "hospital_id",
            "patient_number",
            name="uq_patients_hospital_patient_number",
        ),
    )
    op.create_index(op.f("ix_patients_hospital_id"), "patients", ["hospital_id"], unique=False)
    op.create_index(
        "ix_patients_hospital_full_name",
        "patients",
        ["hospital_id", "full_name"],
        unique=False,
    )
    op.create_index("ix_patients_hospital_mrn", "patients", ["hospital_id", "mrn"], unique=False)
    op.create_index(
        op.f("ix_patients_patient_number"), "patients", ["patient_number"], unique=False
    )
    op.create_index(op.f("ix_patients_user_id"), "patients", ["user_id"], unique=False)

    op.create_table(
        "medical_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "document_type",
            sa.String(length=64),
            server_default=sa.text("'other'"),
            nullable=False,
        ),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column(
            "content_type",
            sa.String(length=128),
            server_default=sa.text("'application/octet-stream'"),
            nullable=False,
        ),
        sa.Column(
            "file_size_bytes",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("s3_key", sa.String(length=512), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_medical_documents_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name=op.f("fk_medical_documents_patient_id_patients"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_medical_documents")),
    )
    op.create_index(
        op.f("ix_medical_documents_hospital_id"),
        "medical_documents",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_medical_documents_patient_id"),
        "medical_documents",
        ["patient_id"],
        unique=False,
    )
    op.create_index(
        "ix_medical_documents_patient_uploaded",
        "medical_documents",
        ["patient_id", "uploaded_at"],
        unique=False,
    )

    op.create_table(
        "medical_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column(
            "encounter_type",
            sa.String(length=64),
            server_default=sa.text("'consultation'"),
            nullable=False,
        ),
        sa.Column(
            "current_version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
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
            name=op.f("fk_medical_records_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_medical_records")),
    )
    op.create_index(
        op.f("ix_medical_records_hospital_id"),
        "medical_records",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        "ix_medical_records_hospital_patient",
        "medical_records",
        ["hospital_id", "patient_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_medical_records_patient_id"),
        "medical_records",
        ["patient_id"],
        unique=False,
    )

    op.create_table(
        "medical_record_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("author_user_id", sa.Uuid(), nullable=False),
        sa.Column("author_role", sa.String(length=32), nullable=False),
        sa.Column("encounter_type", sa.String(length=64), nullable=False),
        sa.Column("chief_complaint", sa.String(length=500), nullable=False),
        sa.Column("clinical_notes", sa.Text(), nullable=False),
        sa.Column(
            "vitals",
            _JSON_VARIANT,
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "diagnosis_codes",
            _JSON_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("treatment_plan", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_medical_record_versions_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["medical_records.id"],
            name=op.f("fk_medical_record_versions_record_id_medical_records"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_medical_record_versions")),
        sa.UniqueConstraint("record_id", "version", name="uq_medical_record_versions_record_ver"),
    )
    op.create_index(
        op.f("ix_medical_record_versions_hospital_id"),
        "medical_record_versions",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        "ix_medical_record_versions_patient_created",
        "medical_record_versions",
        ["patient_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_medical_record_versions_patient_id"),
        "medical_record_versions",
        ["patient_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_medical_record_versions_record_id"),
        "medical_record_versions",
        ["record_id"],
        unique=False,
    )

    op.create_table(
        "prescriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hospital_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=True),
        sa.Column("prescribed_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("medication_name", sa.String(length=255), nullable=False),
        sa.Column("dosage", sa.String(length=128), nullable=False),
        sa.Column("frequency", sa.String(length=128), nullable=False),
        sa.Column(
            "duration_days",
            sa.Integer(),
            server_default=sa.text("7"),
            nullable=False,
        ),
        sa.Column("instructions", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["hospital_id"],
            ["hospitals.id"],
            name=op.f("fk_prescriptions_hospital_id_hospitals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["medical_records.id"],
            name=op.f("fk_prescriptions_record_id_medical_records"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prescriptions")),
    )
    op.create_index(
        op.f("ix_prescriptions_hospital_id"),
        "prescriptions",
        ["hospital_id"],
        unique=False,
    )
    op.create_index(
        "ix_prescriptions_hospital_patient",
        "prescriptions",
        ["hospital_id", "patient_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_prescriptions_patient_id"),
        "prescriptions",
        ["patient_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_prescriptions_record_id"),
        "prescriptions",
        ["record_id"],
        unique=False,
    )

    op.add_column(
        "appointments",
        sa.Column(
            "is_recurring",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "appointments",
        sa.Column("recurrence_rule", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("recurrence_group_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint(op.f("ck_appointments_status_valid"), "appointments", type_="check")
    op.create_check_constraint(
        op.f("ck_appointments_status_valid"),
        "appointments",
        "status IN ('scheduled', 'confirmed', 'checked_in', "
        "'in_progress', 'completed', 'cancelled', 'no_show')",
    )
    op.create_index(
        "ix_appointments_doctor_slot_window",
        "appointments",
        ["doctor_id", "scheduled_start", "scheduled_end"],
        unique=False,
        postgresql_where=sa.text("status != 'cancelled' AND is_emergency_override = false"),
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
    """Drop patient, document, and EMR tables and revert appointment schema extensions."""
    for table_name in reversed(_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")
        op.execute(f"ALTER TABLE {table_name} DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_appointments_doctor_slot_window", table_name="appointments")
    op.drop_constraint(op.f("ck_appointments_status_valid"), "appointments", type_="check")
    op.create_check_constraint(
        op.f("ck_appointments_status_valid"),
        "appointments",
        "status IN ('scheduled', 'checked_in', 'in_progress', 'completed', 'cancelled', 'no_show')",
    )
    op.drop_column("appointments", "cancelled_at")
    op.drop_column("appointments", "confirmed_at")
    op.drop_column("appointments", "recurrence_group_id")
    op.drop_column("appointments", "recurrence_rule")
    op.drop_column("appointments", "is_recurring")

    op.drop_index(op.f("ix_prescriptions_record_id"), table_name="prescriptions")
    op.drop_index(op.f("ix_prescriptions_patient_id"), table_name="prescriptions")
    op.drop_index("ix_prescriptions_hospital_patient", table_name="prescriptions")
    op.drop_index(op.f("ix_prescriptions_hospital_id"), table_name="prescriptions")
    op.drop_table("prescriptions")

    op.drop_index(
        op.f("ix_medical_record_versions_record_id"),
        table_name="medical_record_versions",
    )
    op.drop_index(
        op.f("ix_medical_record_versions_patient_id"),
        table_name="medical_record_versions",
    )
    op.drop_index(
        "ix_medical_record_versions_patient_created",
        table_name="medical_record_versions",
    )
    op.drop_index(
        op.f("ix_medical_record_versions_hospital_id"),
        table_name="medical_record_versions",
    )
    op.drop_table("medical_record_versions")

    op.drop_index(op.f("ix_medical_records_patient_id"), table_name="medical_records")
    op.drop_index("ix_medical_records_hospital_patient", table_name="medical_records")
    op.drop_index(op.f("ix_medical_records_hospital_id"), table_name="medical_records")
    op.drop_table("medical_records")

    op.drop_index("ix_medical_documents_patient_uploaded", table_name="medical_documents")
    op.drop_index(op.f("ix_medical_documents_patient_id"), table_name="medical_documents")
    op.drop_index(op.f("ix_medical_documents_hospital_id"), table_name="medical_documents")
    op.drop_table("medical_documents")

    op.drop_index(op.f("ix_patients_user_id"), table_name="patients")
    op.drop_index(op.f("ix_patients_patient_number"), table_name="patients")
    op.drop_index("ix_patients_hospital_mrn", table_name="patients")
    op.drop_index("ix_patients_hospital_full_name", table_name="patients")
    op.drop_index(op.f("ix_patients_hospital_id"), table_name="patients")
    op.drop_table("patients")
