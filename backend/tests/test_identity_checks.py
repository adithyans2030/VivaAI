"""Voice and photo checks (proctoring Phase 2). Runs without the networks: tests supply their own."""

import base64
import hashlib
import io
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncGenerator, Dict, List, Optional

import httpx
import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient

import app.ws.session_handler as ws_handler
from app.api import subjects as subjects_api
from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.proctoring import ProctorEvent
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.scripts import download_identity_models as download
from app.services import identity_checks as checks
from app.services.face_check import FaceResult, Photo, Seen, compare_faces
from app.services.identity_models import ModelFile
from app.services.proctoring import summarize
from app.services.similarity import largest_group, similarity_matrix
from app.services.voice_check import Answer, VoiceResult, compare_voices
from app.services.voice_print import SAMPLE_RATE, fbank, speech_only, speech_windows
from tests.conftest import route_background_grading, test_async_session, wait_for_background_grading
from tests.test_websocket import _ticket

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
ANA, BEN = 200, 900  # two "speakers": a tone each


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- comparing


def _say(who: int, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * who * t)).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def _tone_embed(speech: np.ndarray) -> Optional[np.ndarray]:
    spectrum = np.abs(np.fft.rfft(speech))
    hz = np.fft.rfftfreq(len(speech), 1 / SAMPLE_RATE)
    return np.array([spectrum[np.abs(hz - f) < 20].sum() for f in (ANA, BEN)])


def test_grouping_finds_the_majority_wherever_it_starts() -> None:
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    assert largest_group(similarity_matrix([b, a, a, b, a]), 0.5) == [1, 2, 4]
    assert largest_group(similarity_matrix([a, b]), 0.5) == [0]  # a tie goes to the earliest


def test_one_voice_throughout_is_not_reported() -> None:
    result = compare_voices([Answer(n, _say(ANA, 6)) for n in range(1, 5)], _tone_embed)
    assert result.compared == [1, 2, 3, 4]
    assert result.different == [] and result.second_voice == {}


def test_an_answer_by_someone_else_is_reported_even_when_it_comes_first() -> None:
    answers = [Answer(1, _say(BEN, 6))] + [Answer(n, _say(ANA, 6)) for n in (2, 3, 4)]
    result = compare_voices(answers, _tone_embed)
    assert result.different == [1]
    assert result.similarity[1] < 0.1 < 0.9 < result.similarity[2]


def test_short_answers_are_left_out_and_one_answer_proves_nothing() -> None:
    result = compare_voices([Answer(1, _say(ANA, 6)), Answer(2, _say(BEN, 1)), Answer(3, _silence(6))], _tone_embed)
    assert result.too_short == [2, 3]
    assert result.compared == [] and result.different == []


def test_a_helper_speaking_during_an_answer_is_located() -> None:
    helped = np.concatenate([_say(ANA, 10), _silence(1), _say(BEN, 9), _say(ANA, 10)])
    result = compare_voices([Answer(1, _say(ANA, 8)), Answer(2, _say(ANA, 8)), Answer(3, helped)], _tone_embed)
    assert result.different == []
    assert list(result.second_voice) == [3]
    ((start, end),) = result.second_voice[3]
    assert 9 < start < 14 and 17 < end < 22


def test_an_answer_shared_half_and_half_is_searched_for_the_helper() -> None:
    """Too unlike the others to join them, too alike to be someone else: it must not fall between the two."""
    shared = np.concatenate([_say(ANA, 4), _say(BEN, 8)])
    result = compare_voices([Answer(1, _say(ANA, 8)), Answer(2, _say(ANA, 8)), Answer(3, shared)], _shared_embed)
    assert result.similarity[3] == 0.35 and result.different == []
    assert list(result.second_voice) == [3]


def _shared_embed(speech: np.ndarray) -> Optional[np.ndarray]:
    vector = _tone_embed(speech)
    assert vector is not None
    if vector.min() > 0.2 * vector.max():  # both voices in one stretch
        return np.array([0.35, np.sqrt(1 - 0.35**2)])
    return vector


def test_features_have_the_shape_the_network_expects_and_pauses_are_cut() -> None:
    feats = fbank(_say(ANA, 1))
    assert feats.shape == (98, 80) and feats.dtype == np.float32
    assert np.allclose(feats.mean(axis=0), 0, atol=1e-4)
    assert fbank(_silence(0.01)).shape == (0, 80)

    paused = np.concatenate([_say(ANA, 2), _silence(3), _say(ANA, 2)])
    assert len(speech_only(paused)) / SAMPLE_RATE == pytest.approx(4, abs=0.1)
    assert len(speech_only(_silence(2))) == 0 and len(speech_only(_silence(0.001))) == 0
    start, end, speech = speech_windows(paused, 3, 1)[0]
    assert start == 0 and end == pytest.approx(6, abs=0.1)  # times are in the recording, pauses included
    assert len(speech) == 3 * SAMPLE_RATE


class _Reader:
    """Photos are text here: "ana", "ben", "two", "none" or "broken", plus anything to vary the bytes."""

    def read(self, data: bytes) -> Optional[Seen]:
        what = data.decode().split()[0]
        if what == "broken":
            return None
        if what in ("two", "none"):
            return Seen(2 if what == "two" else 0, None)
        return Seen(1, np.array([1.0, 0.1] if what == "ana" else [0.0, 1.0]))


def test_photos_are_compared_with_each_other() -> None:
    contents = ["ana 1", "ana 2", "ben 1", "two", "none", "broken", "ana 1"]
    result = compare_faces([Photo(str(i), c.encode()) for i, c in enumerate(contents)], _Reader())
    assert result.faces == {"0": 1, "1": 1, "2": 1, "3": 2, "4": 0, "5": None, "6": 1}
    assert result.different == ["2"]
    assert result.repeated == ["6"]  # the very same bytes: not a live camera
    assert result.reference in {"0", "1", "6"}


def test_too_few_photos_to_compare() -> None:
    assert compare_faces([Photo("a", b"two")], _Reader()).reference is None
    single = compare_faces([Photo("a", b"ana")], _Reader())
    assert single.reference == "a" and single.similarity == {} and single.different == []


def test_photo_outcomes_in_the_summary() -> None:
    def photo(severity: str, **detail) -> ProctorEvent:
        return ProctorEvent(kind="photo_check", severity=severity, offset_ms=0, detail=detail)

    fine = photo("none", status="received", faces=1)
    assert summarize([fine, fine]) == ("none", [])
    concern, reasons = summarize([fine, photo("medium", status="received", problem="different_face")])
    assert concern == "medium" and reasons == ["A random photo showed a different face once"]


# --------------------------------------------------------------------------- opting in


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Act as a server with the networks installed."""
    monkeypatch.setattr(checks, "models_ready", lambda: True)
    monkeypatch.setattr(subjects_api, "models_ready", lambda: True)


async def test_subject_needs_the_networks_before_the_checks_can_be_switched_on(
    client: AsyncClient, teacher_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subjects_api, "models_ready", lambda: False)
    t = _auth(teacher_user)
    body = {"name": "Compilers", "code": "CS402"}
    refused = await client.post("/api/v1/subjects", json={**body, "identity_checks": True}, headers=t)
    assert refused.status_code == 409 and "download_identity_models" in refused.json()["detail"]

    made = (await client.post("/api/v1/subjects", json=body, headers=t)).json()
    assert made["identity_checks"] is False  # off unless asked for
    url = f"/api/v1/subjects/{made['id']}"
    assert (await client.put(url, json={"identity_checks": True}, headers=t)).status_code == 409

    monkeypatch.setattr(subjects_api, "models_ready", lambda: True)
    assert (await client.put(url, json={"identity_checks": True}, headers=t)).json()["identity_checks"] is True
    # Once on, unrelated edits keep working if the networks go missing
    monkeypatch.setattr(subjects_api, "models_ready", lambda: False)
    assert (await client.put(url, json={"name": "Compilers II", "identity_checks": True}, headers=t)).status_code == 200


@pytest.mark.parametrize(
    ("subject_on", "mode", "ready", "consent", "expected"),
    [
        (True, "advisory", True, {"identity_checks_consent": True}, {"status": "on"}),
        (True, "advisory", True, {}, {"status": "declined"}),
        (True, "advisory", False, {"identity_checks_consent": True}, {"status": "unavailable"}),
        (True, "off", True, {"identity_checks_consent": True}, None),
        (False, "advisory", True, {"identity_checks_consent": True}, None),
    ],
)
async def test_checks_need_both_the_subject_and_the_student(
    client: AsyncClient,
    db_session,
    teacher_user: User,
    student_user: User,
    monkeypatch: pytest.MonkeyPatch,
    subject_on: bool,
    mode: str,
    ready: bool,
    consent: dict,
    expected: Optional[dict],
) -> None:
    monkeypatch.setattr(checks, "models_ready", lambda: ready)
    session = await _viva(db_session, teacher_user, student_user, SessionStatus.CREATED, mode, None, subject_on)
    url = f"/api/v1/sessions/{session.id}"
    answer = await client.post(
        f"{url}/consent", json={"recording_consent": True, **consent}, headers=_auth(student_user)
    )
    assert answer.status_code == 200
    assert (await client.get(url, headers=_auth(teacher_user))).json()["identity_checks"] == expected
    assert (await client.get(url, headers=_auth(student_user))).json()["identity_checks"] is None


async def test_agreement_is_fixed_once_the_viva_has_started(
    client: AsyncClient, db_session, teacher_user: User, student_user: User, installed: None
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    await client.post(
        f"/api/v1/sessions/{session.id}/consent", json={"recording_consent": True}, headers=_auth(student_user)
    )
    await db_session.refresh(session)
    assert session.identity_checks == {"status": "on"}


# --------------------------------------------------------------------------- photos during the viva


async def _viva(
    db,
    teacher: User,
    student: User,
    status: SessionStatus = SessionStatus.IN_PROGRESS,
    mode: str = "advisory",
    identity: Optional[dict] = {"status": "on"},  # noqa: B006 - never changed
    subject_on: bool = True,
) -> VivaSession:
    subject = Subject(name="Networks", code=f"N{_now().timestamp()}", teacher_id=teacher.id, identity_checks=subject_on)
    db.add(subject)
    await db.flush()
    session = VivaSession(
        student_id=student.id,
        subject_id=subject.id,
        status=status,
        recording_consent=True,
        proctoring_mode=mode,
        identity_checks=identity,
        proctoring_healthy_at=_now(),
        proctoring_stats={"anchor": (_now() - timedelta(minutes=10)).isoformat()},
    )
    db.add(session)
    await db.commit()
    return session


async def _ask(db, session: VivaSession, number: int, audio: Optional[str] = None) -> None:
    db.add(
        Turn(
            session_id=session.id,
            turn_number=number,
            question_text="Q",
            question_type="conceptual",
            topic="TCP",
            student_audio_path=audio,
            created_at=_now() - timedelta(minutes=9 - number),
        )
    )
    await db.commit()


async def test_photos_are_only_asked_for_while_a_question_is_open_and_the_camera_works(
    db_session, teacher_user: User, student_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await _viva(db_session, teacher_user, student_user)

    async def ask():
        async with test_async_session() as db:
            return await checks.request_photo(db, session.id)

    assert await ask() == (None, True)  # no question yet
    await _ask(db_session, session, 1)
    session.proctoring_healthy_at = _now() - timedelta(minutes=2)
    await db_session.commit()
    assert await ask() == (None, True)  # camera not reported as working

    session.proctoring_healthy_at = _now()
    await db_session.commit()
    request_id, keep_going = await ask()
    assert request_id and keep_going
    event = (await db_session.execute(select(ProctorEvent))).scalar_one()
    assert event.id == request_id and event.turn_number == 1 and event.severity == "none"

    monkeypatch.setattr(checks, "MAX_PHOTOS", 1)
    assert await ask() == (None, False)
    session.identity_checks = {"status": "pending"}
    await db_session.commit()
    assert await ask() == (None, False)  # the viva is over


async def _requested(db, session: VivaSession, seconds_ago: float = 0, **fields) -> ProctorEvent:
    event = ProctorEvent(
        session_id=session.id,
        kind="photo_check",
        severity="none",
        offset_ms=0,
        occurred_at=_now() - timedelta(seconds=seconds_ago),
        **{"detail": {"status": "requested"}, **fields},
    )
    db.add(event)
    await db.commit()
    return event


async def test_a_photo_is_accepted_once_in_time_and_only_from_this_student(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    event, late = await _requested(db_session, session), await _requested(db_session, session, 60)
    body = {"image_b64": base64.b64encode(JPEG).decode()}
    url = f"/api/v1/sessions/{session.id}/proctoring/photos"
    s = _auth(student_user)

    assert (await client.post(f"{url}/{event.id}", json=body, headers=_auth(teacher_user))).status_code == 403
    assert (await client.post(f"{url}/nope", json=body, headers=s)).status_code == 404
    assert (await client.post(f"{url}/{late.id}", json=body, headers=s)).status_code == 409
    gif = {"image_b64": base64.b64encode(b"GIF89a").decode()}
    assert (await client.post(f"{url}/{event.id}", json=gif, headers=s)).status_code == 422

    assert (await client.post(f"{url}/{event.id}", json=body, headers=s)).status_code == 204
    assert (settings.PROCTORING_STORAGE_PATH / session.id / f"{event.id}.jpg").read_bytes() == JPEG
    assert (await client.post(f"{url}/{event.id}", json=body, headers=s)).status_code == 409  # no second try

    # Only this request was answered; the timeline belongs to the teacher
    async with test_async_session() as db:
        await checks.mark_unanswered(db, event.id)
        await checks.mark_unanswered(db, late.id)
    for changed in (event, late):
        await db_session.refresh(changed)
    report = (await client.get(f"/api/v1/sessions/{session.id}/proctoring", headers=_auth(teacher_user))).json()
    assert {e["id"]: e["detail"]["status"] for e in report["events"]} == {event.id: "received", late.id: "unanswered"}
    assert report["identity_checks"] == {"status": "on"}


async def test_the_browser_cannot_report_or_crowd_out_the_servers_own_findings(
    client: AsyncClient, db_session, teacher_user: User, student_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import proctoring as api

    monkeypatch.setattr(api, "MAX_EVENTS_PER_SESSION", 2)
    session = await _viva(db_session, teacher_user, student_user)
    for _ in range(3):
        await _requested(db_session, session)
    url, s = f"/api/v1/sessions/{session.id}/proctoring/events", _auth(student_user)
    for kind in ("photo_check", "voice_change", "second_voice"):
        forged = {"events": [{"kind": kind, "offset_ms": 0}]}
        assert (await client.post(url, json=forged, headers=s)).status_code == 422
    real = {"events": [{"kind": "copy_paste", "offset_ms": 0}]}
    assert (await client.post(url, json=real, headers=s)).json() == {"accepted": 1}


# --------------------------------------------------------------------------- after the viva


def _wav(path: Path, samples: np.ndarray) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        f.writeframes((samples * 32767).astype("<i2").tobytes())
    return str(path)


async def _finished(db, teacher: User, student: User, photos: List[str]) -> tuple[VivaSession, Dict[str, ProctorEvent]]:
    session = await _viva(db, teacher, student, SessionStatus.COMPLETED)
    assert checks.begin_checks(session) and not checks.begin_checks(session)
    await db.commit()
    events = {}
    for i, name in enumerate(photos):
        event = await _requested(db, session, 300 - i, detail={"status": "received"})
        event.snapshot_path = f"{session.id}/{event.id}.jpg"
        path = settings.PROCTORING_STORAGE_PATH / event.snapshot_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        events[name] = event
    await db.commit()
    return session, events


async def test_findings_are_recorded_and_photos_that_were_fine_are_deleted(
    client: AsyncClient,
    db_session,
    teacher_user: User,
    student_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real comparison rules on real files, with stand-ins for the networks only."""

    class Printer:
        def __init__(self, path: Path) -> None: ...

        embed = staticmethod(_tone_embed)

    monkeypatch.setattr(checks, "VoicePrinter", Printer)
    monkeypatch.setattr(checks, "OpenCVFaceReader", lambda *paths: _Reader())

    session, events = await _finished(
        db_session, teacher_user, student_user, ["ana 1", "ana 2", "ana 3", "ben 1", "two 1", "none 1", "broken 1"]
    )
    helped = np.concatenate([_say(ANA, 10), _say(BEN, 9), _say(ANA, 10)])
    for n, samples in enumerate([_say(ANA, 6), _say(ANA, 6), _say(BEN, 6), helped], start=1):
        await _ask(db_session, session, n, _wav(tmp_path / f"{n}.wav", samples))
    await _ask(db_session, session, 5, str(tmp_path / "missing.wav"))
    pending = await _requested(db_session, session)  # the viva ended seconds after this was asked
    dropped = await _requested(db_session, session, 200)  # the connection broke before this was answered
    pending_id = pending.id

    await checks.run_checks(session.id, test_async_session)
    db_session.expire_all()
    await db_session.refresh(session)

    result = session.identity_checks
    assert result["status"] == "done"
    assert result["voice"]["different"] == [3] and result["voice"]["second_voice"] == [4]
    assert result["photos"]["requested"] == 8 and result["photos"]["received"] == 7
    assert result["photos"]["problems"] == 4

    stored = {e.id: e for e in (await db_session.execute(select(ProctorEvent))).scalars()}
    assert pending_id not in stored
    await db_session.refresh(dropped)
    assert dropped.detail == {"status": "unanswered"} and dropped.severity == "low"
    for e in events.values():
        await db_session.refresh(e)
    problems = {name: e.detail.get("problem") for name, e in events.items()}
    assert problems == {
        "ana 1": None,
        "ana 2": None,
        "ana 3": None,
        "ben 1": "different_face",
        "two 1": "multiple_faces",
        "none 1": "no_face",
        "broken 1": "unreadable",
    }
    # One good photo is kept to recognise the student by, plus the ones with a problem
    kept = {name for name, e in events.items() if e.snapshot_path}
    assert len(kept) == 5 and {"ben 1", "two 1", "none 1", "broken 1"} < kept
    folder = settings.PROCTORING_STORAGE_PATH / session.id
    assert len(list(folder.iterdir())) == 5

    voices = {e.kind: e for e in stored.values() if e.kind in ("voice_change", "second_voice")}
    assert voices["voice_change"].turn_number == 3 and voices["second_voice"].turn_number == 4
    assert voices["second_voice"].detail["from_s"] < voices["second_voice"].detail["to_s"]
    assert session.proctoring_concern == "high"  # four medium findings
    assert "An answer sounded like a different person once" in session.proctoring_reasons

    await checks.run_checks(session.id, test_async_session)  # already done: changes nothing
    assert len((await db_session.execute(select(ProctorEvent.id))).all()) == len(stored)


async def test_mostly_unanswered_photo_requests_weigh_more(
    db_session, teacher_user: User, student_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, events = await _finished(db_session, teacher_user, student_user, ["ana"])
    missed = [await _requested(db_session, session, 200, detail={"status": "unanswered"}) for _ in range(2)]
    monkeypatch.setattr(
        checks,
        "compare",
        lambda _: (VoiceResult(), FaceResult(faces={events["ana"].id: 1}, reference=events["ana"].id)),
    )
    await checks.run_checks(session.id, test_async_session)
    for e in missed:
        await db_session.refresh(e)
        assert e.severity == "medium"


async def test_a_failed_comparison_is_recorded_and_a_restart_resumes_waiting_ones(
    db_session, teacher_user: User, student_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_):
        raise RuntimeError("network file is damaged")

    monkeypatch.setattr(checks, "compare", broken)
    failed, events = await _finished(db_session, teacher_user, student_user, ["ana"])
    await checks.run_checks(failed.id, test_async_session)
    await db_session.refresh(failed)
    assert failed.identity_checks == {"status": "failed"}
    await db_session.refresh(events["ana"])
    assert events["ana"].snapshot_path  # nothing is deleted when nothing was checked

    waiting, _ = await _finished(db_session, teacher_user, student_user, [])
    monkeypatch.setattr(checks, "compare", lambda _: (VoiceResult(), FaceResult()))
    await checks.resume_pending(test_async_session)
    for task in list(checks._background):
        await task
    await db_session.refresh(waiting)
    await db_session.refresh(failed)
    assert waiting.identity_checks["status"] == "done" and failed.identity_checks == {"status": "failed"}


@pytest.fixture
async def own_connections(tmp_path: Path, teacher_user: User, student_user: User) -> AsyncGenerator:
    """A database file, one connection per session as in production. The shared in-memory connection lets one
    session's rollback undo another's unsaved work, and here the viva and the background tasks overlap."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'viva.db').as_posix()}", poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as db:
        for user in (teacher_user, student_user):
            await db.merge(user)
        await db.commit()
    yield factory
    await engine.dispose()


def test_photo_requests_over_the_websocket_and_comparison_at_the_end(
    student_user: User, teacher_user: User, monkeypatch: pytest.MonkeyPatch, installed: None, own_connections
) -> None:
    import app.core.database as database

    monkeypatch.setattr(ws_handler, "async_session_factory", own_connections)
    monkeypatch.setattr(database, "async_session_factory", own_connections)
    route_background_grading(monkeypatch, own_connections)
    monkeypatch.setattr(checks, "FIRST_PHOTO_AFTER", (0.0, 0.05))
    monkeypatch.setattr(checks, "RETRY_AFTER", (0.05, 0.1))
    compared: List[checks.Evidence] = []

    def compare(evidence: checks.Evidence):
        compared.append(evidence)
        ids = [i for i, _ in evidence.photos]
        return VoiceResult(), FaceResult(faces=dict.fromkeys(ids, 1), reference=ids[0])

    monkeypatch.setattr(checks, "compare", compare)

    async def override_get_db() -> AsyncGenerator:
        async with own_connections() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_get_db
    teacher, student = _auth(teacher_user), _auth(student_user)
    try:
        with TestClient(app) as client:
            subject = client.post(
                "/api/v1/subjects", headers=teacher, json={"name": "Sec", "code": "S1", "identity_checks": True}
            ).json()
            sid = client.post("/api/v1/sessions", headers=student, json={"subject_id": subject["id"]}).json()["id"]
            consent = {"recording_consent": True, "identity_checks_consent": True}
            client.post(f"/api/v1/sessions/{sid}/consent", headers=student, json=consent)
            token = student["Authorization"].removeprefix("Bearer ")
            with client.websocket_connect(f"/api/v1/ws/sessions/{sid}?ticket={_ticket(client, sid, token)}") as ws:
                heartbeat = {"run": "r1", "offset_ms": 0, "camera": True, "detector": True, "visible": True}
                ws.send_json({"type": "proctor_heartbeat", "payload": {**heartbeat, "frames": 9, "face_frames": 9}})
                ws.send_json({"type": "ready", "payload": {}})
                message = ws.receive_json()
                while message["type"] != "photo_request":
                    message = ws.receive_json()
                assert message["payload"]["reply_within_s"] == 20
                photo = client.post(
                    f"/api/v1/sessions/{sid}/proctoring/photos/{message['payload']['id']}",
                    headers=student,
                    json={"image_b64": base64.b64encode(JPEG).decode()},
                )
                assert photo.status_code == 204
                ws.send_json({"type": "end_session", "payload": {}})
                while ws.receive_json()["type"] != "session_complete":
                    pass
            # The final report, which queues the identity comparison, follows background grading.
            wait_for_background_grading()
            for _ in range(100):
                report = client.get(f"/api/v1/sessions/{sid}/proctoring", headers=teacher).json()
                if report["identity_checks"]["status"] != "pending":
                    break
                time.sleep(0.05)
            assert report["identity_checks"]["status"] == "done"
            assert report["identity_checks"]["photos"]["received"] == 1
            assert len(compared) == 1 and len(compared[0].photos) == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


# --------------------------------------------------------------------------- installing the networks


def test_download_refuses_a_file_that_is_not_the_expected_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    served = b"network"
    calls: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, stream=httpx.ByteStream(io.BytesIO(served).read()))

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        download.httpx, "stream", lambda method, url, **_: httpx.Client(transport=transport).stream(method, url)
    )
    monkeypatch.setattr(settings, "IDENTITY_MODELS_PATH", tmp_path / "models")
    good = ModelFile("good.onnx", "https://models.test/good", hashlib.sha256(served).hexdigest())
    bad = ModelFile("bad.onnx", "https://models.test/bad", "0" * 64)

    monkeypatch.setattr(download, "MODELS", (good,))
    assert download.main() == 0 and good.path.read_bytes() == served
    assert download.main() == 0 and len(calls) == 1  # already there
    monkeypatch.setattr(download, "MODELS", (good, bad))
    assert download.main() == 1 and "checksum" in capsys.readouterr().err
    assert [p.name for p in (tmp_path / "models").iterdir()] == ["good.onnx"]
