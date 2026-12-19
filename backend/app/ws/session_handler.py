"""WebSocket endpoint handler for viva voce examination sessions."""

import asyncio
import base64
import time
from typing import Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.logging import logger
from app.models.session import SessionStatus, VivaSession
from app.models.turn import Turn
from app.models.user import User
from app.schemas.proctoring import ProctorHeartbeat
from app.services.audio_conversion import transcode_to_wav
from app.services.identity_checks import ask_for_photos, status_of
from app.services.proctoring_monitor import handle_heartbeat, holds_next_question
from app.services.session_state import get_viva_orchestrator
from app.services.stt import get_stt_provider
from app.services.student_view import completion_summary_for_student
from app.services.tts import get_tts_provider
from app.ws.connection_manager import manager

router = APIRouter(tags=["websocket"])

IDLE_TIMEOUT_SECONDS = 60.0

PROCTORING_REQUIRED_MESSAGE = (
    "This viva needs your camera and face check running before the next question. "
    "Allow camera access and keep this tab open; the viva continues as soon as they are working."
)


async def authenticate_ws(websocket: WebSocket, session_id: str, ticket: Optional[str] = None) -> Optional[User]:
    """Validate the single-use WebSocket ticket during the handshake.

    Only tickets are accepted: a JWT in the URL would end up in proxy and access logs, and the
    browser's auth cookies are deliberately not used here (that would invite cross-site WebSocket hijacking).
    """
    from app.services.auth_state import consume_ticket

    if not ticket:
        return None
    try:
        async with async_session_factory() as db:
            user_id = (await consume_ticket(db, ticket, session_id)).user_id
    except Exception as e:
        logger.warning(f"WebSocket ticket auth failed for session {session_id}: {e}")
        return None

    async with async_session_factory() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user and user.is_active:
            return user
    return None


@router.websocket("/ws/sessions/{session_id}")
async def viva_session_websocket(
    websocket: WebSocket,
    session_id: str,
    ticket: Optional[str] = Query(None),
):
    """Real-time voice viva session WebSocket endpoint (ticket auth, reconnects, streaming)."""
    user = await authenticate_ws(websocket, session_id, ticket=ticket)
    if not user:
        await websocket.close(code=4401, reason="Authentication failed: invalid or expired ticket")
        return

    # Verify session ownership and consent
    async with async_session_factory() as db:
        stmt = select(VivaSession).where(VivaSession.id == session_id).options(selectinload(VivaSession.turns))
        session = (await db.execute(stmt)).scalar_one_or_none()
        if not session:
            await websocket.close(code=4404, reason="Session not found")
            return

        if session.student_id != user.id and user.role.value != "admin":
            await websocket.close(code=4403, reason="Access denied to session")
            return

        if not session.recording_consent:
            await websocket.close(
                code=4403,
                reason="Recording consent is required before initiating audio stream",
            )
            return

        # Transition status to in_progress if just created
        if session.status == SessionStatus.CREATED:
            session.status = SessionStatus.IN_PROGRESS
            await db.commit()
        photo_checks = status_of(session) == "on"

    await manager.connect(session_id, websocket)

    # Reconnection handling (WS-4): Send current recovery state immediately so client resumes without restart
    orchestrator = get_viva_orchestrator()
    async with async_session_factory() as db:
        recovery_state = await orchestrator.get_recovery_state(db, session_id)
        await manager.send_json(session_id, {"type": "session_state", "payload": recovery_state})

    # Prepare audio output directory for this session
    session_audio_dir = settings.AUDIO_STORAGE_PATH / session_id
    session_audio_dir.mkdir(parents=True, exist_ok=True)

    # Asks for camera pictures at random moments while this connection lasts (opt-in, see identity_checks).
    photo_task = None
    if photo_checks:
        photo_task = asyncio.create_task(
            ask_for_photos(session_id, lambda message: manager.send_json(session_id, message), async_session_factory)
        )

    try:
        while True:
            try:
                # Heartbeat keepalive: terminate orphaned connections after 60 seconds of client silence
                data = await asyncio.wait_for(websocket.receive_json(), timeout=IDLE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                logger.info(f"WebSocket session {session_id} timed out after {IDLE_TIMEOUT_SECONDS}s of silence")
                await websocket.close(code=1000, reason="Idle timeout reached")
                break

            msg_type = data.get("type")
            payload = data.get("payload", {})

            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "payload": {"timestamp": int(time.time())}})

            elif msg_type == "proctor_heartbeat":
                try:
                    heartbeat = ProctorHeartbeat.model_validate(payload)
                except ValidationError:
                    logger.warning(f"Ignored a malformed proctoring heartbeat in session {session_id}")
                    continue
                async with async_session_factory() as db:
                    await handle_heartbeat(db, session_id, heartbeat)

            elif msg_type == "audio_chunk":
                chunk_b64 = payload.get("audio_b64", "")
                if chunk_b64:
                    try:
                        raw_bytes = base64.b64decode(chunk_b64, validate=True)
                    except Exception:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {
                                    "code": "INVALID_AUDIO_ENCODING",
                                    "message": "Malformed base64 audio chunk received",
                                },
                            },
                        )
                        continue

                    try:
                        manager.append_audio_chunk(session_id, raw_bytes)
                    except BufferError:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {
                                    "code": "AUDIO_BUFFER_OVERFLOW",
                                    "message": "Audio buffer exceeds maximum limit (5 minutes of 16kHz audio)",
                                },
                            },
                        )

            elif msg_type == "speech_end":
                turn_id = payload.get("turn_id")
                if not turn_id:
                    await manager.send_json(
                        session_id,
                        {
                            "type": "error",
                            "payload": {"code": "INVALID_TURN", "message": "Missing turn_id in speech_end payload"},
                        },
                    )
                    continue

                # Validate turn existence in DB (Reject unknown turn_id without creating dummy turns)
                async with async_session_factory() as db:
                    turn_stmt = select(Turn).where(Turn.id == turn_id, Turn.session_id == session_id)
                    existing_turn = (await db.execute(turn_stmt)).scalar_one_or_none()
                    if not existing_turn:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {
                                    "code": "INVALID_TURN",
                                    "message": f"Turn '{turn_id}' does not exist for session",
                                },
                            },
                        )
                        continue
                    if existing_turn.score_0_10 is not None:
                        # Already graded: a second answer must not overwrite a score the student has seen.
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {
                                    "code": "TURN_ALREADY_ANSWERED",
                                    "message": "This question has already been answered.",
                                },
                            },
                        )
                        manager.clear_audio_buffer(session_id)
                        continue
                    active_turn_number = existing_turn.turn_number

                # Retrieve buffered audio bytes and validate non-empty
                audio_bytes = manager.consume_audio_buffer(session_id)
                if not audio_bytes or len(audio_bytes.strip()) < 100:
                    await manager.send_json(
                        session_id,
                        {
                            "type": "error",
                            "payload": {
                                "code": "EMPTY_AUDIO",
                                "message": "No audio received. Please speak your answer clearly.",
                            },
                        },
                    )
                    # Re-transition to listening state so student can try speaking again
                    await manager.send_json(
                        session_id,
                        {
                            "type": "state_change",
                            "payload": {"state": "listening", "turn_number": active_turn_number},
                        },
                    )
                    continue

                # Signal processing state with dynamic turn number derived from DB
                await manager.send_json(
                    session_id,
                    {
                        "type": "state_change",
                        "payload": {"state": "processing", "turn_number": active_turn_number},
                    },
                )

                # Persist raw/transcoded audio asynchronously (non-blocking file write & ffmpeg)
                audio_path = session_audio_dir / f"{turn_id}.wav"
                await transcode_to_wav(audio_bytes, audio_path)

                # Execute STT transcription (offloaded to thread inside provider)
                stt_service = get_stt_provider()
                try:
                    stt_result = await stt_service.transcribe(audio_path)
                except Exception as e:
                    logger.error(f"STT transcription failed for turn {turn_id}: {e}")
                    await manager.send_json(
                        session_id,
                        {
                            "type": "error",
                            "payload": {
                                "code": "STT_FAILED",
                                "message": "Speech transcription failed. Please repeat your answer.",
                            },
                        },
                    )
                    await manager.send_json(
                        session_id,
                        {
                            "type": "state_change",
                            "payload": {"state": "listening", "turn_number": active_turn_number},
                        },
                    )
                    continue

                # Broadcast transcript event to student UI
                await manager.send_json(
                    session_id,
                    {
                        "type": "transcript",
                        "payload": {
                            "turn_id": turn_id,
                            "text": stt_result.text,
                            "words": [w.model_dump() for w in stt_result.words],
                        },
                    },
                )

                # Execute AI Grader & Advisory Authenticity assessment
                async with async_session_factory() as db:
                    turn, grade_res, _auth_report = await orchestrator.evaluate_turn_submission(
                        db=db,
                        session_id=session_id,
                        turn_id=turn_id,
                        student_transcript=stt_result.text,
                        word_timestamps=[w.model_dump() for w in stt_result.words],
                        audio_path=str(audio_path),
                        audio_duration_seconds=stt_result.duration_seconds,
                        onset_latency_seconds=payload.get("onset_latency_seconds"),
                    )

                # Dispatch feedback event to student UI
                await manager.send_json(
                    session_id,
                    {
                        "type": "feedback",
                        "payload": {
                            "turn_id": turn_id,
                            "score_0_10": grade_res.score_0_10,
                            "counts_toward_score": turn.question_type != "warmup",
                            "feedback": grade_res.feedback,
                            "rubric": grade_res.rubric.model_dump(),
                            # The advisory authenticity analysis is stored for teachers, never sent to students.
                        },
                    },
                )

            elif msg_type in ("ready", "request_question"):
                # Required proctoring (opt-in per subject): the next question waits until it is running.
                async with async_session_factory() as db:
                    held = await holds_next_question(db, session_id)
                if held:
                    await manager.send_json(
                        session_id,
                        {
                            "type": "error",
                            "payload": {"code": "PROCTORING_REQUIRED", "message": PROCTORING_REQUIRED_MESSAGE},
                        },
                    )
                    continue
                async with async_session_factory() as db:
                    active_turn, is_done = await orchestrator.get_or_create_next_question(db, session_id)
                    if is_done or not active_turn:
                        sess_stmt = (
                            select(VivaSession)
                            .where(VivaSession.id == session_id)
                            .options(selectinload(VivaSession.turns), selectinload(VivaSession.subject))
                        )
                        sess = (await db.execute(sess_stmt)).scalar_one_or_none()
                        if sess is None:
                            await manager.send_json(
                                session_id,
                                {
                                    "type": "error",
                                    "payload": {"code": "SESSION_NOT_FOUND", "message": "Session no longer exists."},
                                },
                            )
                            break
                        report = await orchestrator.finalize_session(db, sess)
                        await manager.send_json(
                            session_id, {"type": "session_complete", "payload": completion_summary_for_student(report)}
                        )
                        break
                    else:
                        # A new question starts a new answer recording.
                        manager.clear_audio_buffer(session_id)
                        await manager.send_json(
                            session_id,
                            {
                                "type": "state_change",
                                "payload": {"state": "examiner_speaking", "turn_number": active_turn.turn_number},
                            },
                        )
                        # Server-side TTS synthesis (WS-7: EdgeTTS / Piper / Mock / Browser)
                        tts_service = get_tts_provider()
                        tts_audio = await tts_service.synthesize_audio(active_turn.question_text)
                        audio_b64 = base64.b64encode(tts_audio).decode("utf-8") if tts_audio else None

                        await manager.send_json(
                            session_id,
                            {
                                "type": "question",
                                "payload": {
                                    "turn_id": active_turn.id,
                                    "turn_number": active_turn.turn_number,
                                    "question_text": active_turn.question_text,
                                    "topic": active_turn.topic,
                                    "question_type": active_turn.question_type,
                                    "audio_b64": audio_b64,
                                    "audio_mime": tts_service.mime_type if audio_b64 else None,
                                },
                            },
                        )
                        await manager.send_json(
                            session_id,
                            {
                                "type": "state_change",
                                "payload": {"state": "listening", "turn_number": active_turn.turn_number},
                            },
                        )

            elif msg_type == "repeat_question":
                turn_id = payload.get("turn_id")
                async with async_session_factory() as db:
                    turn_stmt = select(Turn).where(Turn.id == turn_id, Turn.session_id == session_id)
                    repeat_turn = (await db.execute(turn_stmt)).scalar_one_or_none()
                    if not repeat_turn:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {"code": "INVALID_TURN", "message": "Turn not found to repeat."},
                            },
                        )
                        continue

                    repeat_count = manager.get_repeat_count(session_id, repeat_turn.id)
                    if repeat_count >= 1:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {
                                    "code": "REPEAT_LIMIT_EXCEEDED",
                                    "message": "Question repeat limit reached for this turn (maximum 1 repeat).",
                                },
                            },
                        )
                        continue

                    manager.increment_repeat_count(session_id, repeat_turn.id)
                    # Drop whatever was recorded before the repeat; the student answers afresh.
                    manager.clear_audio_buffer(session_id)
                    await manager.send_json(
                        session_id,
                        {
                            "type": "state_change",
                            "payload": {"state": "examiner_speaking", "turn_number": repeat_turn.turn_number},
                        },
                    )

                    # Re-trigger server TTS on repeat
                    tts_service = get_tts_provider()
                    tts_audio = await tts_service.synthesize_audio(repeat_turn.question_text)
                    audio_b64 = base64.b64encode(tts_audio).decode("utf-8") if tts_audio else None

                    await manager.send_json(
                        session_id,
                        {
                            "type": "question",
                            "payload": {
                                "turn_id": repeat_turn.id,
                                "turn_number": repeat_turn.turn_number,
                                "question_text": repeat_turn.question_text,
                                "topic": repeat_turn.topic,
                                "question_type": repeat_turn.question_type,
                                "is_repeat": True,
                                "audio_b64": audio_b64,
                                "audio_mime": tts_service.mime_type if audio_b64 else None,
                            },
                        },
                    )
                    await manager.send_json(
                        session_id,
                        {
                            "type": "state_change",
                            "payload": {"state": "listening", "turn_number": repeat_turn.turn_number},
                        },
                    )

            elif msg_type == "end_session":
                async with async_session_factory() as db:
                    sess_stmt = (
                        select(VivaSession)
                        .where(VivaSession.id == session_id)
                        .options(
                            selectinload(VivaSession.turns),
                            selectinload(VivaSession.subject),
                        )
                    )
                    active_sess = (await db.execute(sess_stmt)).scalar_one_or_none()
                    if not active_sess:
                        await manager.send_json(
                            session_id,
                            {
                                "type": "error",
                                "payload": {"code": "SESSION_NOT_FOUND", "message": "Session not found."},
                            },
                        )
                        break

                    report = await orchestrator.finalize_session(db, active_sess)

                # Same student-safe summary as a normal finish: the authenticity analysis is teacher-only.
                await manager.send_json(
                    session_id,
                    {
                        "type": "session_complete",
                        "payload": completion_summary_for_student(report),
                    },
                )
                break

    except WebSocketDisconnect:
        logger.info(f"WebSocket client disconnected cleanly: session {session_id}")
    except Exception as e:
        # Details go to the server log only; clients get a generic message.
        logger.exception(f"WebSocket error in session {session_id}: {e}")
        await manager.send_json(
            session_id,
            {
                "type": "error",
                "payload": {"code": "WS_ERROR", "message": "An internal error occurred. Please reconnect to resume."},
            },
        )
    finally:
        if photo_task:
            photo_task.cancel()
        await manager.disconnect(session_id, websocket)
