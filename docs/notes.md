# ScreenPilot: Development Notes

Running log of what was built, the exact commands used, the results, and the problems met.
Use this as raw material for the project report.

## Environment

| Item | Value |
|---|---|
| OS | Windows, PowerShell, VS Code |
| Python | 3.10.11 |
| Git | 2.50.1.windows.1 |
| OpenCode | 1.18.29 (default model: big-pickle, free) |
| Repo folder | `C:\Ammu\Projects\s3` |
| GitHub | https://github.com/Sana-17-Cipher/S3 (branch `main`) |

Repo layout:

```
s3/
  backend/        FastAPI relay (phone <-> laptop)
  laptop-agent/   Python service that runs OpenCode on the laptop
  web/            phone/web UI (later)
  ml/             benchmark + ML model (later)
  docs/           notes and design
```

---

## Task 1: Repository and folders

```powershell
cd C:\Ammu\Projects\s3
git init
git add .
git commit -m "folders created"
```

**Problem:** `git commit` said "nothing to commit".
**Cause:** Git does not track empty folders.
**Fix:** add an empty placeholder file in each folder.

```powershell
ni backend\.gitkeep, docs\.gitkeep, laptop-agent\.gitkeep, ml\.gitkeep, web\.gitkeep
git add .
git commit -m "folders created"
```

`.gitignore` (repo root) keeps generated files out of Git:

```
.venv/
__pycache__/
*.pyc
.env
```

---

## Task 2: Running OpenCode by hand (headless)

**Goal:** prove an AI coding agent can be driven from the command line, without its UI.

```powershell
mkdir C:\sandbox\test1
cd C:\sandbox\test1
opencode run --help
opencode run "create a file hello.py that prints hello"
python hello.py
opencode run --format json "create a file bye.py that prints bye"
```

**Result:** `hello.py` was created and printed `hello`.

**Useful options found in `opencode run --help`:**

| Option | Purpose | Used for |
|---|---|---|
| `--format json` | one raw JSON event per line | live streaming to the phone |
| `-m provider/model` | choose the model | model recommendation / benchmarks |
| `-s <id>` / `--continue` | continue an earlier session | "continue session" from phone |
| `--dir` | working directory | restricting agents to project folders |
| `--auto` | auto-approve permissions (dangerous) | deliberately NOT used; approval gate will replace it |

**JSON event types observed:**

| Event `type` | Meaning | Key fields |
|---|---|---|
| `step_start` | agent begins a step | `sessionID` |
| `tool_use` | agent used a tool (e.g. write a file) | `part.tool`, `part.state.title`, `part.state.status` |
| `text` | agent's message | `part.text` |
| `step_finish` | step done | `part.tokens.total`, `part.cost` |

**Key finding:** every run reports tokens, cost and timestamps. These are the raw metrics needed for the benchmark and ML module, with no extra measuring needed.

---

## Task 3: Spike script (`laptop-agent/spike.py`)

**Goal:** prove Python can start OpenCode, read its output live, and measure the run.

**Method:**
- `subprocess.Popen` starts OpenCode with `--format json`.
- `for line in proc.stdout` reads each line the moment it is printed.
- `json.loads` turns each line into a dictionary; relevant events are printed.
- Tokens and cost are summed from `step_finish` events; time is measured with `time.time()`.

```powershell
cd C:\Ammu\Projects\s3\laptop-agent
python spike.py "create a file hi.py that prints hi"
```

**Result:**

```
[tool] write -> sandbox\test1\hi.py (completed)
[agent] Created `hi.py`.
Session ID : ses_dc888c905ffeJxmOICK4ICV9ya
Time taken : 15.6 seconds
Tokens     : 14676
Cost       : 0.0
Exit code  : 0
```

**Conclusion:** the riskiest technical piece (driving an agent from Python and streaming its output) works.

---

## Task 4: Backend relay (`backend/main.py`)

**Goal:** a middleman server so the phone and laptop never connect directly.

**Why WebSockets:** a WebSocket is a connection that stays open, so either side can send at any time (needed for live logs). A normal HTTP request gives one answer per request.

**Why the laptop connects outward:** no router ports need opening, and it works behind home Wi-Fi.

**Setup:**

```powershell
cd C:\Ammu\Projects\s3\backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install fastapi "uvicorn[standard]" websockets
pip freeze > requirements.txt
```

**Run:**

```powershell
uvicorn main:app --reload
```

**Design:**
- `rooms` dictionary: one room per laptop (`device_id`) holding the laptop connection and its phone connections.
- `/ws/laptop/{device_id}`: laptop connects here. Everything it sends is forwarded to all phones in the room. When it connects or disconnects, phones receive `device.status`.
- `/ws/phone/{device_id}`: phone connects here. It immediately receives the laptop's online/offline status. Everything it sends is forwarded to the laptop; if the laptop is offline the phone gets an `error`.
- `/health`: returns `{"status": "ok"}`.

**Testing without real clients** (`backend/manual_tests/`): `fake_laptop.py` and `fake_phone.py` pretend to be each side. Three terminals: server, fake laptop, fake phone.

**Result:** the fake phone received `device.status`, `task.status`, `task.event`, `task.finished`, and the fake laptop received `task.start`. Relay confirmed.

**Problems and fixes:**

| Problem | Cause | Fix |
|---|---|---|
| `Permission denied ... python.exe` | ran `python -m venv .venv` again while the venv was in use | create the venv once; in new terminals only run `.venv\Scripts\Activate.ps1` |
| Pylance "Import fastapi could not be resolved" | VS Code used the wrong Python | `Ctrl+Shift+P` > Python: Select Interpreter > choose `backend\.venv` |
| PowerShell blocks activation script | execution policy | `Set-ExecutionPolicy -Scope Process Bypass` |

---

## Task 5: Real laptop agent (`laptop-agent/agent.py`)

**Goal:** connect the spike (runs OpenCode) to the relay, so a message from the phone side makes OpenCode run on the laptop.

**Setup (separate venv):**

```powershell
cd C:\Ammu\Projects\s3\laptop-agent
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install websockets
pip freeze > requirements.txt
python agent.py
```

**Behaviour:**
1. Connects to `ws://localhost:8000/ws/laptop/dev1`.
2. On `task.start`, looks up the project name in `ALLOWED_PROJECTS`.
3. Starts OpenCode (`run --format json`) inside that folder using `asyncio.create_subprocess_exec`, so the connection stays responsive while the agent works.
4. Forwards each tool use and agent message as `task.event`; sums tokens and cost.
5. Sends `task.finished` with status, session id, seconds, tokens and cost.
6. If the connection drops, retries every 3 seconds.

**Security rule 1: folder allow-list.** The phone sends a project *name* (`"sandbox"`), never a raw path. The laptop maps names to approved folders. Unknown names are rejected.

```python
ALLOWED_PROJECTS = {"sandbox": r"C:\sandbox\test1"}
```

**Test 1: allowed project** (task `t2`, project `sandbox`):

```
task.status   running
task.event    tool: write -> sandbox\test1\from_phone.py
task.event    text: Done.
task.finished completed | 10.0 s | 16209 tokens | cost 0.0
```

`from_phone.py` was created on the laptop by a message sent through the relay.

**Test 2: blocked project** (project `windows`):

```
task.finished failed | error: Project not allowed
```

The agent never started. Folder restriction confirmed.

**Observation:** during testing the agent printed "Disconnected. Retrying in 3 seconds..." and then reconnected by itself. The cause was uvicorn `--reload` restarting the server after a file was saved. This confirms automatic reconnection works.

---

## Message protocol (current)

| Direction | `type` | Fields |
|---|---|---|
| Phone -> Laptop | `task.start` | `task_id`, `project`, `prompt` |
| Laptop -> Phone | `device.status` (from backend) | `device_id`, `online` |
| Laptop -> Phone | `task.status` | `task_id`, `status` |
| Laptop -> Phone | `task.event` | `task_id`, `kind` (`tool` or `text`), `text` |
| Laptop -> Phone | `task.finished` | `task_id`, `status`, `session_id`, `seconds`, `tokens`, `cost`, `error` |
| Backend -> Phone | `error` | `message` |

---

## Decisions log

| Decision | Reason |
|---|---|
| Support OpenCode only (not many agents) | keeps scope realistic for a solo project; different models still allow agent/model recommendation |
| Laptop connects outward to the backend | no open ports, works behind home Wi-Fi |
| Backend hosted online for the final demo | phone can connect from anywhere |
| Build and test on localhost first, then deploy | easier to debug |
| Phone sends project names, not paths | prevents the phone from targeting arbitrary folders |
| Do not use OpenCode `--auto` | would auto-approve dangerous actions; approval gate planned instead |
| Reference T3 Code source for how agents are driven | saves time; credit it in the report |

## Metrics available for the ML benchmark

Per run we already capture: success/failure (exit code), time in seconds, total tokens, cost, session id. Still to add: model name and task category.

## Commit history

| Commit | Message |
|---|---|
| (early) | folders created |
| (early) | spike works: stream opencode json events |
| (early) | backend: websocket relay between phone and laptop |
| `24c1d6c` | laptop agent: run opencode tasks received over websocket |


## Task 6: Simple phone web page (`backend/static/index.html`)

Single HTML page served by the backend at `/`. Opens a WebSocket to `/ws/phone/dev1`, shows laptop online/offline badge, sends `task.start`, and prints status, tool and agent events and the final summary. Auto-reconnects every 3 s.

main.py changes: added `Path` and `FileResponse` imports and a `GET /` route returning the page.
Run: `uvicorn main:app --reload --host 0.0.0.0` (the host option lets a phone on the same Wi-Fi connect).

Results (screenshots saved): "create a file" -> 21.7 s, 8065 tokens; "can u talk" -> 20.5 s, 8024 tokens.

Findings:
- Each task starts a new OpenCode session, so the agent has no memory of earlier tasks. Continue-session (`-s <session_id>`) planned.
- The agent can reply with a question; the task is marked "completed". A new state `awaiting_input` is needed.
- Token use is ~8000 even for trivial prompts (fixed overhead), so benchmarks must compare models on identical tasks.

## Task 7a: Shared access token (security before going online)

Problem: once hosted online, anyone who finds the server address could connect as a phone and send prompts to the laptop.

Fix: both WebSocket endpoints now require `?token=...`, compared with `hmac.compare_digest` against the `SCREENPILOT_TOKEN` environment variable. If the variable is unset, everyone is rejected. Connections without a valid token are closed before being accepted (HTTP 403).
- backend/main.py: `ACCESS_TOKEN`, `token_ok()`, check at the start of `laptop_socket` and `phone_socket`
- laptop-agent/agent.py: reads `SCREENPILOT_URL` and `SCREENPILOT_TOKEN` from the environment; catches all `WebSocketException` so it keeps retrying
- web page: asks for the token once (stored in browser localStorage); clears it if rejected
- Token generated with: `python -c "import secrets; print(secrets.token_hex(16))"`. Never committed to Git.

Tests (screenshots saved):
- Agent with wrong/missing token: "server rejected WebSocket connection: HTTP 403", retries every 3 s without crashing.
- Page with correct token: laptop online; "2+2" -> 4 in 12.2 s, 8016 tokens.

Note: a shared token is a temporary measure. Phase 2 replaces it with real login (Supabase) and device pairing codes.

## Task 7b: Deployed backend to Render (free tier)

URL: https://screenpilot-backend.onrender.com (deployed from GitHub commit 1db66ff, branch main)

Settings:
- Service type: Web Service, Language Python 3, Instance: Free
- Root Directory: `backend`
- Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Environment variables: `SCREENPILOT_TOKEN` (secret, set only in the dashboard), `PYTHON_VERSION=3.10.11`

Result: deploy succeeded in 44 s. `/health` returns {"status":"ok"}; `/` serves the phone page (laptop shown offline until the agent connects). Screenshots saved.

Limitation: free instances spin down when idle and can delay the first request by 50 s or more (shown in the Render dashboard).
Auto-deploy: pushing to `main` redeploys the service.

## Task 7c: End-to-end test over the internet

Agent started with `SCREENPILOT_URL=wss://screenpilot-backend.onrender.com` and the token in the environment. Browser on the laptop and a phone both loaded the hosted page, showed "Laptop online", and ran tasks.
- Laptop browser: "create a file online_test.py that prints online" -> 11.7 s, 16221 tokens.
- Phone: "Create a word doc saying hello" -> 32.6 s, 24916 tokens; hello.docx created in the sandbox folder.

Finding: the agent ran a PowerShell command through its bash tool, so it is NOT limited to the project folder. Needs the approval gate (Phase 3).
Still to test: behaviour after the free server sleeps (20-minute idle test).

## Task 2a: Supabase project and tables (Phase 2)

**Goal:** a real database and login system to replace the temporary shared token.

**Setup:** created a Supabase project `screenpilot` (Free plan, region South Asia / Mumbai) from supabase.com, signed in with GitHub. Database password saved outside the repo.

**Tables** (created in SQL Editor):

| Table | Purpose | Key columns |
|---|---|---|
| `devices` | one row per laptop | `id` (uuid), `user_id`, `name`, `last_seen_at` |
| `tasks` | one row per task from the phone; also ML benchmark data | `id` (text, same as phone `task_id`), `user_id`, `device_id`, `project`, `prompt`, `status`, `session_id`, `seconds`, `tokens`, `cost`, `error`, `finished_at` |
| `task_events` | live log lines of a task | `id`, `task_id`, `kind` (tool/text), `text` |

**Security:** Row Level Security (RLS) enabled on all three tables. With no policies yet, the `anon` key can read nothing. Per-user policies are added in Task 2c.

**Keys:** Project URL and `anon` key are for the web page; the `service_role` key bypasses RLS and is for the backend only. None are committed to Git.

**Design choices:**
- `tasks.id` is text so it matches the existing `task_id` in the message protocol (no protocol change).
- `user_id` references `auth.users` (Supabase's login table), so deleting a user deletes their data.
- Pairing-code columns and the `awaiting_input` status will be added when those tasks are reached.

**Risks noted:** free projects pause after 1 week of inactivity (open the dashboard weekly, wake before demos); a leaked `service_role` key gives full database access.

## Task 2a: Supabase project and tables (Phase 2)

**Goal:** a real database and login system to replace the temporary shared token.

**Setup:** created a Supabase project `screenpilot` (Free plan, region South Asia / Mumbai) from supabase.com, signed in with GitHub. Database password saved outside the repo.

**Tables** (created in SQL Editor):

| Table | Purpose | Key columns |
|---|---|---|
| `devices` | one row per laptop | `id` (uuid), `user_id`, `name`, `last_seen_at` |
| `tasks` | one row per task from the phone; also ML benchmark data | `id` (text, same as phone `task_id`), `user_id`, `device_id`, `project`, `prompt`, `status`, `session_id`, `seconds`, `tokens`, `cost`, `error`, `finished_at` |
| `task_events` | live log lines of a task | `id`, `task_id`, `kind` (tool/text), `text` |

**Verification:** Table Editor shows all three tables (screenshot saved). Row Level Security (RLS) is enabled on all three; with no policies yet, the publishable key can read nothing. Per-user policies are added in Task 2c.

**Keys:** the dashboard uses the new key system. The Project URL and publishable key (`sb_publishable_...`) are for the web page. The secret key (`sb_secret_...`) bypasses RLS and is for the backend only. None are committed to Git. Legacy anon/service_role keys retire in early 2027, so the new keys are used from the start.

**Design choices:**
- `tasks.id` is text so it matches the existing `task_id` in the message protocol (no protocol change).
- `user_id` references `auth.users` (Supabase's login table), so deleting a user deletes their data.
- Pairing-code columns and the `awaiting_input` status will be added when those tasks are reached.

**Risks noted:** free projects pause after 1 week of inactivity (open the dashboard weekly, wake before demos); a leaked secret key gives full database access.

**Problems and fixes:** none.

## Task 2b: Login with Google (Phase 2)

**Goal:** replace "anyone with the shared token" with real user identity.

**Decision:** Google sign-in first (Google verifies the email, so no fake accounts and no email sender to set up). Email + password with OTP verification is parked for later.

**Setup:**
- Supabase: Authentication > URL Configuration. Site URL set to the Render address; Redirect URLs added for `http://localhost:8000/**`, `http://127.0.0.1:8000/**` and the Render address.
- Google Cloud: project `screenpilot`, OAuth consent screen (External, Testing mode, my Google accounts added as Test users), OAuth client (Web application) whose redirect URI is the Supabase callback URL.
- Supabase: Authentication > Sign In / Providers > Google enabled with the Client ID and secret (kept outside the repo).
- `backend/static/index.html`: loads supabase-js, shows a login card, and opens the WebSocket only after sign-in. Uses the publishable key (safe in the browser). Variable named `sb` because the library already defines a global `supabase`.

**Results:** login card shown when logged out; Google sign-in works; user row appears in Authentication > Users (screenshots saved); email and Sign out button shown on both localhost and the Render URL.

**Problems and fixes:**

| Problem | Cause | Fix |
|---|---|---|
| Render still showed the old page after `git push` | Render had not auto-deployed the new commit (still on `1db66ff`) | Manual Deploy > Deploy latest commit; checked Settings > Auto-Deploy |

**Limitations noted:**
- Login only controls who sees the page; the backend still trusted the shared token (fixed in 2c).
- Google app is in Testing mode: only listed test users can sign in. Publish the app before the demo if other people need access.
- Google blocks sign-in inside in-app browsers (WhatsApp, Instagram); open the link in Chrome or Safari.

## Task 2c: Backend verifies login (Phase 2)

**Goal:** the phone side is accepted only with a valid Google login, not the shared token.

**Design:**
- Page sends its Supabase access token (a JWT) as the first WebSocket message `{"type":"auth","jwt":...}`, not in the URL, because Render logs URLs.
- Backend `jwt_allowed()` calls Supabase `GET /auth/v1/user` with the publishable key and the user's token, then requires a confirmed email that is in `ALLOWED_EMAILS` (temporary allow-list until pairing codes).
- First message must arrive within 10 s; otherwise the connection is closed with code 1008. The page treats 1008 as "rejected" and does not retry.
- The laptop agent still uses the shared token (changed in 2d).

**Environment variables (Render + local):** `SUPABASE_URL`, `SUPABASE_KEY` (publishable key), `ALLOWED_EMAILS` (comma-separated). New dependency: `httpx`.

**Results:** (add screenshots) logged-in user connects and runs a task; account not on the allow-list is rejected.

**Problems and fixes:**

| Problem | Cause | Fix |
|---|---|---|
| `SUPABASE_URL` set to the dashboard address | copied the browser address bar | use `https://<project-ref>.supabase.co` |
| Shared token visible in Render logs | token was in the WebSocket URL | phone no longer uses it; laptop still does until 2d; rotate before the demo |

**Limitations:** login is checked only when the connection opens; the allow-list is a stopgap; the shared token remains for the laptop until pairing codes.

## Task 2d Step 2: Pairing endpoints (Phase 2)

**Goal:** let a laptop obtain its own identity (device_id + secret) instead of the shared token.

**Design:**
- `POST /api/pair/start` (JWT in Authorization header, allow-listed user only) returns a 6-digit code, valid 10 minutes, held in memory, one active code per user.
- `POST /api/pair/claim` (no login; the code is the proof) consumes the code, inserts a `devices` row via the Supabase REST API using the secret key, and returns `device_id` and a random secret once.
- Only the SHA-256 hash of the secret is stored. The secret is 256-bit random, so a fast hash is sufficient (no need for bcrypt as with passwords).
- Brute-force protection: codes are single use; after 10 wrong codes in 60 s, all claims get HTTP 429 for the rest of the window.

**Environment variable:** `SUPABASE_SECRET_KEY` (Render + local only, never Git).

**Results:** (add screenshots: code returned, claim returned device_id, new row in devices, second claim rejected)

**Limitations:** codes lost on server restart; global (not per-IP) lockout; laptop WebSocket still uses the shared token until Step 3.

## Task 2d Step 3: Laptop logs in with its device secret (Phase 2)

**Goal:** laptop identifies itself with its own device_id + secret, not the shared token.

**Design:**
- `python agent.py pair` asks for the 6-digit code, calls `POST /api/pair/claim`, and saves `device_id` + `secret` in `~/.screenpilot/device.json` (outside the repo, so it cannot be committed).
- On start, the agent connects to `/ws/laptop/{device_id}` and sends `{"type":"auth","secret":...}` as the first message (not in the URL, because Render logs URLs).
- Backend `device_secret_ok()` checks the device_id is a valid UUID, reads `secret_hash` from the `devices` table with the secret key, hashes the given secret with SHA-256 and compares with `hmac.compare_digest`. On success it replies `auth.ok`; otherwise it closes with code 1008.
- The agent stops retrying on 1008 and asks the user to pair again.
- The shared token still works as a legacy path until Step 5.

**Results:** (add screenshots: pairing, auth.ok, wrong-secret rejection)

**Limitations:** secret stored as plain text in the user's home folder; no ownership check for phones yet; auth checked only at connect time.