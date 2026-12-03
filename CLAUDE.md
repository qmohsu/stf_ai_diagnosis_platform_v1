# STF AI Diagnosis Platform — Project Rules

## Project Overview

Phase 1 local-first pilot for AI-assisted vehicle diagnosis.

- **Stack**: FastAPI + Pydantic backend (`diagnostic_api/`), pgvector (PostgreSQL) vector store, Ollama/vLLM local LLM, Docker Compose infrastructure
- **Author field**: Li-Ta Hsu
- **Runtime**: No public internet access. All services run locally (127.0.0.1 only)

## Privacy & Data Boundaries (Non-Negotiable)

- NEVER send raw sensor data to the LLM (no vibration waveforms, audio frames, video frames, full GNSS tracks)
- LLM context may contain ONLY summaries, risk scores, and text snippets
- All raw sensor data stays in the backend; only derived features and summaries are LLM-safe

### Vehicle identifier policy (APP-54, current internal-development stage)

- Raw VINs (17-char ISO 3779) **may** be used as `vehicle_id` end-to-end in the backend, including in DB columns, on-disk files, structured logs, and LLM context.  This is a deliberate relaxation of the earlier "no raw VINs ever" rule, justified by the experimental-vehicles / pre-customer stage and the need for stable per-vehicle traceability across pipeline refactors.
- The `pseudonymise_vin()` helper in `obd_agent/log_parser.py` is **dormant** on the upload hot path but retained for the corpus-export redactor.
- **Raw VINs MUST NOT leave the backend to external recipients** without first being pseudonymised.  Any data export, paper artefact, partner demo, or public release goes through `diagnostic_api/scripts/export_anonymised_corpus.py` (or equivalent) so every raw VIN is replaced with its `V-{8-hex}` pseudonym.
- Test fixtures and committed examples in this repo should still use **fake** VINs (e.g. the existing `JHMGK5831HX000000` / `1HGCM82633A123456`) — the policy is "raw VINs in our backend storage are fine"; "raw VINs in the public Git history" is a separate concern and the answer remains no.

## Python Coding Standards (Google Style)

Follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html).

**Naming**:
- `lower_with_under` for functions, methods, variables, modules
- `CapWords` for classes
- `UPPER_WITH_UNDER` for constants
- Leading underscore `_` for private attributes/methods

**Formatting**:
- 4 spaces indentation, no tabs
- Line length <= 80 characters
- 2 blank lines between top-level definitions, 1 between methods

**Imports**:
- Absolute imports only (no `from module import *`)
- Group in order: stdlib, third-party, local — separated by blank lines, alphabetical within groups

**Type Hints**:
- Mandatory for all function parameters and return values
- Use `typing` module for complex types
- All Pydantic models must have explicit type annotations

**Docstrings** (Google style, mandatory for all public functions/classes):
```python
def diagnose_vehicle(vehicle_id: str, time_range: dict) -> dict:
    """Retrieves diagnostic summary for a specific vehicle.

    Args:
        vehicle_id: Pseudonymous vehicle identifier (e.g., 'V12345').
        time_range: Dict with 'start' and 'end' ISO timestamp strings.

    Returns:
        Dict containing subsystem_risk, predicted_faults, confidence,
        key_evidence, and limitations fields per JSON schema v1.0.

    Raises:
        ValueError: If vehicle_id format is invalid.
        DataMissingError: If no sensor data exists for time_range.
    """
```

**Error Handling**:
- Use specific exception types, never bare `except:`
- Use `with` statements for all file/resource handling
- Define custom exceptions for domain errors: `DataMissingError`, `SchemaValidationError`, `CitationMissingError`
- Log errors with context (vehicle_id, timestamp, error type)
- Never allow silent failures

## Schema & Validation

- Use Pydantic models for all API input/output validation
- All data exchange between diagnostic_api, LLM, and UI must adhere to JSON schema v1.0
- When producing expert output, return JSON only (no markdown)
- Recommendations must include citations (`doc_id#section`) or explicitly indicate `NO_SOURCE`
- If schema validation fails, repair and retry once; do not loop

## Testing Standards

- Framework: pytest
- Tests live under `diagnostic_api/tests/` mirroring source structure
- Descriptive names: `test_diagnostic_api_returns_valid_json`
- Every test function must have a docstring explaining intent
- Arrange / Act / Assert pattern
- No external network calls in unit tests
- Validate: schema correctness, error handling

## Repo Structure

```
diagnostic_api/   # FastAPI backend
  app/rag/        # RAG ingestion, chunking, retrieval
  app/            # API endpoints, models
  tests/          # Unit/integration tests
infra/            # Docker Compose, env configs, scripts
docs/             # Architecture docs, setup guides
obd_agent/        # OBD-II edge agent
```

## RAG & Citation Logic

- Every text chunk must retain source metadata (`doc_id`, `section_anchor`)
- Fail gracefully or flag a warning if LLM output lacks a valid citation
- All retrieved chunks must include traceable references

## OBD Pipeline Rules

- OBD streams go through a two-pass reduction before reaching the LLM:
  1. **Subsystem mapping**: DTC family + symptoms → candidate PIDs (10-25)
  2. **Ranking**: Compute features (robust z-score, trend, volatility), keep Top-K (K=15) only
- Evidence Pack is a strictly validated Pydantic model — no raw arrays, no per-sample data
- Every selected signal must include a `why_selected` string from deterministic rules
- If baseline is missing, fall back to window-only scoring and add a `limitations[]` entry
- Mode 06 failures rank above ordinary PID anomalies when aligned with suspected subsystem

## Infrastructure & DevOps

- Local-only deployment (bind ports to 127.0.0.1)
- Pin all versions in Docker Compose and configs (no `latest`)
- Use dedicated internal Docker network for app-to-app traffic
- Only Nginx handles ingress; do not expose Postgres/diagnostic_api to LAN
- Named Docker volumes for persistence (Postgres, Ollama)

## Structured Logging

- All workflow nodes and API endpoints must include structured logging
- Log: `user_input`, `retrieved_chunks` (with doc_id), `tool_outputs`, `final_response_json`
- Log to persistent file or database, not just console
- Use structlog with JSON formatting
- Never log secrets or PII

## Change Discipline

- Never commit secrets — use `.env.example` and gitignore real `.env`
- Prefer deterministic, testable behavior; fail safe when inputs are missing

## Documentation Update Rule (Mandatory — Pre-Commit Gate)

**Before EVERY commit**, you MUST check whether the changes require documentation updates. There are two doc sets — route to the correct one:

### Doc routing: V1 vs V2

**V1 docs** (`docs/design_doc.md` + `docs/dev_plan.md`, ticket prefix `APP‑XX`):
- Shared infrastructure: Docker, Postgres, Ollama, Nginx, networking
- Auth (JWT, users, session isolation)
- RAG pipeline (ingestion, embedding, retrieval, PDF parsing, chunking)
- OBD agent (anomaly detection, clue generation, statistics, format normalization)
- V1 one-shot diagnosis endpoints (`/diagnose`, `/diagnose/premium`)
- Feedback, audio recording, session dashboard
- Model fine-tuning / LoRA / Phase 1.5 / Phase 2
- Deployment (PolyU server, Cloudflare Tunnel)

**V2 docs** (`docs/v2_design_doc.md` + `docs/v2_dev_plan.md`, ticket prefix `HARNESS‑XX`):
- Harness loop (agent loop, ReAct cycle)
- Tool registry and tool wrappers (`harness/`, `harness_tools/`)
- Session event log (`HarnessEventLog`)
- Context management (token budget, compaction)
- Agent diagnosis endpoint (`/diagnose/agent`)
- Graduated autonomy router (tier classification)
- Frontend agent visualization (tool-call cards, iteration counter)
- Sub-agents, skill loading, background tasks (future)

**V3 docs** (`docs/v3_design_doc.md` + `docs/v3_dev_plan.md`, ticket
prefix `PROD‑XX`) — the productized client version (design doc finalized
2026-09-01, dev plan v1.0 finalized 2026-09-08, both via Lavish decision
boards; V1/V2 will eventually be deprecated in its favor):
- V3 backend (Pydantic AI runtime, tools copied from V2, invite-code
  auth, task queue), V3 frontend (Next.js 15 + shadcn/ui), V3
  independent database (vehicles/conversations/messages/reports/
  audit_events schema), vehicle-anchored interaction (Stage 1–4)
- Update the relevant section and add a changelog entry; bump version
  and date in document control. Decision provenance archives live in
  `.lavish/` (local, not committed).
- **Diagram sync rule (mandatory)**: any V3 doc change that alters the
  architecture must update
  `docs/diagrams/stf_v3_final_architecture.excalidraw` **and** its
  `_preview.svg` in the SAME commit, noting "图已同步" in the
  changelog. The diagram is the user's command-and-review view — doc
  and diagram must never diverge. Regenerate the preview with
  `python docs/diagrams/render_excalidraw.py <in.excalidraw> <out.svg>`
  (never hand-edit the SVG).
- `docs/v3_dev_plan.md`: update the ticket (PROD‑XX) status/acceptance,
  §4 "暂缓事项与回头条件" if scope moves, and add a changelog entry.

**Both doc sets (V1/V2)** — update both if the change touches:
- `models_db.py` (shared DB models)
- `config.py` (shared configuration)
- `main.py` (router registration)
- Any module imported by both V1 endpoints and V2 harness tools

### What to update

- `docs/dev_plan.md` — Add/update the relevant ticket (APP‑XX), update scope (§1.1) if needed, update critical path (§2.2) if dependencies change, and add a changelog entry.
- `docs/design_doc.md` — Update architecture descriptions (§7.1 components, §8.3.7 endpoints/tables), update "New in this revision" field, bump version and date in document control.
- `docs/v2_dev_plan.md` — Add/update the relevant ticket (HARNESS‑XX), update scope (§1.1) if needed, and add a changelog entry.
- `docs/v2_design_doc.md` — Update the relevant section, bump version and date in document control, update "New in this revision" field.

### Pre-commit checklist

(run mentally before every `git commit`):
1. Does this commit add/change a feature, endpoint, config, or architecture? → Use routing table above to determine which docs to update.
2. Does this commit fix a bug that was introduced in the current session? → Doc update optional (fold into the parent feature's doc entry).
3. Is this a pure typo/formatting/comment-only change? → No doc update needed.

If in doubt, update the docs. A commit that changes system behavior without updating docs is incomplete. Include the doc updates **in the same commit** as the code change — not in a follow-up commit.

## Post-Implementation Verification (Mandatory)

After implementing something new (a feature, endpoint, or bug fix that is observable in the running app), do NOT stop at "code written + unit tests pass". Carry it through this loop before declaring it done, then hand the merge decision to the user:

1. **Open a PR.** Commit on a feature branch (never `main`; branch from clean `main` before the first commit), push, and open a PR referencing the issue. Doc updates ride in the same commit (per the Documentation Update Rule above).
2. **Deploy the *branch* on the PolyU server.** Run the Server Deployment procedure below, but check out the feature branch instead of pulling `main` in step 3:
   ```
   ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1 && git fetch origin && git checkout <branch> && git pull origin <branch>"
   ```
   Then do the rebuild → force-recreate → Alembic → restart → health-check → LLM warm-up steps exactly as written. Note the current branch/commit first so you can restore it afterward.
3. **Test end-to-end with the Chrome MCP** against the live deployment (`https://stf-diagnosis.dev`). Drive the actual user flow the change touches — log in, exercise the new path, and confirm the observable behaviour with screenshots / network / DB rows. Test in **Incognito** (no extensions, DevTools closed): the Claude-in-Chrome extension buffers streaming fetch/SSE, so streams look stuck until close. For streaming endpoints, trust server-side signals (GPU util, `ollama` logs, `diagnosis_history` / `harness_event_log` rows) and `curl -N`, not in-extension probes.
4. **Report back to the user** with an explicit verdict: what you tested, what passed/failed (with evidence), and **"good to merge"** or **"not yet, because …"**. Do NOT merge yourself — the merge call is the user's.
5. **Restore the server to `main`** after testing (unless the user says to leave the branch up), so prod is never left on an unmerged branch:
   ```
   ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1 && git checkout main && git pull origin main"
   ```
   Redeploy `main` if you had rebuilt containers off the branch.

Skip this loop only for changes with no observable runtime behaviour (pure docs, comments, or internal refactors that can't be exercised in the browser) — those still get a PR and a report, just no deploy/E2E.

**V3 frontend is live (issue #270):** the maintainer deployed
`stf-v3-frontend` and switched the public root on 2026-11-09
(`docs/v3_ops_runbook.md` §11); the legacy `stf-obd-ui` was stopped on
2026-11-10, container + image kept for rollback (§11.3). Frontend changes now
follow the loop above like any other change: the V3 branch verification below
builds and recreates `stf-v3-frontend` together with the API and worker
(`deploy_check.sh` check 11), then Chrome E2E on `https://stf-diagnosis.dev`.
Contributor PRs (Deng Xiao) get our review + doc check; merge and deploy stay
the user's call.

## Server Deployment (PolyU GPU Server)

This procedure is for the legacy V1/V2 stack. The V3 stack (API, worker,
frontend) has its own procedure in the V3 Deployment section below;
`docs/v3_ops_runbook.md` §11 keeps the gateway switch and rollback steps.
When the user says **"deploy to server"** or **"update the server"** for V1/V2, follow this procedure:

1. **Pre-flight: git state**: Run `git status` and `git log origin/main..HEAD` locally to verify all changes are committed and pushed to `origin/main`. If there are unpushed commits or uncommitted changes, warn the user and do NOT proceed until everything is pushed.
2. **Pre-flight: migration backlog check**: List Alembic migrations added since the last successful deploy. Catches schema drift like the HARNESS-20 backlog that silently 500'd `/goldens` on 2026-05-24:
   ```
   ssh polyu-gpu "podman exec stf-diagnostic-api alembic current 2>/dev/null | tail -1"  # what prod is on
   git log --oneline --name-only -- diagnostic_api/alembic/versions/ | head -30          # what's in the repo
   ```
   Any new versions files since the prod head mean migrations will need to run after rebuild. Also confirm a single Alembic head locally — duplicate revision ids (also seen in the HARNESS-20 backlog) make `alembic upgrade head` refuse silently:
   ```
   cd diagnostic_api && python -c "from alembic.script import ScriptDirectory; from alembic.config import Config; import os; c = Config('alembic.ini'); c.set_main_option('script_location', os.path.abspath('alembic')); print(ScriptDirectory.from_config(c).get_heads())"
   ```
   Expected output: a single-element list (`['<rev_id>']`). If you see two or more heads, fix the conflicting migration files before deploying.
3. **Pull on server**: `ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1 && git pull origin main"`
4. **Rebuild images**: `ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1/infra && ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml build diagnostic-api"`
5. **Force-recreate changed containers**: Podman 3.4 does NOT recreate containers when the image changes — `up -d --build` silently keeps old containers. You MUST use `down`+`up` for changed services:
   ```
   ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1/infra && \
     ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml down && sleep 2 && \
     ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d postgres && sleep 5 && \
     ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d ollama && sleep 2 && \
     ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d diagnostic-api && sleep 5 && \
     ~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d nginx"
   ```
6. **Verify containers are fresh**: Check that `CREATED AT` timestamps are recent (within the last minute) for ALL rebuilt services. Old timestamps mean the container was NOT recreated:
   `ssh polyu-gpu "podman ps --format 'table {{.Names}} {{.CreatedAt}}'"`
7. **Run pending Alembic migrations**: After containers are up but BEFORE final verification. `alembic upgrade head` is a no-op if the DB is already current, but skipping this step is what silently leaves prod on an old schema while serving new code (HARNESS-20 surfaced this on 2026-05-24 — `/goldens` 500'd because the `is_locked` column didn't exist). Confirm the post-upgrade head matches what the repo expects:
   ```
   ssh polyu-gpu "podman exec stf-diagnostic-api alembic upgrade head 2>&1 | tail -3 && \
     podman exec stf-diagnostic-api alembic current 2>&1 | tail -1"
   ```
8. **Restart diagnostic-api after migrations**: Startup-time helpers that read from the DB (e.g. `golden_sync`) ran ONCE during the `down`+`up` in step 5 — if migrations applied in step 7 added/changed columns those helpers read, the cached state is stale. Restart so the helpers re-run against the migrated schema:
   ```
   ssh polyu-gpu "podman restart stf-diagnostic-api && sleep 5 && podman logs --tail 10 stf-diagnostic-api 2>&1 | grep -iE 'startup|golden_sync|complete' | tail -5"
   ```
   Skip only when step 7 reported "already at head" (no migrations ran).
9. **Health checks**: Verify these four endpoints are healthy:
   - `curl -sf http://127.0.0.1:11434/api/version` (Ollama)
   - `curl -sf http://127.0.0.1:8001/health` (Diagnostic API)
   - `curl -sf http://127.0.0.1:3002/api/health` (V3 frontend)
   - `curl -sf http://127.0.0.1:8080/health` (Nginx gateway)
10. **Warm up the local LLM** (APP-58, GitHub issue #128): The `down`+`up` in step 5 evicts the resident model, so the FIRST `/v2/obd/{id}/diagnose` triggers a multi-minute cold load. The API now auto-pre-warms in the background at startup (`LLM_PREWARM_ON_STARTUP`, default on) and every diagnose stream has a timer-based SSE keep-alive, so a real user request will survive the load — but a green step-9 health check does NOT yet mean "first generation will succeed", because `/health` returns before the model is resident. Force the load explicitly and confirm it sticks so the first expert request is instant:
    ```
    ssh polyu-gpu "curl -sf http://127.0.0.1:11434/api/generate -d '{\"model\":\"qwen3.5:27b-q8_0\",\"prompt\":\"hi\",\"stream\":false,\"keep_alive\":-1,\"options\":{\"num_predict\":5}}' >/dev/null && echo warmup_ok"
    ssh polyu-gpu "podman exec stf-ollama ollama ps"   # model should be listed as loaded (UNTIL = Forever with keep_alive=-1)
    ```
    On a shared GPU the warm-up POST can take a couple of minutes — that is the cold load happening here instead of in front of a user. If it times out, other tenants may be holding VRAM; re-run once the card frees up.
11. **Verify deployed commit**: Confirm the running code matches what was pushed:
    `ssh polyu-gpu "cd ~/stf_ai_diagnosis_platform_v1 && git log --oneline -1"`

**Server details**: Podman 3.4 (rootless), host networking, API on port 8001, Nginx on port 8080, `runtime: nvidia` for Ollama GPU.

**CRITICAL Podman 3.4 gotcha**: `podman-compose up -d --build` builds new images but does NOT recreate containers. Always use `down` + `up` to ensure containers run the latest image. Verify via `podman ps` creation timestamps.

**CRITICAL Alembic gotchas**:
- **Migrations don't auto-run on container start.** The image bakes in the migration files (under `/app/alembic/`), but no startup hook applies them. You MUST run `alembic upgrade head` after every rebuild that includes new migration files (step 7 above). The diagnostic-api container will happily boot against an out-of-date schema and serve 500s when endpoints touch missing columns. The startup guardrail in `app/services/alembic_check.py` now catches this immediately rather than at first-API-call, but the deploy procedure should still run the migrations explicitly.
- **Duplicate revision ids silently break the whole chain.** If two migration files declare the same `revision = "..."` value, Alembic refuses every upgrade with `Revision X is present more than once`. The wrong way to find out is when prod 500s. The preflight in step 2 catches this — always check `ScriptDirectory.get_heads()` before pushing a migration. When authoring a new migration, copy an unused 12-char hex/alphanum id; don't crib from an old filename.
- **Lossy downgrades are normal here.** Several migrations (including `b1c2d3e4f5a6` and `c2d3e4f5a6b7`) deliberately drop columns whose data has no meaningful pre-migration form. Don't expect `alembic downgrade` to round-trip cleanly. Use downgrades only to roll back schema, never to roll back data.

## V3 Deployment (stf_v3 — independent service, PROD-04)

The deployed V3 API (`stf-v3-api` on 127.0.0.1:8002) and worker run beside
V1/V2 behind Nginx (`/v3/`). The separate `stf-v3-frontend` (Next.js + BFF on
127.0.0.1:3002) has served the public root since 2026-11-09 (issue #270). It
requires `STF_V3_FRONTEND_ORIGIN` in the server's private `infra/.env` in
addition to the existing V3 database URLs and JWT secret, and does not change
V1/V2 containers or databases. Gateway, UID 1001 log-volume, real-IP and
rollback checks live in `docs/v3_ops_runbook.md` §11.
Raw uploaded logs live in the named volume `stf_v3_obd_logs` (mounted at
`/app/data/obd_logs` in api + worker, PROD-05) — separate from V1's
`diagnostic_api_obd_logs`; `deploy_check.sh` check 6 proves it is writable.
Devices reach it through the Jetson uploader's V3 leg (PROD-07):
`obd_agent/jetson_uploader.py` pushes V2 first (unchanged) and then V3
whenever a device env file with the per-vehicle token exists; failures
spool on the device and `--drain` retries. Onboard a real workshop /
vehicles / tokens with `stf_v3/scripts/onboard_first_workshop.py`
(VINs typed twice, never printed; tokens written as 600-mode env files);
hand devices `docs/v3_device_install.md`. Rejected device uploads are the
`ingest.rejected` events in `podman logs stf-v3-api`. The uploader has its
own CI job (py3.8 + 3.11, only `httpx`); never add a dependency to it.
The diagnosis runtime (PROD-08) is `stf_v3/diagnosis/agent/` + `tools/`
on Pydantic AI 2.44: main agent + manual / OBD sub-agents mounted as
tools, 12 text-only tools, the 10 blueprint events, four budget gates
that end a run with a PARTIAL report (never an exception), and
`ingest/loader.py` reading all three raw log formats.  The only model
source is `STF_V3_LLM_BASE_URL/MODEL/API_KEY` — by default the server's
**vLLM** (`Qwen/Qwen3.6-27B-FP8` on 127.0.0.1:8010, PROD-09); the
adapter profile (`STF_V3_LLM_PROFILE=auto`: `qwen-vllm` / `qwen-ollama` /
`qwen-openrouter` (same Qwen via OpenRouter, `reasoning.enabled=false`, local
budgets; eval pre-check `--cloud --cloud-model qwen/qwen3.6-27b
--cloud-provider DeepInfra`, never counts for the gate) / `generic`) switches thinking off per request on vLLM, never sends thinking
back, and sets per-profile budgets; a non-local URL is refused unless
`STF_V3_LLM_ALLOW_CLOUD=true` (prompts then carry a VIN pseudonym) and
`deploy_check.sh` check 9 fails on it — the cloud comparison model is
reached ONLY via `diagnose_once.py --cloud` (`STF_V3_CLOUD_LLM_*`, key
falls back to `STF_V3_OPENROUTER_API_KEY`).  Run one diagnosis on the server
with `podman exec stf-v3-api python scripts/diagnose_once.py --vehicle-id
… --log-id … --out-dir /tmp/runs` (see `docs/v3_ops_runbook.md` §3);
tests drive the agent with Pydantic AI's `TestModel` / `FunctionModel`
(`tests/agent_helpers.py`), never a live model.
**Golden eval gate (PROD-10)**: `stf_v3/evals/` (V2 scorer / judge / mapping
copied verbatim) + data in `stf_v3/evals/` (hash-checked).  A PR touching the
managed paths in `stf_v3/evals/thresholds.yaml` must add a fresh passing
scorecard under `docs/evals/` (CI job `eval-gate`; mean ≥ baseline − lane
tolerance: manual 0.03, OBD 0.06; floor since #253: a golden with baseline ≥ 0.6
fails only when < 0.4 in two of the PR's runs or three dip in one run — a dip in
the only run is "pending confirmation", run once more; copy `<base>.contention.json`
with the scorecard — GPU contention warnings never change the verdict;
baseline 2026-09-24: manual 0.878, OBD 0.885).  Run it on the server with
`bash stf_v3/scripts/run_golden_eval.sh --purpose gate` (one-off container,
never inside stf-v3-api; runbook §5); the user alone adds `eval-exempt` /
`baseline-reset` labels.
**Diagnosis jobs (PROD-11, contract v2)**: `POST /v3/vehicles/{id}/diagnose`
(202; one unfinished conversation per vehicle, a repeat click returns it) →
`diagnosis.run` on the `diagnosis` queue (container worker `-q
default,diagnosis`, one diagnosis at a time via the job lock
`diagnosis-model`, never retried — a stalled one is closed as
`diagnosis_interrupted`) → waits for the model with a `waiting` event per
minute (≤ 60 min from the click) → engine → events via one ordered writer
into `audit_events` → messages / report / status / `done` in ONE transaction.
`GET /v3/conversations/{id}/events` = JSON replay, or SSE with `Accept:
text/event-stream` (ends at `done`, 15 s keepalive, `Last-Event-ID`).  The
**on-demand model controller** (`llm.reconcile`, `llm` queue) runs ONLY on
the host GPU worker (now `-q gpu,llm --concurrency 2`; manual ingest keeps
one-at-a-time via lock `gpu-ingest`): starts vLLM when a diagnosis waits and
anyone else holds < 6 GB on each GPU (user decision 2026-09-27; was "both
empty"; since #255 "anyone else" includes this account's processes outside
the V3 containers / host GPU worker — e.g. the Gemma competition's own vLLM —
processes are told apart by account + container / service, never command
line), stops only a vLLM it started after 30 min
idle (no eval lock, no request in flight); state in `model_service_state`,
visible in `/v3/health` (`diagnosis`, `model_service`).  Ops: runbook §6.
**vLLM policy (user decision 2026-09-24): started on demand, never
resident** — revisit only when we provide a stable service or the hardware
is upgraded.  Start it only when anyone else holds < 6 GB per GPU (shared
server; check `nvidia-smi`; user decision 2026-09-27 — vLLM takes 36.9 of
46 GB, so the other tenant keeps ~3 GB to grow), stop it right after evals /
verification; never install the
`stf-llm.service` auto-start unit.  While it is off (the normal state), run
`deploy_check.sh` with `LLM_CHECK=skip LLM_CHECK_REASON=…`.  **vLLM lifecycle is separate from V3 deploys**: `bash infra/vllm_ctl.sh
start|wait|status|stop|logs|install-unit` (compose project `stf_llm`,
file `infra/docker-compose.vllm.yml`, cold start ≈ 10 min, weights from the
`vllm_hf_cache` volume offline, GPU share 0.80 so MinerU still fits on
GPU 1).  Never start it any other way (it would land in V1/V2's pod).
After a server reboot: `stf-v3-gpu-worker` → V3 containers (vLLM stays off until needed)
(runbook §4.1).  Fallback to Ollama and back = config only, but the two
must never hold GPU memory at the same time (runbook §4.4).
The manual library lives in `stf_v3_manuals` (`/app/data/manuals`, PROD-06),
shared with a **host** GPU worker: systemd user service
`stf-v3-gpu-worker` runs the SAME `stf_v3` package from a user-level
Python 3.11 venv (`~/venv-stf-v3`, editable install of the checkout) and
consumes only the `gpu` queue (manual ingest = MinerU external CLI at
`STF_V3_MINERU_BIN` → index build → cloud summaries → gates). Install /
re-check with `bash stf_v3/gpu_worker/install.sh [--check]` (re-run it without
`--check` whenever the unit file or the `[gpu]` extra pin changes — PROD-11 changed its
queues, PyMuPDF went 1.24.14 → 1.28.0 on 2026-11-17; `--check` fails on a version
mismatch); **restart it
after every deploy** (`systemctl --user restart stf-v3-gpu-worker`) or
`deploy_check.sh` check 7 fails on a commit mismatch. Logs:
`journalctl --user -u stf-v3-gpu-worker -n 50`. Never restart it while a
manual is converting (`/v3/manuals` shows `converting`) — the job would be
re-queued and rerun. Queue ops: `bash stf_v3/scripts/queue_ops.sh status|failed|retry|cancel|drill`.
**Shared Postgres access (2026-09-27, PROD-15A step 0)**: local TCP to the
shared `stf-postgres` needs a password (pg_hba 127.0.0.1/::1 = scram) and it
listens on localhost only; ops go through the container socket (`podman exec
stf-postgres psql -U <superuser>`, still trust).  Never put a password-bearing
URL on a command line (`ps` is world-readable here): source
`stf_v3/scripts/pg_env.sh` and use `podman exec -e PGPASSWORD …`.
**Backups (PROD-15A)**: host user timer `stf-v3-backup.timer` (03:30 HKT,
Persistent) runs `stf_v3/scripts/backup.py run` as the password-less read-only
role `stf_v3_backup`: both DBs (snapshot + in-snapshot row counts), roles,
the raw-log / manual volumes and `infra/.env` → one gpg-encrypted bundle in
`~/stf_v3_backups/daily` + a verified copy on `/localnvme/stf_v3_backups`;
14 daily + 8 weekly successes kept.  Install / check with `bash
stf_v3/ops/install_backup.sh [--check]`; status `python3 stf_v3/scripts/backup.py
status`; restore drill `backup.py drill [--offsite --passphrase-file <escrowed key>]`
(the recovery key is escrowed in the user's Google Drive, never self-kept; throwaway
no-network container, never the live instance); runbook §7.  `/v3/health`
`backup` and `deploy_check.sh` check 10 fail when the last SUCCESSFUL backup is
older than 36 h.  Never `podman volume prune` / `system prune --volumes` /
`down -v`.
**Maintenance, logs, roles (PROD-15A ②)**: after each SUCCESSFUL backup the same
service, as the DB OWNER, archives process events (`audit_events`) of diagnoses
finished > 180 days to `~/stf_v3_backups/archive/` (re-read + checked, deleted in one
transaction, conversation marked `events_archived_at`; the API shows
`events_archived` and replay answers 410) and deletes succeeded / cancelled queue
jobs > 30 days — COUNT-ONLY until `~/stf_v3_backups/maintenance.apply` exists
(`backup.py maintain [--apply]`; runbook §7.5).  The runtime role stays append-only
on `audit_events`.  Weekly `stf-v3-backup-verify.timer` (Sun 05:00 HKT) decrypts the
newest share copy and checks every manifest checksum (`backup.py verify`).  The GPU
worker deletes manual work dirs failed / orphaned 7+ days (daily, ingest lock).
Logs: every long-running process writes the same JSON line to stdout and its own
file (`stf_v3_logs` volume: `api.log`, `worker.log`; host `~/stf_v3_logs/gpu-worker.log`),
daily gzip, 30 days — workers start via `python -m stf_v3.jobs.worker_main <procrastinate
args>` (re-run `gpu_worker/install.sh` after the unit change).  Roles (`bash
stf_v3/scripts/db_roles.sh`, idempotent): `stf_v3_app` CONNECTION LIMIT 50 (pool maxima
43 + 7; `/v3/health` `db_connections`; drill `scripts/conn_limit_drill.sh [--live]`),
`stf_v3_eval` reads ONLY `manuals`, read-only — the golden eval container gets only
`STF_V3_EVAL_DATABASE_URL` and refuses to start under any other identity (first time:
`db_roles.sh --init-eval-password`).  `deploy_check.sh` ends with a storage report
(sizes, re-created volumes, dir modes — WARN only).  CI job `vin-scan` (no path
filter) fails on any VIN-shaped string except the two fakes (+ one textbook example);
the repo is public, never paste a real VIN anywhere (runbook §7.7).
**Collaborator access + deploy watch (#272, 2026-10-30)**: the frontend
collaborator's server account reads our home dir through ONE ACL entry
(`setfacl -m u:<account>:r-x ~`): read-only, no writes; changes to backend
code / deploys / APIs need the user's approval.  Our umask is 0002, so anything
secret (keys, real VINs, logs, exports) must be chmod 600 / 700 when created.
Host timer `stf-v3-deploy-watch.timer` (every 5 min, runs the installed copy in
`~/.local/share/stf_deploy_watch/`) logs every change to the checkout, `stf-*`
containers, host workers, live OpenAPI and alembic heads into `~/stf_v3_status/`.
Run `python3 ~/.local/share/stf_deploy_watch/deploy_watch.py report` at the start
of server work (a change we did not make = someone else touched the backend) and
`… ack --note "<what we did>"` after every deploy / branch verification.  Install
/ check: `bash stf_v3/ops/install_deploy_watch.sh [--check]` (runbook §10).

**Self-heal + uptime alert (2026-11-22, after the 2026-11-21 outage)**: under
server-wide memory pressure `systemd-oomd` kills everything in our user slice, and
containers do not come back on their own (22 h of silent downtime).  Host timer
`stf-v3-selfheal.timer` (every 2 min, installed copy in `~/.local/share/stf_selfheal/`)
`podman start`s the six core containers in order (`stf-postgres` → `stf-diagnostic-api` →
`stf-nginx` → `stf-v3-api` → `stf-v3-worker` → `stf-v3-frontend`) once they have been
exited ≥ 3 min with a NON-zero exit code (exit 0 = stopped on purpose, left alone; waits
while memory is short; ≤ 3 starts per container per hour) and re-stops a `stf-ollama` it
started as a side effect (its warm-up would fill both GPUs and block vLLM).  Run
`python3 ~/.local/share/stf_selfheal/selfheal.py status` at the start of server work;
`… pause --note "<why>"` before deliberately killing a managed container, `… resume`
after.  Install / check: `bash stf_v3/ops/install_selfheal.sh [--check]`.  Since
2026-12-02 (alerts #300 / #301: public site timed out while every container was healthy)
each pass also writes one line to `~/stf_v3_status/tunnel.jsonl` (cloudflared unit state,
connection / request / error counters, local gateway, the public address as seen from the
server) and restarts `cloudflared` when the public address fails 3 passes in a row while
the local gateway is fine (≤ 1 per hour, never while paused); read that file first when a
`site-alert` says the site is unreachable (runbook §12.2.1).  GitHub workflow
`uptime` (every 15 min, from outside the server) keeps ONE open issue labelled
`site-alert` while the site is down or degraded (GPU worker heartbeat, model controller
silent > 15 min, backup > 36 h) and closes it on recovery: an open `site-alert` issue
comes before any other work.  Manual recovery order and traps: runbook §12.

**V3 branch verification** — for any change to the V3 API, worker or
frontend (the build and `up` below include `stf-v3-frontend`; the migrate
step is a no-op when no migration is new). Over non-interactive `ssh`,
`systemctl --user` needs `export XDG_RUNTIME_DIR=/run/user/$(id -u)` first;
keep that export out of the shell that runs `isolation_check.sh compare`
(the snapshot is taken without it, so `v2_marker_worker` would differ):
```
cd ~/stf_ai_diagnosis_platform_v1 && git fetch origin && git checkout <branch> && git pull origin <branch>
bash stf_v3/scripts/predeploy_check.sh                                 # PROD-11: refuses while a diagnosis is unfinished / a manual converts (ALLOW_INTERRUPT=1 to override)
bash stf_v3/scripts/isolation_check.sh snapshot                       # V1/V2 baseline
cd infra && GIT_COMMIT=$(git rev-parse HEAD) ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml build && cd ..
~/.local/bin/podman-compose --profile migrate -p stf_v3 -f infra/docker-compose.v3.yml -f infra/docker-compose.v3.polyu.yml run --rm stf-v3-migrate alembic upgrade head   # --profile migrate is required: without it podman-compose 1.5 only warns 'missing services' and exits 0
cd infra && ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml down &&   ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml up -d stf-v3-api stf-v3-worker stf-v3-frontend && cd ..
podman exec stf-nginx nginx -t && podman exec stf-nginx nginx -s reload   # only if nginx.conf changed
systemctl --user restart stf-v3-gpu-worker && bash stf_v3/gpu_worker/install.sh --check   # host worker on the new code (PROD-06)
bash stf_v3/scripts/deploy_check.sh                                    # 11 checks (9 = model service, 10 = last backup < 36 h, 11 = frontend), exit 1 on any failure
# E2E smoke on a throwaway DB + port 8003 (keeps the real stf_v3 DB clean):
#   create_database.sh stf_v3_test → alembic upgrade → podman run -d --name stf-v3-api-test --network host #   -e STF_V3_DATABASE_URL=<app url to stf_v3_test> -e STF_V3_JWT_SECRET=<random> stf-v3:local #   uvicorn stf_v3.main:app --host 127.0.0.1 --port 8003 → create_workshop.py → smoke_e2e.py --base-url http://127.0.0.1:8003
#   → rm container, DROP DATABASE stf_v3_test
bash stf_v3/scripts/isolation_check.sh compare                        # must print PASS
git checkout main && git pull origin main                              # restore; containers stay on the branch build until main is deployed
python3 ~/.local/share/stf_deploy_watch/deploy_watch.py ack --note "branch <branch> verified"   # #272: mark our own changes as seen
```
**Always pass `-p stf_v3`**: without a project name podman-compose uses the
directory name (`infra`) and puts V3 into the SAME pod as V1/V2, so `down`
tries to tear down the shared pod (found 2026-09-12). With `-p stf_v3` V3
gets its own pod and `down`/`up` never touch V1/V2.
Podman 3.4 gotcha applies: always `down` + `up`, never trust `up -d --build`.
`deploy_check.sh` fails on stale containers (created > 30 min ago) and on an
image whose commit label differs from `git rev-parse HEAD`.

**V3 main deployment** — same as above minus the smoke DB, after merging:
pull main → `predeploy_check.sh` → build with `GIT_COMMIT` → `--profile migrate … run --rm stf-v3-migrate alembic upgrade head`
→ `down` + `up -d stf-v3-api stf-v3-worker stf-v3-frontend` → `deploy_check.sh` → `isolation_check.sh compare`
→ `deploy_watch.py ack --note "main <sha> deployed"`.

**CI** (`.github/workflows/v3.yml`, V3 paths only): unit + contract
(pytest offline, import-linter, OpenAPI `--check`), integration (throwaway
Postgres 15), portable (`check_portable.sh`); `check_unbound.sh` nightly.

## Memory Management

When you discover something valuable for future sessions — architectural decisions, bug fixes, gotchas, environment quirks — immediately append it to .claude/memory.md

Don't wait to be asked. Don't wait for session end.

Keep entries short: date, what, why. Read this file at the start of every session.
