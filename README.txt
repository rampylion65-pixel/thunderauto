THUNDERAUTO V16.1 — 2027 Edition | Deployment and Recovery Guide
===============================================
IMPORTANT: This is an upgrade of the uploaded V15.2 application, not a new
database. Back up your PostgreSQL database and old GitHub code before deploying.
Do NOT delete your old Render service or disconnect existing social accounts
until you have verified the upgraded service. No real social posts were made
during testing. The following steps are for your own authorized channels/Pages.

NEW IN V16.1 — 2027 THEME, UNIQUE TITLES & SEPARATE COMMENT ACCESS
----------------------------------------------------
1) Back up the existing GitHub repository and PostgreSQL database. Extract this
   full ZIP, copy the contents of thunderauto-main into the existing Git repo
   (including hidden .github files, comment_auth.py, comment_auth_policy.py,
   engagement.py, engagement_runtime.py, templates and static assets),
   commit and push to your existing Render-connected GitHub repository. Retain
   the same Render service, environment variables, APP_SECRET_KEY, PostgreSQL
   database, R2 bucket, existing scheduler worker and scheduler token. Migrations
   only add new settings, comment memory/test/authorization tables and job columns.
2) After Render deploy succeeds, open the existing ThunderAuto admin page.
   Existing uploads, old published history and scheduled dates remain untouched.
   Auto Comments is OFF on new profiles. Existing opt-in settings are retained,
   but comment processing waits for the separate grant. No account is disconnected.
3) IMPORTANT FOR THE EXISTING happyworkers.autos DEPLOYMENT:
   The V15.2 ordinary Connect buttons, provider scopes, redirects, account
   selection and publishing credential storage are restored. If you added the
   experimental META_CONFIG_ID=1537787794873131 to Render while diagnosing V16,
   remove ONLY that environment variable to restore your original scope-based
   connection. Keep every other existing environment value. Do not change
   APP_SECRET_KEY or ADMIN_PASSWORD, and do not reset the database.

   Comment authorization is optional and separate. Do not change the original
   Connect buttons to grant it. For Facebook, ensure pages_manage_engagement
   and its required dependencies are available to the Meta app. The logged-in
   user needs the Page MODERATE task. Standard access may be limited to app
   roles; obtain App Review/Advanced Access where required by Meta. If Meta
   requests pages_read_user_content as a dependency, add it in the app's use
   cases only if that permission is available and appropriate. If unavailable,
   do not bypass Meta's permission checks. Posting remains independent.

   Auto Comments > Authorize Facebook comments requests the matching connected
   Page and verifies the grant. By default this uses scope-based login; an
   optional valid Facebook Login for Business USER-access-token configuration
   specifically for comments can be set as META_COMMENT_CONFIG_ID in Render.
   Do not reuse the failed experimental ID automatically or choose pixels,
   ad accounts, Instagram or unrelated assets. The original META_CONFIG_ID
   (if legitimate and previously used) is only for regular publishing login.

   For YouTube, enable the required youtube.force-ssl scope in Google Auth
   Platform > Data Access as appropriate, keeping the existing youtube.upload
   scope. Auto Comments > Authorize YouTube comments asks for the additional
   scope using a separate credential. Choose the intended channel; the
   authorized identity is shown in the dashboard. Automatic comments verify
   that the video belongs to that channel before submission.

   Both optional flows use the existing registered redirect URIs. A new
   thunder_comment_connections table stores the comment authorization encrypted.
   It never overwrites publishing tokens. The local Remove comment access
   button removes only that grant, without revoking the app globally.
   An authorization error or lack of provider access stops comments only.
4) Go to Auto Comments. Select the target profile via the existing sidebar.
   Authorize comment access for the desired platform using the new button.
   Choose YouTube or Facebook, give a direct public video URL, type a relevant
   manual test comment, confirm and Send test comment. A successful API response
   records a real comment ID. Use an owned test video for the most reliable
   result. Tests are individual; a shorter Facebook share URL is not a direct
   video ID. Meta can reject comments if the Page cannot moderate the object.
   A test is not a bulk commenting capability and does not turn automation on.
5) Save a profile category and marketplace, or leave category Auto: the saved
   Smart Upload topic, title/description, profile name and last recognized
   topic are used; unclear categories are marked Not sent. Select
   Enable for this profile & existing schedule. Or confirm Enable for all
   scheduled posts & future posts. It applies to existing profiles; new
   profiles start paused. No schedule or video is recreated or rescheduled.
6) Exactly one first-party comment is queued per eligible job. Existing pending,
   uploading and Facebook-submitted jobs are covered; older already-public
   history is deliberately excluded. YouTube must be public and not for kids;
   Facebook must be confirmed Published. The comment includes a relevant
   WhyFasty category link + affiliate disclosure. Links in YouTube Shorts
   comments are non-clickable by YouTube design; set channel profile links too.
7) Statuses: Queued, Sending, Posted, Retry (read-only processing delay),
   Not sent (known no comment was sent), Needs review (uncertain outcome),
   Skipped. Never retry an uncertain delivery blindly. The durable global
   comment memory prevents exact normalized auto-comment reuse; the finite
   template pool stops safely if exhausted. Pause settings any time; an
   already-submitted comment cannot be recalled. Live permissions and video
   eligibility still depend on the platforms.
8) Smart Upload > review: click Regenerate titles to refresh titles and
   generated descriptions without moving schedule slots. Previously scheduled
   titles remain in permanent memory, including deleted jobs. Preview titles
   excluded within the current wizard session; the commit checks global title
   memory and near-duplicates again. Topic-specific templates are included
   locally (no new AI API key); add new phrases/library titles if a topic pool
   runs out. This is not a video-content or live-trend analysis service.
9) The existing V15.2 dispatch worker and GitHub backup transport generic task
   objects and can process the additional Comment task without a worker change.
   Upload and verification tasks retain their original order; comments follow.
   Review Comment status and actual comment ID before enabling all profiles.

Testing: run PYTHONPATH=. python -m unittest discover -s tests -p 'test_*.py'
and the existing disposable PostgreSQL integration test. Do not test against
production data. All automated tests use fake or local data; real comments
require the administrator's explicitly confirmed test after deployment.

NEW IN V15.2 — ALL-PROFILE AUTOMATIC SCHEDULER
------------------------------------------------
Each connected workspace has independent due YouTube and Facebook work. One
eligible due job per profile/platform is dispatched per batch, oldest first.
Future jobs, disabled/manual-only jobs, blocked accounts, known remote IDs,
and in-flight uploads are not automatically published. Facebook submissions
are checked separately for confirmed publishing. All existing database data,
account tokens, schedules, title memory and R2 files are retained.
The dispatcher prioritizes profiles that ran least recently, up to 14 per
upload platform and 12 verification groups per batch. Two task requests run
concurrently. Unprocessed due work is picked up in a later cycle. This is not
a guarantee of minute-exact publishing during host sleep, long uploads, API
outages, quotas or a large backlog. Do not manually publish future videos to
compensate for a late scheduler.

SET UP THE PRIMARY CLOUDFLARE 1-MINUTE CRON (after deploying V15.2)
1) In Render, confirm the Start Command is:
     gunicorn --timeout 420 --threads 3 app:app
2) Open your Cloudflare dashboard -> Workers & Pages -> your scheduler Worker.
   If you do not have a scheduler Worker, create a dedicated Worker.
   Do not overwrite a Worker that serves your website or other applications.
3) Edit code, replace the scheduler-only Worker code with the complete file
   cloudflare/scheduler-worker.js from this ZIP, and deploy. The Worker calls
   https://happyworkers.autos (not a new domain).
4) Worker Settings -> Variables and Secrets -> add/retain the secret
   SCHEDULER_TOKEN. It must be EXACTLY your existing Render SCHEDULER_TOKEN.
   Never put the secret in source code, chat, screenshots or GitHub files.
5) Worker Settings -> Triggers / Cron Triggers -> add or retain one cron:
     * * * * *
   Delete any obsolete scheduler-only trigger/Worker that calls the old
   /scheduler/run endpoint once you have deployed and verified this Worker.
6) Wait for the trigger to propagate. In Worker logs, look for per-profile
   Facebook/YouTube/Verify results. In ThunderAuto, choose each profile and
   check Scheduler activity and Schedule. A Dispatch heartbeat shows a batch
   scan, not proof that every upload succeeded. "facebook_submitted" means
   Meta accepted the request; "Published" requires the later verification.
7) GitHub Actions now runs a coordinated backup batch about every 10 minutes
   (GitHub may delay schedules). Keep its existing SCHEDULER_TOKEN secret.
   Cloudflare and GitHub share a database lease; overlapping batches skip
   with dispatch_busy. A failed or interrupted batch releases its lease or
   it expires after 15 minutes. An interrupted upload is paused for review
   instead of blindly retrying. Do not repeatedly press Run workflow.

Existing video upload grants remain usable if the original database,
APP_SECRET_KEY, R2 and OAuth credentials are unchanged and tokens remain valid.
V16.1 comment permissions require the separate Comment Access grant. Regular
  publishing is not reauthorized or disconnected.
Create a distinct profile for every Facebook Page/YouTube channel you intend to
manage and make sure it is connected. Only connected, eligible work is dispatched.

NEW IN V15.1 — SMART BULK RESCHEDULE (OVERDUE)
-----------------------------------------------
1) Open ThunderAuto -> Smart reschedule (sidebar, Video queue or Schedule).
2) Select the active profile. The scope is overdue automatic pending jobs and
   eligible overdue failed jobs. Future schedules and published/submitted/
   uploading jobs are preserved. Manual-only pending jobs are not auto-enabled.
3) Click Preview smart schedule. This is read-only. No video is published,
   uploaded, deleted or rescheduled during preview.
4) Review old/new IST times. Each platform gets at most two scheduled slots per
   day (06:30 and 17:30 IST). Existing future jobs have priority regardless of
   time. Existing jobs and known starts today count toward capacity; already
   overbooked days are not made worse. Unused posting windows fill from today,
   provided at least five minutes remain, otherwise from the next available day.
   If one platform has a backlog, the other platform's schedule stays independent.
   This is a planning cap, not a guarantee of actual daily posting times:
   GitHub Actions may be delayed, and manual Publish now can bypass the schedule.
5) Unsafe overdue auto jobs (e.g. same source already queued on the same platform,
   missing R2 source marker, missing YouTube audience, remote ID/uncertain stage)
   are shown as 'Will be paused for review'; applying sets Needs review and
   disables automatic publishing for those entries. In-flight jobs are untouched.
   Old failed jobs without a recorded upload stage stay skipped unless you
   explicitly check that EVERY such old video was never published and enable
   the legacy checkbox before preview. Ambiguous stages must be resolved using
   Recover failed and destination status inspection. Some verified-failed
   Facebook jobs can be rescheduled; their original IDs are recorded in notices.
   Exact source-key checks are scoped to the active profile and platform;
   different reuploads/content hashes or removed history cannot be detected.
6) Review, tick the approval box, then Apply smart reschedule. Existing IDs,
   titles, descriptions, original R2 references and account tokens are retained.
   Application uses an atomic database transaction and signed preview token
   (valid 15 minutes). If another scheduler/queue operation changes the plan,
   regenerate the preview. Reapplying an already-used plan is rejected if it
   changed the queue. No actual publish is triggered by Apply.
   No external API is called; actual object availability is checked when the
   existing publishing engine runs. A missing R2 object still needs reupload.
7) Confirm the new times in Schedule. The existing GitHub Actions scheduler
   runs the jobs as a backup; install the Cloudflare Worker above for primary scheduling.
   Run the feature separately for each profile. If you want to prevent any
   backlog jobs being published while you review, temporarily disable the
   existing GitHub workflow, apply the plan, and re-enable it afterwards.
   A scheduler already in progress may still finish; do not use Publish now
   or Process next due job while preparing the reschedule.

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
V15.2 dispatches due jobs per profile independently for Facebook and YouTube.
The Cloudflare 1-minute cron is the primary scheduler and GitHub Actions is the
coordinated backup. See the setup instructions at the top of this guide.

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
V15.1: additionally verified two-per-platform planning, existing future slots,
read-only preview, profile isolation, duplicate holds, signed preview, stale/replay
rejection, atomic application, and responsive browser controls using test data.
The live Render, Cloudflare, Google and Meta accounts were not accessed. Staging
and the single-video acceptance test above are necessary before relying on it.
V15.2: see tests/test_dispatch.py for isolated dispatch logic tests and
tests/integration.py for expanded PostgreSQL endpoint integration coverage.
The updated PostgreSQL integration tests require a real test database;
verify them in staging before depending on the new scheduler.
The exact old scheduler failure was not proven by the earlier logs; check Github
Actions result and Render log if the upgraded scheduler returns an error.

Official implementation references:
Meta Facebook API Reels Publishing collection:
https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api
GitHub workflow troubleshooting:
https://docs.github.com/en/actions/how-tos/troubleshoot-workflows
