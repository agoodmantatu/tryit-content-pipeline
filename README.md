# TryIT Content Pipeline — Zero Cost Setup

## What This Does

Automatically pulls current affairs (4x/day) and exam notifications,
generates branded banner images, and stages everything for admin review
— all running on GitHub Actions for **$0**, using only free RSS feeds
and free-tier AI (reusing your existing Cerebras/Groq keys from the
question generation pipeline — no new cost surface).

## Zero-Cost Stack (matches what we confirmed works)

```
News source        → Free public RSS feeds (PIB, RBI, ISRO) — no Feedly Enterprise
Exam notifications → Direct HTML scraping of official_website already in
                      your exams table — no paid scraping API
Summarization      → Cerebras/Groq free tier (same keys as question pipeline)
                      Falls back to extractive summary if no AI key set —
                      pipeline NEVER blocks on AI availability
Banner images       → Puppeteer (headless Chrome, bundled, free) — replaces
                      BannerBear/Canva Enterprise entirely
Storage             → Supabase Storage free tier (you already have this)
Database            → Supabase Postgres (you already have this)
Scheduling          → GitHub Actions cron (free on public repos)
Push notifications  → Your existing notification_queue table
```

## Setup Steps

### 1. Run the new SQL file
```
24_content_pipeline_schema.sql
```
Run this in Supabase SQL Editor. Creates `current_affairs_feed`,
`exam_notifications`, `scrape_log`, plus the `content-banners` storage
bucket. Zero collision risk — checked against your existing schema first.

### 2. Create a new GitHub repo (separate from your main app, same
   reasoning as the question-generation pipeline — keeps service_role
   key out of your frontend codebase)

```bash
cd tryit-content-pipeline
git init
git add .
git commit -m "Zero-cost content pipeline"
git remote add origin https://github.com/<you>/tryit-content-pipeline.git
git push -u origin main
```

Make the repo **public** (free unlimited Actions minutes, same as your
question pipeline repo — no secrets are ever in the code itself).

### 3. Add GitHub Secrets
Repo → Settings → Secrets and variables → Actions → New repository secret:

```
SUPABASE_URL
SUPABASE_SERVICE_ROLE_KEY
CEREBRAS_API_KEY   (optional — reuse from question pipeline if you have it)
GROQ_API_KEY        (optional — same)
```

### 4. Test locally first (recommended before trusting the cron)

```bash
pip install feedparser requests beautifulsoup4 --break-system-packages
export SUPABASE_URL="https://ddyxbgclvdyihnylllxl.supabase.co"
export SUPABASE_SERVICE_ROLE_KEY="your-key-here"

python scripts/scrape_current_affairs.py --dry-run --max-items 5
python scripts/scrape_exam_notifications.py --dry-run --max-exams 5
```

`--dry-run` never writes to your database — safe to test as many
times as you want.

### 5. Once confident, remove `--dry-run` and let GitHub Actions take over
The workflow is already scheduled 4x/day. You can also trigger it
manually anytime: repo → Actions tab → "TryIT Content Pipeline" →
"Run workflow".

## The Safety Gate — Read This

Every scraped exam notification lands with `is_verified = FALSE`.
**Nothing reaches students until you approve it** in:

```
Admin Dashboard → 📰 Content Review tab
```

This exists because scrapers occasionally misfire (wrong link matched,
outdated page cached, etc.) — you get a one-tap Approve/Reject on every
item before any push notification goes out. Current affairs feed items
are auto-visible (lower stakes, easy to deactivate after the fact), but
exam notifications — which students might act on for real deadlines —
always wait for your explicit approval first.

## What's NOT Automated (by design)

- Approval of exam notifications (safety gate, see above)
- Daily Bharat Pulse stories (`daily_stories` table) — that's a
  separate, intentionally curated human-interest feature, not part
  of this rapid-fire pipeline
- Deep article content — we only ever store headline + 2-3 sentence
  summary + link to the official source, never scrape/republish full
  articles (copyright-safe by design)