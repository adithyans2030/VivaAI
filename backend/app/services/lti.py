"""Moodle integration over LTI 1.3: launch validation, account provisioning, deep linking and grade sync.

Flow (Moodle -> VivaIQ):
1. Moodle calls the login URL (OIDC third-party initiated login). We store a single-use state/nonce,
   bind the state to this browser with a cookie, and send the browser to Moodle's auth endpoint.
2. Moodle posts a signed id_token to the launch URL. We check its signature against Moodle's public
   keys, the issuer, audience, deployment, nonce and state, then sign the user in.
3. Scores go back with Assignment and Grade Services, authenticated by a JWT signed with this tool's
   private key (published at the JWKS URL that Moodle reads).
"""

import asyncio
import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.core.security import get_password_hash
from app.models.lti import LtiLaunch, LtiLoginState, LtiResourceLink, LtiUserLink
from app.models.session import VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.schemas.user import normalize_register_number

# Claim names (IMS LTI 1.3 core, Deep Linking 2.0, Assignment and Grade Services 2.0)
LTI = "https://purl.imsglobal.org/spec/lti/claim/"
DL = "https://purl.imsglobal.org/spec/lti-dl/claim/"
AGS_ENDPOINT = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
MSG_RESOURCE = "LtiResourceLinkRequest"
MSG_DEEP_LINK = "LtiDeepLinkingRequest"

SCOPE_SCORE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"
SCOPE_LINEITEM = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem"
SCOPE_LINEITEM_READONLY = "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem.readonly"

# Moodle sends #Instructor to anyone who can manage activities in the course (editing teachers,
# managers) and Administrator roles to site admins. Non-editing teachers arrive as Learners.
INSTRUCTOR_ROLES = {
    "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
    "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator",
    "http://purl.imsglobal.org/vocab/lis/v2/system/person#Administrator",
    "http://purl.imsglobal.org/vocab/lis/v2/membership#ContentDeveloper",
}

LOGIN_STATE_TTL_SECONDS = 600
# A launch lets the student start the viva from that page; a long exam day is covered.
LAUNCH_TTL_SECONDS = 8 * 3600
JWKS_CACHE_SECONDS = 3600
CLOCK_LEEWAY_SECONDS = 60
SCORE_MAXIMUM = 10.0
# Moodle timestamps grades in whole seconds; a resend must land in a later second.
SCORE_RETRY_DELAY_SECONDS = 1.1
STATE_COOKIE_PREFIX = "vivaiq_lti_state_"


class LtiError(Exception):
    """A launch or grade sync was refused. The message is safe to show to the user."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# --------------------------------------------------------------------------- URLs


def tool_base_url(request_base_url: str) -> str:
    return settings.LTI_TOOL_BASE_URL or request_base_url.rstrip("/")


def launch_url(base: str) -> str:
    return f"{base}{settings.API_V1_STR}/lti/launch"


def tool_configuration(base: str) -> Dict[str, Any]:
    """What a Moodle admin types into "Configure a tool manually"."""
    api = f"{base}{settings.API_V1_STR}/lti"
    return {
        "enabled": settings.lti_enabled,
        "tool_url": f"{api}/launch",
        "lti_version": "LTI 1.3",
        "public_key_type": "Keyset URL",
        "public_keyset_url": f"{api}/jwks",
        "initiate_login_url": f"{api}/login",
        "redirection_uris": [f"{api}/launch"],
        "content_selection_url": f"{api}/launch",
        "supports_deep_linking": True,
        "recommended_launch_container": "New window",
        "services": {"ims_lti_assignment_and_grade_services": "Use this service for grade sync and column management"},
        "privacy": {"share_launcher_name": "Always", "share_launcher_email": "Always", "accept_grades": "Always"},
    }


# --------------------------------------------------------------------------- tool key pair


@dataclass
class ToolKey:
    private_pem: bytes
    kid: str
    public_jwk: Dict[str, Any]


_tool_key: Optional[ToolKey] = None


def _publish_once(target: Path, data: bytes) -> None:
    """Create `target` with `data` unless another process already did (never overwrite a key)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    try:
        os.link(tmp, target)  # atomic, fails if the target exists
    except FileExistsError:
        pass
    except OSError:
        if not target.exists():
            os.rename(tmp, target)
            return
    finally:
        tmp.unlink(missing_ok=True)


def get_tool_key() -> ToolKey:
    """The tool's RSA key, loaded from LTI_PRIVATE_KEY_PATH (created on first use)."""
    global _tool_key
    if _tool_key is not None:
        return _tool_key
    path = Path(settings.LTI_PRIVATE_KEY_PATH)  # type: ignore[arg-type]
    if not path.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        _publish_once(path, pem)
        logger.info(f"Generated the LTI tool signing key at {path}; keep this file across restarts.")
    pem = path.read_bytes()
    private_key = serialization.load_pem_private_key(pem, password=None)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key())  # type: ignore[arg-type]
    public_jwk = json.loads(jwk) if isinstance(jwk, str) else dict(jwk)
    kid = _thumbprint(public_jwk)
    public_jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    _tool_key = ToolKey(private_pem=pem, kid=kid, public_jwk=public_jwk)
    return _tool_key


def _thumbprint(jwk: Dict[str, Any]) -> str:
    """RFC 7638 thumbprint, used as the key id."""
    import base64
    import hashlib

    canonical = json.dumps({k: jwk[k] for k in ("e", "kty", "n")}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()


def tool_jwks() -> Dict[str, Any]:
    return {"keys": [get_tool_key().public_jwk]}


def sign_tool_jwt(claims: Dict[str, Any]) -> str:
    key = get_tool_key()
    return jwt.encode(claims, key.private_pem, algorithm="RS256", headers={"kid": key.kid})


# --------------------------------------------------------------------------- outgoing HTTP


def http_client() -> httpx.AsyncClient:
    """Factory for calls to Moodle (replaced in tests)."""
    return httpx.AsyncClient(timeout=15.0, follow_redirects=False)


# --------------------------------------------------------------------------- platform keys

_platform_keys: Dict[str, Any] = {}
_platform_keys_fetched_at = 0.0
_platform_keys_lock = asyncio.Lock()


async def _fetch_platform_keys() -> None:
    global _platform_keys, _platform_keys_fetched_at
    async with http_client() as client:
        res = await client.get(settings.LTI_PLATFORM_JWKS_URL)
    res.raise_for_status()
    keys = {}
    for jwk in res.json().get("keys", []):
        try:
            parsed = jwt.PyJWK(jwk)
        except jwt.PyJWTError:
            continue  # keys of a type we do not use
        keys[jwk.get("kid") or ""] = parsed.key
    _platform_keys, _platform_keys_fetched_at = keys, time.time()


async def platform_key(kid: Optional[str]) -> Any:
    """Moodle's public key for `kid`, refetching when the cache is old or the key is new (rotation)."""
    kid = kid or ""
    async with _platform_keys_lock:
        stale = time.time() - _platform_keys_fetched_at > JWKS_CACHE_SECONDS
        if stale or kid not in _platform_keys:
            try:
                await _fetch_platform_keys()
            except (httpx.HTTPError, ValueError) as e:
                logger.error(f"Could not fetch Moodle's public keys from {settings.LTI_PLATFORM_JWKS_URL}: {e}")
                if kid not in _platform_keys:
                    raise LtiError("Could not reach Moodle to verify this launch. Try again in a minute.", 502)
        if kid not in _platform_keys:
            raise LtiError("This launch was signed with a key Moodle does not publish.")
        return _platform_keys[kid]


def reset_caches() -> None:
    """Forget cached keys and tokens (tests, key rotation)."""
    global _platform_keys, _platform_keys_fetched_at, _tool_key
    _platform_keys, _platform_keys_fetched_at, _tool_key = {}, 0.0, None
    _access_tokens.clear()


# --------------------------------------------------------------------------- login (step 1)


def _require_enabled() -> None:
    if not settings.lti_enabled:
        raise LtiError("The Moodle integration is not configured on this server.", 404)


async def begin_login(db: AsyncSession, params: Dict[str, str], redirect_uri: str) -> Tuple[str, str]:
    """Validate Moodle's login initiation. Returns (auth_redirect_url, state)."""
    _require_enabled()
    if params.get("iss", "").rstrip("/") != settings.LTI_ISSUER:
        raise LtiError("This launch comes from an LMS that is not registered with VivaIQ.", 403)
    if params.get("client_id") and params["client_id"] != settings.LTI_CLIENT_ID:
        raise LtiError("This launch is for a different tool registration (client id mismatch).", 403)
    deployment = params.get("lti_deployment_id")
    if deployment and settings.LTI_DEPLOYMENT_IDS and deployment not in settings.LTI_DEPLOYMENT_IDS:
        raise LtiError("This Moodle deployment is not registered with VivaIQ.", 403)
    login_hint = params.get("login_hint")
    if not login_hint:
        raise LtiError("Moodle did not send a login hint.")

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    db.add(LtiLoginState(state=state, nonce=nonce, expires_at=time.time() + LOGIN_STATE_TTL_SECONDS))
    await db.flush()

    query = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": settings.LTI_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "login_hint": login_hint,
        "state": state,
        "nonce": nonce,
    }
    if params.get("lti_message_hint"):
        query["lti_message_hint"] = params["lti_message_hint"]
    return f"{settings.LTI_AUTH_LOGIN_URL}?{httpx.QueryParams(query)}", state


# --------------------------------------------------------------------------- launch (step 2)


async def _consume_state(db: AsyncSession, state: str) -> str:
    """Mark the login state used and return its nonce. Each state works once, within its lifetime."""
    now = time.time()
    result = await db.execute(
        update(LtiLoginState)
        .where(LtiLoginState.state == state, LtiLoginState.used_at.is_(None), LtiLoginState.expires_at > now)
        .values(used_at=now)
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise LtiError("This launch has expired or was already used. Open the activity from Moodle again.")
    return (await db.execute(select(LtiLoginState.nonce).where(LtiLoginState.state == state))).scalar_one()


async def validate_id_token(db: AsyncSession, id_token: str, state: str) -> Dict[str, Any]:
    """Verify the launch token completely; returns its claims."""
    _require_enabled()
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise LtiError("The launch token is malformed.")
    if header.get("alg") != "RS256":
        raise LtiError("The launch token must be signed with RS256.")
    key = await platform_key(header.get("kid"))
    try:
        claims: Dict[str, Any] = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=settings.LTI_CLIENT_ID,
            issuer=settings.LTI_ISSUER,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
        )
    except jwt.PyJWTError as e:
        raise LtiError(f"The launch token is not valid ({e}).")

    aud = claims["aud"]
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != settings.LTI_CLIENT_ID:
        raise LtiError("The launch token was issued for another tool (azp).")

    expected_nonce = await _consume_state(db, state)
    if not secrets.compare_digest(str(claims["nonce"]), expected_nonce):
        raise LtiError("The launch token does not belong to this login (nonce mismatch).")

    if claims.get(LTI + "version") != "1.3.0":
        raise LtiError("Only LTI 1.3 launches are supported.")
    deployment = claims.get(LTI + "deployment_id")
    if not deployment:
        raise LtiError("The launch has no deployment id.")
    if settings.LTI_DEPLOYMENT_IDS and deployment not in settings.LTI_DEPLOYMENT_IDS:
        raise LtiError("This Moodle deployment is not registered with VivaIQ.", 403)
    if claims.get(LTI + "message_type") not in (MSG_RESOURCE, MSG_DEEP_LINK):
        raise LtiError("Unsupported launch type.")
    return claims


def is_instructor(claims: Dict[str, Any]) -> bool:
    return bool(INSTRUCTOR_ROLES & set(claims.get(LTI + "roles") or []))


def _full_name(claims: Dict[str, Any]) -> str:
    name = (claims.get("name") or " ".join(filter(None, [claims.get("given_name"), claims.get("family_name")]))).strip()
    return name[:255] if len(name) >= 2 else "Moodle user"


_email_adapter: TypeAdapter[str] = TypeAdapter(EmailStr)


def _valid_email(email: str) -> Optional[str]:
    """`email` if VivaIQ accepts it (the same check its API responses apply), else None."""
    if not email:
        return None
    try:
        _email_adapter.validate_python(email)
    except ValidationError:
        return None
    return email


def _register_number(claims: Dict[str, Any]) -> Optional[str]:
    """Moodle sends the user's ID number as lis.person_sourcedid; a custom parameter may override it."""
    custom = claims.get(LTI + "custom") or {}
    for raw in (custom.get("register_number"), (claims.get(LTI + "lis") or {}).get("person_sourcedid")):
        if raw and not str(raw).startswith("$"):  # an unsubstituted Moodle variable
            try:
                number = normalize_register_number(str(raw))
            except ValueError:
                continue
            if number:
                return number
    return None


async def provision_user(db: AsyncSession, claims: Dict[str, Any]) -> User:
    """The VivaIQ account for this Moodle user: linked before, matched by email, or created now.

    An existing account keeps its VivaIQ role: Moodle's course role never promotes a student
    account to teacher. New accounts are teachers when Moodle says Instructor, otherwise students.
    """
    issuer, sub = settings.LTI_ISSUER, str(claims["sub"])
    link = (
        await db.execute(select(LtiUserLink).where(LtiUserLink.issuer == issuer, LtiUserLink.lti_sub == sub))
    ).scalar_one_or_none()
    user: Optional[User] = None
    if link:
        user = (await db.execute(select(User).where(User.id == link.user_id))).scalar_one_or_none()

    raw_email = (claims.get("email") or "").strip().lower()
    email = _valid_email(raw_email)
    if user is None:
        if not raw_email:
            raise LtiError(
                "Moodle did not share your email address. Ask the Moodle administrator to set "
                "'Share launcher's email with tool' to Always for VivaIQ.",
                403,
            )
        if not email:
            # Every API response validates the account's email, so an account with this one would be unusable.
            raise LtiError(
                f"Your Moodle email address ({raw_email}) cannot be used by VivaIQ. "
                "Ask the Moodle administrator to give your account a valid email address.",
                403,
            )
        user = (await db.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
        if user is None:
            number = _register_number(claims)
            if number and (await db.execute(select(User.id).where(User.register_number == number))).first():
                number = None  # taken by another account; never steal it
            password = await asyncio.to_thread(get_password_hash, secrets.token_urlsafe(32))
            user = User(
                email=email,
                register_number=number,
                full_name=_full_name(claims),
                hashed_password=password,  # unusable: Moodle accounts sign in through Moodle
                role=UserRole.TEACHER if is_instructor(claims) else UserRole.STUDENT,
                is_active=True,
            )
            db.add(user)
            await db.flush()
            logger.info(f"Created {user.role.value} account {user.id} from a Moodle launch")
        if link is None:
            db.add(LtiUserLink(issuer=issuer, lti_sub=sub, user_id=user.id))
        else:
            link.user_id = user.id
        await db.flush()

    elif email and email != user.email.lower():
        # Moodle is the source of identity for linked accounts: follow an email change if the address is free.
        taken = (await db.execute(select(User.id).where(func.lower(User.email) == email, User.id != user.id))).first()
        if not taken:
            user.email = email

    if not user.is_active:
        raise LtiError("Your VivaIQ account is disabled. Contact your teacher or administrator.", 403)
    if not user.register_number:
        number = _register_number(claims)
        if number and not (await db.execute(select(User.id).where(User.register_number == number))).first():
            user.register_number = number
    return user


async def _subject_from_custom(db: AsyncSession, claims: Dict[str, Any]) -> Optional[Subject]:
    """Subject named by the activity's custom parameters (set by deep linking, or typed by the teacher)."""
    custom = claims.get(LTI + "custom") or {}
    if custom.get("subject_id"):
        subject = (
            await db.execute(select(Subject).where(Subject.id == str(custom["subject_id"])))
        ).scalar_one_or_none()
        if subject:
            return subject
    if custom.get("subject_code"):
        code = str(custom["subject_code"]).strip().upper()
        return (await db.execute(select(Subject).where(Subject.code == code))).scalar_one_or_none()
    return None


async def upsert_resource_link(db: AsyncSession, claims: Dict[str, Any]) -> LtiResourceLink:
    resource = claims.get(LTI + "resource_link") or {}
    if not resource.get("id"):
        raise LtiError("The launch has no resource link id.")
    context = claims.get(LTI + "context") or {}
    ags = claims.get(AGS_ENDPOINT) or {}
    link = (
        await db.execute(
            select(LtiResourceLink).where(
                LtiResourceLink.issuer == settings.LTI_ISSUER,
                LtiResourceLink.resource_link_id == str(resource["id"]),
            )
        )
    ).scalar_one_or_none()
    if link is None:
        link = LtiResourceLink(issuer=settings.LTI_ISSUER, resource_link_id=str(resource["id"]), deployment_id="")
        db.add(link)
    link.deployment_id = claims[LTI + "deployment_id"]
    link.title = (resource.get("title") or link.title or "")[:255] or None
    link.context_id = context.get("id") or link.context_id
    link.context_title = (context.get("title") or context.get("label") or link.context_title or "")[:255] or None
    if ags:
        link.lineitem_url = ags.get("lineitem") or link.lineitem_url
        link.lineitems_url = ags.get("lineitems") or link.lineitems_url
        link.ags_scopes = list(ags.get("scope") or [])

    if link.subject_id and not (await db.execute(select(Subject.id).where(Subject.id == link.subject_id))).first():
        link.subject_id = None  # the subject was deleted
    if link.subject_id is None:
        subject = await _subject_from_custom(db, claims)
        if subject:
            link.subject_id = subject.id
    await db.flush()
    return link


async def create_launch(
    db: AsyncSession, user: User, claims: Dict[str, Any], link: Optional[LtiResourceLink]
) -> LtiLaunch:
    context = claims.get(LTI + "context") or {}
    launch = LtiLaunch(
        user_id=user.id,
        kind="deep_link" if claims[LTI + "message_type"] == MSG_DEEP_LINK else "resource",
        is_instructor=is_instructor(claims),
        resource_link_id=link.id if link else None,
        deployment_id=claims[LTI + "deployment_id"],
        context_title=(context.get("title") or context.get("label") or "")[:255] or None,
        expires_at=time.time() + LAUNCH_TTL_SECONDS,
    )
    if launch.kind == "deep_link":
        dl = claims.get(DL + "deep_linking_settings") or {}
        if not dl.get("deep_link_return_url"):
            raise LtiError("Moodle did not say where to return the selected content.")
        launch.deep_link_return_url = dl["deep_link_return_url"]
        launch.deep_link_data = dl.get("data")
        launch.deep_link_settings = {k: v for k, v in dl.items() if k not in ("deep_link_return_url", "data")}
    db.add(launch)
    await db.flush()
    return launch


async def get_launch(db: AsyncSession, launch_id: str, user: User) -> LtiLaunch:
    """A launch belonging to `user` that has not expired."""
    launch = (await db.execute(select(LtiLaunch).where(LtiLaunch.id == launch_id))).scalar_one_or_none()
    if launch is None or launch.user_id != user.id:
        raise LtiError("Moodle launch not found.", 404)
    if launch.expires_at < time.time():
        raise LtiError("This Moodle launch has expired. Open the activity from Moodle again.", 410)
    return launch


def can_manage(user: User, launch: LtiLaunch) -> bool:
    """Setting up an activity takes a teacher account in VivaIQ and an Instructor role in Moodle."""
    return launch.is_instructor and user.role in (UserRole.TEACHER, UserRole.ADMIN)


# --------------------------------------------------------------------------- deep linking


def deep_link_response(launch: LtiLaunch, subject: Subject, base: str) -> str:
    """Signed LtiDeepLinkingResponse that adds an activity examining `subject`, with a gradebook column."""
    now = int(time.time())
    title = f"{subject.name} – viva"[:255]
    item: Dict[str, Any] = {
        "type": "ltiResourceLink",
        "title": title,
        "text": subject.description[:1000] if subject.description else f"Voice viva on {subject.name}",
        "url": launch_url(base),
        "custom": {"subject_id": subject.id},
        "lineItem": {"scoreMaximum": SCORE_MAXIMUM, "label": title, "resourceId": subject.id},
    }
    claims: Dict[str, Any] = {
        "iss": settings.LTI_CLIENT_ID,
        "aud": settings.LTI_ISSUER,
        "iat": now,
        "exp": now + 600,
        "nonce": secrets.token_urlsafe(16),
        LTI + "deployment_id": launch.deployment_id,
        LTI + "message_type": "LtiDeepLinkingResponse",
        LTI + "version": "1.3.0",
        DL + "content_items": [item],
    }
    if launch.deep_link_data:
        claims[DL + "data"] = launch.deep_link_data
    return sign_tool_jwt(claims)


# --------------------------------------------------------------------------- grades (AGS)

_access_tokens: Dict[str, Tuple[str, float]] = {}


async def _access_token(client: httpx.AsyncClient, scopes: List[str]) -> str:
    scope = " ".join(sorted(scopes))
    cached = _access_tokens.get(scope)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    now = int(time.time())
    assertion = sign_tool_jwt(
        {
            "iss": settings.LTI_CLIENT_ID,
            "sub": settings.LTI_CLIENT_ID,
            "aud": settings.LTI_AUTH_TOKEN_URL,
            "iat": now,
            "exp": now + 300,
            "jti": secrets.token_urlsafe(16),
        }
    )
    res = await client.post(
        settings.LTI_AUTH_TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": assertion,
            "scope": scope,
        },
    )
    if res.status_code != 200:
        raise LtiError(f"Moodle refused the grade service token ({res.status_code}): {res.text[:200]}", 502)
    body = res.json()
    token = body["access_token"]
    _access_tokens[scope] = (token, time.time() + float(body.get("expires_in", 3600)))
    return token


def _scores_url(lineitem_url: str) -> str:
    """`<lineitem>/scores`, keeping the line item's query string (Moodle adds ?type_id=)."""
    parts = urlsplit(lineitem_url)
    return urlunsplit(parts._replace(path=parts.path.rstrip("/") + "/scores"))


async def _ensure_lineitem(client: httpx.AsyncClient, link: LtiResourceLink) -> str:
    """The activity's gradebook column: from the launch, or found/created through the line items service."""
    if link.lineitem_url:
        return link.lineitem_url
    scopes = set(link.ags_scopes or [])
    if not link.lineitems_url or not scopes & {SCOPE_LINEITEM, SCOPE_LINEITEM_READONLY}:
        raise LtiError(
            "This Moodle activity has no grade column. Enable 'IMS LTI Assignment and Grade Services' "
            "for VivaIQ and allow the activity to accept grades.",
            409,
        )
    token = await _access_token(client, [s for s in (SCOPE_LINEITEM, SCOPE_LINEITEM_READONLY) if s in scopes])
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.ims.lis.v2.lineitemcontainer+json"}
    res = await client.get(link.lineitems_url, params={"resource_link_id": link.resource_link_id}, headers=headers)
    if res.status_code == 200:
        for item in res.json():
            if item.get("resourceLinkId") == link.resource_link_id and item.get("id"):
                link.lineitem_url = item["id"]
                return item["id"]
    if SCOPE_LINEITEM not in scopes:
        raise LtiError("Moodle has no grade column for this activity and does not allow VivaIQ to create one.", 409)
    res = await client.post(
        link.lineitems_url,
        json={
            "scoreMaximum": SCORE_MAXIMUM,
            "label": (link.title or "VivaIQ viva")[:255],
            "resourceLinkId": link.resource_link_id,
        },
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/vnd.ims.lis.v2.lineitem+json",
            "Accept": "application/vnd.ims.lis.v2.lineitem+json",
        },
    )
    if res.status_code not in (200, 201) or not res.json().get("id"):
        raise LtiError(f"Moodle did not create a grade column ({res.status_code}): {res.text[:200]}", 502)
    lineitem: str = res.json()["id"]
    link.lineitem_url = lineitem
    return lineitem


async def send_grade(db: AsyncSession, session: VivaSession) -> None:
    """Post the session's score to Moodle and record the outcome on the session (never raises LtiError)."""
    try:
        await _send_grade(db, session)
        session.lti_grade_synced_at = datetime.now(timezone.utc)
        session.lti_grade_error = None
    except LtiError as e:
        session.lti_grade_error = str(e)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        session.lti_grade_error = f"Could not reach Moodle: {e}"
    if session.lti_grade_error:
        logger.warning(f"Moodle grade sync failed for session {session.id}: {session.lti_grade_error}")
    await db.flush()


async def _send_grade(db: AsyncSession, session: VivaSession) -> None:
    _require_enabled()
    if not session.lti_resource_link_id:
        raise LtiError("This viva was not started from Moodle.", 409)
    if session.total_score is None:
        raise LtiError("This viva has no score yet.", 409)
    if session.grades_released_at is None:
        raise LtiError("Release the results first: Moodle gets the score once you approve it.", 409)
    link = (
        await db.execute(select(LtiResourceLink).where(LtiResourceLink.id == session.lti_resource_link_id))
    ).scalar_one_or_none()
    if link is None:
        raise LtiError("The Moodle activity for this viva no longer exists.", 409)
    if SCOPE_SCORE not in set(link.ags_scopes or []):
        raise LtiError(
            "Moodle does not allow VivaIQ to send grades for this activity. Enable "
            "'IMS LTI Assignment and Grade Services' in the tool's settings.",
            409,
        )
    user_link = (
        await db.execute(
            select(LtiUserLink).where(LtiUserLink.issuer == link.issuer, LtiUserLink.user_id == session.student_id)
        )
    ).scalar_one_or_none()
    if user_link is None:
        raise LtiError("The student has no Moodle account linked to VivaIQ.", 409)

    score = max(0.0, min(SCORE_MAXIMUM, float(session.total_score)))
    async with http_client() as client:
        lineitem = await _ensure_lineitem(client, link)
        token = await _access_token(client, [SCOPE_SCORE])
        for attempt in range(2):
            res = await client.post(
                _scores_url(lineitem),
                json={
                    "userId": user_link.lti_sub,
                    "scoreGiven": score,
                    "scoreMaximum": SCORE_MAXIMUM,
                    "activityProgress": "Completed",
                    "gradingProgress": "FullyGraded",
                    "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                },
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/vnd.ims.lis.v1.score+json"},
            )
            # Moodle refuses a score that is not newer than its current grade, comparing whole seconds. Two
            # sends within one second (completion and an override, or "Send again") collide: retry once.
            if res.status_code != 409 or attempt:
                break
            await asyncio.sleep(SCORE_RETRY_DELAY_SECONDS)
    if res.status_code == 409:
        raise LtiError(
            "Moodle already has a newer grade for this student (it may have been changed in Moodle's "
            "gradebook), so VivaIQ did not overwrite it.",
            409,
        )
    if res.status_code not in (200, 201, 202, 204):
        raise LtiError(f"Moodle rejected the score ({res.status_code}): {res.text[:200]}", 502)


# Strong references, so running sync tasks are not garbage-collected mid-flight.
_background_tasks: Set[asyncio.Task] = set()


def schedule_grade_sync(session_id: str) -> None:
    """Send a session's grade after the current transaction commits, without delaying the caller."""
    if not (settings.lti_enabled and settings.LTI_SEND_GRADES):
        return

    async def run() -> None:
        from app.core.database import async_session_factory

        try:
            async with async_session_factory() as db:
                session = (
                    await db.execute(select(VivaSession).where(VivaSession.id == session_id))
                ).scalar_one_or_none()
                if session is not None and session.lti_resource_link_id:
                    await send_grade(db, session)
                    await db.commit()
        except Exception as e:  # a failed sync must never break the viva; it can be resent
            logger.error(f"Background Moodle grade sync failed for session {session_id}: {e}")

    try:
        task = asyncio.get_running_loop().create_task(run())
    except RuntimeError:
        return
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def purge_expired(db: AsyncSession) -> None:
    from sqlalchemy import delete

    now = time.time()
    await db.execute(delete(LtiLoginState).where(LtiLoginState.expires_at < now - 3600))
    await db.execute(delete(LtiLaunch).where(LtiLaunch.expires_at < now - 86400))
    await db.commit()
