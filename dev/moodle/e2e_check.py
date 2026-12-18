"""End-to-end check of the Moodle <-> VivaIQ integration against the local sandbox.

Acts as a browser: signs into Moodle, opens the VivaIQ activity, follows the real LTI 1.3 login and
launch, starts and ends a viva as a student, sets a score as the teacher, then reads the grade back
from Moodle's database.

    backend/.venv/Scripts/python dev/moodle/e2e_check.py <activity_cmid>

Needs the sandbox (dev/moodle/docker-compose.yml) and the VivaIQ backend on :8000 configured for it.
"""

import asyncio
import json
import subprocess
import sys
from html.parser import HTMLParser
from typing import Dict, List, Tuple
from urllib.parse import parse_qs, urlsplit

import httpx
import websockets

MOODLE = "http://localhost:8080"
API = "http://localhost:8000/api/v1"
WS = "ws://localhost:8000/api/v1/ws"
PASSWORD = "Sandbox#2026"
STATE_PREFIX = "vivaiq_lti_state_"
CSRF = {"X-VivaIQ-CSRF": "1"}
SUBJECT_CODE = "MOODLE101"


class Forms(HTMLParser):
    """Collects each <form>'s action, method and input values."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: List[Tuple[str, str, Dict[str, str]]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append((a.get("action") or "", (a.get("method") or "get").upper(), {}))
        elif tag == "input" and self.forms and a.get("name"):
            self.forms[-1][2][a["name"]] = a.get("value") or ""


def forms(page: str) -> List[Tuple[str, str, Dict[str, str]]]:
    parser = Forms()
    parser.feed(page)
    return parser.forms


def step(msg: str) -> None:
    print(f"- {msg}", flush=True)


def fail(msg: str, res: httpx.Response | None = None) -> None:
    print(f"FAILED: {msg}")
    if res is not None:
        print(f"  HTTP {res.status_code} {res.request.method} {res.request.url}")
        print("  " + res.text[:800].replace("\n", "\n  "))
    sys.exit(1)


def moodle_login(client: httpx.Client, username: str) -> None:
    page = client.get(f"{MOODLE}/login/index.php")
    token = next(f[2].get("logintoken", "") for f in forms(page.text) if "logintoken" in f[2])
    res = client.post(
        f"{MOODLE}/login/index.php", data={"username": username, "password": PASSWORD, "logintoken": token}
    )
    if "login/index.php" in str(res.url) and res.status_code == 200 and "loginerrormessage" in res.text:
        fail(f"Moodle login as {username}", res)


def lti_launch(client: httpx.Client, cmid: int) -> str:
    """Click the activity and follow Moodle -> VivaIQ login -> Moodle auth -> VivaIQ launch. Returns the final redirect."""
    page = client.get(f"{MOODLE}/mod/lti/launch.php", params={"id": cmid})
    init = next((f for f in forms(page.text) if "login_hint" in f[2]), None)
    if not init:
        fail("Moodle did not produce the LTI login initiation form", page)
    action, method, fields = init
    res = client.request(method, action, data=fields) if method == "POST" else client.get(action, params=fields)
    if res.status_code != 302:
        fail("VivaIQ /lti/login did not redirect to Moodle", res)
    state_cookie = next(
        (c.split(";")[0] for c in res.headers.get_list("set-cookie") if c.startswith(STATE_PREFIX)), None
    )
    if not state_cookie:
        fail("VivaIQ did not set the state cookie", res)

    auth = client.get(res.headers["location"])
    reply = next((f for f in forms(auth.text) if "id_token" in f[2]), None)
    if not reply:
        fail("Moodle auth.php did not return an id_token form", auth)
    # The state cookie is Secure; a browser sends it to http://localhost, Python's cookie jar does not.
    launch = client.post(reply[0], data=reply[2], headers={"Cookie": state_cookie})
    if launch.status_code != 303:
        fail("VivaIQ refused the launch", launch)
    return launch.headers["location"]


def query(url: str) -> Dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


async def end_viva(session_id: str, ticket: str) -> dict:
    async with websockets.connect(f"{WS}/sessions/{session_id}?ticket={ticket}") as ws:
        first = json.loads(await ws.recv())
        assert first["type"] == "session_state", first
        await ws.send(json.dumps({"type": "end_session", "payload": {}}))
        while True:
            msg = json.loads(await ws.recv())
            if msg["type"] == "session_complete":
                return msg["payload"]


def moodle_grade(username: str, cmid: int) -> str:
    sql = f"""
        select gg.finalgrade from mdl_grade_grades gg
        join mdl_grade_items gi on gi.id = gg.itemid
        join mdl_course_modules cm on cm.instance = gi.iteminstance and gi.itemmodule = 'lti'
        join mdl_user u on u.id = gg.userid
        where cm.id = {cmid} and u.username = '{username}'"""
    out = subprocess.run(
        ["docker", "exec", "vivaiq-moodle-db", "psql", "-U", "moodle", "-d", "moodle", "-tAc", sql],
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def main(cmid: int) -> None:
    with httpx.Client(timeout=30) as teacher:
        step("teacher1 signs into Moodle and opens the activity")
        moodle_login(teacher, "teacher1")
        target = lti_launch(teacher, cmid)
        step(f"VivaIQ sent the teacher to {target.split('?')[0]}")
        me = teacher.get(f"{API}/auth/me").json()
        step(f"signed into VivaIQ as {me['email']} ({me['role']})")

        subjects = teacher.get(f"{API}/subjects").json()
        subject = next((s for s in subjects if s["code"] == SUBJECT_CODE), None)
        if subject is None:
            res = teacher.post(
                f"{API}/subjects",
                json={"name": "Moodle sandbox subject", "code": SUBJECT_CODE, "description": "LTI test"},
                headers=CSRF,
            )
            if res.status_code != 201:
                fail("teacher could not create the subject", res)
            subject = res.json()
            step(f"created VivaIQ subject {SUBJECT_CODE}")
        if "/lti/setup" in target:
            res = teacher.post(
                f"{API}/lti/launches/{query(target)['launch']}/subject", json={"subject_id": subject["id"]}, headers=CSRF
            )
            if res.status_code != 200:
                fail("teacher could not attach the subject to the activity", res)
            step("teacher attached the subject to the Moodle activity")

        for username in ("student1", "student2"):
            with httpx.Client(timeout=30) as student:
                step(f"{username} signs into Moodle and opens the activity")
                moodle_login(student, username)
                target = lti_launch(student, cmid)
                q = query(target)
                if q.get("subject") != subject["id"] or "lti_launch" not in q:
                    fail(f"student was sent to {target}")
                me = student.get(f"{API}/auth/me").json()
                step(f"VivaIQ account {me['email']}, register no. {me.get('register_number')}")

                res = student.post(
                    f"{API}/sessions", json={"subject_id": subject["id"], "lti_launch_id": q["lti_launch"]}, headers=CSRF
                )
                if res.status_code != 201 or not res.json().get("lti_resource_link_id"):
                    fail("session was not linked to the Moodle activity", res)
                session_id = res.json()["id"]
                student.post(f"{API}/sessions/{session_id}/consent", json={"recording_consent": True}, headers=CSRF)
                ticket = student.post(f"{API}/sessions/{session_id}/ws-ticket", headers=CSRF).json()["ticket"]
                summary = asyncio.run(end_viva(session_id, ticket))
                if "authenticity" in summary:
                    fail("student received the authenticity analysis")
                step(f"viva {session_id[:8]} started and ended over the WebSocket")

            score = 8.5 if username == "student1" else 6
            res = teacher.post(
                f"{API}/reports/sessions/{session_id}/override",
                json={"new_score": score, "reason": "Moodle sandbox end-to-end check"},
                headers=CSRF,
            )
            if res.status_code != 200:
                fail("teacher override failed", res)
            res = teacher.post(f"{API}/lti/sessions/{session_id}/grade", headers=CSRF)
            body = res.json()
            if res.status_code != 200 or body.get("error"):
                fail("grade was not sent to Moodle", res)
            step(f"teacher set {score}/10 and VivaIQ sent it to Moodle")

            grade = moodle_grade(username, cmid)
            if not grade or abs(float(grade) - score) > 0.01:
                fail(f"Moodle gradebook shows {grade!r} for {username}, expected {score}")
            step(f"Moodle gradebook: {username} = {float(grade):g}/10")

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main(int(sys.argv[1]))
