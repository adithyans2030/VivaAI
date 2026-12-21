# VivaIQ Architecture

## 1. System overview

```
Browser (React + Vite SPA)
  ├─ REST (fetch, bearer JWT) ───────────────►  FastAPI  /api/v1
  └─ WebSocket (single-use ticket) ──────────►  /api/v1/ws/sessions/{id}
                                                   │
          ┌──────────────┬──────────────┬──────────┼─────────────┬──────────────┐
          ▼              ▼              ▼          ▼             ▼              ▼
         STT            RAG        LLM gateway    TTS      Authenticity    SQL + files
   faster-whisper    ChromaDB +    Ollama │ Gemini │  Edge │ Piper │   analyzer     SQLite/Postgres,
   (word stamps)     embeddings    Grok │ Mock       Browser       (advisory)     audio, documents
```

One viva turn:

1. The **examiner** retrieves context for an uncovered topic from the subject's Chroma collection and asks
   the LLM for a question (type and difficulty adapt to previous scores).
2. **TTS** synthesises it (or the browser speaks it); the browser plays it, then records the answer with
   `MediaRecorder`, streaming `audio_chunk`s.
3. On `speech_end` the audio is transcoded (ffmpeg → 16 kHz WAV), stored, and transcribed by **Whisper**
   with word timestamps.
4. The **grader** scores the transcript against the retrieved context using the rubric (strict JSON,
   validated by Pydantic, one repair attempt on bad JSON).
5. The **authenticity analyzer** computes advisory signals, relative to the warm-up baseline.
6. Results are saved on the `Turn` row and sent as `feedback`; the client asks for the next question.

Protocol details: [websocket-protocol.md](websocket-protocol.md). REST: [api-reference.md](api-reference.md).

## 2. Backend (`backend/app`)

| Package | Responsibility |
|---|---|
| `core/` | Settings (Pydantic `BaseSettings`, startup validation), DB engine, JWT/tickets/rate limits, logging, errors |
| `api/` | Thin REST routers; access rules in `deps.py` (`require_role`, `ensure_session_access`, `ensure_subject_owner`) |
| `ws/` | WebSocket handler and connection manager (buffers, one connection per session) |
| `services/` | All business logic: `examiner`, `grader`, `session_state` (orchestrator), `authenticity`, `rag`, `stt`, `tts`, `llm/`, `retention`, `audio_conversion`, `auth_state` (revocation, tickets, rate limits), `report_pdf` |
| `models/`, `schemas/` | SQLAlchemy 2 models and Pydantic v2 schemas |
| `prompts/v1/`, `prompts/v2/` | Versioned prompt templates (v2 is current); the version is stored on every turn |
| `scripts/` | Seeding and authenticity calibration |

**Provider pattern.** LLM, STT and TTS each have an abstract base and implementations chosen by config
(`LLM_PROVIDER`, `STT_PROVIDER`, `TTS_PROVIDER`). Switching Ollama → Gemini is a config change only.
LLM providers share retry-with-backoff and support JSON mode and token streaming. Mock providers exist for
tests and demos and are refused outside `DEMO_MODE`/testing.

**Examiner and grader models.** Asking and grading are separate roles, each with its own provider, model and
temperature (`EXAMINER_LLM_PROVIDER` / `EXAMINER_MODEL` / `EXAMINER_TEMPERATURE`, and the same for `GRADER_`).
Left blank they use `LLM_PROVIDER` and its model. Using a different model for each role means no model marks
questions it wrote itself, and lets a fast local model ask while a stronger one grades. The examiner runs hot
(0.9 by default) for variety, the grader cold (0.1) for consistent marks. `GET /ready` reports both.
With Gemini, each role can also have its own API key (`EXAMINER_GEMINI_API_KEY`, `GRADER_GEMINI_API_KEY`),
from separate Google Cloud projects so the two roles do not share a rate limit.

**Measuring the grader.** `evals/grading_testset.xlsx` holds spoken answers of known quality (excellent,
partial, wrong, vague, off-topic, transcription errors, attempts to instruct the grader) with reference scores
for review by a teacher. `python scripts/eval_grader.py --models gemini:<model> ollama:<model>` grades them with
the real grader and reports the error against those scores, how often better answers rank higher, consistency,
injection resistance and latency; `--report` compares saved runs. Check any prompt or model change with it.
The grader asks for a compact reply (key points by number, prompt `v4`) held to a JSON schema on Ollama and
Gemini, and works out the missing points itself.

**Unpredictable questions.** Students should not be able to memorise a question list. Each question:
- starts from a randomly chosen chunk of the subject's material that this session has not used yet, plus the
  chunks most similar to it, so questions range over the whole syllabus;
- has a type (conceptual, application, why, what-if, compare) drawn at random from those suited to the
  running score, never the same type twice in a row;
- carries a randomly chosen framing (scenario, trade-off, prediction, misconception, ...);
- is generated with all earlier questions of the session in the prompt. A near-repeat (by word overlap) is
  regenerated once from different material, and then replaced by a fallback question.

Warm-ups and fallbacks are drawn from pools too. Randomness comes from the operating system, so a session cannot
be replayed from a seed. The examiner's expected key points are stored on the turn (never sent to the student), and
the grader marks against them and the source excerpts.

**Background work.** Document ingestion runs as an asyncio task after upload; parsing, chunking and embedding run
in worker threads so live vivas stay responsive. At startup the backend indexes any completed document missing from
ChromaDB (e.g. uploaded while Chroma was unavailable). A maintenance sweep runs at startup and every 24 h: it
deletes expired audio and purges stale auth-state rows. Whisper inference runs in a worker thread so it doesn't block the event loop.

**Data.** SQLite by default (`DATABASE_URL` can point at PostgreSQL). The schema is managed by **Alembic**
(`backend/alembic/versions/`); the server applies pending migrations at startup, and a database created before
migrations existed is recognised and stamped at the matching revision, so no data is lost. Tests use `create_all`
on throwaway databases. Files live under `DATA_DIR` (`audio/`, `documents/`, `chromadb/`).

## 3. Frontend (`frontend/`)

| Path | Role |
|---|---|
| `src/main.tsx` | Entry point and route table (React Router): `/`, `/login`, `/student`, `/design-system`, and the teacher routes |
| `src/pages/` | One component per page. `pages/teacher/TeacherLayout.tsx` is the sidebar shell for `/teacher` (sessions), `/teacher/sessions/:id`, `/teacher/materials`, `/teacher/subjects`, `/teacher/analytics` |
| `src/lib/api.ts` | REST client: cookie session (`credentials: "include"`, CSRF header), automatic refresh-and-retry on 401, authenticated blob downloads |
| `src/lib/ws.ts` | Typed WebSocket client: heartbeat, exponential-backoff reconnect with a fresh ticket |
| `src/lib/audio-recorder.ts` | Mic capture, level meter, volume-based end-of-speech detection, ordered chunk flushing |
| `src/components/` | Audio orb, mic-check/consent dialog, navbar (role-aware), theme provider, UI primitives |

Theming uses CSS custom properties with light and dark token sets (`src/globals.css`); fonts are loaded from
Google Fonts in `index.html`. Configuration comes from `VITE_*` variables, which Vite inlines at build time.

## 4. Hardware sizing (4 GB GPU, e.g. GTX 1650)

| Component | Choice | Approx. memory |
|---|---|---|
| STT | `faster-whisper` `base.en` / `distil-small.en`, float16 (int8 on CPU) | < 1 GB VRAM |
| LLM | Ollama `qwen2.5:3b` or `gemma2:2b` (4-bit), or a cloud provider (no VRAM) | ≈ 2 GB VRAM |
| Embeddings | ChromaDB's built-in ONNX `all-MiniLM-L6-v2` (CPU) | ≈ 100 MB RAM |
| TTS | Browser, EdgeTTS (cloud) or Piper (CPU) | none on GPU |

Larger models (`large-v3`, 8B+ LLMs) need more VRAM; all sizes are environment variables. End-to-end latency
on the target GPU has not been measured yet (see [ROADMAP.md](ROADMAP.md)).

## 5. Related documents

- [Authenticity methodology & limitations](authenticity-methodology.md)
- [Security](security.md) · [Privacy & retention](privacy-and-retention.md)
- [Runbook & demo script](runbook.md) · [Roadmap](ROADMAP.md)
