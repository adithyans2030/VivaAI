# Privacy & Data Retention

This describes what VivaIQ stores about students, who can see it, how long it is kept, and where it can leave
the server. It reflects the current code; if you change providers or deployment, re-check section 4.

> This is a technical description, not legal advice. Your institution should review it against its own
> obligations (e.g. GDPR, India's DPDP Act 2023, FERPA) before using VivaIQ with real students.

## 1. What is collected

| Data | When | Where it is stored |
|---|---|---|
| Account: email, full name, register number, bcrypt password hash, role | Class-list import by a teacher / admin creation | Database (`users`) |
| Recording consent flag | Before every viva (mandatory checkbox) | Database (`viva_sessions.recording_consent`) |
| **Voice recordings** of each answer | During the viva, only after consent | Disk: `AUDIO_STORAGE_PATH/<session_id>/` |
| Transcripts with word timestamps | After each answer | Database (`turns`) |
| Scores, rubric breakdown, feedback | After each answer | Database (`turns`, `viva_sessions`) |
| Authenticity features and reasons (pause, pitch, disfluency, overlap metrics) | After each answer | Database (`turns.speech_features`, reasons) |
| Teacher notes, overrides with reasons | When a teacher acts | Database (`score_overrides`, `audit_logs`) |
| Security records: revoked token ids, WebSocket tickets, login/registration attempt keys (IP + email) | On refresh/logout, viva connect, login | Database; purged automatically (tickets after 1 h, attempts after 24 h, revocations once the token would have expired) |
| Course documents and their embeddings | Teacher upload | Disk: `DOCUMENT_STORAGE_PATH`, `CHROMA_PERSIST_PATH` |
| **Proctoring events**: kind (face not visible, another person, looking away, left the tab, switched window, left full screen, copy/paste, second screen, camera stopped), time into the viva, duration | During the viva | Database (`proctor_events`), advisory summary on `viva_sessions` |
| **Proctoring heartbeats** (every 15 s over the viva connection): camera on/off, face check running, tab visible, full screen, and how many camera frames were analysed and showed one face. Counts only: no images, no face measurements | During the viva | Folded into counters and a coverage figure on `viva_sessions`; gaps are stored as `unmonitored` proctoring events |
| **Proctoring snapshots**: one 320 px JPEG at the moment a *camera* event is flagged (at most 40 per viva) | During the viva | Disk: `PROCTORING_STORAGE_PATH/<session_id>/` |
| **Random photos** (opt-in voice and photo checks only): up to 12 camera photos, 640 px, taken when the server asks | During the viva | Same folder. After the viva, photos with nothing wrong are deleted once compared, except one |
| **Voice and photo check results** (opt-in): how alike the answers and photos are (numbers from -1 to 1), which ones differ, and whether the student agreed | When the viva ends | Database (`viva_sessions.identity_checks`, `proctor_events`) |

**Camera proctoring runs on the student's device.** The browser's face detector (MediaPipe, served by
this app, not a third-party CDN) looks at the camera to count faces and estimate head direction. Video is
never uploaded or stored; only the events above and a snapshot at a flagged moment leave the device
(plus the random photos, where the opt-in checks below are used).
No emotion recognition is performed. Live captions shown to the student come from the browser's
own speech recognition (Chrome/Edge may process this audio on the browser vendor's servers); they are
not stored. The stored transcript is produced by the server's Whisper model.

**Voice and photo checks process biometric data.** They are off unless a teacher turns them on for a
subject *and* the student agrees. After the viva, the server turns each answer and each photo into a vector
and compares the vectors with each other, to see whether the person changed. The vectors exist only in
memory while this runs (usually under a minute or two) and are never stored, so there is no voiceprint or
faceprint on file and nothing to match the student against later. Everything runs on this server. Before
turning the checks on, confirm that your institution permits this kind of processing and has a legal basis
for it. See [proctoring-checks.md](proctoring-checks.md).

## 2. Consent

A viva cannot start without consent: the WebSocket refuses audio (close code `4403`) until
`recording_consent` is true, and the student must tick the consent box in the readiness dialog. That box
covers audio recording **and camera proctoring**; the dialog lists the proctoring rules and what is saved,
and the viva cannot start without a working camera.
Consent is stored with the session.

Where a subject uses the **voice and photo checks**, the dialog asks about them separately, with its own
unticked box. It is a real choice: a student who leaves it unticked takes the same viva, no random photos
are taken and nothing is compared. The teacher sees a neutral note that the checks did not run; it does not
raise the proctoring concern or put the viva in the review list.

## 3. Who can access what

| Role | Access |
|---|---|
| Student | Their own sessions, scores, feedback and recordings only. The advisory authenticity analysis, the proctoring summary and teacher notes are never shown to students (they see live proctoring reminders during the viva) |
| Teacher | Sessions, transcripts, recordings, proctoring events and snapshots, notes and exports **only for subjects they own**; the student list (register number, name, email), with viva activity counted only for their own subjects; can import students and reset their passwords |
| Admin | Everything; creates teacher/admin accounts |

The same rule is enforced on every session endpoint and on audio downloads (see
[api-reference.md](api-reference.md#session-access-rule)). Score and flag overrides are recorded in the
audit log with the teacher, the before/after values and a mandatory reason.

The authenticity assessment is **advisory only**. It never changes a score automatically and is
labelled as advisory in the UI, API payloads and exports. See [authenticity-methodology.md](authenticity-methodology.md).
Proctoring is advisory in the same way: a student gets a reminder, the teacher gets the events, and
nothing ends a viva or changes a score automatically. A teacher may opt a subject into **required**
proctoring: the next question then waits until the camera and face check work (the student is told why
and the viva continues on its own), but it still never ends a viva, rejects an answer or changes a score.
A teacher can also switch proctoring **off** for a subject (e.g. practice vivas): no camera is used.

## 4. Data leaving the server

This depends entirely on configuration:

| Setting | What is sent off-machine |
|---|---|
| `LLM_PROVIDER=ollama` (default for demo) | Nothing; the model runs locally |
| `LLM_PROVIDER=gemini` | Student **transcripts** and retrieved **course material** go to Google's Gemini API |
| `LLM_PROVIDER=grok` | The same data goes to xAI's API |
| `EXAMINER_LLM_PROVIDER` / `GRADER_LLM_PROVIDER` | As above, per role. The grader sees student transcripts; the examiner sees course material and, for follow-up probes, the previous answer |
| `EXAMINER_GEMINI_API_KEY` / `GRADER_GEMINI_API_KEY` | No change in what is sent; each role's data goes to the Google Cloud project that owns its key |
| `STT_PROVIDER=whisper` | Nothing; transcription is local. Voice recordings never leave the server. |
| `TTS_PROVIDER=edge` | **Question text** (not student data) goes to Microsoft's Edge TTS service |
| `TTS_PROVIDER=piper` or `browser` | Nothing |

Before enabling a cloud LLM for real students, check the provider's data-retention and training terms
and your institution's rules on sending student work to third parties. On Gemini's free tier, Google may use
prompts and replies to improve its products; the paid tier does not. For real students, use paid-tier keys.

## 5. Retention

| Data | Retention |
|---|---|
| Voice recordings and proctoring snapshots | Deleted automatically for **every session older than `AUDIO_RETENTION_DAYS`** (default **30**), including sessions abandoned mid-viva. The sweep runs at server start and then every 24 hours. |
| Proctoring events (no images) | Kept with the session, like transcripts and scores |
| Transcripts, scores, reports, audit log | Kept until the student's account is deleted (no automatic expiry yet; see ROADMAP) |
| Course documents | Until a teacher deletes them |
| Logs | Application logs omit passwords and tokens. Gemini API keys are sent in a header, not the URL, so they do not appear in request logs. |

## 6. Student rights: export and deletion

- **Export:** `GET /api/v1/auth/me/export-data` returns the student's profile and every session with
  questions, transcripts, scores, feedback and proctoring events (without snapshots) as JSON.
- **Deletion:** `DELETE /api/v1/auth/me/delete-account-data` permanently deletes the account, all sessions
  and turns, and all recordings and proctoring snapshots on disk. This cannot be undone.

These are API endpoints; there is not yet a button for them in the student UI (see ROADMAP).

## 7. Security measures

Summarised in [security.md](security.md): bcrypt password hashing, short-lived JWTs with refresh rotation,
single-use WebSocket tickets, role and ownership checks, upload type validation, rate limiting on
login/registration, explicit-origin CORS, and secrets only via environment variables.
