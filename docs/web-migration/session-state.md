# Session state / handoff

Last updated: 2026-12-21 (origin/main re-merged into `timelink-web-dev`;
D5–D7 decisions recorded 2026-10-27; consolidation 2026-10-16). Read
this together with [README.md](README.md) and [roadmap.md](roadmap.md).

## Repos and paths

| What | Where |
|---|---|
| timelink-py main checkout | `/Users/jrc/develop/timelink-py` (on `test-gsilva-web-merge`, clean) |
| **Worktree for web work** | `/Users/jrc/develop/timelink-web-dev` (branch `timelink-web-dev`) |
| Legacy Java MHK (reference, read-only) | `/Users/jrc/develop/mhk` (branch `master`) |
| Shared venv | `/Users/jrc/develop/timelink-py/.venv` (Python 3.12; used to run worktree tests) |

## Branch state at handoff

**2026-12-21: origin/main re-merged into `timelink-web-dev`.** By this
date `main` had absorbed the web-migration work and moved far ahead
(211 commits: Phase 1 hygiene done, `timelink/web` consolidated as the
only app stack, `timelink/linking/service.py` + linking page, entity
display with manual linking loop, IDList batch mechanism, comments,
`timelink/mcp` package). The only content unique to
`timelink-web-dev` was the **D5–D7 decisions commit** (`29b26df`,
2026-10-27), now preserved by this merge. After this merge is pushed,
open a PR of `timelink-web-dev` → `main` so the decisions docs land on
main, then continue development on main.

Earlier branch history (all on origin):

1. `0e3dc14` — merge `main` into `timelink-web-dev` (from
   `test-gsilva-web-merge` @ 5b996e5; only conflict was `.gitignore`)
2. `4b6794f` — web deps declared (`setup.py` extras `web`,
   `requirements_web.txt`) + `docs/web-migration/` document set
3. `87fba9c` — add `argon2-cffi`; ignore `.nicegui/`; test results in
   roadmap
4. `23efcbf` — add this session-state handoff document
5. `b180bba` — add UX walkthrough of the live MHK instance (19
   screenshots)
6. `29b26df` — record decisions D5–D7 (branch-only, 2026-10-27)

## Environment changes made this session

* Installed into `/Users/jrc/develop/timelink-py/.venv`
  (2026-12-21, to match the re-merged tree): `nicegui` 2.24.2 →
  **3.18.0** (per `requirements_web.txt`; note `nicegui-tabulator`
  0.2.2 remains installed but requires nicegui<3 — it is no longer
  imported by the code and can be uninstalled) and `mcp>=1.9.0` (new
  `timelink/mcp` package, declared in `requirements.txt`). Earlier
  session (2026-10-16): `apscheduler`, `passlib`, `argon2-cffi`.
* Docker running `timelinkserver/kleio-server:12.9.588` (:8088) and
  `mariadb:10` (:3307, legacy mhk tests) — reused by the suite.

## Validated state

* Full pytest suite after the 2026-12-21 re-merge of origin/main:
  **555 passed / 14 skipped / 0 failed** (10 min; includes Kleio
  translation tests and the web test files). Merge introduced no
  regressions; conflict resolution was docs-only (roadmap Phase
  1b/1c + D7 bullet preserved from this branch, main's reordered
  Phase 2/2b structure kept).
* Earlier run (2026-10-16, pre-re-merge): 391 passed / 13 skipped /
  6 failed — all 6 explained (argon2 backend; flaky kleio imports,
  since hardened with `kleio_retry`).
* Test runs bump a `translations=N` counter inside tracked `.cli`
  fixtures under `tests/timelink-home/...` — restore with
  `git checkout -- tests/` after runs; do not commit that noise.
* Running the webapp: `cd /Users/jrc/develop/timelink-web-dev &&
  timelink start web` (or `python timelink/web/timelink_web.py
  --port 8000 --directory . --database sqlite`).

## Immediate next actions (in order)

0. ~~Push `timelink-web-dev` to origin~~ done 2026-10-16 (later
   commits pushed too — see git log).
1. ~~Phase 1 hygiene~~ done 2026-10-16 (later session): flaky tests
   hardened (`kleio_retry`), secrets configurable
   (`TIMELINK_STORAGE_SECRET`, `TIMELINK_ADMIN_PASSWORD`,
   `GITHUB_CLIENT_ID`/`GITHUB_CLIENT_SECRET`; committed GitHub OAuth
   secret invalidated by removal), SQL console gated to admins,
   `timelink/app/` deleted with live assets salvaged into
   `timelink/web/` (REST API at `/api`, templates, user-property
   methods), `webapp_settings.py` salvaged. Remaining Phase 1 items:
   CI, branch cleanup, side-branch review.
   Env note: `/api` is exempt from the login redirect and has **no
   auth** yet (the old JWT code was a stub) — add token auth before
   any public deployment.
2. Phase 2 web-interface workstream (owner decision 2026-10-16:
   build the web interface first, then record linking, then GEDCOM —
   see roadmap Phase 2/2b): entity display pages, sources pipeline,
   explore/calendar/families, /api auth. Then `timelink/linking/` package per
   [record-linking-port.md](record-linking-port.md), then web linking
   page — build against the captured UX in
   [mhk-ux-walkthrough.md](mhk-ux-walkthrough.md).
3. Live instance access (owner-provided, temporary credentials kept
   out of this repo): `https://linode.timelink-mhk.net/mhk/`, user
   `beta-tester` level 3, db `beta_tester_db` (Ílhavo parish data).
   Available for re-checking flows during linking-page development.

## Owner decisions (updated 2026-10-27; see [decisions.md](decisions.md))

The three formerly-open questions are now decided: **D5** database-
native free-form search (Solr optional behind a flag), **D6** public
databases without registration + bot protection, no public signup,
**D7** keep MHK per-user link ownership (schema already supports it).
Still open (D6 details only): rate-limit parameters, Google OAuth
timing, how non-OAuth researchers get accounts.

## Branches to clean up AFTER push

* `gsilva-timelink-webapp` — fully contained in baseline, delete.
* `test-jrc-web-merge`, `test-gsilva-web-merge` — retire after
  salvage/push respectively.
* Review separately (not web): `kleio-home-marker-walk` (project
  creation hardening, 161 unique commits), `export_rentities`
  (real-entity export sketch, 1 commit).
