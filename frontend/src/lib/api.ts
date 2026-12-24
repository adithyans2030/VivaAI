/**
 * VivaIQ API Client
 */

const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000/api/v1";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: "student" | "teacher" | "admin";
  is_active: boolean;
  register_number?: string | null;
  /** Signed in with a temporary password (import or reset); must choose their own first. */
  must_change_password?: boolean;
}

export interface StudentRosterItem {
  id: string;
  register_number: string | null;
  full_name: string;
  email: string;
  is_active: boolean;
  awaiting_first_login: boolean;
  viva_count: number;
  completed_count: number;
  average_score: number | null;
  last_viva_at: string | null;
}

export interface ImportedStudent {
  register_number: string;
  full_name: string;
  email: string;
  temporary_password: string;
}

export interface StudentImportResult {
  created: ImportedStudent[];
  skipped: Array<{ row: number; register_number: string | null; reason: string }>;
}

export interface Subject {
  id: string;
  name: string;
  code: string;
  description: string;
  teacher_id: string;
  document_count?: number;
  /** off: no proctoring. advisory (default): recorded for the teacher. required (opt-in): each new question waits for it. */
  proctoring_mode: ProctoringMode;
  /** Opt-in: after each viva, compare its voices and random photos with each other (the student must also agree). */
  identity_checks: boolean;
  /** School / discipline: sets how the examiner puts its questions (e.g. IRAC fact patterns for Law). */
  school: School;
  /** Programme, e.g. "BA LLB"; may be empty. */
  program: string;
  /** Lowest and highest Bloom's level (1-6) the examiner may ask at for this subject. */
  bloom_min: number;
  bloom_max: number;
  /** Syllabus (optional). Empty lists: questions come from anywhere in the material. */
  course_outcomes: CourseOutcome[];
  units: SyllabusUnit[];
}

export interface CourseOutcome {
  /** "CO1": letters and digits, stored upper case. */
  code: string;
  description: string;
  /** Bloom's level the outcome is written at (1-6), if given. */
  bloom_level?: number | null;
}

export interface SyllabusUnit {
  number: number;
  title: string;
  topics: string;
  /** Codes of the outcomes this unit serves; empty means any of the subject's outcomes. */
  course_outcomes: string[];
}

export type ProctoringMode = "off" | "advisory" | "required";

export type School =
  | "general"
  | "sciences_engineering"
  | "commerce_management"
  | "law"
  | "social_sciences_humanities"
  | "architecture_education";

export const SCHOOL_LABELS: Record<School, string> = {
  general: "General",
  sciences_engineering: "Sciences & Engineering",
  commerce_management: "Commerce & Management",
  law: "Law",
  social_sciences_humanities: "Social Sciences & Humanities",
  architecture_education: "Architecture & Education",
};

export const BLOOM_LEVEL_NAMES: Record<number, string> = {
  1: "Remember",
  2: "Understand",
  3: "Apply",
  4: "Analyze",
  5: "Evaluate",
  6: "Create",
};

/** "L4 Analyze", or "" for a question with no level (warm-up, fallback, or an older viva). */
export function bloomLabel(level?: number | null): string {
  return level != null && BLOOM_LEVEL_NAMES[level] ? `L${level} ${BLOOM_LEVEL_NAMES[level]}` : "";
}

export interface DocumentItem {
  id: string;
  subject_id: string;
  filename: string;
  file_type: string;
  file_size_bytes: number;
  chunk_count: number;
  ingestion_status: "pending" | "processing" | "completed" | "failed";
  error_message?: string;
}

/**
 * Where a viva's results stand. A finished viva is graded in the background, then waits for the
 * teacher to approve it; only released results (score, feedback, rubric) are shown to the student.
 */
export type ResultsStatus = "not_finished" | "grading" | "awaiting_approval" | "released";

export interface ReleaseResult {
  session_id: string;
  results_status: ResultsStatus;
  grades_released_at: string | null;
}

export interface WithdrawResult extends ReleaseResult {
  /** When Moodle received the score, which stays in its gradebook; null when it never did. */
  moodle_grade_sent_at: string | null;
}

export interface SubjectReleaseResult {
  subject_id: string;
  released: number;
  still_grading: number;
}

export interface OverrideResult {
  message: string;
  updated_session_score: number | null;
  updated_session_flag: "low" | "medium" | "high" | "unknown";
}

export interface Turn {
  id: string;
  turn_number: number;
  question_text: string;
  question_type: string;
  topic: string;
  /** Bloom's taxonomy level 1-6; null for the warm-up, a fallback question, or an older viva. */
  bloom_level?: number | null;
  /** Syllabus unit the question was drawn from, and course outcome it assessed (null without a syllabus). */
  unit_number?: number | null;
  course_outcome?: string | null;
  source_references?: Array<{ source?: string; page?: number; excerpt?: string }>;
  prompt_version?: string;
  transcript?: string;
  score_0_10?: number;
  rubric_breakdown?: {
    correctness: number;
    completeness: number;
    clarity: number;
    depth: number;
    missing_points?: string[];
    incorrect_claims?: string[];
  };
  feedback?: string;
  followup_needed?: boolean;
  followup_type?: string;
  authenticity_likelihood: "low" | "medium" | "high" | "unknown";
  authenticity_confidence?: number;
  authenticity_reasons?: string[];
}

export interface VivaSession {
  id: string;
  student_id: string;
  subject_id: string;
  status: "created" | "warmup" | "in_progress" | "completed" | "cancelled";
  recording_consent: boolean;
  total_score?: number;
  overall_authenticity_likelihood: "low" | "medium" | "high" | "unknown";
  overall_authenticity_confidence?: number;
  overall_authenticity_reasons?: string[];
  teacher_notes?: string;
  /** Advisory proctoring summary (teacher-only; null when proctoring never ran for this viva). */
  proctoring_started_at?: string | null;
  proctoring_concern?: ProctorConcern | null;
  proctoring_reasons?: string[] | null;
  /** Mode the viva was taken under; null for vivas from before modes existed. */
  proctoring_mode?: ProctoringMode | null;
  /** Share of the viva during which proctoring was confirmed running, 0..1 (teacher-only). */
  proctoring_coverage?: number | null;
  /** full | partial | none, from the server's thresholds; null when not applicable. */
  proctoring_coverage_level?: CoverageLevel | null;
  /** Voice and photo checks (teacher-only; null when the subject had them off). */
  identity_checks?: IdentityChecks | null;
  /** Set when the viva was started from a Moodle activity; its score goes to that activity's gradebook. */
  lti_resource_link_id?: string | null;
  lti_grade_synced_at?: string | null;
  lti_grade_error?: string | null;
  /** When the teacher approved the results; until then a student sees no score or feedback. */
  grades_released_at?: string | null;
  results_status?: ResultsStatus;
  created_at: string;
  turns?: Turn[];
  student_name?: string;
  student_register_number?: string | null;
  subject_name?: string;
  subject_code?: string;
}

export type ProctorConcern = "none" | "low" | "medium" | "high";
export type CoverageLevel = "full" | "partial" | "none";

/** Voice and photo checks of one viva. The figures are there once status is "done". */
export interface IdentityChecks {
  /** declined: the student did not agree. unavailable: the server isn't set up. pending: comparing now. */
  status: "declined" | "unavailable" | "on" | "pending" | "done" | "failed";
  voice?: {
    /** Question numbers. */
    compared: number[];
    too_short: number[];
    different: number[];
    second_voice: number[];
    similarity: Record<string, number>;
  };
  photos?: {
    requested: number;
    received: number;
    /** Photos with one clear face, compared with the other photos. */
    compared: number;
    problems: number;
    reference_event_id: string | null;
  };
}

export type ProctorKind =
  | "started"
  | "camera_unavailable"
  | "no_face"
  | "multiple_faces"
  | "looking_away"
  | "tab_hidden"
  | "window_blur"
  | "fullscreen_exit"
  | "copy_paste"
  | "extended_display"
  // Recorded by the server, never sent by the browser:
  /** A stretch with no working proctoring. */
  | "unmonitored"
  /** A camera photo the server asked for at a random moment. */
  | "photo_check"
  | "voice_change"
  | "second_voice";

/** What the student's browser reports. Snapshots are JPEG base64 without the data: prefix. */
export interface ProctorEventIn {
  kind: ProctorKind;
  offset_ms: number;
  duration_ms?: number;
  detail?: Record<string, string | number | boolean>;
  snapshot_b64?: string;
}

export interface ProctorEvent {
  id: string;
  kind: ProctorKind;
  severity: ProctorConcern;
  offset_ms: number;
  duration_ms: number | null;
  detail: Record<string, string | number | boolean> | null;
  has_snapshot: boolean;
  /** Server-estimated time, and the question open at that moment (null for older events). */
  occurred_at: string | null;
  turn_number: number | null;
  created_at: string;
}

export interface ProctoringReport {
  session_id: string;
  mode: ProctoringMode | null;
  started_at: string | null;
  /** When the first question was asked; timeline times count from here. */
  window_started_at: string | null;
  concern: ProctorConcern | null;
  coverage: number | null;
  coverage_level: CoverageLevel | null;
  /** Share of analysed frames that showed exactly one face (null until enough frames). */
  face_visible: number | null;
  identity_checks: IdentityChecks | null;
  reasons: string[];
  events: ProctorEvent[];
  disclaimer: string;
}

/** The Moodle activity a browser was launched from (see /lti/setup). */
export interface LtiLaunchInfo {
  id: string;
  kind: "resource" | "deep_link";
  /** Teacher account in VivaIQ and Instructor in the Moodle course. */
  can_manage: boolean;
  activity_title: string | null;
  context_title: string | null;
  subject: { id: string; name: string; code: string } | null;
}

export interface GradeSyncResult {
  session_id: string;
  synced_at: string | null;
  error: string | null;
}

/** A request the server answered with an error status (network failures throw a plain TypeError). */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** FastAPI returns `detail` as a string, or as a list of validation errors for 422s. */
function formatErrorDetail(body: { detail?: unknown; message?: unknown }): string | null {
  const { detail, message } = body;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => [d.loc?.slice(1).join("."), d.msg].filter(Boolean).join(": "))
      .join("; ");
  }
  return typeof message === "string" ? message : null;
}

const USER_CACHE_KEY = "vivaiq_user";

/**
 * Every request carries this header. The session lives in httpOnly cookies the page cannot read;
 * the backend refuses cookie-authenticated writes without the header, which a cross-site page
 * cannot add (CSRF protection).
 */
const BASE_HEADERS: Record<string, string> = { "X-VivaIQ-CSRF": "1" };

function readCachedUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_CACHE_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

function writeCachedUser(user: User | null) {
  try {
    if (user) localStorage.setItem(USER_CACHE_KEY, JSON.stringify(user));
    else localStorage.removeItem(USER_CACHE_KEY);
  } catch {
    // Storage blocked (private mode): the profile is simply fetched again.
  }
}

// Tokens used to live in localStorage. Remove any left behind by an older build.
try {
  localStorage.removeItem("vivaiq_token");
  localStorage.removeItem("vivaiq_refresh");
} catch {
  // Storage unavailable: nothing to clean up.
}

class ApiClient {
  private refreshInFlight: Promise<boolean> | null = null;
  /** When the last successful refresh finished (ms). */
  private lastRefreshAt = 0;

  /** Profile of the signed-in user from the last successful `getMe`. Not a credential. */
  getCachedUser(): User | null {
    return readCachedUser();
  }

  private clearSession() {
    writeCachedUser(null);
  }

  /** Same-origin cookies go with every request; tokens never touch page script. */
  private send(endpoint: string, options: RequestInit = {}): Promise<Response> {
    return fetch(`${API_BASE}${endpoint}`, {
      ...options,
      credentials: "include",
      headers: { ...BASE_HEADERS, ...(options.headers as Record<string, string>) },
    });
  }

  /**
   * Rotate the session using the httpOnly refresh cookie. Concurrent 401s share one attempt, and a
   * request sent before the last successful refresh just retries: rotating again would be wasted, and
   * a rotation cut off by a navigation leaves the browser holding a revoked refresh cookie.
   */
  private refreshSession(requestSentAt: number): Promise<boolean> {
    if (this.refreshInFlight) return this.refreshInFlight;
    if (requestSentAt < this.lastRefreshAt) return Promise.resolve(true);
    this.refreshInFlight = this.send("/auth/refresh", { method: "POST" })
      .then((res) => {
        if (res.ok) this.lastRefreshAt = Date.now();
        return res.ok;
      })
      .catch(() => false)
      .finally(() => {
        this.refreshInFlight = null;
      });
    return this.refreshInFlight;
  }

  private async request<T>(endpoint: string, options: RequestInit = {}, isRetry = false): Promise<T> {
    const headers: Record<string, string> = { ...(options.headers as Record<string, string>) };
    if (!(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
    }

    const sentAt = Date.now();
    const response = await this.send(endpoint, { ...options, headers });

    if (response.status === 401) {
      if (!isRetry && (await this.refreshSession(sentAt))) {
        return this.request<T>(endpoint, options, true);
      }
      this.clearSession();
      if (typeof window !== "undefined" && !window.location.pathname.includes("/login")) {
        // Plain module (no router available); a full navigation also resets client state.
        window.location.href = "/login";
      }
      throw new Error("Session expired. Please log in again.");
    }

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new ApiError(formatErrorDetail(errorData) || `Request failed (${response.status})`, response.status);
    }

    if (response.status === 204) {
      return {} as T;
    }

    return response.json();
  }

  // Auth
  /** Signs in; the backend answers with httpOnly session cookies. Token fields in the body are ignored. */
  async login(username: string, password: string): Promise<void> {
    const form = new URLSearchParams();
    form.append("username", username);
    form.append("password", password);

    const res = await this.send("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: form.toString(),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(formatErrorDetail(err) || "Invalid email or password");
    }
  }

  /** Revoke the refresh token server-side and clear the session cookies. */
  async logout(): Promise<void> {
    try {
      await this.send("/auth/logout", { method: "POST" });
    } catch {
      // Offline: the cookies expire on their own; forget the cached profile regardless.
    }
    this.clearSession();
  }

  async getMe(): Promise<User> {
    const user = await this.request<User>("/auth/me");
    writeCachedUser(user);
    return user;
  }

  /** Choose a new password (required after signing in with a temporary one). */
  async changePassword(currentPassword: string, newPassword: string): Promise<User> {
    const user = await this.request<User>("/auth/me/password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    writeCachedUser(user);
    return user;
  }

  // Students (teacher/admin)
  async listStudents(q?: string): Promise<StudentRosterItem[]> {
    const qs = q?.trim() ? `?q=${encodeURIComponent(q.trim())}` : "";
    return this.request<StudentRosterItem[]>(`/users/students${qs}`);
  }

  async importStudents(file: File): Promise<StudentImportResult> {
    const formData = new FormData();
    formData.append("file", file);
    return this.request<StudentImportResult>("/users/students/import", { method: "POST", body: formData });
  }

  async resetStudentPassword(studentId: string): Promise<{ register_number: string | null; temporary_password: string }> {
    return this.request(`/users/students/${studentId}/reset-password`, { method: "POST" });
  }

  // Subjects
  async listSubjects(): Promise<Subject[]> {
    return this.request<Subject[]>("/subjects");
  }

  async createSubject(data: {
    name: string;
    code: string;
    description: string;
    school?: School;
    program?: string;
    bloom_min?: number;
    bloom_max?: number;
    course_outcomes?: CourseOutcome[];
    units?: SyllabusUnit[];
    proctoring_mode?: ProctoringMode;
    identity_checks?: boolean;
  }): Promise<Subject> {
    return this.request<Subject>("/subjects", {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  async updateSubject(
    id: string,
    data: Partial<Pick<Subject, "name" | "code" | "description" | "school" | "program" | "bloom_min" | "bloom_max" | "course_outcomes" | "units" | "proctoring_mode" | "identity_checks">>,
  ): Promise<Subject> {
    return this.request<Subject>(`/subjects/${id}`, {
      method: "PUT",
      body: JSON.stringify(data),
    });
  }

  async getSubject(id: string): Promise<Subject & { documents: DocumentItem[] }> {
    return this.request<Subject & { documents: DocumentItem[] }>(`/subjects/${id}`);
  }

  // Documents
  async listDocuments(subjectId: string): Promise<DocumentItem[]> {
    return this.request<DocumentItem[]>(`/subjects/${subjectId}/documents`);
  }

  async uploadDocument(subjectId: string, file: File): Promise<DocumentItem> {
    const formData = new FormData();
    formData.append("file", file);
    return this.request<DocumentItem>(`/subjects/${subjectId}/documents`, {
      method: "POST",
      body: formData,
    });
  }

  async deleteDocument(documentId: string): Promise<void> {
    return this.request<void>(`/documents/${documentId}`, {
      method: "DELETE",
    });
  }

  // Sessions
  /** `ltiLaunchId`: the Moodle launch the viva was opened from, so its score reaches the Moodle gradebook. */
  async createSession(subjectId: string, ltiLaunchId?: string | null): Promise<VivaSession> {
    return this.request<VivaSession>("/sessions", {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId, lti_launch_id: ltiLaunchId || null }),
    });
  }

  // Moodle (LTI 1.3)
  async getLtiLaunch(launchId: string): Promise<LtiLaunchInfo> {
    return this.request<LtiLaunchInfo>(`/lti/launches/${encodeURIComponent(launchId)}`);
  }

  /** Choose which subject a Moodle activity examines. */
  async setLtiActivitySubject(launchId: string, subjectId: string): Promise<LtiLaunchInfo> {
    return this.request<LtiLaunchInfo>(`/lti/launches/${encodeURIComponent(launchId)}/subject`, {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId }),
    });
  }

  /** Moodle "Select content": returns the signed reply the browser must post back to Moodle. */
  async createLtiDeepLink(launchId: string, subjectId: string): Promise<{ return_url: string; jwt: string }> {
    return this.request(`/lti/launches/${encodeURIComponent(launchId)}/deep-link`, {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId }),
    });
  }

  async sendGradeToMoodle(sessionId: string): Promise<GradeSyncResult> {
    return this.request<GradeSyncResult>(`/lti/sessions/${sessionId}/grade`, { method: "POST" });
  }

  async recordConsent(sessionId: string, consent: boolean, identityChecks = false): Promise<VivaSession> {
    return this.request<VivaSession>(`/sessions/${sessionId}/consent`, {
      method: "POST",
      body: JSON.stringify({ recording_consent: consent, identity_checks_consent: identityChecks }),
    });
  }

  /** Answer a `photo_request`: JPEG base64 without the data: prefix, under 200 KB. */
  async sendProctorPhoto(sessionId: string, requestId: string, imageB64: string): Promise<void> {
    await this.request<void>(`/sessions/${sessionId}/proctoring/photos/${requestId}`, {
      method: "POST",
      body: JSON.stringify({ image_b64: imageB64 }),
    });
  }

  /** `keepalive` lets the last events reach the server while the page is closing (body must stay under 64 KB). */
  async reportProctorEvents(sessionId: string, events: ProctorEventIn[], keepalive = false): Promise<{ accepted: number }> {
    return this.request(`/sessions/${sessionId}/proctoring/events`, {
      method: "POST",
      body: JSON.stringify({ events }),
      keepalive,
    });
  }

  async getProctoring(sessionId: string): Promise<ProctoringReport> {
    return this.request<ProctoringReport>(`/sessions/${sessionId}/proctoring`);
  }

  async getProctorSnapshot(sessionId: string, eventId: string): Promise<Blob> {
    return this.fetchBlob(`/sessions/${sessionId}/proctoring/events/${eventId}/snapshot`);
  }

  async listSessions(params: { subject_id?: string; student_id?: string; status_filter?: string } = {}): Promise<VivaSession[]> {
    const query = new URLSearchParams();
    if (params.subject_id) query.append("subject_id", params.subject_id);
    if (params.student_id) query.append("student_id", params.student_id);
    if (params.status_filter) query.append("status_filter", params.status_filter);
    const qs = query.toString() ? `?${query.toString()}` : "";
    return this.request<VivaSession[]>(`/sessions${qs}`);
  }

  async getSession(id: string): Promise<VivaSession> {
    return this.request<VivaSession>(`/sessions/${id}`);
  }

  async getWsTicket(sessionId: string): Promise<string> {
    const data = await this.request<{ ticket: string; expires_in: number }>(`/sessions/${sessionId}/ws-ticket`, {
      method: "POST",
    });
    return data.ticket;
  }

  // Reports & Overrides
  async updateTeacherNotes(sessionId: string, notes: string): Promise<{ message: string }> {
    return this.request<{ message: string }>(`/reports/sessions/${sessionId}/notes`, {
      method: "POST",
      body: JSON.stringify({ teacher_notes: notes }),
    });
  }

  async overrideScore(
    sessionId: string,
    data: { turn_id?: string; new_score: number; new_authenticity?: string; reason: string }
  ): Promise<OverrideResult> {
    return this.request<OverrideResult>(`/reports/sessions/${sessionId}/override`, {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  /** Approve a graded viva's results so the student can see them (and Moodle gets the score). */
  async releaseResults(sessionId: string): Promise<ReleaseResult> {
    return this.request<ReleaseResult>(`/reports/sessions/${sessionId}/release`, { method: "POST" });
  }

  /** Take released results back from the student, with the reason recorded in the audit log. */
  async withdrawResults(sessionId: string, reason: string): Promise<WithdrawResult> {
    return this.request<WithdrawResult>(`/reports/sessions/${sessionId}/withdraw`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  }

  /** Approve every graded viva in a subject that is waiting for approval. */
  async releaseSubjectResults(subjectId: string): Promise<SubjectReleaseResult> {
    return this.request<SubjectReleaseResult>(`/reports/subjects/${subjectId}/release`, { method: "POST" });
  }

  /** Authenticated binary download (the session cookie goes with it). */
  private async fetchBlob(endpoint: string, isRetry = false): Promise<Blob> {
    const sentAt = Date.now();
    const response = await this.send(endpoint);
    if (response.status === 401 && !isRetry && (await this.refreshSession(sentAt))) {
      return this.fetchBlob(endpoint, true);
    }
    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(formatErrorDetail(errorData) || `Request failed (${response.status})`);
    }
    return response.blob();
  }

  async getTurnAudio(sessionId: string, turnId: string): Promise<Blob> {
    return this.fetchBlob(`/sessions/${sessionId}/turns/${turnId}/audio`);
  }

  /** Download a session report export ("csv" or "pdf") with the user's credentials. */
  async downloadSessionExport(sessionId: string, format: "csv" | "pdf"): Promise<void> {
    const blob = await this.fetchBlob(`/reports/sessions/${sessionId}/export/${format}`);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `viva-session-${sessionId}.${format}`;
    link.click();
    URL.revokeObjectURL(url);
  }
}

export const api = new ApiClient();
