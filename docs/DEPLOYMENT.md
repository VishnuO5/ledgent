# Deployment (Phase 8)

This walks through standing up CI/CD and a live deployment exactly as
built. See `adr/0018-cicd-render-deployment.md` for the reasoning behind
each choice, not just the steps.

## 1. One-time Render setup

1. Push this repo to your own GitHub account (the CI workflow and
   `render.yaml` both assume a GitHub-hosted repo).
2. In Render: **New -> Blueprint**, point it at your fork/repo. Render reads
   `render.yaml` and proposes both services (`ledgent`,
   `ledgent-billing`) plus the Postgres database. Free plan on every
   resource — no card required.
3. If your Render account tier doesn't offer a free managed Redis add-on,
   swap the `REDIS_URL` env var in `render.yaml` from `fromService` to a
   plain `value` pointing at an [Upstash](https://upstash.com) free-tier
   Redis connection string instead (same fallback the plan doc names for
   local dev — see `docker-compose.yml`).
4. In the Render dashboard, open **ledgent -> Environment** and fill
   in the six `SF_*` variables from your Salesforce Developer Edition
   Connected App (Setup -> App Manager -> New Connected App). Until these
   are set, `/ready` correctly reports `not_configured` — that's expected,
   not broken (see `app/main.py`).
5. Under each service's **Settings -> Deploy Hook**, copy the deploy hook
   URL. You'll need both in step 2 below.

Render builds directly from `docker/Dockerfile` / `docker/Dockerfile.billing`
in your repo on each triggered deploy — no image registry involved.

## 2. One-time GitHub setup

In your repo's **Settings -> Secrets and variables -> Actions**, add:

| Secret | Value |
|---|---|
| `RENDER_DEPLOY_HOOK_GATEWAY` | Deploy hook URL for the `ledgent` service |
| `RENDER_DEPLOY_HOOK_BILLING` | Deploy hook URL for the `ledgent-billing` service |

If these secrets are absent, the `deploy` job in `.github/workflows/ci-cd.yml`
logs a warning and exits successfully rather than failing the pipeline —
so forking this repo without setting up Render still gives you a fully
working CI signal (lint/type/security/tests/docker build) with no red X
from a deploy step you haven't configured yet.

(Optional but recommended) In **Settings -> Branches**, add a branch
protection rule on `main` requiring the `unit-tests`, `integration-tests`,
and `docker-build` checks to pass before merging. This isn't set via code
here because branch protection is a repo-admin action outside what a
Blueprint/workflow file can express — noting it explicitly rather than
silently assuming it's on.

## 3. What happens on push to `main`

```
push to main
   │
   ▼
lint-typecheck ──┐
                 ├──▶ unit-tests ──▶ integration-tests ──▶ docker-build ──▶ deploy
security ────────┘
```

Each arrow is a real `needs:` dependency in `.github/workflows/ci-cd.yml` —
if `integration-tests` fails, `docker-build` and `deploy` never run. `deploy`
additionally only runs on `push` to `main` (not on pull requests), and posts
to each service's Render deploy hook via `curl`.

## 4. Verifying a live deployment

```bash
curl https://<your-gateway-service>.onrender.com/health
curl https://<your-gateway-service>.onrender.com/ready
curl https://<your-gateway-service>.onrender.com/metrics

curl -X POST https://<your-gateway-service>.onrender.com/v1/agent/cases/sync \
  -H "Content-Type: application/json" \
  -d '{"case_id":"demo-1","subscription_id":"sub_1002","caller_role":"agent"}'
```

## 5. The free-tier trade-off, stated plainly

Render's free web-service tier spins a service down after roughly 15
minutes of inactivity. The next request pays a cold-start cost — typically
10-30 seconds — while Render restarts the container. For a portfolio demo
that isn't under constant traffic, this is an accepted, honestly-documented
trade-off (see `adr/0018-cicd-render-deployment.md`), not a bug: if the
first `curl` above hangs for a few seconds on a cold instance, that's
expected. A paid Render plan (or any always-on host) removes this; it isn't
used here because it would violate the project's $0 / no-card-required cost
target.

## 6. Local CI reproduction

Every check GitHub Actions runs can be run locally first — see the
`Makefile` at the repo root, or run the individual commands directly:

```bash
pip install -r requirements-dev.txt

ruff check .                 # lint
ruff format --check .        # formatting
mypy                         # type check
bandit -q -r app billing_service   # security lint
pip-audit -r requirements.txt      # dependency CVEs
pytest -v                          # unit/contract/adversarial/concurrency
pytest -m integration tests/integration -v   # integration (needs redis-server on PATH)

docker build -f docker/Dockerfile -t ledgent:local .
docker build -f docker/Dockerfile.billing -t ledgent-billing:local .
```
