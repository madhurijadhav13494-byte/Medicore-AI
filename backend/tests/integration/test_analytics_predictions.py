"""Integration tests for tenant-scoped KPI metrics, filtering, exports, and predictions."""

import json
from datetime import date

from app.modules.analytics.service import AnalyticsService, DepartmentMetricRecord


def test_analytics_tenant_isolation_filtering_exports_and_decision_support_labels() -> None:
    service = AnalyticsService()
    service.ingest_metric(
        DepartmentMetricRecord(
            hospital_id="hospital-a",
            department="Cardiology",
            metric_date=date(2026, 12, 1),
            admissions=20,
            avg_wait_minutes=14.5,
            bed_occupancy_rate=0.75,
            readmission_risk_score=0.12,
        )
    )
    service.ingest_metric(
        DepartmentMetricRecord(
            hospital_id="hospital-a",
            department="Neurology",
            metric_date=date(2026, 12, 5),
            admissions=10,
            avg_wait_minutes=20.0,
            bed_occupancy_rate=0.65,
            readmission_risk_score=0.18,
        )
    )
    service.ingest_metric(
        DepartmentMetricRecord(
            hospital_id="hospital-b",
            department="Cardiology",
            metric_date=date(2026, 12, 1),
            admissions=99,
            avg_wait_minutes=45.0,
            bed_occupancy_rate=0.95,
            readmission_risk_score=0.40,
        )
    )

    summary_a = service.get_kpi_summary(hospital_id="hospital-a")
    assert summary_a.total_admissions == 30
    assert summary_a.record_count == 2

    filtered_cardio = service.get_kpi_summary(
        hospital_id="hospital-a",
        department="Cardiology",
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 3),
    )
    assert filtered_cardio.total_admissions == 20
    assert filtered_cardio.record_count == 1

    csv_export = service.export_report(hospital_id="hospital-a", export_format="csv")
    assert "hospital-a" in csv_export
    assert "hospital-b" not in csv_export

    json_export = json.loads(service.export_report(hospital_id="hospital-a", export_format="json"))
    assert len(json_export) == 2
    assert all(item["hospital_id"] == "hospital-a" for item in json_export)

    forecast = service.predict_demand(hospital_id="hospital-a", department="Cardiology")
    assert forecast.hospital_id == "hospital-a"
    assert forecast.requires_clinician_review is True
    assert "Clinical Decision Support Only" in forecast.decision_support_label
