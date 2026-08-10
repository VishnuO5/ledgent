# ADR-0019: Multi-Stage, Non-Root Docker Builds; Two Images, Not One

## Status
Accepted (Phase 8)

## Context
Phases 0-7 ran `ledgent` and `billing_service` as two separate local
`uvicorn` processes (see any README "Terminal 1 / Terminal 2" instructions
since Phase 1) because they represent two genuinely separate systems: the
gateway is the thing being built; `billing_service` stands in for a real
third-party enterprise system the gateway integrates with, deliberately
"genuine state transitions, not a stub that always returns 200"
(plan.md Phase 1). Phase 8 needed to decide how that maps onto container
images for deployment.

## Decision 1: Two images, not one

`docker/Dockerfile` builds the gateway (`app.main:app`);
`docker/Dockerfile.billing` builds the billing stand-in
(`billing_service.main:app`). They are not combined into one image running
two processes behind a supervisor.

Rationale: the entire point of having a second system in this project is
that it's a separate system with its own failure modes, its own restart
lifecycle, and its own (smaller) dependency footprint — `billing_service`
never touches Salesforce, SQLAlchemy, ARQ, or Redis, so
`docker/requirements-billing.txt` is a dedicated three-line lockfile
instead of inheriting the gateway's full `requirements.txt`. Bundling them
into one image would (a) force the smaller service to carry the larger
one's entire dependency surface for no reason, and (b) mean a crash in one
process's supervisor entry takes the other down too — reintroducing a
coupling that two independently-restartable Render services (per
ADR-0018) are specifically meant to avoid.

## Decision 2: Multi-stage builds

Both Dockerfiles use a `builder` stage (compiles the venv, needs `pip` and
whatever wheels require) and a separate `runtime` stage (`python:3.12-slim`
+ the pre-built venv copied in, nothing else). Neither Dockerfile installs
build tooling into the image that actually ships.

Rationale: smaller final image (faster Render cold starts — directly
relevant given ADR-0018's documented spin-down trade-off) and a smaller
dependency surface for any future container-scanning tool to report on.

## Decision 3: Non-root runtime user

Both `runtime` stages create and switch to a dedicated `appuser`
(uid/gid 1000) before `CMD`. Neither service needs root inside the
container for anything — no privileged ports (both bind to userspace
ports via `$PORT`), no filesystem writes outside what's copied in.

Rationale: this is a policy-enforcement, write-capable service in front of
a real Salesforce org and a billing system. Running as root buys nothing
functionally and needlessly widens the blast radius if a future dependency
CVE (the same class of thing `pip-audit` in CI watches for — ADR-0018)
were ever exploited inside the container.

## Decision 4: `HEALTHCHECK` mirrors `/health`, not `/ready`

Each Dockerfile's `HEALTHCHECK` (and Render's `healthCheckPath` in
`render.yaml`) points at `/health`, which is pure liveness with no
downstream calls, not `/ready`, which reports Salesforce-configuration
status. This mirrors the split `app/main.py` already made in Phase 0-1: a
container that's up but not yet holding Salesforce credentials is still a
healthy, correctly-running container — `not_configured` is a valid `/ready`
state, not a crash. Pointing the orchestrator's restart-on-failure logic at
`/ready` instead would cause Render to loop-restart a perfectly working
container just because `.env` variables for Salesforce haven't been filled
in yet.

## Consequences
- Two images means two things to build and two Render services to
  configure — a real, accepted cost, made concrete and reviewable in one
  place via `render.yaml` (ADR-0018) rather than left implicit.
- `docker/Dockerfile`'s runtime stage still needs
  `billing_service/models.py` (not the whole `billing_service` package)
  because `app/integrations/billing_client.py` imports the shared Pydantic
  schemas from it — documented inline in the Dockerfile rather than left
  as a silent cross-package dependency someone has to discover by a failed
  build.
- No image was pushed to a registry from CI (see `docker-build` job in
  `adr/0018-cicd-render-deployment.md`) — Render builds directly from the
  Dockerfiles in the repo on deploy, so CI's Docker step exists purely as a
  build-succeeds gate, not a distribution step. This sandbox has no Docker
  daemon available to execute a live `docker build` during development;
  both Dockerfiles were written and reviewed against the standard
  multi-stage Python pattern and will be exercised for real the first time
  by GitHub Actions' `docker/build-push-action` — named here explicitly
  rather than silently assumed to work, matching this project's existing
  standard for what "verified" means (e.g. ADR-0012's fakeredis /
  ADR-0015's no-live-Redis-binary notes for exactly this kind of sandbox
  constraint).
