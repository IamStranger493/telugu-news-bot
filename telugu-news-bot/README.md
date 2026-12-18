# Accha Telugu News Telegram Bot (100% Free Setup)

Automatically fetches world, India, tech, science, and Telugu news every **20 minutes** between **6:00 AM and 10:00 PM IST**, translates or rephrases it into **Accha Telugu** using Google Gemini (Free Tier), and posts it to your **Telegram Channel** (ready to copy-paste to X/Twitter too).

## 100% Free Components
- **Hosting & Scheduler**: GitHub Actions (Public repo = unlimited free; Private repo = ~1,440 mins/month, within the 2,000 free mins/month).
- **AI Translation**: Google Gemini API Free Tier (`gemini-2.5-flash`).
- **Publishing**: Telegram Bot API (unlimited & free).
- **Dependencies**: Zero external Python packages (uses Python standard library only).

---

## Step-by-Step Setup

### 1. Create a Telegram Bot & Channel
1. Open Telegram, search for **@BotFather**, send `/newbot`, and copy your **Bot Token** (`TELEGRAM_BOT_TOKEN`).
2. Create a new **Telegram Channel** (public or private).
3. Add your new bot as an **Administrator** of the channel (with permission to **Post Messages**).
4. Set `TELEGRAM_CHANNEL_ID`:
   - If your channel is public (e.g. `t.me/my_telugu_news`), use `@my_telugu_news`.
   - If private, forward any message from the channel to `@userinfobot` to get the numeric ID (like `-1001234567890`).

### 2. Get a Free Gemini API Key
1. Go to [Google AI Studio](https://aistudio.google.com/apikey).
2. Create a free API key and copy it (`GEMINI_API_KEY`).

### 3. Deploy on GitHub (Free, No PC Needed)
1. Create a new repository on GitHub and push the `telugu-news-bot` folder to it.
2. Go to **Settings -> Secrets and variables -> Actions -> New repository secret** and add:
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHANNEL_ID`
   - *(Optional, for email copies)*: `GMAIL_USER`, `GMAIL_APP_PASSWORD`, `NOTIFY_EMAIL`
3. Go to the **Actions** tab, enable workflows if prompted, and click **Run workflow** once to test!

---

## Local Testing
Copy `.env.example` to `.env`, fill in `GEMINI_API_KEY`, and run:

```bash
python bot.py --dry-run
```

This fetches a live news headline and prints the Accha Telugu output without posting to Telegram.
