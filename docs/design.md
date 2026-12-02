# ScreenPilot Design (v1)

## 1. Components
- Phone/Web app (Next.js) -> Backend (FastAPI) <- Laptop service (Python)
- The laptop connects OUTWARD to the backend, so no ports need opening.

## 2. Task states
queued -> running -> completed
                  -> failed
                  -> cancelled
running -> awaiting_approval -> running (approved)
                             -> cancelled (denied)

| State             | Meaning                                        |
|-------------------|------------------------------------------------|
| queued            | Task created, waiting for the laptop to pick up |
| running           | Agent is working                               |
| awaiting_approval | Paused, waiting for the user to approve        |
| completed         | Finished successfully                          |
| failed            | Agent crashed or returned an error             |
| cancelled         | User stopped it, or denied approval            |

(Later addition: a "planning" state before running, for the Generative AI plan.)

## 3. Messages (all JSON)

### Phone -> Backend -> Laptop
{ "type": "task.start",  "task_id": "...", "prompt": "...", "project": "...", "model": "..." }
{ "type": "task.cancel", "task_id": "..." }
{ "type": "approval.response", "task_id": "...", "approved": true }

### Laptop -> Backend -> Phone
{ "type": "device.hello",   "device_id": "..." }
{ "type": "task.status",    "task_id": "...", "status": "running" }
{ "type": "task.event",     "task_id": "...", "kind": "tool|text", "text": "..." }
{ "type": "approval.request","task_id": "...", "action": "delete file x" }
{ "type": "task.finished",  "task_id": "...", "status": "completed",
  "seconds": 15.6, "tokens": 14676, "cost": 0.0 }

## 4. Rules
- Only the backend changes a task's status in the database.
- Agents may only run inside registered project folders.
- Sensitive actions (delete, git push, install) always need approval.