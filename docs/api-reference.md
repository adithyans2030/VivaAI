# VivaIQ REST API Reference

Base URL: `http://<host>:8000/api/v1`. The interactive OpenAPI docs are at **`/api/v1/docs`** (Swagger) and
`/api/v1/redoc`; they are generated from the code and always current, with full request and response
schemas. This page summarises the endpoints, who may call them, and the rules that are not visible in the schema.

The real-time viva channel is documented separately in [websocket-protocol.md](websocket-protocol.md).

## Conventions

- **Auth:** API clients send `Authorization: Bearer <access_token>`. The browser frontend uses the httpOnly
  cookies set by `/auth/login` instead, and sends `X-VivaIQ-CSRF: 1` on every request; cookie-authenticated
  `POST`/`PUT`/`DELETE` requests without that header get **403**. Access tokens last 30 min
  (`ACCESS_TOKEN_EXPIRE_MINUTES`). The frontend refreshes automatically on a 401 and retries once.
- **Errors:** `{"detail": "message"}`. Validation errors (422) return `detail` as a list of `{loc, msg}`.
- **Request IDs:** every response carries `X-Request-ID` (echoed if you send one) and `X-Process-Time-Ms`.
- **Roles:** `student`, `teacher`, `admin`. Admins pass every role check.

### Session access rule

Every endpoint that reads or changes a viva session (details, state, report, notes, override, CSV, audio, WebSocket ticket)
applies the same rule:

| Role | May access |
|---|---|
| Student | Only their own sessions |
| Teacher | Only sessions in subjects they own (`subject.teacher_id`) |
| Admin | All sessions |

Anything else returns **403**. `GET /sessions` applies the same rule as a filter.

## System

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/health` | public | Liveness: `{"status": "healthy"}` (not under `/api/v1`) |
| GET | `/ready` | public | Readiness: reports STT/LLM/TTS provider status (not under `/api/v1`) |

## Auth (`/auth`)

| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/auth/register` | public, **off by default** | Returns 403 unless `ALLOW_SELF_REGISTRATION=true`; students are normally created by CSV import. When enabled, creates a **student** account (any `role` is ignored). Password ≥ 8 chars. Rate limit: 10/min per IP. |
| POST | `/auth/login` | public | Form-encoded `username` + `password` (OAuth2 password flow). `username` is an email (case-insensitive) or, without `@`, a register number. Returns `access_token`, `refresh_token`, `expires_in` and sets the httpOnly session cookies. Rate limit: 10/min per IP+email. |
| POST | `/auth/refresh` | refresh token | `{"refresh_token"}` → new access **and** refresh token in the body. Without a body, the refresh cookie is used and the new tokens are returned **only as cookies** (needs `X-VivaIQ-CSRF`). Either way the old refresh token is revoked (rotation, persisted in the DB); reusing it returns 401. |
| POST | `/auth/logout` | refresh token | Revokes the refresh token from the body (`{"refresh_token"}`) or the cookie, and clears the cookies. No valid access token needed. |
| GET | `/auth/me` | any user | Current profile, including `register_number` and `must_change_password`. |
| POST | `/auth/me/password` | any user | `{current_password, new_password (≥ 8)}`. Clears `must_change_password`; the frontend requires it after signing in with a temporary password. |
| GET | `/auth/me/export-data` | any user | Data export: profile plus every session with turns, transcripts, scores and feedback. |
| DELETE | `/auth/me/delete-account-data` | any user | Permanently deletes the caller's account, sessions and audio. |
| POST | `/auth/admin/users` | admin | Create `teacher` or `admin` accounts (the only way to create them). |

## Subjects & documents

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/subjects` | any user | All subjects. |
| POST | `/subjects` | teacher | `{name, code, description}`; the caller becomes the owner. |
| GET | `/subjects/{id}` | any user | Includes documents. |
| PUT | `/subjects/{id}` | teacher | Partial update. |
| DELETE | `/subjects/{id}` | teacher | Deletes the subject and its documents. |
| GET | `/subjects/{id}/documents` | any user | |
| POST | `/subjects/{id}/documents` | teacher | Multipart `file`. PDF, DOCX, TXT or MD; **≤ 25 MB**; content is checked against the extension's magic bytes (a renamed `.exe` is rejected). Ingestion (parse → chunk → embed → Chroma) runs in the background. |
| GET | `/documents/{id}/status` | any user | `ingestion_status`: `pending` / `processing` / `completed` / `failed`, `chunk_count`, `error_message`. |
| DELETE | `/documents/{id}` | teacher | Removes the file and its vectors. |

## Students (`/users`)

| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/users/students/import` | teacher / admin | Multipart `file`: a UTF-8 CSV (≤ 1 MB, ≤ 1000 rows) with columns register number, name and email (headers such as `register_number`, `Register No`, `roll_no`, `name`, `email` are recognised). Creates student accounts with a random 10-character **temporary password** and `must_change_password: true`. Returns `created[]` (including each temporary password, shown only in this response) and `skipped[]` with the row number and reason (malformed register number, invalid email, duplicate in the file, or an existing account). Existing accounts are never changed. |
| GET | `/users/students` | teacher / admin | All students, optional `q` search (register number, name, email). Viva counts and average score cover only the caller's own subjects (admins: all). `awaiting_first_login` means the student is still on a temporary password. |
| POST | `/users/students/{id}/reset-password` | teacher / admin | New temporary password for a student (404 for non-students); they must change it at next sign-in. |

Register numbers are stored upper-case: 3-32 letters, digits, `/` or `-`.

## Sessions (`/sessions`)

| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/sessions` | any user | `{"subject_id", "lti_launch_id"?}`; creates a session for the caller with `recording_consent: false`. With `lti_launch_id` (from a Moodle launch, the caller's own, unexpired, for that subject) the session is linked to the Moodle activity and its score is sent to the Moodle gradebook. |
| POST | `/sessions/{id}/consent` | owner student / admin | `{"recording_consent": true}`. Required before the WebSocket will accept audio. |
| GET | `/sessions` | any user | Filters: `subject_id`, `student_id`, `status_filter`, `flag_level`. Rows include `student_name`, `student_register_number`, `subject_name`, `subject_code`. Students get their own sessions with the authenticity fields set to `unknown`/empty and no teacher notes. |
| GET | `/sessions/{id}` | session access rule | Full record including `turns[]` (question, transcript, word timestamps, rubric, feedback, authenticity reasons, source references, prompt version). **Students** see scores, rubric and feedback, but not the authenticity analysis, word timestamps, teacher notes or `final_report`. |
| GET | `/sessions/{id}/state` | session access rule | Lightweight resume state (same as the WebSocket `session_state`). |
| POST | `/sessions/{id}/ws-ticket` | session access rule | `{"ticket", "expires_in": 30}`; single-use. 400 if the session is completed or cancelled. |
| GET | `/sessions/{id}/turns/{turn_id}/audio` | session access rule | The student's recorded answer (WAV). Alias: `GET /audio/{session_id}/{turn_id}`. |

## Moodle / LTI 1.3 (`/lti`)

See [Moodle integration](moodle-integration.md). Endpoints return 404 until `LTI_ISSUER` and `LTI_CLIENT_ID` are set.

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET/POST | `/lti/login` | none (Moodle) | OIDC login initiation. Redirects to Moodle's auth endpoint and sets a single-use state cookie (`SameSite=None; Secure`). |
| POST | `/lti/launch` | signed `id_token` | Verifies the launch, signs the user in (session cookies) and redirects (303) to `/student`, `/teacher/sessions` or `/lti/setup`. Errors are shown as a small HTML page. |
| GET | `/lti/jwks` | none | The tool's public signing key (Moodle "Public keyset URL"). |
| GET | `/lti/config` | none | The values to enter in Moodle when registering the tool. |
| GET | `/lti/launches/{id}` | the launching user | Activity, course and current subject of a launch; `can_manage` for course teachers. |
| POST | `/lti/launches/{id}/subject` | teacher (Moodle Instructor) | `{"subject_id"}` of one of the caller's subjects: which subject the activity examines. |
| POST | `/lti/launches/{id}/deep-link` | teacher (Moodle Instructor) | `{"subject_id"}` → `{"return_url", "jwt"}`: the signed "Select content" reply; the browser posts `JWT` to `return_url`. Single use. |
| POST | `/lti/sessions/{id}/grade` | teacher who owns the subject / admin | Sends (or resends) the score to Moodle now → `{"synced_at", "error"}`. |

Session responses carry `lti_resource_link_id`, `lti_grade_synced_at` and `lti_grade_error` (teacher view).

## Proctoring (`/sessions/{id}/proctoring`)

Face detection runs in the student's browser; these endpoints carry events, never video.

| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/sessions/{id}/proctoring/events` | the student taking the viva | `{"events": [{kind, offset_ms, duration_ms?, detail?, snapshot_b64?}]}`, 1-25 per call. `kind`: `started`, `camera_unavailable`, `no_face`, `multiple_faces`, `looking_away`, `tab_hidden`, `window_blur`, `fullscreen_exit`, `copy_paste`, `extended_display`. `snapshot_b64` is a JPEG ≤ 200 KB, kept only for `no_face`, `multiple_faces`, `looking_away`. Limits per viva: 400 events, 40 snapshots, at most 5 `started` and 80 of any other kind. Events over a limit are not stored, but they are counted and raise the concern to at least medium; `accepted` says how many were stored. `unmonitored`, `photo_check`, `voice_change` and `second_voice` are recorded by the server and rejected from clients (422). 409 once the viva is cancelled, has been completed for more than 10 minutes, or proctoring is off for it. Returns only `{"accepted": n}`. |
| POST | `/sessions/{id}/proctoring/photos/{request_id}` | the student taking the viva | Answers a [`photo_request`](websocket-protocol.md#photo_request): `{"image_b64"}`, a JPEG ≤ 200 KB. 204. One answer per request; 409 when it comes too late, was already answered, or the checks are not running. |
| GET | `/sessions/{id}/proctoring` | session access rule, **not students** | `{mode, started_at, window_started_at, concern, coverage, coverage_level, face_visible, identity_checks, reasons[], events[], disclaimer}`. `concern` is `none`/`low`/`medium`/`high` (advisory, from behaviour); `coverage` (0..1) is the share of the viva, from the first question, during which healthy heartbeats arrived, and `coverage_level` is `full` (≥ 75%), `partial` (≥ 25%) or `none`. `started_at` is null when proctoring never ran. Events carry a server-assigned `severity`, `has_snapshot`, and `occurred_at` (server-clock estimate) and `turn_number` (the question open then). |
| GET | `/sessions/{id}/proctoring/events/{event_id}/snapshot` | session access rule, **not students** | The JPEG (`Cache-Control: private, no-store`). 404 when there is none or retention deleted it. |

Session responses include `proctoring_mode`, `proctoring_started_at`, `proctoring_concern`,
`proctoring_reasons`, `proctoring_coverage` and `proctoring_coverage_level` for teachers (concern, reasons,
mode and coverage are null for students). CSV and PDF exports include the proctoring concern, coverage and reasons.

Subjects carry `proctoring_mode`: `advisory` (default), `required` (opt-in: each new question waits for
working proctoring) or `off`. Set it on `POST /subjects` or `PUT /subjects/{id}`; each viva keeps the mode
it was created under.

**Voice and photo checks** (opt-in, see [proctoring-checks.md](proctoring-checks.md)): subjects carry
`identity_checks` (default `false`; turning it on returns 409 until the server has the model files). The
student agrees with `identity_checks_consent` on `POST /sessions/{id}/consent`, before the viva starts. The
session then carries `identity_checks` (null for students, and when the subject has them off):
`status` is `declined`, `unavailable` (agreed, but model files are missing), `on`, `pending`, `done` or
`failed`; once `done` there are also `voice` `{compared, too_short, different, second_voice, similarity}`
(question numbers) and `photos` `{requested, received, compared, problems, reference_event_id}`.

## Reports (`/reports`)

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/reports/sessions/{id}` | session access rule | Report with turns, analytics and the **advisory** authenticity summary (teachers). Students get the same report without the authenticity summary, analytics and teacher notes. |
| POST | `/reports/sessions/{id}/notes` | teacher + access rule | `{"teacher_notes"}` (≤ 5000 chars). |
| POST | `/reports/sessions/{id}/override` | teacher + access rule | `{turn_id?, new_score (0–10), new_authenticity?, reason (≥ 5 chars)}`. Writes a `ScoreOverride` row and an `AuditLog` entry with before/after values. With `turn_id`, the session total is recomputed as the mean of turn scores. |
| GET | `/reports/sessions/{id}/export/csv` | teacher + access rule | CSV of questions, transcripts, scores and authenticity flags; authenticity columns are labelled **(Advisory)** and an advisory note ends the file. |
| GET | `/reports/sessions/{id}/export/pdf` | teacher + access rule | Printable report: session details, advisory authenticity panel with reasons, teacher notes, and every question with rubric, answer, feedback and sources. |
