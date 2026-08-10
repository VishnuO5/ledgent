# ADR-0018: CI/CD Pipeline Shape and Render for Deployment

## Status
Accepted (Phase 8)

## Context
Phase 7 gave the project a real, verified test suite (90 tests across two
tiers) but no automation forcing that suite to run before code ships, and
no live deployment. Phase 8's job is to close both gaps without violating
the plan's own constraints: $0 cost, no card on file anywhere, and no
infra complexity ("no Terraform, no IAM setup ... that complexity is
removed, not deferred" — plan.md Phase 8).

Two decisions needed making: what the pipeline actually gates on, and
where the thing runs.

## Decision 1: Pipeline shape — six gated jobs, not one script

`.github/workflows/ci-cd.yml` runs `lint-typecheck` and `security` in
parallel (neither depends on the other), then `unit-tests`, then
`integration-tests`, then `docker-build`, then `deploy` — each as a
separate job with an explicit `needs:`, not one long job that keeps going
after a failure. This matches plan.md's stated order exactly
(lint → type check → unit tests → integration tests → Docker build →
deploy) with one addition: a `security` job (bandit + pip-audit) running
alongside lint/type-check.

Why add security scanning when the plan doesn't name it explicitly: the
target role's JD lists "Security Engineering" as a named cross-functional
partner and the whole project's premise is that agentic writes need
governance. Shipping a CI pipeline for that project with zero automated
security check would be a real gap, not scope discipline. The scope stays
honest, though — this is bandit (static lint for common Python security
mistakes) and pip-audit (known-CVE lookup against installed versions), not
a claim of full SAST/SCA coverage, penetration testing, or a security
team's actual review process.

Why separate jobs instead of one job with sequential steps: a GitHub
Actions **job** is the unit of "fails independently, visible independently
in the PR checks list, cacheable independently." A reviewer (or a branch
protection rule) can require `integration-tests` to pass without caring
whether `docker-build` also ran yet. Splitting steps into one job would
still gate correctly but would hide *which* stage failed behind one
green/red job status.

## Decision 2: Render (Docker-based) over Cloud Run / Kubernetes

The plan's own note already rejected Cloud Run for this project: it has a
generous free tier but requires a card on file, which fails the project's
$0/no-card constraint outright. Render's free web-service tier requires no
card and builds directly from a Dockerfile in the connected repo.

Kubernetes was never seriously considered: this is a two-service system (a
FastAPI gateway and a FastAPI billing stand-in) with no need for pod
autoscaling, multi-node scheduling, or a control plane — bringing in k8s
here would be exactly the "Kubernetes for keyword padding" the plan
explicitly disclaims (plan.md Section 3).

**The trade-off, stated plainly, not hidden:** Render's free tier spins a
service down after ~15 minutes idle; the next request pays a 10-30s
cold-start cost waking it back up. That's real and visible in a live demo.
It's accepted here because (a) it costs nothing and needs no card, and (b)
a portfolio demo isn't under constant production traffic where that would
matter. A paid Render plan (or any always-on host) removes it entirely —
named as the immediate next step if this ever needed to run for real
users, not framed as an unsolvable limitation.

## Decision 3: `render.yaml` Blueprint over manual dashboard config

The two services, their env var wiring (including
`ledgent` -> `ledgent-billing` via Render's internal DNS, and
both -> the managed Postgres/Redis), and the free-tier plan selection are
all declared in `render.yaml` at the repo root rather than clicked together
in Render's dashboard. This means the entire deployment topology is
reviewable in a diff and reproducible from a fresh Render account via
**New -> Blueprint**, rather than living only as tribal knowledge of what
someone clicked.

## Decision 4: `autoDeploy: false` + explicit deploy-hook job

Render's default Blueprint behavior deploys a service on every push to its
connected branch. Left on, that would make "deploy" a side effect of
`git push`, coincidentally usually preceded by CI — not a *consequence* of
CI passing. Both services set `autoDeploy: false`, and the only thing that
triggers a real deploy is the `deploy` job in `ci-cd.yml`, which:

1. only runs on `push` to `main` (never on pull requests),
2. only runs after `docker-build` succeeds, which itself required
   `integration-tests`, which required `unit-tests`, which required both
   `lint-typecheck` and `security`,
3. calls each service's Render deploy hook URL via `curl`.

This is a small amount of extra wiring (two GitHub secrets, one Render
setting per service) for a real correctness property: a broken commit on
`main` cannot reach the live URL, full stop, rather than "usually can't
because CI is fast and people notice."

## Consequences
- Forking this repo without configuring the two `RENDER_DEPLOY_HOOK_*`
  secrets still gets a fully working CI signal (every gate up to and
  including `docker-build`); the `deploy` job logs a warning and exits 0
  rather than failing the pipeline over an optional step. See
  `docs/DEPLOYMENT.md`.
- Two Dockerfiles (`docker/Dockerfile`, `docker/Dockerfile.billing`) exist
  because `ledgent` and `ledgent-billing` are genuinely
  separate deployables on Render, matching how they already ran as two
  separate `uvicorn` processes locally since Phase 1 — see
  `adr/0019-docker-multi-stage-build.md`.
- The Salesforce Connected App credentials are never in `render.yaml`
  (`sync: false` for each `SF_*` var) — they're set once, by hand, in
  Render's dashboard, the same trust boundary `.env`/`.env.example` already
  established for local dev.
