# Lucky Hackmind · Daily Cyber Brief agent

Every morning, ready by about **08:00 JST**, this agent:

1. **Researches** the last 24 hours of security news (The Hacker News, BleepingComputer, Krebs, SecurityWeek, Dark Reading, The Record, CISA advisories), the **CISA KEV** catalog, AI news, and trending open-source security tools on GitHub.
2. **Selects** the most important items: it skips anything already posted, merges the same story from different sites, and ranks **actively exploited → major breaches → widely used software** first.
3. **Writes** the post with Claude: Top 3 news, an AI update, Tool of the Day, Learning Pathway Day N, and a practical tip. A **fact checker** then rejects invented CVEs, invented numbers, copied sentences, model-written links and any attack commands.
4. **Draws** a 1080×1080 branded image card.
5. **Emails you the draft** and waits for your **Approve** click (approval mode).
6. **Publishes** to your Facebook Page, Instagram and LinkedIn, logs the result and emails you if anything fails.
   The daily video can also go to **YouTube Shorts and TikTok** ([setup](#tiktok-and-youtube-shorts-optional)).

Nothing is ever posted unless you set `DRY_RUN=false`. See `samples/2026-12-06/` for a full example day (all three posts and the image card).

```
 22:07 UTC ─► draft job ──► GitHub Pages (hosts card.jpg) ──► publish job ──► Facebook / Instagram / LinkedIn
 (07:07 JST)   research       Instagram needs a public          waits for your     each platform independent;
               rank, write    image URL                         Approve click      failures → email
               card, email
```

---

## What you need before you start

| You need | Notes |
|---|---|
| A **Facebook Page** | A personal profile, even in *professional mode*, is **not** a Page, and Meta's API cannot post to personal profiles. Create a Page called "Lucky Hackmind" (step 2a). |
| An **Instagram professional account** (Business or Creator) **linked to that Page** | Switch in the Instagram app (step 2b). |
| Your **LinkedIn** personal account | The agent posts to your personal profile. |
| A **GitHub** account | The repository must be **public** (free GitHub Pages and the free approval button need it). No secrets are stored in the code. |
| A **Gmail** account | For alerts, using an *app password*. |
| An **Anthropic API key** | For writing the posts (small daily cost). |
| Python 3.11+ on your computer | Only for the one-time setup scripts and local testing. |

---

## Step 1: Put the code on GitHub

1. Create a new **public** repository on GitHub, e.g. `lucky-hackmind-agent`.
2. Upload this folder (or `git init`, `git add .`, `git commit`, `git push`).
3. On your computer:
   ```bash
   cd lucky-hackmind-agent
   python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
   pip install -r requirements.txt -r requirements-dev.txt
   cp .env.example .env                                     # fill it in as you go; never commit .env
   python -m pytest -q                                      # should say "passed"
   ```

## Step 2: Facebook Page + Instagram (Meta)

### 2a. Create the Facebook Page
Facebook → **Menu → Pages → Create new Page** → name it *Lucky Hackmind*, category e.g. *Education* or *Community*. (Your personal profile stays separate.)

### 2b. Make Instagram professional and link it
Instagram app → **Settings → Account type and tools → Switch to professional account** (Business or Creator). Then in **Meta Business Suite** (business.facebook.com) or the Page settings, **link the Instagram account to the Lucky Hackmind Page**.

### 2c. Create a business portfolio
Go to **business.facebook.com** → create a business portfolio (free) and add your **Page** and **Instagram account** to it (**Settings → Accounts → Pages / Instagram accounts**).

### 2d. Create a Meta Developer app
1. Go to **developers.facebook.com → My Apps → Create app**.
2. Pick the use cases for **managing a Page** and **managing content on Instagram** (wording changes over time; choose the ones that mention Pages and Instagram publishing). Connect it to your business portfolio.
3. You can leave the app in **Development mode**. Because you are the app's admin and it only posts to *your own* Page, no App Review is needed.
4. Note the **App ID** and **App Secret** (App settings → Basic). They go into `META_APP_ID` / `META_APP_SECRET` (used only for the token health check).

### 2e. Get a token that never expires (recommended: System User)
1. **business.facebook.com → Settings → Users → System users → Add** (role: Admin or Employee).
2. **Assign assets** to the system user: your **Page** (full control) and your **Instagram account**, plus the **app**.
3. Click **Generate token**, choose your app, set **expiry: Never**, and tick these permissions:
   `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, `business_management`.
4. Copy the token into `.env` as `META_ACCESS_TOKEN`.

> **Alternative:** a long-lived *user* token from the Graph API Explorer works too, but it expires after about 60 days. The health check emails you 7 days before it does.

### 2f. Find your Page ID and Instagram ID
```bash
python scripts/meta_check.py
```
It prints whether the token is valid, when it expires, its permissions, your **`META_PAGE_ID`** and your **`META_IG_USER_ID`** (a long number, not your @username). Put both in `.env`.

## Step 3: LinkedIn

1. Go to **linkedin.com/developers/apps → Create app**. LinkedIn asks you to associate the app with a LinkedIn Page; if you don't have one, create a simple "Lucky Hackmind" page first (it's only used for the app listing).
2. **Products** tab → add **Share on LinkedIn** (gives `w_member_social`) and **Sign In with LinkedIn using OpenID Connect** (lets the script find your person URN).
3. **Auth** tab → copy **Client ID** and **Client Secret** into `.env` (`LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`) and add the redirect URL `http://localhost:8765/callback`.
4. Run:
   ```bash
   python scripts/linkedin_auth.py
   ```
   Your browser opens, you click **Allow**, and the script prints `LINKEDIN_ACCESS_TOKEN`, `LINKEDIN_PERSON_URN` and `LINKEDIN_TOKEN_EXPIRES_AT`.

**Renewing:** LinkedIn tokens last **60 days**. About 7 days before expiry you'll get an email; run the script again and update the three GitHub secrets (2 minutes).

## Step 4: Gmail app password
1. Turn on **2-Step Verification** for your Google account.
2. Go to **myaccount.google.com/apppasswords**, create one named "Lucky Hackmind agent", and copy the 16 characters.
3. `.env`: `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, and optionally `NOTIFY_EMAIL` (where alerts go; defaults to the same address).

## Step 5: Anthropic API key
**console.anthropic.com → API keys → Create key** → `.env`: `ANTHROPIC_API_KEY`. Set a monthly spend limit in the console if you like.

## Step 6: Test locally in DRY_RUN (nothing is posted)
```bash
python scripts/meta_check.py           # Meta token OK?
python -m agent.main health --no-email # all tokens OK?
DRY_RUN=true python -m agent.main run  # full day: research → write → card → (no publish)
```
Open `output/<today>/preview.md` (all three posts, character counts, and *why* each story was chosen) and `output/<today>/card.jpg`.

Offline test with the included sample (no API keys needed):
```bash
DRY_RUN=true python -m agent.main run --date 2026-12-06 --no-email \
  --fixture samples/2026-12-06/research_fixture.json --components samples/2026-12-06/components.json
```

## Step 7: Add GitHub Secrets and Variables
Repository → **Settings → Secrets and variables → Actions**.

**Secrets** (New repository secret):

| Name | Value |
|---|---|
| `ANTHROPIC_API_KEY` | from step 5 |
| `META_ACCESS_TOKEN` | system-user token (step 2e) |
| `META_PAGE_ID` | from `meta_check.py` |
| `META_IG_USER_ID` | from `meta_check.py` |
| `META_APP_ID`, `META_APP_SECRET` | optional, better health check |
| `LINKEDIN_ACCESS_TOKEN` | from `linkedin_auth.py` |
| `LINKEDIN_PERSON_URN` | `urn:li:person:...` |
| `LINKEDIN_TOKEN_EXPIRES_AT` | `YYYY-MM-DD` |
| `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET` | lets the health check ask LinkedIn for the exact expiry |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `NOTIFY_EMAIL` | step 4 |
| `BUFFER_API_KEY` | optional: [TikTok and YouTube Shorts](#tiktok-and-youtube-shorts-optional) |

**Variables** (Variables tab → New repository variable):

| Name | Value | Meaning |
|---|---|---|
| `DRY_RUN` | `true` at first, `false` when you're ready | `true` = never post |
| `APPROVAL_MODE` | `true` | wait for your Approve click before posting |

## Step 8: Turn on GitHub Pages (hosts the image cards)
**Settings → Pages → Build and deployment → Source: GitHub Actions.** Cards will be served at `https://<your-username>.github.io/<repo>/cards/YYYY-MM-DD.jpg`. Instagram downloads the image from there.

## Step 9: Set up the approval button
**Settings → Environments → New environment** → name it exactly **`publish-approval`** → tick **Required reviewers** → add **yourself** → Save. (Leave "Prevent self-review" **off**.)

Each morning you get two emails: the agent's draft (all three posts + card attached) and GitHub's "review pending deployment". Click **Review deployments → Approve** to post, or **Reject** to skip the day. A draft older than 30 hours is never posted.

To post automatically without approval later: set the variable `APPROVAL_MODE` to `false`.

## Step 10: Enable and run
1. **Actions** tab → enable workflows if asked.
2. **Daily cyber post → Run workflow** with **Dry run ✓** → check the run, the email, and `output/` in the repo.
3. When happy: set variable **`DRY_RUN` = `false`**. From then on it runs every morning and the draft is ready by about 08:00 JST.

(GitHub often starts scheduled runs 15–60 minutes late, so the job is scheduled at 07:07 JST: `7 22 * * *` in UTC, because Japan is UTC+9 and 07:07 JST is 22:07 the previous day in UTC. With approval mode on, the post goes out the moment you approve.)

---

## Everyday use

| What | Where |
|---|---|
| Today's draft, posts and card | `output/YYYY-MM-DD/` (`preview.md` shows why each story won) |
| What was posted, post IDs/URLs, errors | `logs/YYYY-MM-DD.json` |
| Everything ever posted (for de-duplication) | `state/posted_history.json` |
| Learning Pathway progress | `state/curriculum_progress.json` |

**Skipped days:** if research finds fewer than 3 good new stories (or no new tool), nothing is posted and you get an email explaining why.
**Partial failures:** each platform is independent. If Instagram fails but Facebook and LinkedIn succeed, you get an email; re-running the workflow retries **only** the failed platform (no duplicates).

## Daily video (Reel with AI voice-over)

Every morning the agent also makes a vertical video (1080x1920, about 45-85 s) from the **same checked
content** as the image post, read by an AI voice. The order is: **the day's lesson in simple words first**
("Learn cybersecurity in simple words, one lesson a day. Today's lesson: ..."), then the 3 stories, a quick
tip, the **Tool of the Day last** (short), and "follow". There is no date in the video or its captions.

- **Voice:** [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), a free open-source voice model that runs on
  GitHub's machine (no paid service, no extra key). The music is generated by the agent, so there are no copyright problems.
- **Review:** the video is attached to the draft email. **One approval posts both.**
- **When:** the image post goes out when you approve; the video goes out in the evening
  (`video.not_before`, default 18:00 your time) by `daily-video.yml`. If you approve after that time, the
  video is posted right after the image post. If you don't approve, neither is posted.
- **Where it is kept:** on GitHub Pages at `https://<you>.github.io/<repo>/videos/YYYY-MM-DD.mp4`
  (Instagram downloads it from there). Daily videos are not committed to git, so the repo stays small.
- **Log:** `logs/YYYY-MM-DD-video.json`. A failed platform is retried by running the
  "Daily video post" workflow again; platforms that already have the video are skipped.
- **Remake a day's video** (for example after changing the style): Actions → "Remake a daily video" →
  Run workflow (leave the date empty for today). It puts the new video online; the evening run posts it.
  It refuses once that day's video has been posted.
- **One-off videos:** put `video.mp4` + `post.json` in `output/videos/<name>/` and run the
  "Post a video" workflow (it also waits for your approval).
- **Turn it off:** `config/settings.yaml` → `video.enabled: false`. Change the voice
  (`video.voice`, e.g. `am_michael` for a male voice) or speed there too.

## TikTok and YouTube Shorts (optional)

The daily video can also go to YouTube Shorts and TikTok, with the same single approval and at the same time as the
other videos. Both are posted through [Buffer](https://buffer.com), a posting service, with one key.

**Why Buffer?** TikTok shows posts from an app to the public only after TikTok has audited that app, and its rules
turn away apps made for personal use or for uploading to your own accounts. So a personal agent can't get its own
TikTok access; an approved service can post for you. YouTube could be connected directly (since 2 November 2026 Google
no longer forces uploads from small, unaudited projects to private), but that needs a Google Cloud project. Using Buffer
for both means one sign-up. Its free plan (checked December 2026) covers 3 channels and includes the API; you need 2.

**Set it up (about 10 minutes)**
1. Have a YouTube **channel** and a **public** TikTok account.
2. Sign up at [buffer.com](https://buffer.com) (Free plan) and connect both: **Channels → Connect** → YouTube, then TikTok.
3. Create a key at [publish.buffer.com/settings/api](https://publish.buffer.com/settings/api) and copy it.
4. In this repository: **Settings → Secrets and variables → Actions → New repository secret**, name `BUFFER_API_KEY`.
5. **Actions → Check TikTok and YouTube → Run workflow.** Green means ready; if it is red, open the run and it says what is missing.

From then on every approved daily video goes to all five platforms. To post one straight away: **Actions → Daily video
post → Run workflow**, tick **Post now**. Platforms that already have the video are skipped. The run page lists the links.

- Without the `BUFFER_API_KEY` secret, YouTube and TikTok are simply skipped.
- Turn one off, or change the YouTube category or privacy: `config/settings.yaml` → `platforms.youtube` / `platforms.tiktok`.
- The videos are marked as AI-generated on both (`buffer.ai_label`), because their voice and text are.
- The daily health check emails you if Buffer loses its connection to a channel; reconnect it in Buffer → Channels.
- Buffer can post to the accounts you connect. To take that away, disconnect the channel in Buffer and delete the key.

## Customizing

| Change | File |
|---|---|
| News/AI feeds, weights | `config/sources.yaml` |
| Ranking keywords, vendor list | `config/settings.yaml` → `ranking` |
| Card colors | `config/settings.yaml` → `image.theme` |
| Turn a platform on/off | `config/settings.yaml` → `platforms.<name>.enabled` |
| Number of news/AI items, hashtag counts, LinkedIn length | `config/settings.yaml` |
| Lessons (add more at the end) | `config/curriculum.yaml` (70 lessons ≈ 10 weeks; you get an email when it runs out) |
| Claude model | `config/settings.yaml` → `writer.model` |
| API versions (Meta `v27.0`, LinkedIn `202611`, checked Dec 2026) | `config/settings.yaml` → `apis` |

## How your content rules are enforced (in code, not just in the prompt)

| Rule | Enforcement |
|---|---|
| Never invent CVEs | Any CVE in the draft that isn't in the source material → draft rejected |
| Never invent statistics | Numbers/percentages not found in the sources → rejected |
| Own words, no copying | 10+ words in a row matching a source → rejected (Claude is shown the phrase and rewrites, up to 3 attempts) |
| Always link the source | Links are inserted by code from the research data; the model may not write URLs |
| Defensive only | Code blocks, shell commands and exploit tooling terms → rejected; tools carry an "authorized use only" note; malware-type repos are excluded from Tool of the Day |
| Post nothing if quality is low | Fewer than 3 new news items or no tool → skip + email |

If a draft is rejected, Claude gets up to two rewrites with the exact reasons. If it fails again, nothing is posted and you're emailed.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "image not reachable" | Step 8 (Pages source must be **GitHub Actions**) and the repo must be public |
| Facebook error 200 / permissions | Token missing `pages_manage_posts`, or the system user isn't assigned the Page |
| Instagram "media type" / aspect errors | Cards are 1080×1080 JPEG, which Instagram accepts. If you changed `image.size`, keep it square |
| Instagram error about the account | The Instagram account must be **professional** and **linked to the Page** |
| LinkedIn 401 | Token expired → `python scripts/linkedin_auth.py`, update secrets |
| LinkedIn text cut off | Shouldn't happen (special characters are escaped). Open an issue with the log |
| No emails | Check the Gmail app password; spaces in it are fine |
| TikTok or YouTube didn't get the video | Run **Actions → Check TikTok and YouTube**; it says what is wrong. Then run **Daily video post** with **Post now** |
| A feed keeps failing | It's listed in `logs/<date>.json → feed_errors`; fix or remove it in `sources.yaml` |

## Project structure
```
config/      settings.yaml · sources.yaml · curriculum.yaml
agent/       research · history (dedupe) · ranking · curriculum · writer · factcheck
             formatting · image_maker · notify · token_health · main
agent/publishers/   facebook.py · instagram.py · linkedin.py · buffer.py (YouTube Shorts + TikTok)
state/       posted_history.json · curriculum_progress.json   (committed by the workflow)
output/      daily drafts      logs/  daily results      docs/cards/  public image cards
scripts/     linkedin_auth.py · meta_check.py
samples/     2026-12-06: a complete DRY_RUN example day
tests/       dedupe · ranking · formatting/limits · curriculum · fact checks · publishers (mocked)
```

Fonts: Inter (SIL OFL 1.1) and DejaVu Sans Mono (free license); license files are in `assets/fonts/`.
