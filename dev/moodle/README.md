# Moodle sandbox

A local Moodle for testing the VivaIQ LTI 1.3 integration (single sign-on, activity setup, deep linking, grade sync). Not for production.

## Start

```bash
docker compose -f dev/moodle/docker-compose.yml up -d
# First start installs Moodle (a few minutes). Ready when http://localhost:8080 shows the login page.
docker exec vivaiq-moodle php /opt/vivaiq/setup_lti.php
```

The setup script registers VivaIQ as an external tool and creates a course **CS302 Computer Networks** with these users:

| Moodle user | Password | Role | ID number |
|---|---|---|---|
| `admin` | `Admin#12345` | site admin | |
| `teacher1` | `Sandbox#2026` | editing teacher | |
| `student1` | `Sandbox#2026` | student | 21BCS001 |
| `student2` | `Sandbox#2026` | student | 21BCS002 |

It also adds an activity, **Unit 1 viva (VivaIQ)**, that examines the VivaIQ subject with code `MOODLE101` (custom parameter `subject_code=MOODLE101`). Its last output line is JSON with `issuer`, `client_id` and `deployment_id`.

Git Bash: prefix the `docker exec` with `MSYS_NO_PATHCONV=1` so the path is not rewritten.

## Point VivaIQ at it

In the repository's root `.env`, using the values the setup script printed:

```env
FRONTEND_URL="http://localhost:3000"
LTI_ISSUER="http://localhost:8080"
LTI_CLIENT_ID="<client_id>"
LTI_DEPLOYMENT_IDS="<deployment_id>"
LTI_TOOL_BASE_URL="http://localhost:8000"
```

Restart the backend (`uvicorn app.main:app --port 8000` from `backend/`). `.env` changes are not picked up by a running server.

## Try it in the browser

Use `http://localhost` addresses throughout, not `127.0.0.1`. Browsers accept VivaIQ's secure launch cookie over plain http only on `localhost`.

1. **Teacher:** sign into Moodle as `teacher1`, open *Computer Networks > Unit 1 viva (VivaIQ)*. VivaIQ opens in a new window, signed in as teacher. The first time, choose or create the subject; a subject with code `MOODLE101` is picked up automatically.
2. **Student:** in a private window, sign in as `student1` and open the same activity. VivaIQ opens with the viva ready to start. When it is completed, the score appears in Moodle's gradebook (*Course > Grades*).
3. **Deep linking:** as `teacher1`, *Add an activity > VivaIQ > Select content*. VivaIQ lists the teacher's subjects; *Add to Moodle* creates the activity with a grade column.

## Automated check

With the sandbox and the backend running:

```bash
backend/.venv/Scripts/python dev/moodle/e2e_check.py <activity_cmid>   # from the setup script output (2 on a fresh sandbox)
```

The check signs into Moodle as the teacher and both students, follows the real LTI launch, starts and ends a viva, sets a score, and confirms it in Moodle's gradebook.

## How the networking works

| Who calls | URL | Why |
|---|---|---|
| Browser → Moodle | `http://localhost:8080` | Moodle's `wwwroot` and LTI issuer |
| Browser → VivaIQ | `http://localhost:8000/api/v1/lti/login`, `/launch` | Same site as Moodle (ports don't count), so cookies flow |
| Moodle server → VivaIQ | `http://host.docker.internal:8000/api/v1/lti/jwks` | Inside the container, `localhost` is Moodle itself |
| VivaIQ → Moodle | `http://localhost:8080/mod/lti/certs.php`, `token.php`, AGS | Port 8080 is published on this machine |

The setup script clears Moodle's *cURL blocked hosts* and *allowed ports* so Moodle may call a private address on port 8000. Never do that on a real Moodle.

## Stop / reset

```bash
docker compose -f dev/moodle/docker-compose.yml down      # keep data
docker compose -f dev/moodle/docker-compose.yml down -v   # wipe Moodle completely
```

After a wipe, run the setup script again and update `LTI_CLIENT_ID` (Moodle generates a new one).
