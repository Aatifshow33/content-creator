# Content Agent — Full Codex Handoff

## What This Is

An AI-powered content agent that finds live geopolitical news, researches each story, generates sharp Twitter takes, and posts them — with human approval at every step.

**Niche:** World politics, conflicts, and wars
**Current platform:** Twitter/X (expandable to LinkedIn, WordPress, Reddit, YouTube, Instagram)
**AI model:** OpenAI GPT-5.4

---

## Project Location

```
/Users/muhammadaatif/content writer/
```

## File Structure

```
content writer/
├── .env                    # All API keys and config (NEVER commit this)
├── .env.example            # Template for env vars
├── requirements.txt        # Python dependencies
├── config.py               # Config class — loads all .env vars
├── agent.py                # Main orchestrator — run this
├── trends.py               # Live trend detection (RSS + X + DDG + fallback)
├── researcher.py           # Researches each topic via web search + GPT synthesis
├── generator.py            # OpenAI content generation for all platforms
├── affiliate.py            # Affiliate link matching by category
├── monitor.py              # Engagement tracking + follow-up generation
├── scheduler.py            # Cron-style recurring runs
├── publishers/
│   ├── __init__.py         # Exports all publisher functions
│   ├── twitter.py          # Tweepy v2 posting
│   ├── linkedin.py         # LinkedIn UGC Posts API
│   ├── wordpress.py        # WordPress REST API + markdown→HTML
│   ├── reddit.py           # PRAW Reddit posting
│   ├── youtube.py          # Google OAuth2 YouTube Community posts
│   └── instagram.py        # Facebook Graph API Instagram posting
├── logs/
│   ├── agent_YYYY-MM-DD.log       # Daily execution logs
│   └── results_YYYYMMDD_HHMMSS.json  # JSON results of each run
└── venv/                   # Python 3.14 virtual environment
```

---

## How It Works

### Content Pipeline (5 steps)

```
1. TRENDS      →  Fetches 100+ live headlines from 11 RSS feeds
                   (BBC, Al Jazeera, Guardian, NPR, France24, Foreign Affairs,
                    War on the Rocks, BBC regional feeds)
                   + X/Twitter trending (limited to free tier)
                   + DuckDuckGo news (backup)
                   + Hardcoded fallbacks (last resort)

2. SELECTION   →  Shows top 10 trending topics
                   User picks which ones to write about (e.g. "1,3,5")

3. RESEARCH    →  For each selected topic:
                   - Uses RSS article snippet already fetched
                   - Searches DuckDuckGo News for 10+ additional articles
                   - GPT synthesizes: KEY FACTS, CONTEXT, TWEET ANGLES
                   - Returns a structured ResearchBrief

4. GENERATION  →  GPT writes platform-specific content using the research brief
                   - Twitter: ≤280 chars, sharp analytical take, 1-3 hashtags
                   - LinkedIn: 150-300 words, professional tone
                   - WordPress: 800-1200 words, SEO title + meta description
                   - Reddit: Title + body, conversational tone
                   - YouTube: Community post, 100-200 words
                   - Instagram: Caption + 20-30 hashtags

5. APPROVAL    →  Shows full preview with research brief
                   User can: [a]pprove, [s]kip, [r]egenerate, [e]dit, [q]uit
                   Only posts after explicit approval
```

### Engagement Monitor Pipeline

```
1. FETCH       →  Gets your last 48h of tweets with metrics (likes, RTs, replies, impressions)
2. SCORE       →  Weighted score: likes×1 + retweets×3 + replies×2
                   Heat levels: COLD → WARMING → HOT → BLAZING → VIRAL
3. SELECT      →  Dashboard shows all tweets ranked by engagement
                   User picks which hot tweet(s) to follow up on
4. RESEARCH    →  Researches the topic again for latest developments
5. FOLLOW-UP   →  Generates 4 options:
                   🧵 Thread continuation (new angle)
                   🔬 Deeper analysis (what everyone's missing)
                   📰 Fresh update (what changed)
                   ❓ Engagement question (drive replies)
6. POST        →  Posts as a reply to the original tweet (builds thread)
```

---

## Commands

### Post new content (interactive — recommended)
```bash
cd ~/content\ writer && ./venv/bin/python agent.py
```

### Dry run (preview only, no posting)
```bash
cd ~/content\ writer && ./venv/bin/python agent.py --dry-run
```

### Auto mode (no approval, posts everything)
```bash
cd ~/content\ writer && ./venv/bin/python agent.py --auto
```

### Monitor engagement + follow up on hot tweets
```bash
cd ~/content\ writer && ./venv/bin/python agent.py --monitor
```

### Scheduled runs (every N hours, set SCHEDULE_HOURS in .env)
```bash
cd ~/content\ writer && ./venv/bin/python scheduler.py        # starts scheduler
cd ~/content\ writer && ./venv/bin/python scheduler.py --now   # run immediately + schedule
```

---

## Current State & Known Issues

### Working
- [x] RSS feed trend detection (11 feeds, 100+ articles per run)
- [x] DuckDuckGo web research
- [x] GPT-5.4 research synthesis
- [x] GPT-5.4 tweet generation
- [x] Twitter posting via Tweepy v2
- [x] Interactive approval flow (approve/skip/regenerate/edit)
- [x] Engagement monitor with heat scoring
- [x] Follow-up tweet generation (4 styles)
- [x] Result logging to JSON
- [x] Only generates content for enabled platforms (saves API calls)

### Issues to Fix
- [ ] **Twitter X Trends API returns 403** — free tier doesn't include trends endpoint. Need Basic tier ($100/mo) or use RSS-only (current workaround works fine)
- [ ] **Twitter 401 on posting** — app permissions may need to be set to "Read and Write" in developer.x.com. The keys were regenerated after changing app type, should be fixed now. If still 401, regenerate keys again with R+W permissions confirmed.
- [ ] **NewsAPI key not configured** — optional. Get free key at newsapi.org for additional headlines
- [ ] **`duckduckgo_search` deprecation warning** — fixed by importing `ddgs` first with fallback. Package renamed but both installed.

### Not Yet Built
- [ ] LinkedIn, WordPress, Reddit, YouTube, Instagram credentials not configured (publishers are built and ready)
- [ ] Image generation for Instagram posts
- [ ] Thread posting (multi-tweet threads)
- [ ] Analytics dashboard / historical performance tracking
- [ ] A/B testing different tweet styles
- [ ] Auto-scheduling optimal post times

---

## API Keys Configured

| Service | Status | Key Location |
|---------|--------|-------------|
| OpenAI (GPT-5.4) | ✅ Working | .env `OPENAI_API_KEY` |
| Twitter/X | ⚠️ Keys set, test posting | .env `TWITTER_*` |
| LinkedIn | ❌ Placeholder | .env `LINKEDIN_*` |
| WordPress | ❌ Placeholder | .env `WORDPRESS_*` |
| Reddit | ❌ Placeholder | .env `REDDIT_*` |
| YouTube | ❌ Placeholder | .env `YOUTUBE_*` |
| Instagram | ❌ Placeholder | .env `INSTAGRAM_*` |
| NewsAPI | ❌ Not set | .env `NEWS_API_KEY` |

---

## Key Config (.env)

```
OPENAI_MODEL=gpt-5.4
TOPICS_PER_RUN=10              # How many headlines to show
ENABLED_PLATFORMS=twitter       # Comma-separated: twitter,linkedin,wordpress,reddit,youtube,instagram
SCHEDULE_HOURS=6                # How often scheduler runs
CONTENT_NICHE=world politics, conflicts, and wars
HEAT_THRESHOLD=30               # Engagement score to flag as "hot"
```

---

## Architecture Decisions

1. **RSS feeds as primary trend source** — free, reliable, always current, no API keys. 11 curated geopolitics feeds.
2. **Research before generation** — every tweet is grounded in real facts from web search + GPT synthesis. No hallucinated content.
3. **Human-in-the-loop** — approval required before posting (unless `--auto` flag). Can regenerate, edit, or skip.
4. **Platform-agnostic content pipeline** — same research brief feeds all platform generators. Adding a new platform = one new generator function + one new publisher.
5. **OpenAI GPT-5.4** — chosen by user. System prompt tuned for "sharp geopolitical commentator" voice.
6. **Engagement-driven follow-ups** — monitor mode tracks which tweets perform well and generates continuation content to ride momentum.

---

## How to Add a New Platform

1. Create `publishers/newplatform.py` with a `post_to_newplatform()` function
2. Add generator function in `generator.py`
3. Add to `publishers/__init__.py`
4. Add publishing logic in `agent.py` `_publish()` function
5. Add API keys to `.env` and `config.py`
6. Add platform name to `ENABLED_PLATFORMS` in `.env`

---

## Dependencies

```
openai>=1.0.0
python-dotenv>=1.0.0
pytrends>=4.9.2
praw>=7.7.0
tweepy>=4.14.0
requests>=2.31.0
schedule>=1.2.0
google-api-python-client>=2.100.0
google-auth-oauthlib>=1.1.0
google-auth-httplib2>=0.1.1
newsapi-python>=0.2.7
feedparser>=6.0.0
ddgs>=9.0.0
```

Python version: 3.14 (venv at `./venv/`)

---

## Security Notes

⚠️ **API keys were shared in plaintext during development.** The following should be rotated ASAP:
- OpenAI API key
- Twitter API Key, Secret, Access Token, Access Token Secret, Bearer Token

Never commit `.env` to git. The `.env.example` file has placeholder values for reference.
