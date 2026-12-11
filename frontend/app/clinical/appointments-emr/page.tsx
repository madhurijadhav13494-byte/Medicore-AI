"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { apiClient, ApiError } from "@/lib/api-client";
import { ensureArray } from "@/lib/utils";

interface DoctorItem {
  id: string;
  full_name: string;
  specialization: string | null;
  department_name: string | null;
  is_available: boolean;
}

interface PatientItem {
  id: string;
  patient_number: string;
  full_name: string;
}

interface SlotItem {
  doctor_id: string;
  slot_start: string;
  slot_end: string;
  duration_minutes: number;
}

interface AppointmentItem {
  id: string;
  doctor_id: string;
  doctor_name: string | null;
  patient_id: string;
  patient_name: string | null;
  scheduled_start: string;
  scheduled_end: string;
  status: string;
  appointment_type: string;
  is_emergency_override: boolean;
  is_recurring: boolean;
  recurrence_rule: string | null;
  reason: string | null;
  reminder_sent?: boolean;
  reminder_queued?: boolean;
  occurrences_created?: number;
  overridden_appointment_ids?: string[];
  emergency_override_policy?: string | null;
}

interface ReminderDispatchResult {
  checked_count: number;
  queued_count: number;
  dispatched_appointment_ids: string[];
  job_ids: string[];
}

interface EmrVersionItem {
  record_id: string;
  version: number;
  patient_id: string;
  encounter_type: string;
  chief_complaint: string;
  clinical_notes: string;
  diagnosis_codes: string[];
  treatment_plan: string | null;
  created_at: string;
}

interface PrescriptionItem {
  id: string;
  patient_id: string;
  medication_name: string;
  dosage: string;
  frequency: string;
  duration_days: number;
  status: string;
  created_at: string;
}

export default function AppointmentsEmrPage() {
  const [doctors, setDoctors] = useState<DoctorItem[]>([]);
  const [patients, setPatients] = useState<PatientItem[]>([]);
  const [appointments, setAppointments] = useState<AppointmentItem[]>([]);
  const [slots, setSlots] = useState<SlotItem[]>([]);
  const [emrRecords, setEmrRecords] = useState<EmrVersionItem[]>([]);
  const [selectedVersions, setSelectedVersions] = useState<EmrVersionItem[]>([]);
  const [prescriptions, setPrescriptions] = useState<PrescriptionItem[]>([]);

  const [selectedDoctorId, setSelectedDoctorId] = useState("");
  const [selectedPatientId, setSelectedPatientId] = useState("");
  const [targetDate, setTargetDate] = useState(
    () => new Date().toISOString().slice(0, 10),
  );
  const [scheduledStart, setScheduledStart] = useState(
    () => `${new Date().toISOString().slice(0, 10)}T10:00:00Z`,
  );
  const [appointmentType, setAppointmentType] = useState("routine");
  const [isEmergencyOverride, setIsEmergencyOverride] = useState(false);
  const [isRecurring, setIsRecurring] = useState(false);
  const [recurrenceRule, setRecurrenceRule] = useState("weekly");
  const [recurrenceCount, setRecurrenceCount] = useState(2);
  const [reason, setReason] = useState("Consultation");

  // EMR form
  const [chiefComplaint, setChiefComplaint] = useState("");
  const [clinicalNotes, setClinicalNotes] = useState("");
  const [diagnosisCodesText, setDiagnosisCodesText] = useState("");
  const [treatmentPlan, setTreatmentPlan] = useState("");

  // Prescription form
  const [medName, setMedName] = useState("");
  const [dosage, setDosage] = useState("500mg");
  const [frequency, setFrequency] = useState("Twice daily");
  const [durationDays, setDurationDays] = useState(7);

  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadWorkspace = useCallback(async () => {
    setError(null);
    try {
      const [docs, pats, appts, records, rxs] = await Promise.all([
        apiClient.get<DoctorItem[]>("/v1/doctors"),
        apiClient.get<PatientItem[]>("/v1/patients").catch(() => []),
        apiClient.get<AppointmentItem[]>("/v1/appointments"),
        apiClient.get<EmrVersionItem[]>("/v1/emr/records").catch(() => []),
        apiClient.get<PrescriptionItem[]>("/v1/emr/prescriptions").catch(() => []),
      ]);
      const safeDocs = ensureArray<DoctorItem>(docs);
      const safePats = ensureArray<PatientItem>(pats);
      setDoctors(safeDocs);
      setPatients(safePats);
      setAppointments(ensureArray(appts));
      setEmrRecords(ensureArray(records));
      setPrescriptions(ensureArray(rxs));
      if (safeDocs.length > 0 && !selectedDoctorId) {
        setSelectedDoctorId(safeDocs[0].id);
      }
      if (safePats.length > 0 && !selectedPatientId) {
        setSelectedPatientId(safePats[0].id);
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Sign in to access appointment scheduling and the clinician EMR workspace.",
      );
    }
  }, [selectedDoctorId, selectedPatientId]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  const loadSlots = useCallback(async () => {
    if (!selectedDoctorId || !targetDate) return;
    try {
      const available = await apiClient.get<SlotItem[]>(
        `/v1/doctors/${selectedDoctorId}/slots`,
        { params: { target_date: targetDate } },
      );
      setSlots(ensureArray(available));
    } catch {
      setSlots([]);
    }
  }, [selectedDoctorId, targetDate]);

  useEffect(() => {
    void loadSlots();
  }, [loadSlots]);

  async function handleBookAppointment(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    if (!selectedDoctorId || !selectedPatientId) {
      setError("Select both a doctor and a patient before booking.");
      return;
    }
    const patient = patients.find((p) => p.id === selectedPatientId);
    try {
      const booked = await apiClient.post<AppointmentItem>("/v1/appointments", {
        body: {
          doctor_id: selectedDoctorId,
          patient_id: selectedPatientId,
          patient_name: patient?.full_name,
          scheduled_start: scheduledStart,
          appointment_type: appointmentType,
          is_emergency_override: isEmergencyOverride,
          is_recurring: isRecurring,
          recurrence_rule: isRecurring ? recurrenceRule : undefined,
          recurrence_count: isRecurring ? recurrenceCount : 1,
          reason,
        },
      });
      const details: string[] = [];
      if ((booked.occurrences_created ?? 1) > 1) {
        details.push(
          `Recurring series (${booked.occurrences_created} occurrences, ${booked.recurrence_rule})`,
        );
      }
      if (booked.emergency_override_policy) {
        const preservedCount = booked.overridden_appointment_ids?.length ?? 0;
        details.push(
          `Emergency override (${booked.emergency_override_policy}, ${preservedCount} existing booking(s) preserved)`,
        );
      }
      const suffix = details.length > 0 ? ` — ${details.join("; ")}` : "";
      setMessage(
        `Appointment booked (${booked.status}) for ${booked.scheduled_start}${suffix}`,
      );
      await loadWorkspace();
      await loadSlots();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `Scheduling Conflict / Error: ${err.message}`
          : "Failed to book appointment",
      );
    }
  }

  async function handleStatusTransition(appointmentId: string, status: string) {
    setError(null);
    setMessage(null);
    try {
      const updated = await apiClient.patch<AppointmentItem>(
        `/v1/appointments/${appointmentId}/status`,
        { body: { status } },
      );
      setMessage(`Appointment status updated to "${updated.status}"`);
      await loadWorkspace();
      await loadSlots();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update status");
    }
  }

  async function handleDispatchReminders() {
    setError(null);
    setMessage(null);
    try {
      const result = await apiClient.post<ReminderDispatchResult>(
        "/v1/appointments/reminders/dispatch",
        { body: { lead_minutes: 1440 } },
      );
      setMessage(
        `Reminder scheduler checked ${result.checked_count} appointment(s) and queued ${result.queued_count} reminder(s).`,
      );
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dispatch reminders");
    }
  }

  async function handleCreateEmr(e: FormEvent) {
    e.preventDefault();
    if (!selectedPatientId) {
      setError("Select a patient first.");
      return;
    }
    setError(null);
    setMessage(null);
    try {
      const created = await apiClient.post<EmrVersionItem>("/v1/emr/records", {
        body: {
          patient_id: selectedPatientId,
          encounter_type: "consultation",
          chief_complaint: chiefComplaint,
          clinical_notes: clinicalNotes,
          diagnosis_codes: diagnosisCodesText
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          treatment_plan: treatmentPlan || undefined,
        },
      });
      setMessage(`Saved EMR record v${created.version}`);
      setChiefComplaint("");
      setClinicalNotes("");
      setDiagnosisCodesText("");
      setTreatmentPlan("");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save EMR record");
    }
  }

  async function handleViewVersions(recordId: string) {
    try {
      const versions = await apiClient.get<EmrVersionItem[]>(
        `/v1/emr/records/${recordId}/versions`,
      );
      setSelectedVersions(ensureArray(versions));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load EMR versions");
    }
  }

  async function handleCreatePrescription(e: FormEvent) {
    e.preventDefault();
    if (!selectedPatientId) return;
    setError(null);
    setMessage(null);
    try {
      await apiClient.post<PrescriptionItem>("/v1/emr/prescriptions", {
        body: {
          patient_id: selectedPatientId,
          medication_name: medName,
          dosage,
          frequency,
          duration_days: durationDays,
        },
      });
      setMessage(`Issued prescription for ${medName}`);
      setMedName("");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to issue prescription");
    }
  }

  return (
    <main className="mx-auto min-h-screen max-w-6xl space-y-8 bg-background p-8 font-sans">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground">
            Conflict-Free Appointment Calendar &amp; EMR Workspace
          </h1>
          <p className="text-sm text-muted-foreground">
            Book, confirm, cancel, and track appointments with slot conflict prevention,
            recurring series, emergency overrides, and versioned EMR notes.
          </p>
        </div>
        <nav className="flex items-center gap-3">
          <Link
            href="/"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Home
          </Link>
          <Link
            href="/patients"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Patients
          </Link>
          <Link
            href="/login"
            className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground"
          >
            Auth Portal
          </Link>
        </nav>
      </header>

      {message && (
        <div
          data-testid="appointments-feedback"
          className="rounded-md border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-700"
        >
          {message}
        </div>
      )}
      {error && (
        <div
          data-testid="appointments-error"
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
        >
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <section
          data-testid="appointment-booking-section"
          className="rounded-lg border bg-card p-6 shadow-sm"
        >
          <h2 className="text-lg font-semibold">Book Appointment</h2>
          <form onSubmit={handleBookAppointment} className="mt-4 space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <select
                value={selectedDoctorId}
                onChange={(e) => setSelectedDoctorId(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              >
                <option value="">Select Doctor</option>
                {ensureArray(doctors).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.full_name} ({d.specialization ?? "General"})
                  </option>
                ))}
              </select>
              <select
                value={selectedPatientId}
                onChange={(e) => setSelectedPatientId(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              >
                <option value="">Select Patient</option>
                {ensureArray(patients).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.full_name} ({p.patient_number})
                  </option>
                ))}
              </select>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <input
                type="date"
                value={targetDate}
                onChange={(e) => setTargetDate(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                value={scheduledStart}
                onChange={(e) => setScheduledStart(e.target.value)}
                placeholder="ISO Start (e.g. 2026-12-11T10:00:00Z)"
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
            </div>

            {slots.length > 0 && (
              <div className="space-y-1">
                <div className="text-xs font-medium text-muted-foreground">
                  Available Slots on {targetDate}:
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {ensureArray(slots).slice(0, 8).map((slot) => (
                    <button
                      key={slot.slot_start}
                      type="button"
                      onClick={() => setScheduledStart(slot.slot_start)}
                      className="rounded border px-2 py-1 text-xs hover:bg-muted"
                    >
                      {new Date(slot.slot_start).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid gap-3 sm:grid-cols-2">
              <select
                value={appointmentType}
                onChange={(e) => setAppointmentType(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              >
                <option value="routine">Routine</option>
                <option value="follow_up">Follow-up</option>
                <option value="emergency">Emergency</option>
              </select>
              <input
                placeholder="Reason for visit"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
            </div>

            <div className="flex flex-wrap items-center gap-4 text-sm">
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={isEmergencyOverride}
                  onChange={(e) => setIsEmergencyOverride(e.target.checked)}
                />
                Emergency Override
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={isRecurring}
                  onChange={(e) => setIsRecurring(e.target.checked)}
                />
                Recurring Series
              </label>
              {isRecurring && (
                <>
                  <select
                    value={recurrenceRule}
                    onChange={(e) => setRecurrenceRule(e.target.value)}
                    className="rounded border bg-background px-2 py-1 text-xs"
                  >
                    <option value="daily">Daily</option>
                    <option value="weekly">Weekly</option>
                    <option value="biweekly">Biweekly</option>
                    <option value="monthly">Monthly</option>
                  </select>
                  <input
                    type="number"
                    min={2}
                    max={12}
                    value={recurrenceCount}
                    onChange={(e) => setRecurrenceCount(Number(e.target.value))}
                    className="w-16 rounded border bg-background px-2 py-1 text-xs"
                  />
                </>
              )}
            </div>

            <button
              type="submit"
              className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
            >
              Book Appointment
            </button>
          </form>
        </section>

        <section
          data-testid="appointment-calendar-section"
          className="rounded-lg border bg-card p-6 shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Appointment Calendar &amp; Status</h2>
            <button
              type="button"
              data-testid="dispatch-reminders-btn"
              onClick={() => void handleDispatchReminders()}
              className="rounded-md border px-2.5 py-1 text-xs font-medium hover:bg-muted"
            >
              Dispatch Due Reminders
            </button>
          </div>
          {appointments.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">No appointments scheduled.</p>
          ) : (
            <div className="mt-4 space-y-2">
              {ensureArray(appointments).map((appt) => (
                <div
                  key={appt.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded border p-3 text-sm"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-1.5 font-medium">
                      <span>
                        {appt.patient_name ?? appt.patient_id} →{" "}
                        {appt.doctor_name ?? appt.doctor_id}
                      </span>
                      {appt.is_emergency_override && (
                        <span
                          data-testid="emergency-override-badge"
                          className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-700"
                        >
                          Emergency Override
                        </span>
                      )}
                      {appt.is_recurring && (
                        <span
                          data-testid="recurring-badge"
                          className="rounded bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-blue-700"
                        >
                          {appt.recurrence_rule ?? "recurring"}
                        </span>
                      )}
                      {appt.reminder_sent && (
                        <span
                          data-testid="reminder-badge"
                          className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-emerald-700"
                        >
                          Reminder Queued
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {new Date(appt.scheduled_start).toLocaleString()} ·{" "}
                      {appt.appointment_type} ·{" "}
                      <span className="font-semibold uppercase">{appt.status}</span>
                      {appt.is_recurring ? ` · recurring (${appt.recurrence_rule})` : ""}
                    </div>
                  </div>
                  <div className="flex gap-1.5">
                    {appt.status === "scheduled" && (
                      <button
                        type="button"
                        onClick={() => void handleStatusTransition(appt.id, "confirmed")}
                        className="rounded border px-2 py-1 text-xs font-medium hover:bg-muted"
                      >
                        Confirm
                      </button>
                    )}
                    {appt.status !== "cancelled" && appt.status !== "completed" && (
                      <button
                        type="button"
                        onClick={() => void handleStatusTransition(appt.id, "cancelled")}
                        className="rounded border border-destructive/40 px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <section
        data-testid="emr-workspace-section"
        className="rounded-lg border bg-card p-6 shadow-sm"
      >
        <h2 className="text-lg font-semibold">Clinician EMR &amp; Prescriptions Workspace</h2>
        <div className="mt-4 grid gap-6 lg:grid-cols-2">
          <form onSubmit={handleCreateEmr} className="space-y-3">
            <h3 className="text-sm font-semibold">New Clinical Encounter Note</h3>
            <input
              required
              placeholder="Chief Complaint"
              value={chiefComplaint}
              onChange={(e) => setChiefComplaint(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            />
            <textarea
              required
              rows={3}
              placeholder="Clinical Notes & Observations"
              value={clinicalNotes}
              onChange={(e) => setClinicalNotes(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            />
            <input
              placeholder="ICD-10 Diagnosis Codes (comma-separated)"
              value={diagnosisCodesText}
              onChange={(e) => setDiagnosisCodesText(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            />
            <input
              placeholder="Treatment Plan"
              value={treatmentPlan}
              onChange={(e) => setTreatmentPlan(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            />
            <button
              type="submit"
              className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
            >
              Save EMR Record
            </button>
          </form>

          <form onSubmit={handleCreatePrescription} className="space-y-3">
            <h3 className="text-sm font-semibold">Issue Prescription</h3>
            <input
              required
              placeholder="Medication Name"
              value={medName}
              onChange={(e) => setMedName(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            />
            <div className="grid grid-cols-3 gap-2">
              <input
                required
                placeholder="Dosage"
                value={dosage}
                onChange={(e) => setDosage(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                required
                placeholder="Frequency"
                value={frequency}
                onChange={(e) => setFrequency(e.target.value)}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                type="number"
                min={1}
                value={durationDays}
                onChange={(e) => setDurationDays(Number(e.target.value))}
                className="rounded-md border bg-background px-3 py-2 text-sm"
              />
            </div>
            <button
              type="submit"
              className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
            >
              Issue Prescription
            </button>

            <div className="space-y-1.5 pt-2">
              {ensureArray(prescriptions).slice(0, 5).map((rx) => (
                <div key={rx.id} className="rounded border p-2 text-xs">
                  <span className="font-medium">{rx.medication_name}</span> · {rx.dosage} ·{" "}
                  {rx.frequency} ({rx.duration_days}d)
                </div>
              ))}
            </div>
          </form>
        </div>

        {emrRecords.length > 0 && (
          <div className="mt-6 space-y-2">
            <h3 className="text-sm font-semibold">Recent EMR Encounters</h3>
            {ensureArray(emrRecords).map((rec) => (
              <div
                key={`${rec.record_id}-${rec.version}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded border p-3 text-sm"
              >
                <div>
                  <div className="font-medium">
                    {rec.chief_complaint} (v{rec.version})
                  </div>
                  <div className="text-xs text-muted-foreground">{rec.clinical_notes}</div>
                </div>
                <button
                  type="button"
                  onClick={() => void handleViewVersions(rec.record_id)}
                  className="rounded border px-2.5 py-1 text-xs hover:bg-muted"
                >
                  Version History
                </button>
              </div>
            ))}
          </div>
        )}

        {selectedVersions.length > 0 && (
          <div className="mt-4 rounded border bg-muted/30 p-4">
            <h4 className="text-xs font-semibold uppercase text-muted-foreground">
              Immutable Version History
            </h4>
            <ul className="mt-2 space-y-1 text-xs">
              {ensureArray(selectedVersions).map((ver) => (
                <li key={ver.version}>
                  v{ver.version} · {ver.chief_complaint} — {ver.clinical_notes} (
                  {new Date(ver.created_at).toLocaleString()})
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </main>
  );
}
