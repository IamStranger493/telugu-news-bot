"""Automated Accha Telugu news & trending topics bot for Telegram Channel."""

from __future__ import annotations

import argparse
from datetime import datetime
from email.message import EmailMessage
import hashlib
import html
import json
import os
from pathlib import Path
import random
import re
import smtplib
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
FEEDS_FILE = BASE_DIR / "feeds.json"
HISTORY_FILE = BASE_DIR / "posted_history.json"
ENV_FILE = BASE_DIR / ".env"

IST = ZoneInfo("Asia/Kolkata")
START_HOUR_IST = 6
END_HOUR_IST = 22  # Runs from 06:00 up to 21:59 IST
MAX_HISTORY_ITEMS = 500
USER_AGENT = "TeluguNewsBot/1.0 (+https://github.com/)"


def load_dotenv(path: Path) -> None:
    """Load key=value pairs from a local .env file if present."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def is_within_active_hours(now_ist: datetime) -> bool:
    """Return True when current IST time is between 6:00 AM and 10:00 PM."""
    return START_HOUR_IST <= now_ist.hour < END_HOUR_IST


def clean_html(raw_text: str) -> str:
    """Strip HTML tags, unescape entities, and collapse whitespace."""
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def make_item_id(title: str, link: str) -> str:
    """Create a stable short hash for deduplicating news items."""
    normalized = f"{title.strip().lower()}|{link.strip()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def fetch_url(url: str, timeout: int = 15) -> bytes:
    """Fetch raw bytes from a URL with a standard User-Agent header."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_feed_items(xml_bytes: bytes, source_name: str, lang: str) -> list[dict]:
    """Parse RSS 2.0 or Atom XML bytes into normalized news item dicts."""
    root = ET.fromstring(xml_bytes)
    items: list[dict] = []

    # RSS 2.0 <channel><item>
    for elem in root.findall(".//item"):
        title = clean_html(elem.findtext("title") or "")
        link = (elem.findtext("link") or "").strip()
        desc = clean_html(elem.findtext("description") or "")
        if title and link:
            items.append(
                {
                    "id": make_item_id(title, link),
                    "title": title,
                    "summary": desc[:400],
                    "link": link,
                    "source": source_name,
                    "lang": lang,
                }
            )

    if items:
        return items

    # Atom <entry>
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for elem in root.findall(".//atom:entry", ns):
        title = clean_html(elem.findtext("atom:title", default="", namespaces=ns))
        link_el = elem.find("atom:link", ns)
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        summary = clean_html(elem.findtext("atom:summary", default="", namespaces=ns))
        if title and link:
            items.append(
                {
                    "id": make_item_id(title, link),
                    "title": title,
                    "summary": summary[:400],
                    "link": link,
                    "source": source_name,
                    "lang": lang,
                }
            )

    return items


def load_history() -> list[str]:
    """Load previously posted item IDs from posted_history.json."""
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return list(data.get("posted", []))
    except (json.JSONDecodeError, OSError):
        return []


def save_history(posted_ids: list[str]) -> None:
    """Persist the most recent posted item IDs to posted_history.json."""
    trimmed = posted_ids[-MAX_HISTORY_ITEMS:]
    HISTORY_FILE.write_text(
        json.dumps({"posted": trimmed}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def pick_fresh_item(feeds: list[dict], posted_ids: set[str]) -> dict | None:
    """Fetch feeds in randomized order and return the first unposted news item."""
    shuffled = list(feeds)
    random.shuffle(shuffled)

    for feed in shuffled:
        try:
            raw_xml = fetch_url(feed["url"])
            items = parse_feed_items(raw_xml, feed["name"], feed.get("lang", "en"))
        except (urllib.error.URLError, ET.ParseError, TimeoutError) as exc:
            print(f"[WARN] Failed feed '{feed['name']}': {exc}", file=sys.stderr)
            continue

        # Check top 8 items from the feed so we pick recent headlines
        for item in items[:8]:
            if item["id"] not in posted_ids:
                return item

    return None


def discover_gemini_models(api_key: str) -> list[str]:
    """Query Gemini API for available generateContent models, preferring Flash."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not list Gemini models: {exc}", file=sys.stderr)
        return []

    excluded = ("image", "tts", "audio", "embedding", "robotics", "computer-use")
    stable_flash: list[str] = []
    lite_flash: list[str] = []
    preview_flash: list[str] = []
    fallback_gemini: list[str] = []

    for entry in data.get("models", []):
        methods = entry.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue
        name = entry.get("name", "").removeprefix("models/")
        lower = name.lower()
        if not lower.startswith("gemini") or any(tag in lower for tag in excluded):
            continue
        is_preview = any(tag in lower for tag in ("preview", "exp", "omni"))
        if "flash" in lower and not is_preview and "lite" not in lower:
            stable_flash.append(name)
        elif "flash" in lower and not is_preview:
            lite_flash.append(name)
        elif "flash" in lower:
            preview_flash.append(name)
        elif not is_preview:
            fallback_gemini.append(name)

    stable_flash.sort(reverse=True)
    lite_flash.sort(reverse=True)
    preview_flash.sort(reverse=True)
    fallback_gemini.sort(reverse=True)
    return stable_flash + lite_flash + fallback_gemini + preview_flash


def generate_accha_telugu_post(item: dict, api_key: str, preferred_model: str) -> str:
    """Translate or rephrase a news item into crisp Accha Telugu via Gemini API."""
    task_instruction = (
        "ఈ తెలుగు వార్తను మరింత సహజమైన, స్వచ్ఛమైన అచ్చ తెలుగులో తిరిగి రాయండి (rephrase)."
        if item["lang"] == "te"
        else "ఈ ఆంగ్ల వార్తను స్వచ్ఛమైన, సహజమైన అచ్చ తెలుగులో అనువదించి సంక్షిప్తంగా రాయండి."
    )

    prompt = (
        f"{task_instruction}\n\n"
        "నియమాలు:\n"
        "1. పూర్తి పోస్ట్ 250 అక్షరాల (characters) లోపు ఉండాలి, తద్వారా X (Twitter) లో కూడా నేరుగా కాపీ-పేస్ట్ చేయవచ్చు.\n"
        "2. అనవసరమైన ఆంగ్ల పదాలు వాడకుండా సహజమైన తెలుగు పదాలు వాడండి (వ్యక్తులు, దేశాలు, సంస్థల పేర్లు తప్ప).\n"
        "3. చివరలో 2 లేదా 3 సంబంధిత తెలుగు/ఆంగ్ల హ్యాష్‌ట్యాగ్‌లు (#తెలుగువార్తలు మొదలైనవి) చేర్చండి.\n"
        "4. కేవలం JSON format లో మాత్రమే జవాబు ఇవ్వండి: {\"post\": \"ఇక్కడ తెలుగు వార్త\"}\n"
        "5. ఎటువంటి Draft, ఉపోద్ఘాతం, లేదా markdown (**) వాడకండి.\n\n"
        f"మూలం: {item['source']}\n"
        f"శీర్షిక: {item['title']}\n"
        f"వివరాలు: {item['summary']}\n"
    )

    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "maxOutputTokens": 1024,
                "responseMimeType": "application/json",
            },
        }
    ).encode("utf-8")

    candidates_models: list[str] = []
    if preferred_model:
        candidates_models.append(preferred_model)
    for discovered in discover_gemini_models(api_key):
        if discovered not in candidates_models:
            candidates_models.append(discovered)
    if not candidates_models:
        candidates_models = ["gemini-2.5-flash", "gemini-2.0-flash"]

    last_error: Exception | None = None
    data: dict = {}
    for model in candidates_models:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                print(f"[INFO] Used Gemini model: {model}")
                break
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            print(f"[WARN] Model '{model}' failed ({exc.code}): {body[:300]}", file=sys.stderr)
            last_error = exc
            if exc.code in (404, 429, 500, 502, 503, 504):
                continue
            raise
        except (TimeoutError, urllib.error.URLError) as exc:
            print(f"[WARN] Model '{model}' network/timeout error: {exc}", file=sys.stderr)
            last_error = exc
            continue
    else:
        raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")

    candidates = data.get("candidates", [])
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates: {data}")

    parts = candidates[0].get("content", {}).get("parts", [])
    raw_text = "".join(
        part.get("text", "") for part in parts if not part.get("thought")
    ).strip()
    if not raw_text:
        raise RuntimeError("Gemini returned empty text.")

    try:
        parsed = json.loads(raw_text)
        text = str(parsed.get("post", "")).strip()
    except json.JSONDecodeError:
        text = raw_text

    if not text or len(text) < 20:
        raise RuntimeError(f"Gemini returned incomplete text: {raw_text!r}")
    return text


def normalize_channel_id(channel_id: str) -> str:
    """Normalize Telegram channel ID from t.me links or bare usernames."""
    cid = channel_id.strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if cid.lower().startswith(prefix):
            cid = cid[len(prefix):].strip("/")
            break
    if cid and not cid.startswith("@") and not cid.lstrip("-").isdigit():
        cid = f"@{cid}"
    return cid


def send_telegram_message(bot_token: str, channel_id: str, text: str) -> None:
    """Publish a formatted message to the target Telegram channel."""
    normalized_id = normalize_channel_id(channel_id)
    endpoint = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": normalized_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if not result.get("ok"):
                raise RuntimeError(f"Telegram API error: {result}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(
            f"[ERROR] Telegram sendMessage failed ({exc.code}) for chat_id='{normalized_id}': {body}",
            file=sys.stderr,
        )
        raise


def send_email_copy(
    gmail_user: str, app_password: str, to_email: str, subject: str, body: str
) -> None:
    """Send an optional email copy via Gmail SMTP."""
    msg = EmailMessage()
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(gmail_user, app_password)
        smtp.send_message(msg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Accha Telugu News Telegram Bot")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and translate one news item without posting or saving history.",
    )
    parser.add_argument(
        "--ignore-hours",
        action="store_true",
        help="Run even outside the 6:00 AM - 10:00 PM IST window.",
    )
    args = parser.parse_args()

    load_dotenv(ENV_FILE)

    now_ist = datetime.now(IST)
    if not args.ignore_hours and not args.dry_run and not is_within_active_hours(now_ist):
        print(
            f"[INFO] Outside active hours (6 AM - 10 PM IST). "
            f"Current IST time: {now_ist.strftime('%H:%M')}. Skipping."
        )
        return 0

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "").strip()
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_channel = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()

    if not gemini_key:
        print("[ERROR] GEMINI_API_KEY is not set.", file=sys.stderr)
        return 1
    if not args.dry_run and (not tg_token or not tg_channel):
        print(
            "[ERROR] TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID are required.",
            file=sys.stderr,
        )
        return 1

    feeds_data = json.loads(FEEDS_FILE.read_text(encoding="utf-8"))
    history = load_history()
    item = pick_fresh_item(feeds_data["feeds"], set(history))

    if not item:
        print("[INFO] No fresh news items found across configured feeds.")
        return 0

    telugu_post = generate_accha_telugu_post(item, gemini_key, gemini_model)
    safe_post = html.escape(telugu_post)
    safe_link = html.escape(item["link"], quote=True)
    safe_source = html.escape(item["source"])
    telegram_text = f'{safe_post}\n\n📰 <a href="{safe_link}">మూలం: {safe_source}</a>'

    if args.dry_run:
        print("=== DRY RUN OUTPUT ===")
        print(f"Source: {item['source']} ({item['lang']})")
        print(f"Original: {item['title']}")
        print("-" * 40)
        print(telegram_text)
        return 0

    send_telegram_message(tg_token, tg_channel, telegram_text)
    print(f"[OK] Posted to Telegram channel {tg_channel}: {item['title']}")

    # Optional Gmail notification if all three env vars are configured
    gmail_user = os.getenv("GMAIL_USER", "").strip()
    gmail_pass = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    notify_email = os.getenv("NOTIFY_EMAIL", "").strip()
    if gmail_user and gmail_pass and notify_email:
        send_email_copy(
            gmail_user,
            gmail_pass,
            notify_email,
            subject=f"Telugu News Update ({now_ist.strftime('%I:%M %p IST')})",
            body=f"X (Twitter) లో పోస్ట్ చేయడానికి సిద్ధంగా ఉన్న వార్త:\n\n{telugu_post}\n\nమూలం: {item['link']}",
        )
        print(f"[OK] Email copy sent to {notify_email}")

    history.append(item["id"])
    save_history(history)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
