"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { apiClient, ApiError } from "@/lib/api-client";
import { ensureArray } from "@/lib/utils";

interface PatientRecord {
  id: string;
  hospital_id: string;
  patient_number: string;
  mrn: string;
  full_name: string;
  date_of_birth: string;
  gender: string | null;
  phone: string | null;
  email: string | null;
  address: string | null;
  blood_group: string | null;
  emergency_contact_name: string | null;
  emergency_contact_phone: string | null;
  emergency_contact_relation: string | null;
  allergies: string[];
  medications: string[];
  existing_conditions: string[];
  previous_visits: Record<string, unknown>[];
  is_active: boolean;
  created_at: string;
}

interface MedicalDocumentRecord {
  id: string;
  patient_id: string;
  title: string;
  document_type: string;
  file_name: string;
  content_type: string;
  file_size_bytes: number;
  s3_key: string;
  notes: string | null;
  uploaded_at: string;
}

interface TimelineEvent {
  id: string;
  event_type: string;
  title: string;
  summary: string;
  occurred_at: string;
}

interface PatientTimeline {
  patient_id: string;
  patient_number: string;
  full_name: string;
  events: TimelineEvent[];
}

function splitCsv(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

export default function PatientsPage() {
  const [patients, setPatients] = useState<PatientRecord[]>([]);
  const [selectedPatient, setSelectedPatient] = useState<PatientRecord | null>(null);
  const [documents, setDocuments] = useState<MedicalDocumentRecord[]>([]);
  const [timeline, setTimeline] = useState<PatientTimeline | null>(null);

  const [searchQ, setSearchQ] = useState("");
  const [filterBloodGroup, setFilterBloodGroup] = useState("");
  const [filterCondition, setFilterCondition] = useState("");
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Registration form state
  const [fullName, setFullName] = useState("");
  const [dob, setDob] = useState("1990-01-15");
  const [gender, setGender] = useState("female");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [bloodGroup, setBloodGroup] = useState("O+");
  const [emergencyName, setEmergencyName] = useState("");
  const [emergencyPhone, setEmergencyPhone] = useState("");
  const [emergencyRelation, setEmergencyRelation] = useState("");
  const [allergiesText, setAllergiesText] = useState("");
  const [medicationsText, setMedicationsText] = useState("");
  const [conditionsText, setConditionsText] = useState("");

  // Edit medical history state
  const [editAllergies, setEditAllergies] = useState("");
  const [editMedications, setEditMedications] = useState("");
  const [editConditions, setEditConditions] = useState("");
  const [editPhone, setEditPhone] = useState("");

  // Document upload state
  const [docTitle, setDocTitle] = useState("");
  const [docType, setDocType] = useState("lab_report");
  const [docFileName, setDocFileName] = useState("report.txt");
  const [docNotes, setDocNotes] = useState("");
  const [docContentBase64, setDocContentBase64] = useState<string | null>(null);

  const loadPatients = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiClient.get<PatientRecord[]>("/v1/patients", {
        params: {
          q: searchQ || undefined,
          blood_group: filterBloodGroup || undefined,
          condition: filterCondition || undefined,
        },
      });
      setPatients(ensureArray(list));
    } catch (err) {
      setPatients([]);
      setError(
        err instanceof ApiError
          ? err.message
          : "Sign in as a Receptionist, Doctor, Nurse, or Hospital Admin to access patient records.",
      );
    } finally {
      setLoading(false);
    }
  }, [searchQ, filterBloodGroup, filterCondition]);

  const loadPatientDetails = useCallback(async (patient: PatientRecord) => {
    setSelectedPatient(patient);
    setEditAllergies(ensureArray(patient.allergies).join(", "));
    setEditMedications(ensureArray(patient.medications).join(", "));
    setEditConditions(ensureArray(patient.existing_conditions).join(", "));
    setEditPhone(patient.phone ?? "");
    try {
      const [docs, tl] = await Promise.all([
        apiClient.get<MedicalDocumentRecord[]>(`/v1/patients/${patient.id}/documents`),
        apiClient.get<PatientTimeline>(`/v1/patients/${patient.id}/timeline`),
      ]);
      setDocuments(ensureArray(docs));
      setTimeline(tl ? { ...tl, events: ensureArray(tl.events) } : null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load patient timeline");
    }
  }, []);

  useEffect(() => {
    void loadPatients();
  }, [loadPatients]);

  async function handleRegisterPatient(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const created = await apiClient.post<PatientRecord>("/v1/patients", {
        body: {
          full_name: fullName,
          date_of_birth: dob,
          gender,
          phone: phone || undefined,
          email: email || undefined,
          blood_group: bloodGroup || undefined,
          emergency_contact_name: emergencyName || undefined,
          emergency_contact_phone: emergencyPhone || undefined,
          emergency_contact_relation: emergencyRelation || undefined,
          allergies: splitCsv(allergiesText),
          medications: splitCsv(medicationsText),
          existing_conditions: splitCsv(conditionsText),
        },
      });
      setMessage(`Registered ${created.full_name} (${created.patient_number})`);
      setFullName("");
      setPhone("");
      setEmail("");
      setAllergiesText("");
      setMedicationsText("");
      setConditionsText("");
      await loadPatients();
      await loadPatientDetails(created);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to register patient");
    }
  }

  async function handleUpdatePatient(e: FormEvent) {
    e.preventDefault();
    if (!selectedPatient) return;
    setError(null);
    setMessage(null);
    try {
      const updated = await apiClient.patch<PatientRecord>(
        `/v1/patients/${selectedPatient.id}`,
        {
          body: {
            phone: editPhone || undefined,
            allergies: splitCsv(editAllergies),
            medications: splitCsv(editMedications),
            existing_conditions: splitCsv(editConditions),
          },
        },
      );
      setMessage(`Updated intake history for ${updated.patient_number}`);
      await loadPatients();
      await loadPatientDetails(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update patient");
    }
  }

  async function handleUploadDocument(e: FormEvent) {
    e.preventDefault();
    if (!selectedPatient) return;
    setError(null);
    setMessage(null);
    try {
      await apiClient.post<MedicalDocumentRecord>(
        `/v1/patients/${selectedPatient.id}/documents`,
        {
          body: {
            title: docTitle || docFileName,
            document_type: docType,
            file_name: docFileName,
            content_type: "text/plain",
            content_base64:
              docContentBase64 ?? btoa(`Medical report: ${docTitle || docFileName}`),
            notes: docNotes || undefined,
          },
        },
      );
      setMessage(`Uploaded medical document "${docTitle || docFileName}"`);
      setDocTitle("");
      setDocNotes("");
      setDocContentBase64(null);
      await loadPatientDetails(selectedPatient);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to upload document");
    }
  }

  return (
    <main className="mx-auto min-h-screen max-w-6xl space-y-8 bg-background p-8 font-sans">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground">
            Patient Intake, Directory &amp; Health Timeline
          </h1>
          <p className="text-sm text-muted-foreground">
            Register patients with auto-generated IDs, search records, upload reports, and
            inspect chronological care timelines.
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
            href="/clinical/appointments-emr"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Appointments &amp; EMR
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
          data-testid="patients-feedback"
          className="rounded-md border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-700"
        >
          {message}
        </div>
      )}
      {error && (
        <div
          data-testid="patients-error"
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
        >
          {error}
        </div>
      )}

      <section
        data-testid="patient-registration-section"
        className="rounded-lg border bg-card p-6 shadow-sm"
      >
        <h2 className="text-lg font-semibold">Register New Patient</h2>
        <form onSubmit={handleRegisterPatient} className="mt-4 grid gap-3 sm:grid-cols-3">
          <input
            required
            placeholder="Full Name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            required
            type="date"
            value={dob}
            onChange={(e) => setDob(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <select
            value={gender}
            onChange={(e) => setGender(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          >
            <option value="female">Female</option>
            <option value="male">Male</option>
            <option value="other">Other</option>
          </select>
          <input
            placeholder="Phone"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Blood Group (e.g. O+)"
            value={bloodGroup}
            onChange={(e) => setBloodGroup(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Emergency Contact Name"
            value={emergencyName}
            onChange={(e) => setEmergencyName(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Emergency Contact Phone"
            value={emergencyPhone}
            onChange={(e) => setEmergencyPhone(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Emergency Relation"
            value={emergencyRelation}
            onChange={(e) => setEmergencyRelation(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Allergies (comma-separated)"
            value={allergiesText}
            onChange={(e) => setAllergiesText(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Medications (comma-separated)"
            value={medicationsText}
            onChange={(e) => setMedicationsText(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <input
            placeholder="Existing Conditions (comma-separated)"
            value={conditionsText}
            onChange={(e) => setConditionsText(e.target.value)}
            className="rounded-md border bg-background px-3 py-2 text-sm"
          />
          <button
            type="submit"
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground sm:col-span-3 sm:w-fit"
          >
            Register Patient
          </button>
        </form>
      </section>

      <section
        data-testid="patient-directory-section"
        className="rounded-lg border bg-card p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Patient Directory</h2>
          <div className="flex flex-wrap gap-2">
            <input
              placeholder="Search name, ID, MRN, phone..."
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              className="rounded-md border bg-background px-3 py-1.5 text-sm"
            />
            <input
              placeholder="Blood group"
              value={filterBloodGroup}
              onChange={(e) => setFilterBloodGroup(e.target.value)}
              className="w-28 rounded-md border bg-background px-3 py-1.5 text-sm"
            />
            <input
              placeholder="Condition"
              value={filterCondition}
              onChange={(e) => setFilterCondition(e.target.value)}
              className="w-36 rounded-md border bg-background px-3 py-1.5 text-sm"
            />
          </div>
        </div>

        {loading ? (
          <p className="mt-4 text-sm text-muted-foreground">Loading patients...</p>
        ) : patients.length === 0 ? (
          <p className="mt-4 text-sm text-muted-foreground">No patients found.</p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs uppercase text-muted-foreground">
                <tr>
                  <th className="py-2 pr-4">Patient ID</th>
                  <th className="py-2 pr-4">Name</th>
                  <th className="py-2 pr-4">DOB</th>
                  <th className="py-2 pr-4">Blood</th>
                  <th className="py-2 pr-4">Conditions</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {ensureArray(patients).map((patient) => (
                  <tr key={patient.id}>
                    <td className="py-2 pr-4 font-mono text-xs">{patient.patient_number}</td>
                    <td className="py-2 pr-4 font-medium">{patient.full_name}</td>
                    <td className="py-2 pr-4">{patient.date_of_birth}</td>
                    <td className="py-2 pr-4">{patient.blood_group ?? "-"}</td>
                    <td className="py-2 pr-4">
                      {ensureArray(patient.existing_conditions).length > 0
                        ? ensureArray(patient.existing_conditions).join(", ")
                        : "-"}
                    </td>
                    <td className="py-2">
                      <button
                        type="button"
                        onClick={() => void loadPatientDetails(patient)}
                        className="rounded border px-2.5 py-1 text-xs font-medium hover:bg-muted"
                      >
                        Open Record
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selectedPatient && (
        <div className="grid gap-6 lg:grid-cols-2">
          <section
            data-testid="patient-profile-update-section"
            className="rounded-lg border bg-card p-6 shadow-sm"
          >
            <h2 className="text-lg font-semibold">
              {selectedPatient.full_name} ({selectedPatient.patient_number})
            </h2>
            <p className="mt-1 text-xs text-muted-foreground">
              MRN: {selectedPatient.mrn} | Emergency:{" "}
              {selectedPatient.emergency_contact_name ?? "Not set"}{" "}
              {selectedPatient.emergency_contact_phone
                ? `(${selectedPatient.emergency_contact_phone})`
                : ""}
            </p>
            <form onSubmit={handleUpdatePatient} className="mt-4 space-y-3">
              <input
                placeholder="Phone"
                value={editPhone}
                onChange={(e) => setEditPhone(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                placeholder="Allergies (comma-separated)"
                value={editAllergies}
                onChange={(e) => setEditAllergies(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                placeholder="Medications (comma-separated)"
                value={editMedications}
                onChange={(e) => setEditMedications(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <input
                placeholder="Existing Conditions (comma-separated)"
                value={editConditions}
                onChange={(e) => setEditConditions(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <button
                type="submit"
                className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
              >
                Save Medical History
              </button>
            </form>

            <h3 className="mt-6 text-sm font-semibold">Upload Medical Document</h3>
            <form onSubmit={handleUploadDocument} className="mt-2 space-y-2">
              <input
                required
                placeholder="Document Title (e.g. CBC Lab Report)"
                value={docTitle}
                onChange={(e) => setDocTitle(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={docType}
                  onChange={(e) => setDocType(e.target.value)}
                  className="rounded-md border bg-background px-3 py-2 text-sm"
                >
                  <option value="lab_report">Lab Report</option>
                  <option value="imaging">Imaging</option>
                  <option value="discharge_summary">Discharge Summary</option>
                  <option value="other">Other</option>
                </select>
                <input
                  placeholder="File Name"
                  value={docFileName}
                  onChange={(e) => setDocFileName(e.target.value)}
                  className="rounded-md border bg-background px-3 py-2 text-sm"
                />
              </div>
              <input
                type="file"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  setDocFileName(file.name);
                  const reader = new FileReader();
                  reader.onload = () => {
                    const result = typeof reader.result === "string" ? reader.result : "";
                    const base64 = result.includes(",") ? result.split(",")[1] : result;
                    setDocContentBase64(base64);
                  };
                  reader.readAsDataURL(file);
                }}
                className="w-full text-xs text-muted-foreground"
              />
              <input
                placeholder="Notes"
                value={docNotes}
                onChange={(e) => setDocNotes(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
              />
              <button
                type="submit"
                className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
              >
                Upload Document
              </button>
            </form>

            <div className="mt-4 space-y-2">
              {ensureArray(documents).map((doc) => (
                <div key={doc.id} className="rounded border p-2 text-xs">
                  <div className="font-medium">{doc.title}</div>
                  <div className="text-muted-foreground">
                    {doc.document_type} · {doc.file_name} · {doc.file_size_bytes} bytes
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section
            data-testid="patient-timeline-section"
            className="rounded-lg border bg-card p-6 shadow-sm"
          >
            <h2 className="text-lg font-semibold">Chronological Health Timeline</h2>
            {timeline && ensureArray(timeline.events).length > 0 ? (
              <ol className="mt-4 space-y-3 border-l-2 border-primary/30 pl-4">
                {ensureArray(timeline.events).map((ev) => (
                  <li key={ev.id} className="space-y-0.5">
                    <div className="text-xs font-mono text-muted-foreground">
                      {new Date(ev.occurred_at).toLocaleString()} · {ev.event_type}
                    </div>
                    <div className="text-sm font-medium">{ev.title}</div>
                    <div className="text-xs text-muted-foreground">{ev.summary}</div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="mt-4 text-sm text-muted-foreground">No timeline events yet.</p>
            )}
          </section>
        </div>
      )}
    </main>
  );
}
