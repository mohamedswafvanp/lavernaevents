## 7. Findings: bugs and bottlenecks

Nothing below has been fixed. Each item has its evidence and a proposed fix that waits for approval.
Throttle changes are proposed **through environment variables only**.

### B1. Concurrent selfie searches crash web workers (blocker)

**Evidence.** Baseline run `20261217-205525` (`--workers 3 --threads 2`, the deploy unit's flags):
during the 7-minute selfie scenario gunicorn logged **46 × SIGSEGV and 24 × SIGABRT**, i.e. 68 new
worker processes. 219 of 581 selfie requests and 118 of 2,088 probe requests (health check and RSVP
page, not selfie related) failed with "connection reset by peer"/EOF: a crashing worker takes down the
request on its other thread too. The diagnostic run `20261217-213426`, identical except
`--threads 1`, had **0 crashes and 0 failed requests** under the same load (sections b4/b5). The smoke
run (2 concurrent selfies) never triggered it.

**Cause.** `qr_codes/services.py` calls `face_recognition.face_locations()` / `face_encodings()`
(dlib) with no lock. With gthread workers two selfies can run inside dlib in one process at the same
time, and dlib's detector/encoder are not safe for that. The Celery face scan is not affected (prefork
processes, one task each).

**Proposed fix.** (a) A process-wide `threading.Lock` around the dlib calls in
`qr_codes/services.py` (small, safe, keeps `--threads 2` for everything else); and (b) the selfie pool
of recommendation R1, so dlib never runs in the main workers at all.

### B2. Selfie search slows the whole site down

**Evidence.** With `--threads 1` (no crashes), 10 concurrent selfies gave selfie p95 6.1 s and the
probe (health + RSVP page) p95 **8.5 s, median 3.3 s**; at 20 concurrent selfie p95 10.8 s. The
concurrency ramp (b5) shows the pool saturating at about **1.3 selfies per second** for 3 workers on
this laptop (about 1.1–2.5 s of CPU per selfie at low load); beyond that every extra concurrent
selfie only adds queueing, and ordinary pages queue behind it (probe p95 2 s at 10, 7.8 s at 20,
19 s at 40 concurrent). Selfies were generated images (section b): real faces add encoding with 10
jitters, so real selfies are at least this slow.

**Proposed fix.** A separate selfie pool with a concurrency cap (R1, R3). Moving selfie search to
Celery (asynchronous) would also isolate it, but the decision of 2026-12-17 was to keep it
synchronous; revisit only if the pool is not enough.

### B3. Photo upload: most of a 100-photo batch is refused

**Evidence.** Upload run `20261217-214730`: 5 organizers × 100 photos, 3 at a time like
`useUploadQueue.ts`: **342 of 500 uploads answered 429**; each organizer ended with 30–32 photos
stored. The `upload` throttle is 30/min per user; three parallel uploads of a 3 MB photo take about
0.3–2 s each on this machine, so the page reaches 30 within the first minute. The page does not retry,
so the organizer must press "Retry failed" repeatedly. (6 more uploads show as network errors: the
server answered 429 and closed the connection while the client was still sending the body; behind
nginx, which buffers the body, these arrive as plain 429s.) Uploads that were accepted were stored and
scanned (queue drained in 224 s for 152 photos, worker peak 494 MB of its 2 GB cap).

**Proposed fix.** Now, env only: `THROTTLE_UPLOAD=200/min` (the plan's storage limit stays the real
guard). Later (frontend): retry a 429 after its `Retry-After`/wait time instead of marking the photo
failed.

### B4. Bulk SMS send stops when two sends overlap; one send is close to the limit

**Evidence.** Bulk run: the single 500-guest send finished cleanly (500 of 500, quota 500 = SMS 500,
0 duplicates), but only because the mock waits about 300 ms per SMS (a 10-guest batch took 3.2–3.6 s,
about 18 batches/min). The same send started twice ("two tabs") made **both loops stop with 429 after
15 batches**: 150 of 500 guests reached, the page says "Sending was interrupted". No duplicate SMS
and the quota stayed exact (the send lock works). If Fast2SMS answers faster than about 180 ms per
SMS, a single send also passes 30 batches/min and stops.

**Proposed fix.** Env: `THROTTLE_SEND=120/min`. Frontend later: on 429 wait and continue from
`next_after_id` (safe: `skip_already_sent` prevents duplicates, as this run shows).

### B5. Guests behind one IP are throttled (venue Wi-Fi, carrier NAT)

**Evidence.** RSVP from one IP at 50 guests/min: **46 of 166 requests (28 %) answered 429**
(`guest_public` 60/min and `anon` 120/min per IP; each guest makes 2–3 requests). Selfie from one IP:
9 of 16 selfies refused in 20 s (`selfie` 6/min per IP). Indian mobile carriers put many users
behind shared addresses (CGNAT), so this happens outside venues too.

**Proposed fix.** Env: `THROTTLE_GUEST_PUBLIC=300/min`, `THROTTLE_ANON=600/min`,
`THROTTLE_SELFIE=20/min`, `THROTTLE_SELFIE_HOUR=120/hour`. Selfie CPU is protected by the pool cap
(R3), not by the per-IP limit.

### B6. Several delete paths leave stored files behind (section 4)

**Evidence.** `check_file_cleanup.py` ran 14 delete paths for real. Correct: organizer event delete,
delete-my-account, admin-panel user delete, gallery media delete, organizer custom-template delete.
Wrong: admin-panel template delete (preview/background images stay), organizer guest delete
(invitation card image and PDF stay), and every Django `/admin/` delete (event page and "delete
selected", user, gallery media, template, guest). Admin-panel user delete **fails** for an organizer
whose own template was used for a card (`Invitation.template` is PROTECT), with the misleading
message "This user has payment or other records that must be kept".

**Proposed fix (approved for a separate branch `fix/delete-file-cleanup`, not started):**
`delete_guest` and admin `delete_template` remove their files after the commit; admin `delete_user`
deletes the user's events first, then the user, with a correct message when real payment rows block
it; the Django `/admin/` delete action is removed for Event, User, Guest, GalleryMedia and
InvitationTemplate; a test per path. The weekly orphan sweep (`sweep_orphan_files`, report only)
remains the backstop.

### B7. Login costs about 0.4 s of CPU (by design)

**Evidence.** 100 organizers logging in within 30 s: login p95 **1.36 s** (p50 0.72 s); one
PBKDF2 hash takes 414 ms here (Django 6 default, 1,500,000 iterations). Dashboard pages stayed fast
(p95 32–50 ms) but their p99 rose to 230–490 ms while logins held the threads. Not a bug.

**Options.** Accept it and set the login target to p95 < 1.5 s (logins are rare compared with page
views); or switch to Argon2id (`argon2-cffi`, a new dependency: needs your approval), tuned to about
50–100 ms. Lowering PBKDF2 iterations is not recommended.

### Ordinary traffic: plenty of headroom

RSVP burst (500 guests in 8 minutes): p95 38 ms (page) and 46 ms (answer), 0 errors, 494 of 500
guests answered (6 still reading when the run ended). Ramp (mixed RSVP, dashboard, health): p95 under
100 ms up to about **145 req/s**, under 1 s up to about **172 req/s**, past 2 s at about 182 req/s;
no errors at all, the limit is CPU queueing (89 % CPU, with k6 and Postgres on the same machine).
Launch-day RSVP peaks are a few requests per second. Postgres connections never passed 8 and swap
stayed at 0. A normal web worker uses about **86 MB**.

## 8. Recommendations

**R1. Two gunicorn pools.** Keep the main service as it is (`--workers 3 --threads 2`, about 90 MB
per worker). Add a selfie service (for example `laverna-selfie.service`, its own socket) with
`--workers 2 --threads 1 --timeout 60 --max-requests 500`, and route `POST /api/qr/<token>/selfie/` and
`GET /api/events/<id>/gallery/face-scan/` (it also loads the face library) to it in nginx. Each selfie
worker costs about **650 MB** once the library is loaded (measured peak 640 MB). Add the B1 lock in any
case.

**R2. VPS size: 8 GB RAM, 4 vCPU.** Budget: main pool 3 × 90 MB, selfie pool 2 × 650 MB, Celery
worker cap 2 GB (measured peak 0.5–0.6 GB at concurrency 2), Postgres ~0.7 GB, Redis 0.1 GB, OS and
nginx 0.6 GB: about 5 GB with the cap, 3.6 GB at measured peaks. 4 GB works only with one selfie
worker and the Celery cap lowered to 1.2 GB, with no headroom for an upload burst. This matches
the launch checklist (≥ 4 GB, 8 GB recommended).

**R3. Selfie concurrency cap.** On this laptop 3 single-thread workers served about 1.3 selfies/s
and kept p95 under 10 s up to about 20 in flight. For a 2-worker selfie pool start with **at most 10
selfies in flight** (nginx `limit_conn` on the selfie location; above it answer 503 and let the scan
page say "Busy, please try again in a minute"), then adjust from the staging run with real faces.

**R4. Throttles (env only).** `THROTTLE_UPLOAD=200/min`, `THROTTLE_SEND=120/min`,
`THROTTLE_GUEST_PUBLIC=300/min`, `THROTTLE_ANON=600/min`, `THROTTLE_SELFIE=20/min`,
`THROTTLE_SELFIE_HOUR=120/hour`. These are starting values, to be checked again on staging.

**R5. Order.** B1 (crash) is a launch blocker: lock + selfie pool before launch. B3–B5: the env
values now, frontend retry-on-429 in a later phase. B6 on its own branch. B7: decide on the target or
on Argon2.

**R6. Staging re-run** with real (consented or synthetic) face photos in `loadtest/fixtures/faces/`,
nginx in front, R2 storage and the R1 layout, using the commands in section 9.

### Run notes

- Baseline: run `20261217-205525` (all scenarios, deploy flags). Its upload step failed inside k6
  (a kit bug: k6 only lets a script open files that the first init pass opened; the smoke run used
  only 2 photos, so it did not show). After the fix, upload was measured alone in run
  `20261217-214730` (same machine, same flags). Diagnostic run `20261217-213426`: selfie scenarios
  with `--threads 1`, everything else identical.
- No face fixtures were supplied: every selfie number is from generated images (section b).
- All three runs used throwaway containers on 55432/56379, which were removed afterwards; the tagged
  data was deleted by `cleanup.py` at the end of each run (0 tagged users left).
