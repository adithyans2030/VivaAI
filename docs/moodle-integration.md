# Moodle integration (LTI 1.3)

VivaIQ plugs into Moodle as an **External tool** using LTI 1.3. Once set up:

- Students click the viva activity in their Moodle course and land straight in the viva, already signed in. There is no separate VivaIQ password.
- Accounts are created on first launch, from the name, email and ID number Moodle shares.
- Teachers choose which VivaIQ subject (course material) an activity examines.
- Each completed viva's score (out of 10) goes to the activity's column in the Moodle gradebook. Teacher overrides are sent again automatically.

## 1. Deploy VivaIQ on the university domain

Host VivaIQ on a subdomain of the same domain as Moodle, for example `viva.university.edu` next to `lms.university.edu`. Browsers then treat the two as the same site, so sign-in cookies work even when Moodle shows VivaIQ inside a frame. On an unrelated domain, Safari and privacy-focused browsers block those cookies.

VivaIQ must be served over **HTTPS**. Moodle's launch flow needs secure cookies.

## 2. Register VivaIQ in Moodle (Moodle administrator)

*Site administration > Plugins > Activity modules > External tool > Manage tools > configure a tool manually.*

`GET https://<vivaiq-backend>/api/v1/lti/config` returns the exact URLs for your deployment.

| Moodle field | Value |
|---|---|
| Tool name | VivaIQ |
| Tool URL | `https://viva.university.edu/api/v1/lti/launch` |
| LTI version | LTI 1.3 |
| Public key type | Keyset URL |
| Public keyset | `https://viva.university.edu/api/v1/lti/jwks` |
| Initiate login URL | `https://viva.university.edu/api/v1/lti/login` |
| Redirection URI(s) | `https://viva.university.edu/api/v1/lti/launch` |
| Supports Deep Linking (Content-Item Message) | ✔ |
| Content Selection URL | `https://viva.university.edu/api/v1/lti/launch` |
| Default launch container | **New window** (the viva uses the camera, microphone and full screen) |
| *Services:* IMS LTI Assignment and Grade Services | Use this service for grade sync and column management |
| *Privacy:* Share launcher's name with tool | Always |
| *Privacy:* Share launcher's email with tool | **Always** (required: accounts are matched by email) |
| *Privacy:* Accept grades from the tool | Always |

After saving, open the tool's **View configuration details** (the list icon). Moodle shows the **Platform ID**, **Client ID** and **Deployment ID**.

## 3. Configure VivaIQ (server administrator)

In the backend environment:

```env
LTI_ISSUER=https://lms.university.edu        # Moodle "Platform ID"
LTI_CLIENT_ID=<Moodle "Client ID">
LTI_DEPLOYMENT_IDS=<Moodle "Deployment ID">
LTI_TOOL_BASE_URL=https://viva.university.edu # how Moodle reaches the VivaIQ backend
FRONTEND_URL=https://viva.university.edu      # where the VivaIQ web app is served
CORS_ORIGINS=["https://viva.university.edu"]
```

For the frontend container, allow Moodle to show VivaIQ in its "Select content" dialog:

```env
FRAME_ANCESTORS='self' https://lms.university.edu
```

Moodle's login, token and key URLs are derived from `LTI_ISSUER` (`/mod/lti/auth.php`, `/mod/lti/token.php`, `/mod/lti/certs.php`). Override them with `LTI_AUTH_LOGIN_URL`, `LTI_AUTH_TOKEN_URL` and `LTI_PLATFORM_JWKS_URL` only if your Moodle is unusual.

VivaIQ creates its signing key on first use at `DATA_DIR/lti/tool_private_key.pem`. **Keep this file.** It must survive restarts and be shared by every backend instance. If it changes, Moodle rejects grade updates until it reloads the keyset.

## 4. Add a viva to a course (teacher)

1. In the course, turn editing on and use **Add an activity > External tool**. Pick **VivaIQ** as the preconfigured tool, then click **Select content**.
2. VivaIQ opens and lists your subjects. You can also create one there. Pick the subject and click **Add to Moodle**. Moodle creates the activity and a gradebook column out of 10.
3. Upload the course material to that subject in VivaIQ (**Materials**) if you haven't already.

Without "Select content", the first time a teacher opens the activity VivaIQ asks which subject it examines. As another alternative, add the custom parameter `subject_code=CS302` to the activity.

Teachers who open the activity land on that subject's vivas. **Change subject** switches which subject the activity uses.

## How accounts are matched

| Situation | Result |
|---|---|
| Moodle user launched before | Same VivaIQ account (matched by Moodle's user id, even if their email changed) |
| Email already has a VivaIQ account (e.g. a CSV import) | That account is linked; nothing is duplicated |
| New user | Account created: teacher if Moodle says *Instructor* (editing teacher or manager), otherwise student |

- **Existing roles are never changed by Moodle.** A student account stays a student account even if that person is a teacher in some Moodle course. An administrator changes roles in VivaIQ.
- **Register numbers.** VivaIQ takes the register number from the Moodle user's *ID number* field (sent as `lis.person_sourcedid`). An activity custom parameter `register_number=$Person.sourcedId` does the same.
- **No password.** Accounts created from Moodle have no usable VivaIQ password; those users always come in through Moodle.

## Grades

- **When scores are sent.** A viva started from a Moodle activity sends its score when it completes, and again whenever a teacher overrides it.
- **Checking delivery.** The teacher's session page shows whether the score reached Moodle, with **Send again** if it did not.
- **Missing grade column.** If the activity has no grade column, VivaIQ asks Moodle to create one through the line items service.
- **Status and history.** Scores are sent as `FullyGraded` with `activityProgress: Completed`. Moodle keeps the most recent score for each student.
- **Turning it off.** To keep AI scores out of the gradebook until a teacher has reviewed them, set `LTI_SEND_GRADES=false`. Teachers then use **Send to Moodle** on each reviewed viva.

## Troubleshooting

| Message | Cause and fix |
|---|---|
| "Your browser did not keep the launch cookie" | The activity is embedded and the browser blocks the cookie. Set the launch container to **New window**, or host VivaIQ on the same domain as Moodle. |
| "Moodle did not share your email address" | Set *Share launcher's email with tool* to **Always**. |
| "This Moodle deployment is not registered" | `LTI_DEPLOYMENT_IDS` does not contain the deployment id Moodle shows. |
| "launch token is not valid (Invalid audience)" | `LTI_CLIENT_ID` does not match Moodle's Client ID. |
| "Your teacher has not finished setting up this viva" | No subject is chosen yet. A teacher opens the activity once and picks one. |
| Grade "Not sent: … Assignment and Grade Services" | Enable that service in the tool's settings, then click **Send again**. |

## Security notes

- **Launch verification.** VivaIQ checks each launch against Moodle's published keys, plus the issuer, client id, deployment id, expiry, and a single-use state/nonce pair. The state is tied to the browser with a cookie, so one browser cannot complete another browser's launch.
- **Launch links.** A launch link (`lti_launch=…`) works only for the user it was issued to and expires after 8 hours.
- **Setup permissions.** Only a VivaIQ teacher who is also an *Instructor* in the Moodle course can set up an activity, and only with subjects they own.
