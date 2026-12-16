# Phase log

Every session must read `CLAUDE.md` and this file first. Update this file at the end of every phase.

## Phase 1: Foundation and data safety
**Status:** in progress on `phase-1-foundation`. Step A (commit existing work) done; steps B and C not started.

## Phase 2: Cashfree to Razorpay
**Status:** not started

## Phase 3: Messaging (OTP DLT, Fast2SMS voice, remove Plivo/Twilio, reminders, idempotency)
**Status:** not started

## Phase 4: Frontend, content and legal
**Status:** not started

## Phase 5: Production readiness (tests, workers, Redis, Sentry, backups, final audit, launch checklist)
**Status:** not started

## Decisions and notes

Decided 2026-12-16:
- **Hosting is temporary.** Render, Supabase and Cloudflare Pages are test hosts. After all 5 phases: Hostinger VPS (gunicorn, nginx, Postgres, Redis, Celery) with Cloudflare R2 for media and backups. No new Render- or Supabase-specific code or config; storage must work with any S3-compatible bucket and with local storage.
- **Startup guard:** with `DEBUG=False`, startup passes if `PROXY_SHARED_SECRET` is set **or** `TRUSTED_PROXY_COUNT` is explicitly set in the environment (the VPS has no Pages proxy). A storage bucket is still required.
- **Render is on the free plan:** do not rely on a pre-deploy command (whether it is paid-only is unverified). Start command: `python manage.py migrate --no-input && gunicorn config.wsgi:application --workers 2 --threads 2 --timeout 60`; `migrate` comes out of `build.sh`.
- **Payments PROTECT:** a user who ever opened checkout can only be suspended, never hard-deleted. A DPDP-style "delete my account" needs an anonymize-account feature (plan for Phase 4/5; not now).
- **Existing photos with GPS are not fixed** (all current data is test data). Only new uploads get stripped.
