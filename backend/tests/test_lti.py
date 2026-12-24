"""Moodle (LTI 1.3) integration: login, launch validation, provisioning, activity setup, deep linking, grades."""

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.models.lti import LtiResourceLink, LtiUserLink
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.services import lti

ISSUER = "https://moodle.test"
CLIENT_ID = "vivaiq-client"
DEPLOYMENT = "3"
PLATFORM_KID = "moodle-key-1"
LINEITEM = f"{ISSUER}/mod/lti/services.php/2/lineitems/5/lineitem?type_id=1"
LINEITEMS = f"{ISSUER}/mod/lti/services.php/2/lineitems?type_id=1"
API = "/api/v1"
CSRF = {"X-VivaIQ-CSRF": "1"}

LEARNER = ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"]
INSTRUCTOR = ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"]
ALL_SCOPES = [lti.SCOPE_SCORE, lti.SCOPE_LINEITEM, lti.SCOPE_LINEITEM_READONLY]


class FakeMoodle:
    """Moodle's side: signs launch tokens, serves its keys, issues AGS tokens and records scores."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.requests: List[httpx.Request] = []
        self.lineitems: List[Dict[str, Any]] = []

    def jwks(self) -> Dict[str, Any]:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))  # type: ignore[arg-type]
        jwk.update({"kid": PLATFORM_KID, "alg": "RS256", "use": "sig"})
        return {"keys": [jwk]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == settings.LTI_PLATFORM_JWKS_URL:
            return httpx.Response(200, json=self.jwks())
        if url == settings.LTI_AUTH_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "ags-token", "token_type": "Bearer", "expires_in": 3600})
        if request.method == "GET" and url.startswith(LINEITEMS.split("?")[0]):
            return httpx.Response(200, json=self.lineitems)
        if request.method == "POST" and url == LINEITEMS:
            item = {**json.loads(request.content), "id": LINEITEM}
            self.lineitems.append(item)
            return httpx.Response(201, json=item)
        if request.method == "POST" and "/scores" in url:
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def id_token(self, login_nonce: str, /, **overrides: Any) -> str:
        now = int(time.time())
        claims: Dict[str, Any] = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "42",
            "iat": now,
            "exp": now + 300,
            "nonce": login_nonce,
            "name": "Grace Hopper",
            "email": "grace@university.edu",
            lti.LTI + "version": "1.3.0",
            lti.LTI + "message_type": lti.MSG_RESOURCE,
            lti.LTI + "deployment_id": DEPLOYMENT,
            lti.LTI + "target_link_uri": "https://api.viva.test/api/v1/lti/launch",
            lti.LTI + "roles": LEARNER,
            lti.LTI + "resource_link": {"id": "rl-77", "title": "Unit 3 viva"},
            lti.LTI + "context": {"id": "course-9", "label": "CS302", "title": "Computer Networks"},
            lti.LTI + "lis": {"person_sourcedid": "21bcs001"},
            lti.LTI + "custom": {},
            lti.AGS_ENDPOINT: {"scope": ALL_SCOPES, "lineitems": LINEITEMS, "lineitem": LINEITEM},
        }
        for key, value in overrides.items():
            if value is None:
                claims.pop(key, None)
            else:
                claims[key] = value
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": PLATFORM_KID})


@pytest.fixture
def moodle(monkeypatch, tmp_path) -> FakeMoodle:
    fake = FakeMoodle()
    values = {
        "LTI_ISSUER": ISSUER,
        "LTI_CLIENT_ID": CLIENT_ID,
        "LTI_DEPLOYMENT_IDS": [DEPLOYMENT],
        "LTI_AUTH_LOGIN_URL": f"{ISSUER}/mod/lti/auth.php",
        "LTI_AUTH_TOKEN_URL": f"{ISSUER}/mod/lti/token.php",
        "LTI_PLATFORM_JWKS_URL": f"{ISSUER}/mod/lti/certs.php",
        "LTI_TOOL_BASE_URL": "https://api.viva.test",
        "FRONTEND_URL": "https://viva.test",
        "LTI_PRIVATE_KEY_PATH": tmp_path / "tool_key.pem",
        "LTI_SEND_GRADES": False,  # tests call the sync explicitly
    }
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(lti, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    lti.reset_caches()
    yield fake
    lti.reset_caches()


async def _login(client: AsyncClient) -> tuple:
    res = await client.get(
        f"{API}/lti/login",
        params={"iss": ISSUER, "login_hint": "42", "client_id": CLIENT_ID, "lti_deployment_id": DEPLOYMENT},
    )
    assert res.status_code == 302, res.text
    query = parse_qs(urlsplit(res.headers["location"]).query)
    return query["state"][0], query["nonce"][0]


async def _launch(client: AsyncClient, moodle: FakeMoodle, *, cookie: bool = True, **claims: Any) -> httpx.Response:
    state, nonce = await _login(client)
    token = moodle.id_token(nonce, **claims)
    headers = {"Cookie": f"{lti.STATE_COOKIE_PREFIX}{state}=1"} if cookie else {}
    return await client.post(f"{API}/lti/launch", data={"id_token": token, "state": state}, headers=headers)


def _query(res: httpx.Response) -> Dict[str, str]:
    assert res.status_code == 303, res.text
    return {k: v[0] for k, v in parse_qs(urlsplit(res.headers["location"]).query).items()}


async def _subject(db: AsyncSession, teacher: User, code: str = "CS302") -> Subject:
    subject = Subject(name="Computer Networks", code=code, description="OSI and TCP/IP", teacher_id=teacher.id)
    db.add(subject)
    await db.commit()
    return subject


def _bearer(user: User) -> Dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


# --------------------------------------------------------------------------- login and launch validation


async def test_login_sends_browser_to_moodle_with_state_cookie(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await client.get(f"{API}/lti/login", params={"iss": ISSUER, "login_hint": "42", "lti_message_hint": "m"})
    assert res.status_code == 302
    location = urlsplit(res.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/mod/lti/auth.php"
    query = parse_qs(location.query)
    assert query["redirect_uri"] == ["https://api.viva.test/api/v1/lti/launch"]
    assert query["client_id"] == [CLIENT_ID] and query["lti_message_hint"] == ["m"]
    cookie = res.headers["set-cookie"].lower()
    assert f"{lti.STATE_COOKIE_PREFIX}{query['state'][0]}".lower() in cookie
    assert "samesite=none" in cookie and "secure" in cookie and "httponly" in cookie


async def test_login_from_unregistered_lms_is_refused(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await client.get(f"{API}/lti/login", params={"iss": "https://evil.test", "login_hint": "42"})
    assert res.status_code == 403
    assert "not registered" in res.text


async def test_lti_disabled_by_default(client: AsyncClient) -> None:
    assert not settings.lti_enabled
    res = await client.get(f"{API}/lti/login", params={"iss": ISSUER, "login_hint": "42"})
    assert res.status_code == 404


async def test_student_launch_creates_account_and_links_the_viva(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    res = await _launch(client, moodle, **{lti.LTI + "custom": {"subject_id": subject.id}})
    query = _query(res)
    assert res.headers["location"].startswith("https://viva.test/student?")
    assert query["subject"] == subject.id

    user = (await db_session.execute(select(User).where(User.email == "grace@university.edu"))).scalar_one()
    assert user.role == UserRole.STUDENT and user.register_number == "21BCS001"
    assert user.full_name == "Grace Hopper"

    # The launch signed the browser in: the session cookie now works for the API.
    me = await client.get(f"{API}/auth/me")
    assert me.status_code == 200 and me.json()["id"] == user.id

    created = await client.post(
        f"{API}/sessions", json={"subject_id": subject.id, "lti_launch_id": query["lti_launch"]}, headers=CSRF
    )
    assert created.status_code == 201, created.text
    link = (await db_session.execute(select(LtiResourceLink))).scalar_one()
    assert created.json()["lti_resource_link_id"] == link.id
    assert link.lineitem_url == LINEITEM and link.title == "Unit 3 viva"


async def test_second_launch_reuses_the_account(
    client: AsyncClient, moodle: FakeMoodle, db_session, teacher_user
) -> None:
    subject = await _subject(db_session, teacher_user)
    custom = {lti.LTI + "custom": {"subject_id": subject.id}}
    _query(await _launch(client, moodle, **custom))
    # Email changed in Moodle: the account is found through the stable `sub`, not the email.
    _query(await _launch(client, moodle, email="grace.h@university.edu", **custom))
    users = (await db_session.execute(select(User).where(User.role == UserRole.STUDENT))).scalars().all()
    assert len(users) == 1
    await db_session.refresh(users[0])
    assert users[0].email == "grace.h@university.edu"  # follows Moodle
    assert len((await db_session.execute(select(LtiUserLink))).scalars().all()) == 1


async def test_replayed_launch_is_refused(client: AsyncClient, moodle: FakeMoodle, db_session, teacher_user) -> None:
    subject = await _subject(db_session, teacher_user)
    state, nonce = await _login(client)
    token = moodle.id_token(nonce, **{lti.LTI + "custom": {"subject_id": subject.id}})
    headers = {"Cookie": f"{lti.STATE_COOKIE_PREFIX}{state}=1"}
    first = await client.post(f"{API}/lti/launch", data={"id_token": token, "state": state}, headers=headers)
    assert first.status_code == 303
    again = await client.post(f"{API}/lti/launch", data={"id_token": token, "state": state}, headers=headers)
    assert again.status_code == 400 and "already used" in again.text


async def test_launch_without_state_cookie_is_refused(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await _launch(client, moodle, cookie=False)
    assert res.status_code == 400 and "New window" in res.text


async def test_forged_signature_is_refused(client: AsyncClient, moodle: FakeMoodle) -> None:
    state, nonce = await _login(client)
    forged = FakeMoodle()  # a different key that claims Moodle's key id
    token = forged.id_token(nonce)
    res = await client.post(
        f"{API}/lti/launch",
        data={"id_token": token, "state": state},
        headers={"Cookie": f"{lti.STATE_COOKIE_PREFIX}{state}=1"},
    )
    assert res.status_code == 400 and "not valid" in res.text


@pytest.mark.parametrize(
    ("claims", "message"),
    [
        ({"aud": "another-tool"}, "not valid"),
        ({"iss": "https://evil.test"}, "not valid"),
        ({"nonce": "not-the-login-nonce"}, "nonce mismatch"),
        ({lti.LTI + "deployment_id": "99"}, "deployment"),
        ({lti.LTI + "version": "1.1"}, "LTI 1.3"),
        ({"email": None}, "email"),
    ],
)
async def test_invalid_launch_claims_are_refused(client: AsyncClient, moodle: FakeMoodle, claims, message) -> None:
    res = await _launch(client, moodle, **claims)
    assert res.status_code in (400, 403), res.text
    assert message in res.text


async def test_unusable_moodle_email_is_refused_not_stored(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession
) -> None:
    # Reserved domains (.test, localhost) fail the email check every API response applies; an account
    # created with one used to answer every request with a 500.
    res = await _launch(client, moodle, email="ada@moodle.test")
    assert res.status_code == 403 and "cannot be used" in res.text
    assert (await db_session.execute(select(User))).first() is None


async def test_linked_account_keeps_its_email_when_moodle_sends_a_bad_one(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    custom = {lti.LTI + "custom": {"subject_id": subject.id}}
    _query(await _launch(client, moodle, **custom))
    _query(await _launch(client, moodle, email="grace@localhost", **custom))
    user = (await db_session.execute(select(User).where(User.role == UserRole.STUDENT))).scalar_one()
    await db_session.refresh(user)
    assert user.email == "grace@university.edu"
    assert (await client.get(f"{API}/auth/me")).status_code == 200


async def test_expired_token_is_refused(client: AsyncClient, moodle: FakeMoodle) -> None:
    old = int(time.time()) - 3600
    res = await _launch(client, moodle, iat=old, exp=old + 300)
    assert res.status_code == 400 and "expired" in res.text.lower()


# --------------------------------------------------------------------------- roles and activity setup


async def test_existing_student_account_is_not_promoted(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, student_user: User, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    res = await _launch(
        client,
        moodle,
        email=student_user.email,
        **{lti.LTI + "roles": INSTRUCTOR, lti.LTI + "custom": {"subject_id": subject.id}},
    )
    assert res.headers["location"].startswith("https://viva.test/student?")
    await db_session.refresh(student_user)
    assert student_user.role == UserRole.STUDENT


async def test_student_cannot_open_an_activity_that_is_not_set_up(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await _launch(client, moodle)
    assert res.status_code == 409 and "not finished setting up" in res.text


async def test_teacher_sets_up_activity_and_students_then_land_in_it(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    mine = await _subject(db_session, teacher_user)
    other_teacher = User(
        email="other@vivaiq.edu", hashed_password="x", full_name="Other Teacher", role=UserRole.TEACHER
    )
    db_session.add(other_teacher)
    await db_session.commit()
    theirs = await _subject(db_session, other_teacher, code="EE101")

    res = await _launch(client, moodle, sub="7", email=teacher_user.email, **{lti.LTI + "roles": INSTRUCTOR})
    assert res.headers["location"].startswith("https://viva.test/lti/setup?")
    launch_id = _query(res)["launch"]

    info = await client.get(f"{API}/lti/launches/{launch_id}")
    assert info.status_code == 200
    assert info.json()["can_manage"] is True and info.json()["subject"] is None
    assert info.json()["activity_title"] == "Unit 3 viva"

    refused = await client.post(f"{API}/lti/launches/{launch_id}/subject", json={"subject_id": theirs.id}, headers=CSRF)
    assert refused.status_code == 403
    chosen = await client.post(f"{API}/lti/launches/{launch_id}/subject", json={"subject_id": mine.id}, headers=CSRF)
    assert chosen.status_code == 200 and chosen.json()["subject"]["id"] == mine.id

    # The teacher's next launch goes to the activity's sessions; a student's to the viva.
    again = await _launch(client, moodle, sub="7", email=teacher_user.email, **{lti.LTI + "roles": INSTRUCTOR})
    assert again.headers["location"].startswith(f"https://viva.test/teacher/sessions?subject={mine.id}")
    student = await _launch(client, moodle)
    assert _query(student)["subject"] == mine.id


async def test_launch_belongs_to_the_user_who_launched(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User, student_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    launch_id = _query(await _launch(client, moodle, **{lti.LTI + "custom": {"subject_id": subject.id}}))["lti_launch"]
    res = await client.post(
        f"{API}/sessions",
        json={"subject_id": subject.id, "lti_launch_id": launch_id},
        headers=_bearer(student_user),
    )
    assert res.status_code == 404


async def test_launch_cannot_be_used_for_another_subject(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    other = await _subject(db_session, teacher_user, code="CS999")
    launch_id = _query(await _launch(client, moodle, **{lti.LTI + "custom": {"subject_id": subject.id}}))["lti_launch"]
    res = await client.post(f"{API}/sessions", json={"subject_id": other.id, "lti_launch_id": launch_id}, headers=CSRF)
    assert res.status_code == 400


async def test_subject_code_custom_parameter_binds_the_activity(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    res = await _launch(client, moodle, **{lti.LTI + "custom": {"subject_code": "cs302"}})
    assert _query(res)["subject"] == subject.id


# --------------------------------------------------------------------------- deep linking


async def test_deep_linking_returns_a_signed_activity_with_grade_column(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    subject = await _subject(db_session, teacher_user)
    res = await _launch(
        client,
        moodle,
        sub="7",
        email=teacher_user.email,
        **{
            lti.LTI + "roles": INSTRUCTOR,
            lti.LTI + "message_type": lti.MSG_DEEP_LINK,
            lti.LTI + "resource_link": None,
            lti.DL + "deep_linking_settings": {
                "deep_link_return_url": f"{ISSUER}/mod/lti/contentitem_return.php",
                "accept_types": ["ltiResourceLink"],
                "data": "opaque-moodle-data",
            },
        },
    )
    launch_id = _query(res)["launch"]
    info = (await client.get(f"{API}/lti/launches/{launch_id}")).json()
    assert info["kind"] == "deep_link" and info["can_manage"] is True

    form = await client.post(f"{API}/lti/launches/{launch_id}/deep-link", json={"subject_id": subject.id}, headers=CSRF)
    assert form.status_code == 200, form.text
    assert form.json()["return_url"] == f"{ISSUER}/mod/lti/contentitem_return.php"

    jwks = (await client.get(f"{API}/lti/jwks")).json()
    key = jwt.PyJWK(jwks["keys"][0]).key
    claims = jwt.decode(form.json()["jwt"], key, algorithms=["RS256"], audience=ISSUER)
    assert claims["iss"] == CLIENT_ID
    assert claims[lti.LTI + "message_type"] == "LtiDeepLinkingResponse"
    assert claims[lti.LTI + "deployment_id"] == DEPLOYMENT
    assert claims[lti.DL + "data"] == "opaque-moodle-data"
    (item,) = claims[lti.DL + "content_items"]
    assert item["custom"] == {"subject_id": subject.id}
    assert item["url"] == "https://api.viva.test/api/v1/lti/launch"
    assert item["lineItem"]["scoreMaximum"] == 10

    # Single use
    reused = await client.post(
        f"{API}/lti/launches/{launch_id}/deep-link", json={"subject_id": subject.id}, headers=CSRF
    )
    assert reused.status_code == 410


async def test_students_cannot_use_content_selection(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await _launch(
        client,
        moodle,
        **{
            lti.LTI + "message_type": lti.MSG_DEEP_LINK,
            lti.DL + "deep_linking_settings": {"deep_link_return_url": f"{ISSUER}/x"},
        },
    )
    assert res.status_code == 403


# --------------------------------------------------------------------------- grades


async def _completed_lti_session(
    client: AsyncClient,
    moodle: FakeMoodle,
    db: AsyncSession,
    teacher: User,
    score: Optional[float],
    released: bool = True,
    **claims: Any,
) -> VivaSession:
    subject = await _subject(db, teacher)
    launch = _query(await _launch(client, moodle, **{lti.LTI + "custom": {"subject_id": subject.id}, **claims}))
    created = await client.post(
        f"{API}/sessions", json={"subject_id": subject.id, "lti_launch_id": launch["lti_launch"]}, headers=CSRF
    )
    session = (await db.execute(select(VivaSession).where(VivaSession.id == created.json()["id"]))).scalar_one()
    session.status = SessionStatus.COMPLETED
    session.total_score = score
    session.final_report = {"total_score": score}  # graded
    if released:
        session.grades_released_at = datetime.now(timezone.utc)
    await db.commit()
    return session


async def test_teacher_sends_grade_to_moodle(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 7.5)
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert res.status_code == 200, res.text
    assert res.json()["error"] is None and res.json()["synced_at"]

    token_req = next(r for r in moodle.requests if str(r.url) == settings.LTI_AUTH_TOKEN_URL)
    form = parse_qs(token_req.content.decode())
    assert form["scope"] == [lti.SCOPE_SCORE]
    jwks = lti.tool_jwks()
    assertion = jwt.decode(
        form["client_assertion"][0],
        jwt.PyJWK(jwks["keys"][0]).key,
        algorithms=["RS256"],
        audience=settings.LTI_AUTH_TOKEN_URL,
    )
    assert assertion["iss"] == assertion["sub"] == CLIENT_ID

    score_req = next(r for r in moodle.requests if "/scores" in str(r.url))
    assert str(score_req.url) == f"{ISSUER}/mod/lti/services.php/2/lineitems/5/lineitem/scores?type_id=1"
    assert score_req.headers["authorization"] == "Bearer ags-token"
    assert score_req.headers["content-type"] == "application/vnd.ims.lis.v1.score+json"
    body = json.loads(score_req.content)
    assert body["userId"] == "42" and body["scoreGiven"] == 7.5 and body["scoreMaximum"] == 10
    assert body["gradingProgress"] == "FullyGraded"


async def test_unreleased_results_are_not_sent_to_moodle(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 7.5, released=False)
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert res.status_code == 200
    assert res.json()["synced_at"] is None
    assert "Release the results first" in res.json()["error"]
    assert not any("/scores" in str(r.url) for r in moodle.requests)


async def test_score_in_the_same_second_is_retried(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User, monkeypatch
) -> None:
    monkeypatch.setattr(lti, "SCORE_RETRY_DELAY_SECONDS", 0)
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 7.0)
    replies = iter([httpx.Response(409, text="Refusing score with an earlier timestamp"), httpx.Response(200)])
    handler = moodle.handler

    def flaky(request: httpx.Request) -> httpx.Response:
        if "/scores" in str(request.url):
            moodle.requests.append(request)
            return next(replies)
        return handler(request)

    monkeypatch.setattr(moodle, "handler", flaky)
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert res.json()["error"] is None
    assert sum("/scores" in str(r.url) for r in moodle.requests) == 2


async def test_newer_grade_in_moodle_is_reported_not_overwritten(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User, monkeypatch
) -> None:
    monkeypatch.setattr(lti, "SCORE_RETRY_DELAY_SECONDS", 0)
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 7.0)
    handler = moodle.handler
    monkeypatch.setattr(
        moodle,
        "handler",
        lambda r: httpx.Response(409, text="earlier timestamp") if "/scores" in str(r.url) else handler(r),
    )
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert "newer grade" in res.json()["error"]


async def test_grade_column_is_created_when_moodle_has_none(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    session = await _completed_lti_session(
        client,
        moodle,
        db_session,
        teacher_user,
        6.0,
        **{lti.AGS_ENDPOINT: {"scope": ALL_SCOPES, "lineitems": LINEITEMS}},
    )
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert res.json()["error"] is None, res.json()
    assert moodle.lineitems and moodle.lineitems[0]["resourceLinkId"] == "rl-77"
    assert any("/scores" in str(r.url) for r in moodle.requests)


async def test_grade_sync_reports_missing_grade_service(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 6.0, **{lti.AGS_ENDPOINT: None})
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(teacher_user))
    assert res.status_code == 200
    assert "Assignment and Grade Services" in res.json()["error"]


async def test_other_teachers_cannot_send_grades(
    client: AsyncClient, moodle: FakeMoodle, db_session: AsyncSession, teacher_user: User
) -> None:
    session = await _completed_lti_session(client, moodle, db_session, teacher_user, 5.0)
    stranger = User(email="x@vivaiq.edu", hashed_password="x", full_name="Stranger", role=UserRole.TEACHER)
    db_session.add(stranger)
    await db_session.commit()
    res = await client.post(f"{API}/lti/sessions/{session.id}/grade", headers=_bearer(stranger))
    assert res.status_code == 403


async def test_tool_key_is_created_once_and_reused(moodle: FakeMoodle) -> None:
    first = lti.tool_jwks()
    lti.reset_caches()
    assert lti.tool_jwks() == first  # read back from disk, not regenerated
    assert first["keys"][0]["kid"] and "d" not in first["keys"][0]  # public part only


async def test_config_lists_moodle_registration_values(client: AsyncClient, moodle: FakeMoodle) -> None:
    res = await client.get(f"{API}/lti/config")
    body = res.json()
    assert body["enabled"] is True
    assert body["initiate_login_url"] == "https://api.viva.test/api/v1/lti/login"
    assert body["public_keyset_url"] == "https://api.viva.test/api/v1/lti/jwks"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1", ["1"]), ("1,2", ["1", "2"]), ('["3", "4"]', ["3", "4"]), ("[5]", ["5"]), ("", [])],
)
def test_deployment_ids_from_environment(monkeypatch, raw: str, expected: list) -> None:
    """Read the way the server reads it: pydantic-settings JSON-decodes "1" to the number 1."""
    from app.core.config import Settings

    monkeypatch.setenv("LTI_DEPLOYMENT_IDS", raw)
    assert Settings().LTI_DEPLOYMENT_IDS == expected


def test_deployment_ids_accept_comma_lists() -> None:
    from app.core.config import Settings

    assert Settings.assemble_deployment_ids("1, 2") == ["1", "2"]
    assert Settings.assemble_deployment_ids('["3"]') == ["3"]
    assert Settings.assemble_deployment_ids("") == []
