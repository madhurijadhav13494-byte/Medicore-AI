"""Tenant-scoped hospital KPI metrics, filtering, exports, and predictive decision support."""

import csv
import io
import json
from datetime import date

from pydantic import BaseModel, Field

from app.core.tenancy import validate_hospital_id
from app.modules.ai_assistant.llm_gateway import CLINICAL_DECISION_SUPPORT_DISCLAIMER


class DepartmentMetricRecord(BaseModel):
    """Single tenant-scoped operational metric datapoint."""

    hospital_id: str
    department: str
    metric_date: date
    admissions: int = Field(ge=0)
    avg_wait_minutes: float = Field(ge=0.0)
    bed_occupancy_rate: float = Field(ge=0.0, le=1.0)
    readmission_risk_score: float = Field(ge=0.0, le=1.0)


class KpiSummaryResponse(BaseModel):
    """Aggregated KPI summary for a hospital tenant."""

    hospital_id: str
    total_admissions: int
    avg_wait_minutes: float
    avg_bed_occupancy_rate: float
    record_count: int


class PredictiveForecastResponse(BaseModel):
    """Predictive analytics output labeled strictly as clinical/operational decision support."""

    hospital_id: str
    department: str | None
    predicted_bed_demand_rate: float
    predicted_readmission_risk: float
    decision_support_label: str = CLINICAL_DECISION_SUPPORT_DISCLAIMER
    requires_clinician_review: bool = True


class AnalyticsService:
    """Computes tenant-isolated KPIs, exports, and predictive decision-support outputs."""

    def __init__(self) -> None:
        self._records: list[DepartmentMetricRecord] = []

    def clear(self) -> None:
        self._records.clear()

    def ingest_metric(self, record: DepartmentMetricRecord) -> None:
        validate_hospital_id(record.hospital_id)
        self._records.append(record)

    def _filter_records(
        self,
        *,
        hospital_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        department: str | None = None,
    ) -> list[DepartmentMetricRecord]:
        clean_hospital = validate_hospital_id(hospital_id)
        dept_filter = department.strip().lower() if department else None
        results: list[DepartmentMetricRecord] = []
        for rec in self._records:
            if rec.hospital_id != clean_hospital:
                continue
            if start_date is not None and rec.metric_date < start_date:
                continue
            if end_date is not None and rec.metric_date > end_date:
                continue
            if dept_filter is not None and rec.department.lower() != dept_filter:
                continue
            results.append(rec)
        return results

    def get_kpi_summary(
        self,
        *,
        hospital_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        department: str | None = None,
    ) -> KpiSummaryResponse:
        rows = self._filter_records(
            hospital_id=hospital_id,
            start_date=start_date,
            end_date=end_date,
            department=department,
        )
        if not rows:
            return KpiSummaryResponse(
                hospital_id=hospital_id,
                total_admissions=0,
                avg_wait_minutes=0.0,
                avg_bed_occupancy_rate=0.0,
                record_count=0,
            )
        total_adm = sum(r.admissions for r in rows)
        avg_wait = round(sum(r.avg_wait_minutes for r in rows) / len(rows), 2)
        avg_occ = round(sum(r.bed_occupancy_rate for r in rows) / len(rows), 4)
        return KpiSummaryResponse(
            hospital_id=hospital_id,
            total_admissions=total_adm,
            avg_wait_minutes=avg_wait,
            avg_bed_occupancy_rate=avg_occ,
            record_count=len(rows),
        )

    def export_report(
        self,
        *,
        hospital_id: str,
        export_format: str = "csv",
        start_date: date | None = None,
        end_date: date | None = None,
        department: str | None = None,
    ) -> str:
        rows = self._filter_records(
            hospital_id=hospital_id,
            start_date=start_date,
            end_date=end_date,
            department=department,
        )
        if export_format.lower() == "json":
            return json.dumps([r.model_dump(mode="json") for r in rows], indent=2)

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "hospital_id",
                "department",
                "metric_date",
                "admissions",
                "avg_wait_minutes",
                "bed_occupancy_rate",
                "readmission_risk_score",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.hospital_id,
                    r.department,
                    r.metric_date.isoformat(),
                    r.admissions,
                    r.avg_wait_minutes,
                    r.bed_occupancy_rate,
                    r.readmission_risk_score,
                ]
            )
        return buf.getvalue()

    def predict_demand(
        self,
        *,
        hospital_id: str,
        department: str | None = None,
    ) -> PredictiveForecastResponse:
        rows = self._filter_records(hospital_id=hospital_id, department=department)
        if not rows:
            return PredictiveForecastResponse(
                hospital_id=hospital_id,
                department=department,
                predicted_bed_demand_rate=0.0,
                predicted_readmission_risk=0.0,
            )
        avg_occ = sum(r.bed_occupancy_rate for r in rows) / len(rows)
        avg_risk = sum(r.readmission_risk_score for r in rows) / len(rows)
        return PredictiveForecastResponse(
            hospital_id=hospital_id,
            department=department,
            predicted_bed_demand_rate=round(min(1.0, avg_occ * 1.05), 4),
            predicted_readmission_risk=round(avg_risk, 4),
        )
