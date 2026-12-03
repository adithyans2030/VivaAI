"""Moodle (LTI 1.3) endpoints: login initiation, launch, the tool's public keys, activity setup and grade sync.

Moodle reaches /login, /launch and /jwks directly; the browser lands on the frontend afterwards
(/student, /teacher/sessions or /lti/setup) already signed in with the usual httpOnly cookies.
"""

import html
import time
from datetime import datetime
from typing import Annotated, Any, Dict, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ensure_session_access, get_current_user, require_role
from app.core.auth_cookies import set_auth_cookies
from app.core.config import settings
from app.core.database import get_db
from app.core.logging import logger
from app.core.security import create_access_token, create_refresh_token
from app.models.lti import LtiResourceLink
from app.models.session import VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.services import lti
from app.services.lti import LTI, MSG_DEEP_LINK, STATE_COOKIE_PREFIX, LtiError

router = APIRouter(prefix="/lti", tags=["lti"])


def _cookie_path() -> str:
    return f"{settings.API_V1_STR}/lti"


def _base(request: Request) -> str:
    return lti.tool_base_url(str(request.base_url))


def _error_page(message: str, status_code: int = 400) -> HTMLResponse:
    """Launch errors happen before the app loads, so they are shown as a small standalone page."""
    body = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VivaIQ – cannot open this activity</title>
<style>body{{font-family:system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem;color:#1f2937}}
h1{{font-size:1.25rem}}p{{line-height:1.5}}.hint{{color:#6b7280;font-size:.9rem}}</style></head>
<body><h1>VivaIQ could not open this activity</h1><p>{html.escape(message)}</p>
<p class="hint">Go back to Moodle and open the activity again. If this keeps happening, show this message to your teacher.</p>
</body></html>"""
    return HTMLResponse(body, status_code=status_code, headers={"Cache-Control": "no-store"})


@router.get("/jwks")
async def tool_jwks() -> Dict[str, Any]:
    """This tool's public signing key (Moodle: "Public keyset URL")."""
    if not settings.lti_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Moodle integration is not configured")
    return lti.tool_jwks()


@router.get("/config")
async def tool_config(request: Request) -> Dict[str, Any]:
    """The values a Moodle administrator enters when registering VivaIQ as an external tool."""
    return lti.tool_configuration(_base(request))


@router.api_route("/login", methods=["GET", "POST"], include_in_schema=True)
async def lti_login(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):
    """OIDC login initiation from Moodle (Moodle: "Initiate login URL")."""
    params: Dict[str, str] = dict(request.query_params)
    if request.method == "POST":
        params.update({k: str(v) for k, v in (await request.form()).items()})
    try:
        target, state = await lti.begin_login(db, params, lti.launch_url(_base(request)))
    except LtiError as e:
        return _error_page(str(e), e.status_code)
    await db.commit()

    response = RedirectResponse(target, status_code=status.HTTP_302_FOUND)
    # Binds the login to this browser. SameSite=None: Moodle posts the launch back cross-site.
    response.set_cookie(
        STATE_COOKIE_PREFIX + state,
        "1",
        max_age=lti.LOGIN_STATE_TTL_SECONDS,
        path=_cookie_path(),
        secure=True,
        httponly=True,
        samesite="none",
    )
    return response


@router.post("/launch")
async def lti_launch(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    id_token: Optional[str] = Form(None),
    state: Optional[str] = Form(None),
    error: Optional[str] = Form(None),
    error_description: Optional[str] = Form(None),
):
    """Moodle posts the signed launch here (Moodle: "Tool URL" and "Redirection URI")."""
    if error:
        return _error_page(f"Moodle reported an error: {error_description or error}")
    if not id_token or not state:
        return _error_page("The launch is missing its token. Open the activity from Moodle again.")
    if not request.cookies.get(STATE_COOKIE_PREFIX + state):
        return _error_page(
            "Your browser did not keep the launch cookie. This happens when VivaIQ is embedded inside "
            "the Moodle page: ask your Moodle administrator to set VivaIQ's launch container to "
            "'New window', or allow third-party cookies for this site."
        )
    try:
        claims = await lti.validate_id_token(db, id_token, state)
        user = await lti.provision_user(db, claims)
        target = await _route_launch(db, user, claims)
    except LtiError as e:
        await db.commit()  # keep the state marked used, so the same token cannot be replayed
        return _error_page(str(e), e.status_code)
    await db.commit()

    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
    set_auth_cookies(
        response,
        create_access_token(subject=user.id, role=user.role.value),
        create_refresh_token(subject=user.id, role=user.role.value),
    )
    response.delete_cookie(STATE_COOKIE_PREFIX + state, path=_cookie_path(), secure=True, samesite="none")
    return response


async def _route_launch(db: AsyncSession, user: User, claims: Dict[str, Any]) -> str:
    """Where the browser goes after a valid launch."""
    front = settings.FRONTEND_URL
    instructor_account = user.role in (UserRole.TEACHER, UserRole.ADMIN)

    if claims[LTI + "message_type"] == MSG_DEEP_LINK:
        if not (instructor_account and lti.is_instructor(claims)):
            raise LtiError("Only teachers can add VivaIQ activities.", 403)
        launch = await lti.create_launch(db, user, claims, None)
        return f"{front}/lti/setup?launch={launch.id}"

    link = await lti.upsert_resource_link(db, claims)
    launch = await lti.create_launch(db, user, claims, link)
    if instructor_account:
        if link.subject_id:
            # The launch id lets the sessions page offer "change subject" to the course's teachers.
            return f"{front}/teacher/sessions?subject={link.subject_id}&lti_launch={launch.id}"
        if lti.can_manage(user, launch):
            return f"{front}/lti/setup?launch={launch.id}"
    if not link.subject_id:
        raise LtiError("Your teacher has not finished setting up this viva yet. Try again later.", 409)
    if lti.is_instructor(claims) and user.role == UserRole.STUDENT:
        logger.info(f"Moodle instructor {user.id} has a student account in VivaIQ; opening the student view")
    return f"{front}/student?subject={link.subject_id}&lti_launch={launch.id}"


# --------------------------------------------------------------------------- activity setup (frontend)


class LaunchSubject(BaseModel):
    id: str
    name: str
    code: str


class LaunchInfo(BaseModel):
    id: str
    kind: str
    can_manage: bool
    activity_title: Optional[str] = None
    context_title: Optional[str] = None
    subject: Optional[LaunchSubject] = None


class SubjectChoice(BaseModel):
    subject_id: str


class DeepLinkForm(BaseModel):
    """Auto-submitted by the browser: POST `jwt` as a form field `JWT` to `return_url`."""

    return_url: str
    jwt: str


class GradeSyncResult(BaseModel):
    session_id: str
    synced_at: Optional[datetime] = None
    error: Optional[str] = None


def _http_error(e: LtiError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


async def _launch_info(db: AsyncSession, user: User, launch_id: str) -> LaunchInfo:
    launch = await lti.get_launch(db, launch_id, user)
    link = (
        (
            await db.execute(select(LtiResourceLink).where(LtiResourceLink.id == launch.resource_link_id))
        ).scalar_one_or_none()
        if launch.resource_link_id
        else None
    )
    subject = None
    if link and link.subject_id:
        s = (await db.execute(select(Subject).where(Subject.id == link.subject_id))).scalar_one_or_none()
        if s:
            subject = LaunchSubject(id=s.id, name=s.name, code=s.code)
    return LaunchInfo(
        id=launch.id,
        kind=launch.kind,
        can_manage=lti.can_manage(user, launch),
        activity_title=link.title if link else None,
        context_title=launch.context_title,
        subject=subject,
    )


async def _owned_subject(db: AsyncSession, user: User, subject_id: str) -> Subject:
    subject = (await db.execute(select(Subject).where(Subject.id == subject_id))).scalar_one_or_none()
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    if user.role != UserRole.ADMIN and subject.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Choose one of your own subjects")
    return subject


@router.get("/launches/{launch_id}", response_model=LaunchInfo)
async def get_launch(
    launch_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> LaunchInfo:
    """The Moodle activity this browser was launched from."""
    try:
        return await _launch_info(db, current_user, launch_id)
    except LtiError as e:
        raise _http_error(e)


@router.post("/launches/{launch_id}/subject", response_model=LaunchInfo)
async def choose_activity_subject(
    launch_id: str,
    choice: SubjectChoice,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER]))],
) -> LaunchInfo:
    """Set (or change) which subject a Moodle activity examines."""
    try:
        launch = await lti.get_launch(db, launch_id, teacher)
    except LtiError as e:
        raise _http_error(e)
    if launch.kind != "resource" or not launch.resource_link_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This launch is not an activity")
    if not lti.can_manage(teacher, launch):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the course's teachers can set this up")
    subject = await _owned_subject(db, teacher, choice.subject_id)
    link = (await db.execute(select(LtiResourceLink).where(LtiResourceLink.id == launch.resource_link_id))).scalar_one()
    link.subject_id = subject.id
    await db.flush()
    return await _launch_info(db, teacher, launch_id)


@router.post("/launches/{launch_id}/deep-link", response_model=DeepLinkForm)
async def create_deep_link(
    launch_id: str,
    choice: SubjectChoice,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER]))],
) -> DeepLinkForm:
    """Answer Moodle's "Select content": a new activity examining the chosen subject, with a grade column."""
    try:
        launch = await lti.get_launch(db, launch_id, teacher)
    except LtiError as e:
        raise _http_error(e)
    if launch.kind != "deep_link" or not launch.deep_link_return_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This launch is not a content selection")
    if not lti.can_manage(teacher, launch):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only the course's teachers can add activities"
        )
    subject = await _owned_subject(db, teacher, choice.subject_id)
    token = lti.deep_link_response(launch, subject, _base(request))
    launch.expires_at = time.time()  # single use
    await db.flush()
    return DeepLinkForm(return_url=launch.deep_link_return_url, jwt=token)


@router.post("/sessions/{session_id}/grade", response_model=GradeSyncResult)
async def resend_grade(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER]))],
) -> GradeSyncResult:
    """Send (or resend) a viva's score to the Moodle gradebook now."""
    session = (await db.execute(select(VivaSession).where(VivaSession.id == session_id))).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    await ensure_session_access(db, teacher, session)
    if not session.lti_resource_link_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This viva was not started from Moodle")
    await lti.send_grade(db, session)
    return GradeSyncResult(session_id=session.id, synced_at=session.lti_grade_synced_at, error=session.lti_grade_error)
