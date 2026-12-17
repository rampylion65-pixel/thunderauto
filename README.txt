THUNDERAUTO V15 — Deployment and Recovery Guide
===============================================
IMPORTANT: This is an upgrade of the uploaded V14 application, not a new
database. Back up your PostgreSQL database and old GitHub code before deploying.
Do NOT delete your old Render service or disconnect existing social accounts
until you have verified the upgraded service. No real social posts were made
during testing. The following steps are for your own authorized channels/Pages.

1. UPDATE EXISTING GITHUB REPOSITORY
----------------------------------
1) Extract the ZIP. Open the thunderauto-main folder.
2) Replace the corresponding files at the ROOT of your existing repository.
   Include the hidden .github/workflows/scheduler.yml and the new static folder,
   engine.py and templates. Do not put the whole folder inside another folder.
3) Commit to your default branch (usually main). Keep the old commit for rollback.
4) In Render, open your existing web service -> Settings.
   Build command: pip install -r requirements.txt
   Start command: gunicorn --timeout 420 --threads 3 app:app
5) Deploy latest commit. Keep ALL existing environment variables unchanged
   unless a configuration change is explicitly needed. The database migrations
   add columns/tables; they do not reset jobs, profiles or connections.
6) Open https://happyworkers.autos, check your profile and account connections.
   Verify the old queue and title history are still present.

2. FIX FACEBOOK AUTO POSTING
----------------------------
The original scheduler processed Facebook only when no YouTube job was due.
V15 runs separate scheduler requests for Facebook, YouTube and verification.
The provided workflow runs approximately every five minutes, subject to GitHub
scheduling delays. It processes at most one due upload per platform per cycle.

GitHub -> repository -> Actions -> Thunder scheduler -> Run workflow.
If Actions is disabled, enable the existing workflow. Make sure it is on main.
In repository Settings -> Secrets and variables -> Actions, retain the secret
named SCHEDULER_TOKEN. It must match the Render SCHEDULER_TOKEN exactly.
Never print, screenshot or share it.

In the new website:
- Accounts -> Facebook -> Test connection checks Page-token identity.
- Video queue -> select Facebook, Pending.
- Publish now on ONE eligible video to test immediately, or use
  Process next due job with Facebook selected for one due video.
- Submitted to Facebook means Meta accepted the publish request; processing
  is not yet confirmed. Verification runs automatically; Check status is
  available manually. Published means Meta reported ready and publishing complete.
- Needs review shows a sanitized API code or diagnosis. For code 190 reconnect
  the correct Page. For code 10/200 check Page/App publishing permissions.
  For code 100 check video format, Reel eligibility and API configuration.
  Check Meta Business Suite / your actual Page to confirm destination visibility.

V15 defaults to Meta hosted-Reel transfer using a private R2 signed GET URL
(valid one hour, only sent to Meta's official upload endpoint). This avoids
downloading Facebook videos onto Render. Your R2 bucket does NOT need to be public.
If Meta rejects hosted URLs, set META_UPLOAD_MODE=local in Render and redeploy.
Local mode uses application/octet-stream and checks disk space first.
The API uses your current META_GRAPH_VERSION (default v24.0), App ID, secret,
redirect URL, optional configuration ID and the selected Page token.
Testing/Advanced Access and Page-role restrictions still apply. No implementation
can guarantee delivery if Meta denies access, rate-limits, or rejects content.

3. RECOVER FAILED VIDEOS
------------------------
Recover failed -> choose eligible videos (up to 100 per request) -> choose future
IST start time and spacing -> choose placement (fill open times or continue after
existing schedule) -> confirm that the destination has NO duplicate video ->
Reschedule selected.
- No video reupload required if the R2 object still exists.
- Published or submitted jobs must not be blindly retried. Known Facebook Reel
  IDs must be checked; only Meta-confirmed failure is eligible to reschedule.
- For historical failed jobs with no remote ID, inspect the destination manually
  because the old V14 app did not record every remote ID.
- A failed YouTube job with a remote ID cannot be resent. Legacy YouTube entries
  without audience need an explicit audience choice.
- Keep original title to retry the same content, or choose new unique title.
- The app retains the old title memory and does not reuse it for new videos.
- A storage-cleaned or legacy local-file job cannot be recovered without the
  source video. Upload the original file again only after checking that it is
  not already published.
- Backlog is not deleted automatically. Existing due pending jobs will resume
  publication as scheduler runs. Future entries retain their schedule.

4. PORTABILITY: MOVE TO ANOTHER RENDER SERVICE
----------------------------------------------
Render hosts application code only. Existing external PostgreSQL stores social
tokens, notifications, title history, profiles and jobs. R2 stores source videos.
To move to another authorized host or Render account:
A. While the old service is available, privately record all environment variable
   values from its Render dashboard (use a password manager). Do not commit
   secrets or put them in a ZIP. .env.example lists the variable NAMES only.
B. Confirm the database and R2 are external, not tied to the suspended account,
   and back up PostgreSQL using your provider's backup feature or pg_dump:
     pg_dump --format=custom --file=thunder-backup.dump "$DATABASE_URL"
   Keep the backup encrypted and private. The backup contains encrypted OAuth
   tokens and account/job data. Keep/backup R2 objects separately as needed.
C. Keep exactly the same APP_SECRET_KEY. This is critical. V14 derived the key
   as follows when APP_SECRET_KEY was not set:
     sha256((OLD_ADMIN_PASSWORD + OLD_YOUTUBE_CLIENT_SECRET).encode()).hexdigest()
   If your V14 service never had an explicit APP_SECRET_KEY, preserve the old
   ADMIN_PASSWORD and YOUTUBE_CLIENT_SECRET until after migration, OR run
   the included migration_key.py offline on your own computer and privately
   store its output as APP_SECRET_KEY. Use the EXACT OLD values, not new ones.
   This preserves the encryption key and existing tokens. The script does not
   send the values anywhere. If APP_SECRET_KEY already existed, simply copy it.
D. Create a new service from the same repository and add all the old environment
   values (especially DATABASE_URL, R2_*, APP_SECRET_KEY, YOUTUBE_*, META_*,
   SCHEDULER_TOKEN). Do not use randomly generated replacement secrets.
E. Configure the same custom domain happyworkers.autos on the new host. Follow
   Render DNS and TLS instructions. Keep YouTube and Meta OAuth callback URLs
   exactly as configured now. Change DNS to the new service only when ready.
   Avoid running old and new publishing schedulers simultaneously. Stop the old
   service when ready to switch, and verify HTTPS/domain on the new service.
F. Open the new service and verify queue, accounts, test connection, and then
   one real publication. The GitHub workflow still calls the same domain.
   Hosting changes alone do not require OAuth reconnection if the external data,
   original encryption key and OAuth configuration are retained. Revoked/expired
   tokens, lost keys, changed OAuth app or deleted backing data still require
   recovery or reconnection. This is portability, not a guarantee that any hosting
   provider will continue service or that suspended environments can be bypassed.

5. NEW FEATURES
---------------
- Clean responsive design, light/dark mode, subtle motion, search and filters.
- Smart Upload: separate unique titles for each selected platform; choose
  language, topic, library/hybrid/internal source, schedule, then edit previews.
- Exact normalized title reuse is blocked across profiles, platforms, deleted
  jobs and render migrations. Similar word-order/overlap checking is heuristic,
  not perfect semantic similarity. The offline library of combinations is
  finite; add/import more relevant phrases if exhausted. No external AI key
  required; the title generator does not inspect video content or live SEO trends.
- Smart uploads stage one file at a time (95 MB per video). Keep browser open
  while staging. Resume already staged drafts; not byte-level resume.
- Accounts and job metadata remain in your existing database.
- In-app notification bell polls every 30 seconds when dashboard is open.
  Optional Telegram alerts: configure TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
  in Render. They send job result notices; no account credentials are included.
  Delivery is best effort and not a guaranteed outbox. No OS push notifications.
- Temporary files are cleaned after upload; abandoned V15 work directories
  older than 24 hours are swept when starting or running the scheduler.
  Temporary disk free space is visible in Settings. R2 cleanup is explicit
  and only for verified published entries with no other retained job reference.
- Public privacy, terms and deletion instructions remain at their original paths.

6. TESTS AND LIMITATIONS
------------------------
Run offline helper tests:
  python -m unittest discover -s tests -p "test_*.py" -v
Run integration tests with a disposable PostgreSQL URL:
  THUNDER_TEST_DATABASE_URL=postgresql://... PYTHONPATH=. python tests/integration.py
The test creates a random temporary schema and cleans it. NEVER run against a
production database. External Meta, YouTube and storage calls are mocked, not live.
Locally verified: Python compilation, JavaScript syntax, Flask template rendering,
real PostgreSQL legacy-table migration and old-key decryption, Facebook submit and
verify status, scheduler platform separation, authorization and CSRF, reschedule,
duplicate title rejection, account-health blocking, YouTube token-refresh persistence and notifications.
The live Render, Cloudflare, Google and Meta accounts were not accessed. Staging
and the single-video acceptance test above are necessary before relying on it.
The exact old scheduler failure was not proven by the earlier logs; check Github
Actions result and Render log if the upgraded scheduler returns an error.

Official implementation references:
Meta Facebook API Reels Publishing collection:
https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api
GitHub workflow troubleshooting:
https://docs.github.com/en/actions/how-tos/troubleshoot-workflows
