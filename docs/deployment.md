# ThreadLine Deployment Plan

Decisions recorded 2026-12-24. Goal: anyone can run ThreadLine
personally on their laptop with minimal setup, demo it, and put it on
the resume. Three phases; **Phase 1 is the current target.**

## Background: what runs where today

- `backend/services/`, `backend/db/`, `backend/llm/` are plain Python,
  transport-independent. The CLI imports and calls them directly in the
  same process. No HTTP involved.
- `backend/main.py` is a FastAPI skeleton (lifespan + health route, no
  real API routes yet; `backend/api/` is empty). FastAPI turns Python
  functions into HTTP endpoints for a future web frontend.
- `uvicorn` is the web server that would run FastAPI
  (`uvicorn backend.main:app`). It is not needed by the CLI.
- Removing FastAPI/uvicorn would not affect the CLI at all, but they
  stay: Phase 3 reuses the same services behind HTTP with no service
  changes. That is why services are transport-independent.

Current shape: `CLI -> services -> PostgreSQL + Gemini`.

## Phase 1 — Docker Compose (current target)

Anyone with Docker can run the whole setup on their laptop:

```bash
git clone <repo> && cd threadline
docker compose up -d            # PostgreSQL, schema auto-applied
docker compose run threadline   # opens the TUI
```

### How it works

- `docker-compose.yml` defines two services:
  - `postgres`: official PostgreSQL image, named volume so
    conversations survive restarts, schema SQL mounted into the
    image's init folder so it is applied automatically on first boot.
  - `threadline`: app image built from a `Dockerfile`
    (Python + `requirements.txt` + code), entrypoint
    `python -m backend.cli`, interactive terminal attached
    (stdin/TTY) so the TUI works inside the container.
- The app reaches PostgreSQL by compose service name; the user never
  configures a database URL by hand.
- Optional later: a tiny install script/alias so the second command
  becomes just `threadline`.

### API key handling (first-run wizard)

Standard CLI pattern (Claude Code style), adapted for self-hosting:

1. First run asks the user to paste their Gemini API key.
2. The key is saved in a config volume (survives container restarts),
   never asked again.
3. `/settings` inside the app can view/change the key and model.
4. `GEMINI_API_KEY` environment variable is still supported as an
   override for developers/CI.
5. **No key never locks the user out.** The app opens, old
   conversations are readable, and only sending is blocked with a
   clear warning (`No API key. Run /settings to add one.`), matching
   the existing stub-mode boot behaviour.

### Caveats

- User needs Docker installed.
- First build downloads images and takes a few minutes.
- Data lives in a Docker volume on the user's machine; deleting the
  volume deletes conversations.

### Phase 1 checklist

- [ ] Chat wiring works end to end (CLI -> chat service -> Gemini).
- [ ] `Dockerfile` for the app image.
- [ ] `docker-compose.yml` (postgres + threadline, volumes, env).
- [ ] Schema auto-apply on first boot, verified on a clean volume.
- [ ] First-run API-key wizard + `/settings`.
- [ ] README quickstart: the two commands above, screenshots/GIF.
- [ ] Demo recording for resume/portfolio.

## Phase 2 — pipx/PyPI (only if the DB problem is solved)

```bash
pipx install threadline
threadline
```

Packaging (`pyproject.toml`, console entry point) is easy; PostgreSQL
is the problem. If the user still needs Docker Compose just for the
database, Phase 2 is double work and not worth it. It only makes sense
with an embedded local database mode (e.g. SQLite) so there is no
Docker at all. That is a separate decision for later.

## Phase 3 — Hosted, multi-user (Claude model)

- Server runs FastAPI under uvicorn + PostgreSQL + the Gemini key.
- User installs only the TUI, logs in, and chats; no Docker, no key.
- Requires: auth, per-user data isolation, per-user quota/cost
  management, deployment/hosting. The same transport-independent
  services are reused behind HTTP/SSE.
- Only when there are real users; not now.

## Reference: how Claude Code ships

1. Install script downloads one native binary onto PATH.
2. First run: login via browser (subscription) or paste API key.
3. Credentials/settings saved in `~/.claude/`; never asked again.
4. No local database; intelligence is server-side, the local binary
   runs the TUI and tools.
5. Messages stream to the provider API over HTTPS; quota and billing
   are handled by the account.
6. Auto-updates in the background.

ThreadLine differs because it is self-hosted: the user brings Docker
and their own Gemini key. First-run key prompt + local database is the
standard pattern for self-hosted tools.
