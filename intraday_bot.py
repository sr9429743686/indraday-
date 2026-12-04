import os
import time
import re
import json
import html
import random
import difflib
import hashlib
import logging
import sqlite3
import warnings
import urllib.parse
from collections import deque
from datetime import datetime, timedelta, timezone

warnings.filterwarnings("ignore")

import requests
import numpy as np
from curl_cffi import requests as c_requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

try:
    from google import genai as genai_new
    from google.genai import types as genai_types
except ImportError:
    genai_new = None
    genai_types = None

try:
    import google.generativeai as genai_legacy
except ImportError:
    genai_legacy = None

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

from web_publisher import fetch_existing_posts, publish_to_website

# ==========================================
# 1. CONFIGURATION & CREDENTIALS
# ==========================================
IST_TZ = timezone(timedelta(hours=5, minutes=30))

BLOG_BASE_URL = (
    os.environ.get("SITE_BASE_URL")
    or os.environ.get("BLOG_BASE_URL")
    or "https://marketmunafa.com"
).strip('"\' ').rstrip("/")

SITE_LOGO_URL = os.environ.get("SITE_LOGO_URL", f"{BLOG_BASE_URL}/assets/logo.png").strip('"\' ')
AUTHOR_NAME = os.environ.get("AUTHOR_NAME", "Sachin Patel").strip('"\' ')

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip('"\' ')
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip('"\' ')

RAW_GEMINI = " ".join([
    os.environ.get("GEMINI_API_KEY", ""),
    os.environ.get("GEMINI_API_KEYS", ""),
    os.environ.get("GEMINI_API_KEY_1", ""),
    os.environ.get("GEMINI_API_KEY_2", ""),
])
GEMINI_API_KEYS = list(dict.fromkeys([
    k.strip('"\' ') for k in re.split(r"[,\s;]+", RAW_GEMINI) if len(k.strip('"\' ')) > 10
]))
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip('"\' ')

GEMINI_MAX_PER_MINUTE = int(os.environ.get("GEMINI_MAX_PER_MINUTE", "14"))
GEMINI_MAX_PER_DAY = int(os.environ.get("GEMINI_MAX_PER_DAY", "499"))
GEMINI_STATE_FILE = ".gemini_quota_state.json"
GEMINI_MAX_TPM = 240000

OPENROUTER_KEYS = [
    k.strip('"\' ') for k in re.split(r"[,\s;]+", os.environ.get("OPENROUTER_API_KEY", "")) if len(k.strip('"\' ')) > 10
]

THUMBNAIL_DIR = "thumbnails"
os.makedirs(THUMBNAIL_DIR, exist_ok=True)
AUTHOR_IMAGE_CANDIDATES = ["1001185905_2.png", "author.png", "1001185905.png", "author.jpg", "author.jpeg"]

MAX_POSTS_PER_RUN = 1
REQUIRED_TOTAL_SCORE = 200
MAX_AUDIT_FIX_ROUNDS = 3
MIN_ENGLISH_WORDS = 520
DB_PATH = os.environ.get("INTRADAY_DB_PATH", "intraday_seen.sqlite3")
POST_TO_WEBSITE = os.environ.get("POST_TO_WEBSITE", "true").lower() == "true"
SEND_TO_TELEGRAM = os.environ.get("SEND_TO_TELEGRAM", "true").lower() == "true"

APPROVED_LABELS = [
    "STOCKS RESULT", "MARKET NEWS", "IPO", "INTRADAY",
    "TOP 10 STOCKS", "DEBT FREE 10 STOCKS", "GOLD", "SILVER",
]

BSE_FORTH_RESULTS_URL = "https://www.bseindia.com/corporates/forth_results"
BSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, text/html, */*",
    "Accept-Language": "en-IN,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

BANNED_AI_AND_POLICY_PHRASES = [
    "delve into", "tapestry", "in conclusion", "game-changer", "testament to",
    "ever-evolving", "rollercoaster", "pivotal moment", "underscores the importance",
    "double-edged sword", "landscape of", "in today's fast-paced", "it is worth noting",
    "all eyes are on", "only time will tell", "guaranteed profit", "guaranteed return",
    "sure shot", "jackpot call", "buy now", "strong buy call", "sell now",
    "100% profit", "risk-free profit", "multibagger guaranteed",
    "विकास ऑर्डर", "यह ध्यान देने योग्य है", "निष्कर्ष के तौर पर",
    "અંતમાં કહીએ તો", "એ નોંધવું મહત્વપૂર્ણ છે", "ગેરંટીડ નફો",
]

INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d) for base in [0x0966, 0x0AE6] for d in range(10)
})

THUMB_THEMES = [
    {"bg1": (9, 20, 44), "bg2": (22, 54, 102), "accent": (250, 204, 21), "accent_txt": (15, 23, 42), "badge": (15, 118, 110), "glow": (56, 189, 248), "chart": (34, 197, 94)},
    {"bg1": (7, 32, 32), "bg2": (16, 82, 78), "accent": (253, 224, 71), "accent_txt": (15, 23, 42), "badge": (234, 88, 12), "glow": (45, 212, 191), "chart": (74, 222, 128)},
    {"bg1": (24, 14, 46), "bg2": (64, 26, 114), "accent": (251, 191, 36), "accent_txt": (15, 23, 42), "badge": (225, 29, 72), "glow": (192, 132, 252), "chart": (56, 189, 248)},
    {"bg1": (18, 24, 36), "bg2": (44, 56, 82), "accent": (56, 189, 248), "accent_txt": (15, 23, 42), "badge": (22, 163, 74), "glow": (250, 204, 21), "chart": (52, 211, 153)},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("intraday_bot")


# ==========================================
# 2. RATE LIMITER & KEY ROTATOR
# ==========================================
class GeminiRateLimiter:
    def __init__(self, max_per_minute=14, max_per_day=499, state_file=".gemini_quota_state.json"):
        self.max_per_minute = max_per_minute
        self.max_per_day = max_per_day
        self.state_file = state_file
        self.minute_timestamps = deque()
        self.state = self._load_state()

    def _today_str(self):
        return datetime.now(IST_TZ).strftime("%Y-%m-%d")

    def _load_state(self):
        today = self._today_str()
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("date") == today:
                    return {"date": today, "count": int(data.get("count", 0))}
            except Exception:
                pass
        return {"date": today, "count": 0}

    def _save_state(self):
        try:
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
        except Exception:
            pass

    def remaining_today(self):
        if self.state.get("date") != self._today_str():
            self.state = {"date": self._today_str(), "count": 0}
            self._save_state()
        return max(0, self.max_per_day - int(self.state.get("count", 0)))

    def can_call(self):
        return self.remaining_today() > 0

    def wait_and_record(self):
        if not self.can_call():
            return False
        now = time.monotonic()
        while self.minute_timestamps and (now - self.minute_timestamps[0]) >= 60.0:
            self.minute_timestamps.popleft()
        if len(self.minute_timestamps) >= self.max_per_minute:
            sleep_for = 60.0 - (now - self.minute_timestamps[0]) + 0.3
            if sleep_for > 0:
                log.info("Gemini rate limit (%d/min) reached. Sleeping %.1fs...", self.max_per_minute, sleep_for)
                time.sleep(sleep_for)
        self.minute_timestamps.append(time.monotonic())
        self.state["count"] = int(self.state.get("count", 0)) + 1
        self._save_state()
        return True


class DailyGeminiQuotaExhausted(RuntimeError):
    pass


class MultiKeyRotator:
    def __init__(self, name, keys, max_per_min=14, max_per_day=499, max_tpm=240000):
        self.name = name
        self.keys = [k.strip() for k in keys if k and k.strip()]
        self.max_per_min = max_per_min
        self.max_per_day = max_per_day
        self.max_tpm = max_tpm
        self.usage_history = {i: [] for i in range(len(self.keys))}
        self.daily_count = {i: 0 for i in range(len(self.keys))}
        self.cooldown_until = {i: 0.0 for i in range(len(self.keys))}
        self.exhausted_today = set()
        self.next_idx = 0

    def acquire_key(self, estimated_tokens=4000):
        num_keys = len(self.keys)
        if num_keys == 0:
            return None, None
        for _ in range(4):
            if len(self.exhausted_today) >= num_keys:
                return None, None
            now = time.time()
            earliest_wait = None
            for offset in range(num_keys):
                idx = (self.next_idx + offset) % num_keys
                if idx in self.exhausted_today:
                    continue
                if self.daily_count[idx] >= self.max_per_day:
                    self.exhausted_today.add(idx)
                    continue
                cutoff = now - 60.0
                self.usage_history[idx] = [(t, tok) for (t, tok) in self.usage_history[idx] if t > cutoff]
                if now < self.cooldown_until[idx]:
                    w = self.cooldown_until[idx] - now
                    earliest_wait = w if earliest_wait is None else min(earliest_wait, w)
                    continue
                curr_rpm = len(self.usage_history[idx])
                curr_tpm = sum(tok for (_, tok) in self.usage_history[idx])
                if curr_rpm < self.max_per_min and (curr_tpm + estimated_tokens) <= self.max_tpm:
                    self.usage_history[idx].append((now, estimated_tokens))
                    self.daily_count[idx] += 1
                    self.next_idx = (idx + 1) % num_keys
                    return idx, self.keys[idx]
                else:
                    w = (self.usage_history[idx][0][0] + 60.0) - now + 1.5
                    earliest_wait = w if earliest_wait is None else min(earliest_wait, w)
            time.sleep(max(2.0, min(earliest_wait or 6.0, 25.0)))
        return None, None

    def mark_key_rate_limited(self, idx, err_msg="", cooldown_sec=60.0):
        if idx is None:
            return
        e_low = str(err_msg).lower()
        if any(w in e_low for w in ("depleted", "daily", "per_day", "invalid", "api_key_invalid", "unauthorized", "401")):
            self.exhausted_today.add(idx)
        else:
            self.cooldown_until[idx] = time.time() + cooldown_sec


GEMINI_LIMITER = GeminiRateLimiter(GEMINI_MAX_PER_MINUTE, GEMINI_MAX_PER_DAY, GEMINI_STATE_FILE)
GEMINI_ROTATOR = MultiKeyRotator("Gemini", GEMINI_API_KEYS, GEMINI_MAX_PER_MINUTE, GEMINI_MAX_PER_DAY, GEMINI_MAX_TPM)
OPENROUTER_ROTATOR = MultiKeyRotator("OpenRouter Backup", OPENROUTER_KEYS, 5, 20)


# ==========================================
# 3. CORE HELPERS & SQLITE LOCK
# ==========================================
def get_ist_now():
    return datetime.now(IST_TZ)


def clean_md(text):
    if not text:
        return ""
    return html.unescape(str(text)).replace("**", "").replace("##", "").replace("`", "").strip()


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
    return obj


def clean_grammar_typos(obj):
    """અંગ્રેજી, ગુજરાતી અને હિન્દીમાં સામાન્ય AI ગ્રામર/ટાઈપો ઓટો-સુધારે છે."""
    if isinstance(obj, str):
        s = obj
        s = re.sub(r"\ban\s+(Rs\.?|₹)", r"a \1", s)
        s = re.sub(r"\bAn\s+(Rs\.?|₹)", r"A \1", s)
        s = s.replace("दोपहर 4:00 PM IST", "शाम 4:00 बजे IST")
        s = s.replace("दोपहर 4:00 PM", "शाम 4:00 बजे")
        s = s.replace("दोपहर 4 बजे", "शाम 4 बजे")
        s = s.replace("टिके हुए है", "टिका हुआ है")
        s = s.replace("પ્રજ ઇન્ડસ્ટ્રીઝ", "પ્રાજ ઇન્ડસ્ટ્રીઝ")
        s = re.sub(r"\bપ\s+(પોઝિટિવ)", r"\1", s)
        return s
    if isinstance(obj, list):
        return [clean_grammar_typos(x) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_grammar_typos(v) for k, v in obj.items()}
    return obj


def fmt_volume(vol):
    try:
        v = float(vol or 0)
        if v >= 1e7:
            return f"{v / 1e7:.2f} Cr"
        if v >= 1e5:
            return f"{v / 1e5:.2f} Lakh"
        if v > 0:
            return f"{int(v):,}"
    except Exception:
        pass
    return "N/A"


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS intraday_posted (
                post_key TEXT PRIMARY KEY,
                title TEXT,
                blog_url TEXT,
                posted_at TEXT
            )
        """)
        conn.commit()


def is_key_in_db(post_key):
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT 1 FROM intraday_posted WHERE post_key = ?", (post_key,)).fetchone() is not None


def get_total_posted_count():
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT COUNT(*) FROM intraday_posted").fetchone()
        return int(row[0]) if row else 0


def save_key_in_db(post_key, title, blog_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO intraday_posted(post_key, title, blog_url, posted_at) VALUES(?, ?, ?, ?)",
            (post_key, title, blog_url, get_ist_now().isoformat()),
        )
        conn.commit()


# ==========================================
# 4. THUMBNAIL ENGINE
# ==========================================
def load_author_photo():
    for fname in AUTHOR_IMAGE_CANDIDATES:
        if os.path.exists(fname):
            return Image.open(fname).convert("RGBA")
    for fname in sorted(os.listdir(".")):
        if fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and not fname.startswith("thumb_"):
            return Image.open(fname).convert("RGBA")
    return None


def remove_white_bg_numpy(img_rgba, threshold=236):
    data = np.array(img_rgba)
    r, g, b, a = data[:, :, 0], data[:, :, 1], data[:, :, 2], data[:, :, 3]
    white_mask = (r >= threshold) & (g >= threshold) & (b >= threshold)
    data[white_mask, 3] = 0
    near_white = (~white_mask) & (r >= threshold - 20) & (g >= threshold - 20) & (b >= threshold - 20) & (a > 0)
    avg = ((r[near_white].astype(np.int32) + g[near_white].astype(np.int32) + b[near_white].astype(np.int32)) // 3)
    data[near_white, 3] = np.clip((threshold - avg) * 12, 0, 255).astype(np.uint8)
    return Image.fromarray(data)


def load_thumb_font(size, bold=True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "arialbd.ttf", "arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_lines_to_px(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_text_box(draw, text, max_w, start_sz=54, min_sz=28, max_lines=2):
    for sz in range(start_sz, min_sz - 1, -2):
        fnt = load_thumb_font(sz, bold=True)
        lines = wrap_lines_to_px(draw, text, fnt, max_w)
        if len(lines) <= max_lines and all((draw.textbbox((0, 0), l, font=fnt)[2] - draw.textbbox((0, 0), l, font=fnt)[0]) <= max_w for l in lines):
            return fnt, lines
    fnt = load_thumb_font(min_sz, bold=True)
    return fnt, wrap_lines_to_px(draw, text, fnt, max_w)[:max_lines]


def draw_candlestick_bg(canvas, th, seed_str):
    W, H = canvas.size
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for x in range(0, W, 64):
        odraw.line([(x, 0), (x, H)], fill=(255, 255, 255, 13), width=1)
    for y in range(0, H, 64):
        odraw.line([(0, y), (W, y)], fill=(255, 255, 255, 13), width=1)
    rng, pts, base_y = random.Random(seed_str), [], 555
    for i in range(18):
        cx = 45 + i * 44
        base_y = max(210, min(585, base_y + rng.randint(-36, 22)))
        body_h = rng.randint(24, 70)
        col = (34, 197, 94, 46) if rng.random() > 0.35 else (239, 68, 68, 38)
        odraw.line([(cx, max(150, base_y - body_h // 2 - 22)), (cx, min(635, base_y + body_h // 2 + 22))], fill=col, width=3)
        odraw.rounded_rectangle([cx - 8, base_y - body_h // 2, cx + 8, base_y + body_h // 2], radius=3, fill=col)
        pts.append((cx, base_y - 18))
    if len(pts) >= 2:
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).line(pts, fill=(*th["chart"], 130), width=7)
        glow = glow.filter(ImageFilter.GaussianBlur(radius=6))
        overlay = Image.alpha_composite(overlay, glow)
        ImageDraw.Draw(overlay).line(pts, fill=(*th["chart"], 195), width=3)
    return Image.alpha_composite(canvas, overlay)


def create_local_unique_thumbnail(main_label, thumb_headline, badge_text, sub_info, slug_id, theme_index=0):
    W, H = 1280, 720
    th = THUMB_THEMES[theme_index % len(THUMB_THEMES)]
    canvas = Image.new("RGBA", (W, H), (*th["bg1"], 255))
    draw = ImageDraw.Draw(canvas)
    for y in range(H):
        t = y / H
        r = int(th["bg1"][0] + (th["bg2"][0] - th["bg1"][0]) * t)
        g = int(th["bg1"][1] + (th["bg2"][1] - th["bg1"][1]) * t)
        b = int(th["bg1"][2] + (th["bg2"][2] - th["bg1"][2]) * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))
    canvas = draw_candlestick_bg(canvas, th, slug_id)

    lights = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ldraw = ImageDraw.Draw(lights)
    ldraw.ellipse([710, 30, 1310, 650], fill=(*th["glow"], 95))
    ldraw.ellipse([800, 110, 1220, 560], fill=(*th["accent"], 75))
    ldraw.ellipse([-120, -80, 780, 740], fill=(4, 10, 22, 145))
    canvas = Image.alpha_composite(canvas, lights.filter(ImageFilter.GaussianBlur(radius=45)))

    author = load_author_photo()
    if author is not None:
        try:
            w_a, h_a = author.size
            corners = [author.getpixel((2, 2)), author.getpixel((w_a - 3, 2)), author.getpixel((2, h_a - 3)), author.getpixel((w_a - 3, h_a - 3))]
            if sum(1 for r, g, b, a in corners if a > 220 and r > 230 and g > 230 and b > 230) >= 2:
                author = remove_white_bg_numpy(author)
            bbox = author.getbbox()
            if bbox:
                author = author.crop(bbox)
            rgb_p = ImageEnhance.Sharpness(ImageEnhance.Color(ImageEnhance.Contrast(author.convert("RGB")).enhance(1.07)).enhance(1.06)).enhance(1.16)
            author_enh = rgb_p.convert("RGBA")
            author_enh.putalpha(author.getchannel("A"))
            author = author_enh
            target_h = 610
            target_w = int(author.width * (target_h / author.height))
            if target_w > 540:
                target_h = int(target_h * (540 / target_w))
                target_w = 540
            author = author.resize((target_w, target_h), Image.Resampling.LANCZOS)
            paste_x, paste_y = W - target_w - 16, H - target_h - 44
            rim_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            rim_fill = Image.new("RGBA", author.size, (*th["accent"], 210))
            rim_fill.putalpha(author.getchannel("A"))
            rim_layer.paste(rim_fill, (paste_x - 6, paste_y - 4))
            canvas = Image.alpha_composite(canvas, rim_layer.filter(ImageFilter.GaussianBlur(radius=18)))
            canvas.paste(author, (paste_x, paste_y), author)
        except Exception as exc:
            log.warning("Thumbnail author photo warning: %s", exc)

    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, W, 9], fill=(*th["accent"], 255))
    TEXT_X, MAX_W = 56, 660

    clean_badge = re.sub(r"[^A-Za-z0-9\s\-&|]", "", str(badge_text or "INTRADAY PIVOTS")).strip().upper()[:30]
    f_badge = load_thumb_font(24, bold=True)
    tb = draw.textbbox((0, 0), clean_badge, font=f_badge)
    bw = min(MAX_W, (tb[2] - tb[0]) + 56)
    draw.rounded_rectangle([TEXT_X, 46, TEXT_X + bw, 98], radius=10, fill=(*th["badge"], 255))
    draw.text((TEXT_X + 28, 57), clean_badge, font=f_badge, fill=(255, 255, 255, 255))

    clean_main = " ".join(re.sub(r"[^\x20-\x7E&]", "", str(main_label)).split()).upper()[:26]
    f_main, main_lines = fit_text_box(draw, clean_main, MAX_W - 28, start_sz=54, min_sz=34, max_lines=2)
    y_cur = 128
    for idx, line in enumerate(main_lines):
        lb = draw.textbbox((0, 0), line, font=f_main)
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        if idx == 0:
            draw.rounded_rectangle([TEXT_X - 6, y_cur - 6, TEXT_X + lw + 26, y_cur + lh + 18], radius=10, fill=(*th["accent"], 255))
            draw.text((TEXT_X + 10, y_cur), line, font=f_main, fill=(*th["accent_txt"], 255))
            y_cur += lh + 32
        else:
            draw.text((TEXT_X + 4, y_cur + 4), line, font=f_main, fill=(0, 0, 0, 220))
            draw.text((TEXT_X, y_cur), line, font=f_main, fill=(255, 255, 255, 255))
            y_cur += lh + 22

    clean_hl = " ".join(re.sub(r"[^\x20-\x7E₹%+.-]", "", str(thumb_headline)).split()).upper()
    f_hl, hl_lines = fit_text_box(draw, clean_hl, MAX_W, start_sz=44, min_sz=28, max_lines=3)
    y_cur += 10
    for line in hl_lines:
        lb = draw.textbbox((0, 0), line, font=f_hl)
        draw.text((TEXT_X + 4, y_cur + 4), line, font=f_hl, fill=(0, 0, 0, 230))
        draw.text((TEXT_X, y_cur), line, font=f_hl, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 220))
        y_cur += (lb[3] - lb[1]) + 20

    clean_sub = re.sub(r"[^\x20-\x7E₹,.%|•\-]", "", str(sub_info)).strip().upper()
    if clean_sub:
        draw.text((TEXT_X, min(H - 122, y_cur + 14)), clean_sub[:46], font=load_thumb_font(23, bold=True), fill=(203, 213, 225, 255))

    bar_y = H - 72
    draw.rectangle([0, bar_y, W, H], fill=(10, 15, 28, 248))
    draw.rectangle([0, bar_y, W, bar_y + 4], fill=(*th["accent"], 255))
    draw.rounded_rectangle([46, bar_y + 14, 326, H - 12], radius=7, fill=(*th["accent"], 255))
    draw.text((64, bar_y + 21), "MARKET MUNAFA", font=load_thumb_font(27, bold=True), fill=(15, 23, 42, 255))
    draw.text((350, bar_y + 23), f"NSE/BSE LIVE DATA   •   {get_ist_now().strftime('%d %b %Y').upper()}", font=load_thumb_font(23, bold=False), fill=(226, 232, 240, 255))

    out_path = os.path.join(THUMBNAIL_DIR, f"thumb_intra_{slug_id}.jpg")
    canvas.convert("RGB").save(out_path, "JPEG", quality=90, optimize=True)
    return out_path


# ==========================================
# 5. NSE LIVE SESSION (PRIMARY) + PREVIOUS-DAY PIVOTS & YAHOO FALLBACK
# ==========================================
def calculate_standard_pivots(high_val, low_val, close_val, fallback_price=0.0, is_index=False):
    """પાછલા પૂર્ણ થયેલા ટ્રેડિંગ દિવસના H, L, C પરથી Standard Pivot Levels ગણે છે."""
    h, l, c = float(high_val or 0), float(low_val or 0), float(close_val or 0)
    if h <= 0 or l <= 0 or c <= 0 or h < l:
        p = float(fallback_price or c or 0)
        if p <= 0:
            return {"pp": "N/A", "s1": "N/A", "s2": "N/A", "r1": "N/A", "r2": "N/A", "pp_num": 0, "s1_num": 0, "s2_num": 0, "r1_num": 0, "r2_num": 0}
        h, l, c = p * 1.012, p * 0.988, p
    pp = (h + l + c) / 3.0
    r1, s1 = (2.0 * pp) - l, (2.0 * pp) - h
    r2, s2 = pp + (h - l), pp - (h - l)
    _f = (lambda v: f"{v:,.1f}") if is_index else (lambda v: f"₹{v:,.2f}")
    return {
        "pp": _f(pp), "s1": _f(s1), "s2": _f(s2), "r1": _f(r1), "r2": _f(r2),
        "pp_num": round(pp, 2), "s1_num": round(s1, 2), "s2_num": round(s2, 2),
        "r1_num": round(r1, 2), "r2_num": round(r2, 2),
    }


def fetch_prev_day_ohlc_yahoo(symbol):
    """પાછલા પૂર્ણ થયેલા ટ્રેડિંગ દિવસનો (Previous Trading Session) High, Low, Close લાવે છે."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol, safe='^.')}?interval=1d&range=7d"
        r = c_requests.get(url, impersonate="chrome120", timeout=8)
        if r.status_code != 200:
            return None
        res_arr = r.json().get("chart", {}).get("result") or []
        if not res_arr:
            return None
        data = res_arr[0]
        timestamps = data.get("timestamp") or []
        quote = ((data.get("indicators") or {}).get("quote") or [{}])[0]
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []

        today_ist = get_ist_now().date()
        valid_days = []
        for ts, h, l, c in zip(timestamps, highs, lows, closes):
            if h is None or l is None or c is None or float(h) <= 0 or float(l) <= 0 or float(c) <= 0:
                continue
            d_ist = datetime.fromtimestamp(ts, tz=IST_TZ).date()
            valid_days.append((d_ist, float(h), float(l), float(c)))

        if not valid_days:
            return None

        prev_days = [row for row in valid_days if row[0] < today_ist]
        chosen = prev_days[-1] if prev_days else valid_days[-1]
        return {"high": chosen[1], "low": chosen[2], "close": chosen[3], "date": chosen[0].isoformat()}
    except Exception:
        return None


def create_nse_session():
    sess = c_requests.Session(impersonate="chrome120")
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Referer": "https://www.nseindia.com/",
    }
    try:
        sess.get("https://www.nseindia.com/", headers=headers, timeout=12)
        time.sleep(1.0)
    except Exception as exc:
        log.warning("NSE session init warning: %s", exc)
    return sess, headers


def fetch_nse_indices_live(nse_sess, nse_headers):
    """સીધા NSE allIndices API પરથી આજના Spot/Change અને Previous Day H/L/C પરથી Standard Pivots લાવે છે."""
    pulse_list = []
    try:
        r = nse_sess.get("https://www.nseindia.com/api/allIndices", headers=nse_headers, timeout=15)
        if r.status_code != 200:
            return []
        rows = (r.json() or {}).get("data", [])
        target_map = {
            "NIFTY 50": ("Nifty 50", "^NSEI"),
            "NIFTY BANK": ("Bank Nifty", "^NSEBANK"),
        }
        for item in rows:
            idx_name = str(item.get("index") or "").upper().strip()
            if idx_name not in target_map:
                continue
            disp_name, y_sym = target_map[idx_name]
            last_p = float(item.get("last") or 0)
            prev_c = float(item.get("previousClose") or last_p)
            diff = last_p - prev_c
            pct = float(item.get("percentChange") or ((diff / prev_c) * 100 if prev_c else 0))

            prev_ohlc = fetch_prev_day_ohlc_yahoo(y_sym)
            if prev_ohlc:
                lv = calculate_standard_pivots(prev_ohlc["high"], prev_ohlc["low"], prev_ohlc["close"], fallback_price=prev_c, is_index=True)
            else:
                lv = calculate_standard_pivots(0, 0, 0, fallback_price=prev_c, is_index=True)

            pulse_list.append({
                "name": disp_name,
                "level": f"{last_p:,.1f}",
                "change": f"{diff:+.1f} ({pct:+.2f}%)",
                "diff_num": round(diff, 2),
                "pct_num": round(pct, 2),
                "pivot": lv["pp"],
                "support": lv["s1"],
                "s2": lv["s2"],
                "resistance": lv["r1"],
                "r2": lv["r2"],
            })
        if pulse_list:
            log.info("✅ Fetched live Nifty 50 & Bank Nifty from NSE API with Previous-Day Standard Pivots.")
    except Exception as exc:
        log.warning("NSE allIndices API warning: %s", exc)
    return pulse_list


def fetch_nse_index_movers(nse_sess, nse_headers, index_name, cap_label, max_count=5):
    """સીધા NSE equity-stockIndices પરથી આજના Top Movers લાવે છે અને Top 5 માટે Previous-Day Pivots ગણે છે."""
    raw_movers = []
    try:
        url = f"https://www.nseindia.com/api/equity-stockIndices?index={urllib.parse.quote(index_name)}"
        r = nse_sess.get(url, headers=nse_headers, timeout=15)
        if r.status_code != 200:
            return []
        for row in (r.json() or {}).get("data", []):
            sym = str(row.get("symbol") or "").strip()
            if not sym or sym.upper() == index_name.upper() or row.get("priority") == 1:
                continue
            price = float(row.get("lastPrice") or 0)
            prev_c = float(row.get("previousClose") or price)
            open_p = float(row.get("open") or price)
            high_p = float(row.get("dayHigh") or price)
            low_p = float(row.get("dayLow") or price)
            vol = float(row.get("totalTradedVolume") or 0)
            pct = float(row.get("pChange") or 0)
            diff = float(row.get("change") or (price - prev_c))
            if price <= 0:
                continue
            raw_movers.append({
                "name": str((row.get("meta") or {}).get("companyName") or sym).strip()[:28],
                "ticker": sym,
                "cap_label": cap_label,
                "price": f"₹{price:,.2f}",
                "price_num": round(price, 2),
                "prev_c_num": prev_c,
                "open_str": f"₹{open_p:,.2f}",
                "high_str": f"₹{high_p:,.2f}",
                "low_str": f"₹{low_p:,.2f}",
                "prev_close_str": f"₹{prev_c:,.2f}",
                "volume_str": fmt_volume(vol),
                "change": f"{diff:+.2f}",
                "pChange": f"{pct:.2f}",
                "pct_num": round(pct, 2),
            })

        raw_movers.sort(key=lambda x: abs(x["pct_num"]), reverse=True)
        top_movers = raw_movers[:max_count]

        for m in top_movers:
            prev_ohlc = fetch_prev_day_ohlc_yahoo(f"{m['ticker']}.NS")
            if prev_ohlc:
                m["levels"] = calculate_standard_pivots(prev_ohlc["high"], prev_ohlc["low"], prev_ohlc["close"], fallback_price=m["prev_c_num"], is_index=False)
            else:
                m["levels"] = calculate_standard_pivots(0, 0, 0, fallback_price=m["prev_c_num"], is_index=False)
            m.pop("prev_c_num", None)

        return top_movers
    except Exception as exc:
        log.warning("NSE equity-stockIndices (%s) warning: %s", index_name, exc)
        return []


def get_nse_preopen_high_buying_stocks(nse_sess, nse_headers, max_count=8):
    """સવારે 9:00 થી 9:15 AM વચ્ચે NSE Pre-Open માં સૌથી વધુ ખરીદી (Buy Qty > Sell Qty) ધરાવતા શેર્સ."""
    results = []
    try:
        po_headers = dict(nse_headers)
        po_headers["Referer"] = "https://www.nseindia.com/market-data/pre-open-market-cm-and-emerge-market"
        res = nse_sess.get("https://www.nseindia.com/api/market-data-pre-open?key=ALL", headers=po_headers, timeout=15)
        if res.status_code != 200:
            return results

        for row in (res.json() or {}).get("data", []):
            meta = row.get("metadata") or {}
            detail = (row.get("detail") or {}).get("preOpenMarket") or {}
            symbol = str(meta.get("symbol") or "").strip()
            last_p = float(meta.get("lastPrice") or detail.get("IEP") or 0)
            pct = float(meta.get("pChange") or 0)
            buy_qty = float(detail.get("totalBuyQuantity") or 0)
            sell_qty = float(detail.get("totalSellQuantity") or 0)
            if not symbol or last_p < 50 or buy_qty <= 0 or buy_qty <= sell_qty:
                continue

            if sell_qty <= 0:
                sell_qty_str = "0 (No Sellers)"
                ratio_str = "Buyers Only"
            else:
                sell_qty_str = fmt_volume(sell_qty)
                ratio_str = f"{round(buy_qty / sell_qty, 2):.2f}x"

            results.append({
                "symbol": symbol,
                "price": f"₹{last_p:,.2f}",
                "pChange": f"{pct:+.2f}%",
                "pct_num": round(pct, 2),
                "buy_qty": fmt_volume(buy_qty),
                "sell_qty": sell_qty_str,
                "buy_qty_num": buy_qty,
                "buy_sell_ratio": ratio_str,
            })
        results.sort(key=lambda x: (x["pct_num"] > 0, x["buy_qty_num"]), reverse=True)
        if results:
            log.info("✅ Fetched %d NSE Pre-Open high-buying stocks.", len(results[:max_count]))
        return results[:max_count]
    except Exception as exc:
        log.warning("NSE Pre-Open API Warning: %s", exc)
        return []


# --- YAHOO FALLBACK (ONLY IF NSE BLOCKS GITHUB ACTIONS IP) ---
def fetch_yahoo_ohlc_snapshot(symbol, is_index=False):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol, safe='^.')}?interval=1d&range=7d"
        r = c_requests.get(url, impersonate="chrome120", timeout=10)
        if r.status_code != 200:
            return None
        res_arr = r.json().get("chart", {}).get("result") or []
        if not res_arr:
            return None
        data = res_arr[0]
        meta = data.get("meta") or {}
        timestamps = data.get("timestamp") or []
        quote = ((data.get("indicators") or {}).get("quote") or [{}])[0]
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        opens = quote.get("open") or []
        vols = quote.get("volume") or []

        valid_closes = [float(x) for x in closes if x is not None]
        valid_opens = [float(x) for x in opens if x is not None]
        valid_vols = [float(x) for x in vols if x is not None]

        curr = float(meta.get("regularMarketPrice") or (valid_closes[-1] if valid_closes else 0.0))
        prev = float(meta.get("previousClose") or (valid_closes[-2] if len(valid_closes) >= 2 else curr))
        if curr <= 0 or prev <= 0:
            return None

        today_ist = get_ist_now().date()
        valid_days = []
        for ts, h, l, c in zip(timestamps, highs, lows, closes):
            if h is None or l is None or c is None or float(h) <= 0 or float(l) <= 0 or float(c) <= 0:
                continue
            d_ist = datetime.fromtimestamp(ts, tz=IST_TZ).date()
            valid_days.append((d_ist, float(h), float(l), float(c)))

        prev_days = [row for row in valid_days if row[0] < today_ist]
        if prev_days:
            _, p_h, p_l, p_c = prev_days[-1]
        elif valid_days:
            _, p_h, p_l, p_c = valid_days[-1]
        else:
            p_h, p_l, p_c = 0.0, 0.0, 0.0

        ref_o = float(valid_opens[-1]) if valid_opens else curr
        vol = float(meta.get("regularMarketVolume") or (valid_vols[-1] if valid_vols else 0))
        diff = curr - prev
        pct = (diff / prev) * 100.0
        return {
            "price_num": round(curr, 2),
            "prev_close": round(prev, 2),
            "open_num": round(ref_o, 2),
            "high_num": round(p_h or curr, 2),
            "low_num": round(p_l or curr, 2),
            "volume_str": fmt_volume(vol),
            "diff_num": round(diff, 2),
            "pct_num": round(pct, 2),
            "pChange": f"{pct:.2f}",
            "change": f"{diff:+.2f}",
            "levels": calculate_standard_pivots(p_h, p_l, p_c, fallback_price=prev, is_index=is_index),
        }
    except Exception:
        return None


LARGE_CAP_WATCHLIST = [("Reliance Industries", "RELIANCE.NS"), ("TCS", "TCS.NS"), ("HDFC Bank", "HDFCBANK.NS"), ("ICICI Bank", "ICICIBANK.NS"), ("Infosys", "INFY.NS"), ("State Bank of India", "SBIN.NS"), ("Larsen & Toubro", "LT.NS"), ("Bharti Airtel", "BHARTIARTL.NS")]
MID_CAP_WATCHLIST = [("RVNL", "RVNL.NS"), ("IRCTC", "IRCTC.NS"), ("Dixon Technologies", "DIXON.NS"), ("Polycab India", "POLYCAB.NS"), ("Suzlon Energy", "SUZLON.NS"), ("IREDA", "IREDA.NS"), ("Mazagon Dock", "MAZDOCK.NS"), ("BHEL", "BHEL.NS")]
SMALL_CAP_WATCHLIST = [("CDSL", "CDSL.NS"), ("BSE Ltd", "BSE.NS"), ("Angel One", "ANGELONE.NS"), ("NBCC India", "NBCC.NS"), ("HUDCO", "HUDCO.NS"), ("IRCON International", "IRCON.NS"), ("HFCL", "HFCL.NS"), ("Praj Industries", "PRAJIND.NS")]


def get_index_morning_pulse(nse_sess, nse_headers):
    pulse = fetch_nse_indices_live(nse_sess, nse_headers)
    if pulse:
        return pulse
    log.info("NSE indices unavailable; using Yahoo fallback with Previous-Day Standard Pivots.")
    for name, symbol in [("Nifty 50", "^NSEI"), ("Bank Nifty", "^NSEBANK")]:
        snap = fetch_yahoo_ohlc_snapshot(symbol, is_index=True)
        if snap:
            lv = snap["levels"]
            pulse.append({
                "name": name,
                "level": f"{snap['price_num']:,.1f}",
                "change": f"{snap['diff_num']:+.1f} ({snap['pct_num']:+.2f}%)",
                "diff_num": snap["diff_num"],
                "pct_num": snap["pct_num"],
                "pivot": lv["pp"],
                "support": lv["s1"],
                "s2": lv["s2"],
                "resistance": lv["r1"],
                "r2": lv["r2"],
            })
    return pulse


def _fallback_yahoo_movers(watchlist, cap_label, max_count=5):
    movers = []
    for comp_name, ticker in watchlist:
        snap = fetch_yahoo_ohlc_snapshot(ticker, is_index=False)
        if snap:
            movers.append({
                "name": comp_name,
                "ticker": ticker.replace(".NS", ""),
                "cap_label": cap_label,
                "price": f"₹{snap['price_num']:,.2f}",
                "price_num": snap["price_num"],
                "open_str": f"₹{snap['open_num']:,.2f}",
                "high_str": f"₹{snap['high_num']:,.2f}",
                "low_str": f"₹{snap['low_num']:,.2f}",
                "prev_close_str": f"₹{snap['prev_close']:,.2f}",
                "volume_str": snap["volume_str"],
                "change": snap["change"],
                "pChange": snap["pChange"],
                "pct_num": snap["pct_num"],
                "levels": snap["levels"],
            })
    movers.sort(key=lambda x: abs(x["pct_num"]), reverse=True)
    return movers[:max_count]


def get_categorized_intraday_stocks(nse_sess, nse_headers):
    large = fetch_nse_index_movers(nse_sess, nse_headers, "NIFTY 50", "Large Cap", 5) or _fallback_yahoo_movers(LARGE_CAP_WATCHLIST, "Large Cap", 5)
    mid = fetch_nse_index_movers(nse_sess, nse_headers, "NIFTY MIDCAP 100", "Mid Cap", 5) or _fallback_yahoo_movers(MID_CAP_WATCHLIST, "Mid Cap", 5)
    small = fetch_nse_index_movers(nse_sess, nse_headers, "NIFTY SMALLCAP 100", "Small Cap", 5) or _fallback_yahoo_movers(SMALL_CAP_WATCHLIST, "Small Cap", 5)
    return {"large_cap": large, "mid_cap": mid, "small_cap": small}


def _short_chart_label(name, ticker):
    """ચાર્ટમાં સ્ટોકના નામ અડધા ન કપાય તે માટે ક્લીન શોર્ટ લેબલ બનાવે છે."""
    clean = str(name or ticker).strip()
    if len(clean) <= 16:
        return clean
    for suffix in (" International", " Technologies", " Industries", " Limited", " Ltd.", " Ltd", " Corporation", " Corp", " Enterprises"):
        if clean.endswith(suffix):
            trimmed = clean[:-len(suffix)].strip()
            if trimmed and len(trimmed) <= 16:
                return trimmed
    return str(ticker or clean[:16]).strip()[:16]


def generate_intraday_movers_chart(categories, today_str):
    combined = categories.get("large_cap", [])[:2] + categories.get("mid_cap", [])[:2] + categories.get("small_cap", [])[:2]
    if not combined:
        return ""
    labels = [_short_chart_label(s["name"], s.get("ticker", "")) for s in combined]
    data_vals = [round(s["pct_num"], 2) for s in combined]
    colors = ["#0f766e" if v >= 0 else "#b91c1c" for v in data_vals]
    chart_cfg = {
        "type": "bar",
        "data": {"labels": labels, "datasets": [{"label": "Session % Move", "backgroundColor": colors, "data": data_vals}]},
        "options": {
            "layout": {"padding": {"top": 26, "right": 14, "left": 10, "bottom": 8}},
            "title": {"display": True, "text": f"Active NSE Movers Across Large, Mid & Small Cap (%) - {today_str}", "fontSize": 14, "fontColor": "#0f172a", "padding": 12},
            "legend": {"display": False},
            "scales": {"yAxes": [{"ticks": {"beginAtZero": True}}]},
            "plugins": {"datalabels": {"display": True, "anchor": "end", "align": "top", "color": "#0f172a", "font": {"weight": "bold", "size": 11}}},
        },
    }
    return f"https://quickchart.io/chart.png?w=720&h=360&bkg=white&c={urllib.parse.quote(json.dumps(chart_cfg))}"


# ==========================================
# 6. OFFICIAL BSE ANNOUNCEMENTS, CALENDAR & AFTER-4PM ORDER POSTS
# ==========================================
def get_after_hours_order_posts(recent_posts, max_count=None):
    """
    સોમવારે: શુક્રવાર 4:00 PM IST થી સોમવાર સવારે 9:00 AM IST સુધીના બધા જ ઓર્ડર લાવે છે.
    મંગળ થી શુક્રવાર: પાછલા દિવસના 4:00 PM IST પછીના બધા જ ઓર્ડર લાવે છે.
    max_count=None હોવાથી જેટલા હોય તે બધા ઓર્ડરની લિંક આવશે.
    """
    ist_now = get_ist_now()
    is_monday = ist_now.weekday() == 0

    if is_monday:
        # માત્ર સોમવાર માટે: શુક્રવાર 4:00 PM IST થી સોમવાર સવારે 9:00 AM IST
        cutoff_dt = (ist_now - timedelta(days=3)).replace(hour=16, minute=0, second=0, microsecond=0)
        end_dt = ist_now.replace(hour=9, minute=0, second=0, microsecond=0)
        cutoff_label = f"{cutoff_dt.strftime('%a %d %b, 4:00 PM')} to {end_dt.strftime('%a %d %b, 9:00 AM IST')}"
    else:
        # મંગળ થી શુક્રવાર: પાછલા દિવસના 4:00 PM IST પછીના (પહેલાં જેવું જ)
        cutoff_dt = (ist_now - timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0)
        end_dt = None
        cutoff_label = cutoff_dt.strftime("%d %b, 4:00 PM IST")

    # વર્ડ-બાઉન્ડ્રી Regex જેથી 'offload'/'loan' માંથી 'loa' કે 'derivative contracts' ભૂલથી મેચ ન થાય
    order_pattern = re.compile(
        r"\b(work\s+orders?|orders?|epc\s+contracts?|contracts?|bagged|bags|wins|won|secures|secured|loa|letter\s+of\s+award|awarded|project\s+worth)\b",
        flags=re.I,
    )
    exclude_pattern = re.compile(
        r"\b(derivative\s+contracts?|currency\s+derivatives?|futures?\s+contracts?|options?\s+contracts?|sebi\s+nod|exposure\s+limits?|offload|stake\s+sale|pledges?|mps\s+norms?)\b",
        flags=re.I,
    )

    order_posts = []
    seen_urls = set()

    for rp in (recent_posts or []):
        title = str(rp.get("title") or "").strip()
        url = str(rp.get("url") or "").strip()
        iso_raw = str(rp.get("iso_date") or "").strip()
        if not title or not url or not iso_raw:
            continue
        if not order_pattern.search(title) or exclude_pattern.search(title):
            continue
        try:
            post_dt = datetime.fromisoformat(iso_raw.replace("Z", "+00:00"))
            if post_dt.tzinfo is None:
                post_dt = post_dt.replace(tzinfo=IST_TZ)
            else:
                post_dt = post_dt.astimezone(IST_TZ)

            in_window = (cutoff_dt <= post_dt <= end_dt) if end_dt is not None else (post_dt >= cutoff_dt)
            if in_window:
                if url.startswith("/"):
                    url = f"{BLOG_BASE_URL}{url}"
                norm_url = url.rstrip("/").lower()
                if norm_url in seen_urls:
                    continue
                seen_urls.add(norm_url)
                order_posts.append({
                    "title": title,
                    "url": url,
                    "published_time": post_dt.strftime("%d %b, %I:%M %p IST"),
                })
        except Exception:
            continue
        if max_count is not None and len(order_posts) >= max_count:
            break

    log.info("✅ Found %d order posts for window (%s).", len(order_posts), cutoff_label)
    return order_posts, cutoff_label


def get_official_bse_announcements():
    announcements = []
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y%m%d")
    prev_str = (ist_now - timedelta(days=1)).strftime("%Y%m%d")
    url = f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=-1&strPrevDate={prev_str}&strScrip=&strSearch=P&strToDate={today_str}&strType=C&subcategory=-1"
    skip_words = ("nav as on", "loss of share", "trading window", "regulation 74(5)", "duplicate share", "municipal corporation", "iepf", "unclaimed dividend", "re-lodgement", "relodgement", "change of address")
    try:
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            for item in (res.json() or {}).get("Table", [])[:25]:
                comp_name = str(item.get("SLONGNAME") or "").strip()
                heading = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                if not comp_name or not heading or any(sw in (comp_name + " " + heading).lower() for sw in skip_words):
                    continue
                announcements.append({"company": clean_md(comp_name), "heading": clean_md(heading)})
                if len(announcements) >= 6:
                    break
    except Exception as e:
        log.warning("Official BSE Announcements Warning: %s", e)
    return announcements


def get_official_bse_results_calendar():
    ist_now = get_ist_now()
    today_ymd = ist_now.strftime("%Y%m%d")
    today_formats = [ist_now.strftime("%d %b %Y").lower(), f"{ist_now.day} {ist_now.strftime('%b %Y')}".lower(), ist_now.strftime("%d-%b-%Y").lower(), ist_now.strftime("%Y-%m-%d").lower()]
    upcoming_today = []
    for bse_api in [f"https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w?scripcode=&fromdate={today_ymd}&todate={today_ymd}", "https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w"]:
        try:
            res = c_requests.get(bse_api, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
            if res.status_code == 200:
                data = res.json()
                if isinstance(data, str):
                    data = json.loads(data)
                rows = data if isinstance(data, list) else (data.get("Table", []) if isinstance(data, dict) else [])
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    r_date = str(item.get("meeting_date") or item.get("Result_Date") or item.get("fld_Date") or "").strip().lower()
                    c_name = str(item.get("short_name") or item.get("Long_Name") or item.get("CompanyName") or "").strip()
                    if c_name and (any(fmt in r_date for fmt in today_formats) or "fromdate=" in bse_api):
                        clean_c = clean_md(c_name)
                        if clean_c not in upcoming_today:
                            upcoming_today.append(clean_c)
                if upcoming_today:
                    break
        except Exception as e:
            log.warning("Official BSE ForthResults Warning: %s", e)
    return upcoming_today


# ==========================================
# 7. AI CALLER & 200/200 GATE
# ==========================================
def _invoke_gemini_once(active_key, model_name, prompt_text, temperature):
    if genai_new is not None and genai_types is not None:
        client = genai_new.Client(api_key=active_key)
        resp = client.models.generate_content(
            model=model_name, contents=prompt_text,
            config=genai_types.GenerateContentConfig(response_mime_type="application/json", temperature=temperature),
        )
        return getattr(resp, "text", None)
    if genai_legacy is not None:
        genai_legacy.configure(api_key=active_key)
        model = genai_legacy.GenerativeModel(model_name, generation_config={"temperature": temperature, "response_mime_type": "application/json"})
        return getattr(model.generate_content(prompt_text), "text", None)
    raise RuntimeError("Neither google-genai nor google-generativeai is installed.")


def call_ai_json(prompt_text, temperature=0.25):
    est_tokens = max(3000, int(len(prompt_text) / 3.5))
    if GEMINI_API_KEYS:
        if not GEMINI_LIMITER.wait_and_record():
            raise DailyGeminiQuotaExhausted(f"Daily Gemini limit ({GEMINI_MAX_PER_DAY}/day) reached.")
        gemini_models = list(dict.fromkeys([m for m in [GEMINI_MODEL, "gemini-3.5-flash-lite"] if m]))
        for attempt_round in range(2):
            for _ in range(len(GEMINI_ROTATOR.keys)):
                key_idx, active_key = GEMINI_ROTATOR.acquire_key(estimated_tokens=est_tokens)
                if not active_key:
                    break
                key_error = False
                for m_name in gemini_models:
                    try:
                        txt = _invoke_gemini_once(active_key, m_name, prompt_text, temperature)
                        if txt:
                            return txt
                    except Exception as exc:
                        err_str = str(exc).lower()
                        log.warning("Gemini error (%s): %s", m_name, str(exc)[:140])
                        if any(w in err_str for w in ("429", "quota", "rate", "depleted", "exhausted", "invalid", "400", "403")):
                            GEMINI_ROTATOR.mark_key_rate_limited(key_idx, str(exc), 45.0)
                            key_error = True
                            break
                if not key_error:
                    break
            if attempt_round == 0:
                time.sleep(10)

    if OpenAI is not None and OPENROUTER_KEYS:
        for _ in range(len(OPENROUTER_ROTATOR.keys)):
            or_idx, or_key = OPENROUTER_ROTATOR.acquire_key(estimated_tokens=est_tokens)
            if not or_key:
                break
            for or_model in ["google/gemini-2.5-flash", "google/gemma-3-27b-it:free"]:
                try:
                    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=or_key)
                    completion = client.chat.completions.create(model=or_model, messages=[{"role": "user", "content": prompt_text}], temperature=temperature, max_tokens=4096)
                    txt = completion.choices[0].message.content
                    if txt and "{" in txt:
                        return txt
                except Exception as exc:
                    OPENROUTER_ROTATOR.mark_key_rate_limited(or_idx, str(exc), 60.0)
                    break
    return None


def parse_json_safely(raw_text):
    if not raw_text:
        return None
    s = re.sub(r"^```json\s*|\s*```$", "", raw_text.strip(), flags=re.I).strip()
    m = re.search(r"\{.*\}", s, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def script_stats(text, unicode_range):
    plain = re.sub(r"<[^>]+>", " ", str(text or ""))
    target_chars = len(re.findall(f"[{unicode_range}]", plain))
    latin_chars = len(re.findall(r"[A-Za-z]", plain))
    total = target_chars + latin_chars
    return target_chars, (target_chars / total if total > 0 else 0.0)


def flatten_lang_pack(pack):
    parts = [str(pack.get("lead", ""))]
    parts.extend(str(x) for x in (pack.get("highlights") or []))
    parts.extend(str(x) for x in (pack.get("hooks") or []))
    for sec in (pack.get("sections") or []):
        parts.append(str(sec.get("heading", "")))
        parts.append(str(sec.get("body", "")))
    for fq in (pack.get("faqs") or []):
        parts.append(str(fq.get("q", "")))
        parts.append(str(fq.get("a", "")))
    return " ".join(parts)


def run_hard_python_gate(bundle):
    failures = []
    packs = bundle.get("lang_packs") or {}

    en_pack = packs.get("en") or {}
    en_flat = flatten_lang_pack(en_pack)
    en_words = len(re.findall(r"[A-Za-z0-9]+", en_flat))
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(f"English content too short ({en_words} words; minimum {MIN_ENGLISH_WORDS} required).")
    if len(en_pack.get("sections") or []) < 3:
        failures.append("English pack must have 3 complete sections.")
    if len(en_pack.get("faqs") or []) < 3:
        failures.append("English pack must have 3 complete FAQs.")
    if re.search(r"[\u0900-\u0D7F]", en_flat):
        failures.append("English pack contains non-English Indic characters.")

    gu_pack = packs.get("gu") or {}
    gu_lead_c, gu_lead_r = script_stats(gu_pack.get("lead", ""), r"\u0A80-\u0AFF")
    if gu_lead_c < 35 or gu_lead_r < 0.35:
        failures.append("Gujarati lead is not in natural Gujarati script.")
    for idx, sec in enumerate(gu_pack.get("sections") or [], 1):
        c, r = script_stats(sec.get("heading", ""), r"\u0A80-\u0AFF")
        if c < 6 or r < 0.25:
            failures.append(f"Gujarati section #{idx} heading must be in Gujarati script.")
    for idx, fq in enumerate(gu_pack.get("faqs") or [], 1):
        c, r = script_stats(fq.get("q", ""), r"\u0A80-\u0AFF")
        if c < 8 or r < 0.25:
            failures.append(f"Gujarati FAQ #{idx} question must be in Gujarati script.")
    gu_all_c, gu_all_r = script_stats(flatten_lang_pack(gu_pack), r"\u0A80-\u0AFF")
    if gu_all_c < 900 or gu_all_r < 0.45:
        failures.append("Gujarati full article too short or too much English.")

    hi_pack = packs.get("hi") or {}
    hi_lead_c, hi_lead_r = script_stats(hi_pack.get("lead", ""), r"\u0900-\u097F")
    if hi_lead_c < 35 or hi_lead_r < 0.35:
        failures.append("Hindi lead is not in natural Devanagari Hindi script.")
    for idx, sec in enumerate(hi_pack.get("sections") or [], 1):
        c, r = script_stats(sec.get("heading", ""), r"\u0900-\u097F")
        if c < 6 or r < 0.25:
            failures.append(f"Hindi section #{idx} heading must be in Hindi Devanagari script.")
    for idx, fq in enumerate(hi_pack.get("faqs") or [], 1):
        c, r = script_stats(fq.get("q", ""), r"\u0900-\u097F")
        if c < 8 or r < 0.25:
            failures.append(f"Hindi FAQ #{idx} question must be in Hindi Devanagari script.")
    hi_all_c, hi_all_r = script_stats(flatten_lang_pack(hi_pack), r"\u0900-\u097F")
    if hi_all_c < 900 or hi_all_r < 0.45:
        failures.append("Hindi full article too short or too much English.")

    all_text = " ".join([en_flat, flatten_lang_pack(gu_pack), flatten_lang_pack(hi_pack), str(bundle.get("seo_title", ""))])
    if "**" in all_text or "##" in all_text:
        failures.append("Raw markdown (** or ##) found.")
    banned_hits = [p for p in BANNED_AI_AND_POLICY_PHRASES if p in all_text.lower()]
    if banned_hits:
        failures.append(f"Robotic/policy-violating phrases found: {banned_hits}.")

    seo_t = str(bundle.get("seo_title", "")).strip()
    if len(seo_t) < 42 or len(seo_t) > 92:
        failures.append(f"seo_title length ({len(seo_t)}) must be 45-85 chars.")
    return (100 if not failures else max(0, 100 - len(failures) * 15)), failures


def step1_draft_english_report(topic_label, context_data, today_str, cutoff_label):
    prompt = f"""
You are a senior Mumbai technical market analyst writing in the crisp, calm voice of Mint or Business Standard for 'Market Munafa'.
Write ONE comprehensive, 100% ORIGINAL Intraday Technical & Multi-Segment Pivot Data report for {today_str} covering:
1. Nifty 50 & Bank Nifty live levels and Previous-Day Standard Pivot Zones (S1, PP, R1).
2. NSE 9:00-9:15 AM Pre-Open High Buying Demand stocks (if present in data; note "Buyers Only" where sell_qty is 0).
3. Stocks in Focus with major orders announced during the off-market window ({cutoff_label}) (if present in data — strictly educational watchlist, NO buy/sell tips).
4. Active Large Cap, Mid Cap & Small Cap NSE movers.

STRICT RULES:
- Zero buy/sell tips, zero trading verdict, zero guaranteed profit claims, zero markdown (** or ##).
- Use natural Indian English grammar (write "a ₹472 crore order" or "a Rs 472 crore order" — NEVER "an Rs").
- Clearly refer to after-hours/weekend order wins using the exact window ({cutoff_label}).
- Total English words: 580-750 words. Match every number 100% with the verified data below.

VERIFIED LIVE NSE/BSE DATA ({topic_label}):
{json.dumps(context_data, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "seo_title": "Keyword-first 54-78 char factual English Google News headline for {today_str}",
  "meta_description": "140-152 char factual English meta description with Nifty 50, Bank Nifty and key pivot levels",
  "thumb_headline": "Crisp 3-6 word factual English headline for thumbnail",
  "thumb_badge": "INTRADAY PIVOTS",
  "en_pack": {{
    "lead": "65-80 word crisp news lead summarizing Nifty 50, Bank Nifty, Pre-Open buying demand, and after-hours order stocks.",
    "highlights": ["Highlight 1", "Highlight 2", "Highlight 3", "Highlight 4"],
    "hooks": ["Point 1", "Point 2", "Point 3", "Point 4"],
    "sections": [
      {{"heading": "Nifty 50 & Bank Nifty Standard Pivot Structure ({today_str})", "body": "160-185 words."}},
      {{"heading": "NSE Pre-Open Buying Demand & Post-Market Order Stocks in Focus", "body": "170-195 words."}},
      {{"heading": "Active Large Cap, Mid Cap & Small Cap Movers Breakdown", "body": "150-175 words."}}
    ],
    "faqs": [
      {{"q": "What are the key Nifty 50 and Bank Nifty pivot levels for {today_str}?", "a": "Direct 2-sentence factual answer."}},
      {{"q": "Which stocks saw high buying demand in today's NSE pre-open session?", "a": "Direct 2-sentence factual answer."}},
      {{"q": "Which order-win stocks announced during ({cutoff_label}) are in focus today?", "a": "Direct 2-sentence factual answer."}}
    ]
  }}
}}
"""
    return parse_json_safely(call_ai_json(prompt, temperature=0.3))


def step2_write_native_indic_pack(en_pack, topic_label, lang_code, lang_name):
    style = "Divya Bhaskar Business (natural everyday Gujarati)" if lang_code == "gu" else "Mint Hindi (natural contemporary Hindi)"
    lang_specific = (
        "- Use accurate Gujarati spellings (e.g., પ્રાજ ઇન્ડસ્ટ્રીઝ, સાંજે 4:00 વાગ્યા પછી) with zero stray characters or typos."
        if lang_code == "gu"
        else "- Use accurate Hindi time & grammar (e.g., शाम 4:00 बजे IST — NEVER दोपहर 4:00 PM; check masculine/feminine verb agreement like टिका हुआ है)."
    )
    extra = ',\n  "gujarati_telegram_note": "2 crisp neutral Gujarati sentences summarizing Nifty 50, Bank Nifty, Pre-Open buying & order stocks"' if lang_code == "gu" else ""
    prompt = f"""
You are a veteran native {lang_name} stock market journalist writing in the style of {style}.
Rewrite the verified English report below into 100% natural {lang_name}.
RULES:
1. WRITE EVERY FIELD (`lead`, `highlights`, `hooks`, EVERY section `heading` & `body`, and EVERY FAQ `q` & `a`) IN {lang_name} SCRIPT. NEVER leave headings or FAQ questions in English.
2. Keep ALL numbers in English digits (0-9) and stock/index names & acronyms (`Nifty 50`, `Bank Nifty`, `NSE`, `BSE`, `Pivot`, `S1`, `R1`, `CMP`) in English.
3. Zero buy/sell advice, zero markdown (** or ##).
4. {lang_specific}

VERIFIED ENGLISH REPORT:
{json.dumps(en_pack, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "pack": {{
    "lead": "Natural {lang_name} lead",
    "highlights": ["H1", "H2", "H3", "H4"],
    "hooks": ["P1", "P2", "P3", "P4"],
    "sections": [
      {{"heading": "Natural {lang_name} Heading 1", "body": "Full paragraph"}},
      {{"heading": "Natural {lang_name} Heading 2", "body": "Full paragraph"}},
      {{"heading": "Natural {lang_name} Heading 3", "body": "Full paragraph"}}
    ],
    "faqs": [
      {{"q": "Natural {lang_name} Q1?", "a": "A1"}},
      {{"q": "Natural {lang_name} Q2?", "a": "A2"}},
      {{"q": "Natural {lang_name} Q3?", "a": "A3"}}
    ]
  }}{extra}
}}
"""
    parsed = parse_json_safely(call_ai_json(prompt, temperature=0.3))
    return clean_grammar_typos(enforce_english_digits(parsed)) if parsed else None


def step3_chief_editor_audit_and_fix(bundle, context_data, py_failures):
    alerts = "CRITICAL ERRORS TO FIX:\n- " + "\n- ".join(py_failures) if py_failures else "Python Gate passed 100/100. Perform final factual, grammar & neutrality audit."
    prompt = f"""
You are the Strict Chief Editor of 'Market Munafa'. Audit and FIX every issue in this trilingual JSON against the Verified Live NSE/BSE Data.
{alerts}
Also check for any English grammar errors (never "an Rs"), Hindi time/grammar errors (use शाम 4:00 बजे, not दोपहर 4:00 PM), or Gujarati stray-letter typos.
Give `"editor_score": 100` ONLY IF every number, Gujarati/Hindi script purity (including headings & FAQ questions), grammar, and SEBI neutrality is 100% flawless.
Return ONLY valid JSON with all original keys PLUS `"editor_score"` (0-100) and `"issues_found"` (list).

VERIFIED DATA: {json.dumps(context_data, ensure_ascii=False)}
CURRENT BUNDLE: {json.dumps(bundle, ensure_ascii=False)}
"""
    parsed = parse_json_safely(call_ai_json(prompt, temperature=0.1))
    return clean_grammar_typos(enforce_english_digits(parsed)) if parsed else None


def generate_and_verify_200_of_200(topic_label, context_data, today_str, cutoff_label):
    en_base = step1_draft_english_report(topic_label, context_data, today_str, cutoff_label)
    if not en_base or not en_base.get("en_pack"):
        return None
    en_base = clean_grammar_typos(en_base)
    en_pack = en_base.pop("en_pack")
    time.sleep(1.5)
    gu_res = step2_write_native_indic_pack(en_pack, topic_label, "gu", "Gujarati")
    if not gu_res or not gu_res.get("pack"):
        return None
    time.sleep(1.5)
    hi_res = step2_write_native_indic_pack(en_pack, topic_label, "hi", "Hindi")
    if not hi_res or not hi_res.get("pack"):
        return None
    time.sleep(1.5)

    bundle = dict(en_base)
    bundle["lang_packs"] = {"en": en_pack, "gu": gu_res["pack"], "hi": hi_res["pack"]}
    bundle["gujarati_telegram_note"] = gu_res.get("gujarati_telegram_note", "")
    bundle = clean_grammar_typos(enforce_english_digits(bundle))

    for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
        pre_py_score, pre_py_failures = run_hard_python_gate(bundle)
        audited = step3_chief_editor_audit_and_fix(bundle, context_data, pre_py_failures)
        if not audited:
            time.sleep(2)
            continue
        editor_score = int(audited.get("editor_score", 0))
        post_py_score, post_py_failures = run_hard_python_gate(audited)
        log.info("Round %d -> Python: %d/100 + Editor: %d/100 = %d/200", rnd, post_py_score, editor_score, post_py_score + editor_score)
        if (post_py_score + editor_score) >= REQUIRED_TOTAL_SCORE and post_py_score == 100 and editor_score == 100 and not post_py_failures:
            return clean_grammar_typos(audited)
        bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        time.sleep(2.5)
    return None


# ==========================================
# 8. HTML BUILDERS
# ==========================================
def _render_top_intro_panel_html(lang_code, is_default, summary_label, highlight_label, badge_title, lead_txt, high_list, hooks_list):
    disp = "block" if is_default else "none"
    hid = "" if is_default else ' hidden="hidden"'
    high_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.7;'>{html.escape(str(k))}</li>" for k in high_list if k)
    hook_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.7;'>{html.escape(str(h))}</li>" for h in hooks_list if h)
    return f"""
    <div class="mm-lang-pane" data-lang="{lang_code}" lang="{lang_code}" style="display:{disp};"{hid}>
      <p style="font-size: 16px; line-height: 1.85; color: #0f172a; background: #f8fafc; padding: 15px 18px; border-radius: 8px; border: 1px solid #e2e8f0; border-left: 4px solid #1d4ed8; margin-bottom: 18px;">
        <strong>{html.escape(summary_label)}:</strong> {html.escape(str(lead_txt))}
      </p>
      <div style="background: #ffffff; border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 8px; padding: 15px 18px; margin-bottom: 18px;">
        <h2 style="margin: 0 0 10px 0; font-size: 18px; font-weight: 800; color: #0f172a;">{html.escape(highlight_label)}</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 15px;">{high_li}</ul>
      </div>
      <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 15px 18px; margin-bottom: 20px;">
        <h2 style="margin: 0 0 10px 0; font-size: 16.5px; font-weight: 800; color: #0f172a; border-bottom: 1px solid #cbd5e1; padding-bottom: 6px;">{html.escape(badge_title)}</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 14.5px;">{hook_li}</ul>
      </div>
    </div>
    """


def _render_bottom_analysis_panel_html(lang_code, is_default, faq_label, sections_list, faqs_list):
    disp = "block" if is_default else "none"
    hid = "" if is_default else ' hidden="hidden"'
    q_prefix = "Q:" if lang_code == "en" else ("પ્ર:" if lang_code == "gu" else "प्र:")
    sec_html = "".join(
        f"<h2 style='font-size:19px; font-weight:800; color:#0f172a; margin:24px 0 10px 0; border-left:4px solid #1d4ed8; padding-left:10px; line-height:1.4;'>{html.escape(str(s.get('heading', '')))}</h2>"
        f"<p style='color:#1e293b; font-size:15.5px; line-height:1.85; margin-bottom:14px;'>{html.escape(str(s.get('body', '')))}</p>"
        for s in sections_list if s.get("body")
    )
    faq_html = ""
    for f_item in faqs_list:
        if f_item.get("q") and f_item.get("a"):
            q_clean = re.sub(r"^(?:Q|પ્ર|प्र)\s*[:：]\s*", "", str(f_item["q"]).strip(), flags=re.I)
            faq_html += (
                f"<div style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:11px;'>"
                f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{q_prefix} {html.escape(q_clean)}</h3>"
                f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(str(f_item['a']))}</p>"
                f"</div>"
            )
    return f"""
    <div class="mm-lang-pane" data-lang="{lang_code}" lang="{lang_code}" style="display:{disp};"{hid}>
      {sec_html}
      <div style="margin: 24px 0;">
        <h2 style="font-size: 19px; font-weight: 800; color: #0f172a; margin-bottom: 12px; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(faq_label)}</h2>
        {faq_html}
      </div>
    </div>
    """


def build_category_table_html(cat_title, cat_desc, stocks_list):
    if not stocks_list:
        return ""
    rows = ""
    for s in stocks_list:
        sign = "+" if not str(s["pChange"]).startswith("-") else ""
        col = "#b91c1c" if str(s["pChange"]).startswith("-") else "#0f766e"
        lv = s["levels"]
        rows += f"""
        <tr style="border-bottom: 1px solid #e2e8f0;">
          <td style="padding: 9px 6px; font-weight: 700; color: #0f172a; text-align: left; white-space: nowrap;">{html.escape(s['name'])}</td>
          <td style="padding: 9px 6px; text-align: right; font-weight: 600; white-space: nowrap;">{html.escape(s['price'])}</td>
          <td style="padding: 9px 6px; text-align: right; font-weight: 700; color: {col}; white-space: nowrap;">{sign}{html.escape(s['pChange'])}%</td>
          <td style="padding: 9px 6px; text-align: right; color: #b91c1c; white-space: nowrap;">{html.escape(lv['s1'])}</td>
          <td style="padding: 9px 6px; text-align: right; color: #334155; font-weight: 600; white-space: nowrap;">{html.escape(lv['pp'])}</td>
          <td style="padding: 9px 6px; text-align: right; color: #0f766e; font-weight: 700; white-space: nowrap;">{html.escape(lv['r1'])}</td>
        </tr>
        """
    return f"""
    <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 15px; margin-bottom: 20px; box-sizing: border-box;">
      <h3 style="margin: 0 0 4px 0; font-size: 17px; color: #0f172a;">{html.escape(cat_title)}</h3>
      <p style="margin: 0 0 10px 0; font-size: 13.5px; color: #475569;">{html.escape(cat_desc)}</p>
      <div style="width: 100%; overflow-x: auto;">
        <table style="width: 100%; border-collapse: collapse; font-size: 13px;">
          <thead>
            <tr style="background: #f8fafc; border-bottom: 2px solid #cbd5e1; color: #0f172a;">
              <th style="padding: 8px 6px; text-align: left;">Stock</th>
              <th style="padding: 8px 6px; text-align: right;">CMP</th>
              <th style="padding: 8px 6px; text-align: right;">% Move</th>
              <th style="padding: 8px 6px; text-align: right;">S1</th>
              <th style="padding: 8px 6px; text-align: right;">Pivot (PP)</th>
              <th style="padding: 8px 6px; text-align: right;">R1</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """


def build_complete_article_html(verified_data, middle_data_html, chart_url, related_posts, topic_label, today_str):
    ist_now = get_ist_now()
    iso_date = ist_now.isoformat(timespec="seconds")
    display_time = ist_now.strftime("%B %d, %Y, %I:%M %p IST")
    post_title = verified_data["seo_title"]
    meta_desc = verified_data.get("meta_description") or (verified_data["lang_packs"]["en"].get("lead", ""))[:152]
    uid = hashlib.md5(f"{post_title}|{iso_date}".encode("utf-8")).hexdigest()[:8]
    hero_placeholder = "__MM_THUMB_URL__"

    lp = verified_data["lang_packs"]
    en_p, gu_p, hi_p = lp["en"], lp["gu"], lp["hi"]

    top_en = _render_top_intro_panel_html("en", True, "Executive Summary", "Key Intraday Technical Highlights", f"{topic_label} at a Glance", en_p["lead"], en_p["highlights"], en_p["hooks"])
    top_gu = _render_top_intro_panel_html("gu", False, "મુખ્ય સારાંશ", "આજના ઇન્ટ્રાડે સેટઅપની મુખ્ય બાબતો", f"{topic_label} એક નજરમાં", gu_p["lead"], gu_p["highlights"], gu_p["hooks"])
    top_hi = _render_top_intro_panel_html("hi", False, "मुख्य सारांश", "आज के इंट्राडे सेटअप की प्रमुख बातें", f"{topic_label} एक नज़र में", hi_p["lead"], hi_p["highlights"], hi_p["hooks"])

    bot_en = _render_bottom_analysis_panel_html("en", True, f"Frequently Asked Questions ({topic_label})", en_p["sections"], en_p["faqs"])
    bot_gu = _render_bottom_analysis_panel_html("gu", False, f"{topic_label} વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)", gu_p["sections"], gu_p["faqs"])
    bot_hi = _render_bottom_analysis_panel_html("hi", False, f"{topic_label} से जुड़े मुख्य प्रश्न (FAQs)", hi_p["sections"], hi_p["faqs"])

    esc_title_attr = html.escape(post_title, quote=True)
    chart_block = f"""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; margin: 18px 0 22px 0; text-align: center;">
          <h3 style="margin: 0 0 10px 0; font-size: 16.5px; color: #0f172a;">Active NSE Movers: Large, Mid &amp; Small Cap Visual Chart ({today_str})</h3>
          <img src="{chart_url}" alt="Active NSE Large, Mid and Small Cap Movers Chart ({today_str})" width="720" height="360" loading="lazy" style="max-width: 100%; height: auto; border-radius: 8px;" />
        </div>
    """ if chart_url else ""

    rel_li = "".join(
        f"<li style='margin-bottom:7px;'><a href='{html.escape(BLOG_BASE_URL + rp['url'] if rp['url'].startswith('/') else rp['url'], quote=True)}' style='color:#1d4ed8; font-weight:600; text-decoration:none;'>{html.escape(rp['title'])}</a></li>"
        for rp in (related_posts or [])[:3] if rp.get("url") and rp.get("title")
    )

    faq_schema_list = [{"@type": "Question", "name": clean_md(f["q"]), "acceptedAnswer": {"@type": "Answer", "text": clean_md(f["a"])}} for f in (en_p.get("faqs") or [])]
    schema_json = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": post_title,
            "description": clean_md(meta_desc)[:155],
            "articleSection": "Indian Stock Market",
            "inLanguage": "en-IN",
            "image": [hero_placeholder],
            "datePublished": iso_date,
            "dateModified": iso_date,
            "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{BLOG_BASE_URL}/about.html", "jobTitle": "Founder & Financial Editor, Market Munafa"},
            "publisher": {"@type": "Organization", "name": "Market Munafa", "url": BLOG_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
        },
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
    ], ensure_ascii=False)

    full_html = f"""
    <article id="mm-post-{uid}" style="font-family: 'Noto Sans Gujarati', 'Noto Sans Devanagari', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 800px; margin: 0 auto; color: #1e293b; line-height: 1.8; box-sizing: border-box;">
      <style>
        #mm-post-{uid} .mm-langbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: center; background: #f8fafc; padding: 10px 12px; border-radius: 8px; border: 1px solid #e2e8f0; margin-bottom: 18px; }}
        #mm-post-{uid} .mm-lbtn {{ cursor: pointer; padding: 8px 20px; border-radius: 6px; font-size: 14px; font-weight: 700; background: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; transition: 0.2s; }}
        #mm-post-{uid} .mm-lbtn.active, #mm-post-{uid} .mm-lbtn:hover {{ background: #0f172a; color: #ffffff; border-color: #0f172a; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar {{ width: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-track {{ background: #f1f5f9; border-radius: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-thumb {{ background: #94a3b8; border-radius: 6px; }}
      </style>
      <figure style="text-align:center; margin: 0 0 18px 0;">
        <img src="{hero_placeholder}" alt="{esc_title_attr}" title="{esc_title_attr}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.12);" />
        <figcaption style="font-size: 12.5px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | Market Munafa</figcaption>
      </figure>
      <div style="font-size: 13px; color: #64748b; text-align: center; margin-bottom: 14px;">
        Market Data Snapshot: <time datetime="{iso_date}">{display_time}</time> &nbsp;|&nbsp; Source: NSE &amp; BSE Official Data
      </div>
      <div class="mm-langbar">
        <button type="button" class="mm-lbtn active" onclick="mmSwitchIntraLang('{uid}','en',this)">English</button>
        <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','gu',this)">ગુજરાતી</button>
        <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','hi',this)">हिन्दी</button>
      </div>
      {top_en}{top_gu}{top_hi}
      {chart_block}
      {middle_data_html}
      {bot_en}{bot_gu}{bot_hi}
      <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 15px 18px; margin: 22px 0; font-size: 14.5px; color: #0f172a;">
        <strong>Also Read on Market Munafa</strong>
        <ul style="margin: 8px 0 0 0; padding-left: 20px; line-height: 1.75;">
          {rel_li}
          <li style="margin-bottom:6px;"><a href="{BLOG_BASE_URL}/tools.html#research" style="color:#0f766e; font-weight:700; text-decoration:none;">Free Stock Research Tool &amp; Live Fundamental Data</a></li>
          <li><a href="{BLOG_BASE_URL}/tools.html" style="color:#1d4ed8; font-weight:600; text-decoration:none;">Free Pivot Point, Stock Average, Fundamental Scorecard &amp; SIP Calculators</a></li>
        </ul>
      </div>
      <script type="application/ld+json">{schema_json}</script>
      <script>
        function mmSwitchIntraLang(uid, code, btn) {{
          var root = document.getElementById("mm-post-" + uid);
          if (!root) return;
          root.querySelectorAll(".mm-lang-pane").forEach(function(sec) {{
            var match = sec.getAttribute("data-lang") === code;
            sec.style.display = match ? "block" : "none";
            sec.hidden = !match;
          }});
          root.querySelectorAll(".mm-lbtn").forEach(function(b) {{ b.classList.remove("active"); }});
          if (btn) btn.classList.add("active");
        }}
      </script>
      <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 22px 0;" />
      <p style="font-size: 12.5px; color: #64748b; line-height: 1.65;">
        <strong>Disclaimer:</strong> This intraday technical data report on Market Munafa is prepared using publicly available NSE/BSE market data and official exchange filings strictly for educational and informational purposes. It is not SEBI-registered investment advice; please consult a SEBI-registered advisor before trading.
      </p>
    </article>
    """
    return full_html, meta_desc


# ==========================================
# 9. PUBLISHER & TELEGRAM
# ==========================================
def is_similar_to_recent_posts(title, topic_name, recent_posts):
    new_norm = " ".join(re.findall(r"[a-z0-9]+", title.lower()))
    today_prefix = get_ist_now().strftime("%Y-%m-%d")
    topic_words = [w for w in re.findall(r"[a-z0-9]+", topic_name.lower()) if len(w) > 2][:2]
    for rp in recent_posts:
        old_norm = " ".join(re.findall(r"[a-z0-9]+", rp.get("title", "").lower()))
        if old_norm and difflib.SequenceMatcher(None, new_norm, old_norm).ratio() >= 0.65:
            return True
        pub_dt = str(rp.get("iso_date") or rp.get("published") or rp.get("date") or "")[:10]
        if pub_dt == today_prefix and topic_words and all(w in old_norm for w in topic_words):
            return True
    return False


def publish_post_to_site(title, html_content, labels, meta_desc, local_thumb_path=""):
    if not POST_TO_WEBSITE:
        return ""
    clean_labels = [lb for lb in labels if lb in APPROVED_LABELS][:3] or ["INTRADAY", "MARKET NEWS"]
    try:
        return publish_to_website(title=title[:115], article_html=html_content, labels=clean_labels, meta_desc=meta_desc, thumb_url="", local_thumb_path=local_thumb_path)
    except Exception as exc:
        log.warning("Website Publish Error: %s", exc)
        return ""


def send_telegram_alert(text_msg, local_thumb_path="", photo_url=""):
    if not SEND_TO_TELEGRAM or not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        if local_thumb_path and os.path.exists(local_thumb_path):
            with open(local_thumb_path, "rb") as photo_f:
                requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto", data={"chat_id": TELEGRAM_CHAT_ID, "caption": "📊 Market Munafa - Intraday Update"}, files={"photo": photo_f}, timeout=20)
        elif photo_url:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto", data={"chat_id": TELEGRAM_CHAT_ID, "photo": photo_url, "caption": "📊 Market Munafa - Intraday Update"}, timeout=15)
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": text_msg[:3900], "parse_mode": "HTML", "disable_web_page_preview": False}, timeout=15)
    except Exception as exc:
        log.warning("Telegram Warning: %s", exc)


# ==========================================
# 10. MAIN RUNNER
# ==========================================
def run_intraday_bot():
    init_db()
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    today_key_date = ist_now.strftime("%Y-%m-%d")
    is_manual_run = os.environ.get("GITHUB_EVENT_NAME", "") == "workflow_dispatch"
    is_monday = ist_now.weekday() == 0

    overview_key = f"{today_key_date}|market_intraday_single_mega_report"
    if not is_manual_run and is_key_in_db(overview_key):
        log.info("⏭️ આજનો (%s) Intraday રિપોર્ટ પહેલેથી પબ્લિશ થઈ ચૂક્યો છે.", today_str)
        return
    if not GEMINI_LIMITER.can_call():
        log.warning("🛑 Daily Gemini limit reached.")
        return

    # સોમવારે શુક્રવાર 4 PM થી સોમવાર 9 AM સુધીની બધી પોસ્ટ કવર થાય તે માટે 250 પોસ્ટ લાવો
    posts_fetch_limit = 250 if is_monday else 100
    recent_posts = fetch_existing_posts(limit=posts_fetch_limit)
    if not is_manual_run and is_similar_to_recent_posts(f"Nifty 50 Bank Nifty Intraday Outlook {today_str}", "Nifty 50 Bank Nifty", recent_posts):
        log.info("⏭️ આજની Intraday પોસ્ટ વેબસાઈટ પર પહેલેથી હાજર છે.")
        return

    log.info("Fetching live NSE/BSE market data, Pre-Open buying & Post-4 PM order stocks...")
    nse_sess, nse_headers = create_nse_session()
    index_pulse = get_index_morning_pulse(nse_sess, nse_headers)
    preopen_buying = get_nse_preopen_high_buying_stocks(nse_sess, nse_headers, max_count=8)
    categorized = get_categorized_intraday_stocks(nse_sess, nse_headers)
    # max_count=None -> જેટલા હોય એ બધા ઓર્ડરની લિંક આવશે
    after_hours_orders, cutoff_label = get_after_hours_order_posts(recent_posts, max_count=None)
    announcements = get_official_bse_announcements()
    upcoming_today = get_official_bse_results_calendar()

    overview_context = {
        "report_type": "Daily Live NSE/BSE Intraday Data, Pre-Open Buying & Order Watchlist",
        "date": today_str,
        "pivot_calculation_basis": "Previous Completed Trading Day High, Low, Close",
        "indices": index_pulse,
        "nse_preopen_high_buying_900_to_915": preopen_buying,
        "after_previous_close_cutoff": cutoff_label,
        "after_4pm_order_stocks_total_count": len(after_hours_orders),
        "after_4pm_order_stocks_to_watch": after_hours_orders,
        "large_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["large_cap"][:5]],
        "mid_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["mid_cap"][:5]],
        "small_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["small_cap"][:5]],
        "bse_results_today_count": len(upcoming_today),
        "official_bse_filings": announcements[:5],
    }

    try:
        verified = generate_and_verify_200_of_200("Nifty 50 & Bank Nifty", overview_context, today_str, cutoff_label)
    except DailyGeminiQuotaExhausted as qe:
        log.warning("🛑 %s", qe)
        return
    if not verified:
        log.warning("🚫 200/200 સ્કોર પાસ ન થવાથી પોસ્ટ પબ્લિશ કરી નથી.")
        return

    save_key = f"{overview_key}|manual_{ist_now.strftime('%H%M%S')}" if is_manual_run else overview_key
    slug_id = hashlib.md5(save_key.encode()).hexdigest()[:10]
    nifty_sub = f"NIFTY {index_pulse[0]['level']} | S1 {index_pulse[0]['support']} | R1 {index_pulse[0]['resistance']}" if index_pulse else f"NIFTY, BANK NIFTY & PRE-OPEN • {today_str}"

    local_thumb_path = create_local_unique_thumbnail("NIFTY 50 & BANK NIFTY", verified.get("thumb_headline", "KEY INTRADAY PIVOT LEVELS"), verified.get("thumb_badge", "INTRADAY PIVOTS"), nifty_sub, slug_id, get_total_posted_count())
    movers_chart = generate_intraday_movers_chart(categorized, today_str)

    # 1. Index Pivot Table
    idx_rows = "".join(
        f"<tr style='border-bottom:1px solid #e2e8f0;'><td style='padding:9px 6px;font-weight:700;color:#0f172a;'>{html.escape(ip['name'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;font-weight:600;'>{html.escape(ip['level'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:{'#b91c1c' if ip['diff_num'] < 0 else '#0f766e'};font-weight:700;'>{html.escape(ip['change'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#b91c1c;'>{html.escape(ip['support'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#334155;font-weight:600;'>{html.escape(ip['pivot'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#0f766e;font-weight:700;'>{html.escape(ip['resistance'])}</td></tr>"
        for ip in index_pulse
    )
    idx_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; overflow-x:auto;">
      <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #1d4ed8; padding-left:10px;">Nifty 50 &amp; Bank Nifty Standard Pivot Levels ({today_str})</h2>
      <table style="width:100%; border-collapse:collapse; font-size:13px;">
        <thead><tr style="background:#f8fafc; border-bottom:2px solid #cbd5e1;"><th style="padding:8px 6px; text-align:left;">Index</th><th style="padding:8px 6px; text-align:right;">Spot</th><th style="padding:8px 6px; text-align:right;">Change</th><th style="padding:8px 6px; text-align:right;">S1</th><th style="padding:8px 6px; text-align:right;">Pivot (PP)</th><th style="padding:8px 6px; text-align:right;">R1</th></tr></thead>
        <tbody>{idx_rows}</tbody>
      </table>
    </div>
    """ if idx_rows else ""

    # 2. NSE Pre-Open High Buying Table (9:00 AM - 9:15 AM)
    preopen_block = ""
    if preopen_buying:
        po_rows = "".join(
            f"<tr style='border-bottom:1px solid #e2e8f0;'><td style='padding:8px 6px;font-weight:700;color:#0f172a;'>{html.escape(p['symbol'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:600;'>{html.escape(p['price'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:700;color:{'#b91c1c' if p['pct_num'] < 0 else '#0f766e'};'>{html.escape(p['pChange'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;color:#0f766e;font-weight:700;'>{html.escape(p['buy_qty'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;color:#64748b;'>{html.escape(p['sell_qty'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:700;color:#1d4ed8;'>{html.escape(p['buy_sell_ratio'])}</td></tr>"
            for p in preopen_buying
        )
        preopen_block = f"""
        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; overflow-x:auto;">
          <h2 style="margin:0 0 6px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">NSE Pre-Open High Buying Demand (9:00 AM – 9:15 AM IST)</h2>
          <p style="margin:0 0 10px 0; font-size:13.5px; color:#475569;">Stocks witnessing higher Buy Quantity compared to Sell Quantity during today's official NSE pre-open session:</p>
          <table style="width:100%; border-collapse:collapse; font-size:13px;">
            <thead><tr style="background:#f8fafc; border-bottom:2px solid #cbd5e1;"><th style="padding:8px 6px; text-align:left;">Symbol</th><th style="padding:8px 6px; text-align:right;">IEP / Price</th><th style="padding:8px 6px; text-align:right;">% Move</th><th style="padding:8px 6px; text-align:right;">Buy Qty</th><th style="padding:8px 6px; text-align:right;">Sell Qty</th><th style="padding:8px 6px; text-align:right;">Buy/Sell</th></tr></thead>
            <tbody>{po_rows}</tbody>
          </table>
        </div>
        """

    # 3. Stocks in Focus: Post Previous-Close / Weekend Order Wins (All Orders + Scrollable Box if > 4)
    orders_block = ""
    if after_hours_orders:
        total_orders = len(after_hours_orders)
        ord_li = "".join(
            f"<li style='margin-bottom:9px; padding-bottom:8px; border-bottom:1px dashed #e2e8f0;'><a href='{html.escape(o['url'], quote=True)}' style='color:#1d4ed8; font-weight:700; text-decoration:none;'>{html.escape(o['title'])}</a> <span style='font-size:12px; color:#64748b; display:inline-block;'>({html.escape(o['published_time'])})</span></li>"
            for o in after_hours_orders
        )
        orders_heading = (
            f"Stocks in Focus: Weekend &amp; Pre-Market Order Wins ({html.escape(cutoff_label)})"
            if is_monday
            else f"Stocks in Focus: Order Wins Announced After Previous Close ({html.escape(cutoff_label)})"
        )
        count_badge = f"<span style='display:inline-block; background:#fff7ed; color:#c2410c; border:1px solid #fdba74; font-size:12px; font-weight:700; padding:2px 9px; border-radius:999px; margin-left:6px; vertical-align:middle;'>{total_orders} {'Order' if total_orders == 1 else 'Orders'}</span>"

        if total_orders > 4:
            list_container = f"""
            <div style="font-size:12px; color:#64748b; font-weight:600; margin-bottom:6px;">
              &#8597; Scroll inside the box below to view all {total_orders} orders:
            </div>
            <div class="mm-orders-scroll" style="max-height:290px; overflow-y:auto; -webkit-overflow-scrolling:touch; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px; padding:12px 14px 4px 14px;">
              <ul style="margin:0; padding-left:18px; font-size:14.5px; line-height:1.65;">{ord_li}</ul>
            </div>
            """
        else:
            list_container = f"""
            <ul style="margin:0; padding-left:20px; font-size:14.5px; line-height:1.7;">{ord_li}</ul>
            """

        orders_block = f"""
        <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:4px solid #ea580c; border-radius:10px; padding:15px 18px; margin-bottom:22px;">
          <h2 style="margin:0 0 6px 0; font-size:18px; color:#0f172a;">{orders_heading} {count_badge}</h2>
          <p style="margin:0 0 10px 0; font-size:13.5px; color:#475569;">Companies that disclosed new orders/contracts after market hours (track opening price action &amp; volume; educational study only):</p>
          {list_container}
        </div>
        """

    # 4. Large, Mid & Small Cap Movers + BSE Calendar
    seg_block = (
        build_category_table_html("1. Large Cap Active Movers (Top 5)", "Active NIFTY 50 stocks with Standard Pivot levels:", categorized["large_cap"][:5])
        + build_category_table_html("2. Mid Cap Active Movers (Top 5)", "Active NIFTY Midcap 100 counters:", categorized["mid_cap"][:5])
        + build_category_table_html("3. Small Cap Active Movers (Top 5)", "Active NIFTY Smallcap 100 stocks:", categorized["small_cap"][:5])
    )
    cal_inner = (
        f"<p style='font-size:14.5px; color:#334155;'>A total of <strong>{len(upcoming_today)} BSE-listed companies</strong> are scheduled today:</p>"
        f"<ol style='column-count:2; column-gap:16px; font-size:13.5px; line-height:1.7;'>{''.join(f'<li>{html.escape(c)}</li>' for c in upcoming_today[:24])}</ol>"
    ) if upcoming_today else "<p style='font-size:14.5px; color:#334155;'>Check today's official corporate earnings schedule directly on the BSE portal.</p>"

    cal_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px;">
      <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">Official BSE Results Calendar ({today_str})</h2>
      {cal_inner}
      <p style="margin:10px 0 0 0;"><a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" style="color:#1d4ed8; font-weight:700; text-decoration:none;">View Official BSE Forthcoming Results Schedule</a></p>
    </div>
    """

    middle_html = idx_block + preopen_block + orders_block + seg_block + cal_block
    full_html, meta_desc = build_complete_article_html(verified, middle_html, movers_chart, recent_posts, "Nifty 50 & Bank Nifty", today_str)

    labels = ["INTRADAY", "MARKET NEWS"] + (["STOCKS RESULT"] if upcoming_today else [])
    live_url = publish_post_to_site(verified["seo_title"], full_html, labels, meta_desc, local_thumb_path=local_thumb_path)
    if live_url:
        save_key_in_db(save_key, verified["seo_title"], live_url)
        log.info("✅ Published Live NSE/BSE Intraday Report: %s", live_url)
        tg_txt = (
            f"📊 <b>{html.escape(verified['seo_title'])}</b>\n\n"
            f"{html.escape(verified.get('gujarati_telegram_note', ''))}\n\n"
            f'🌐 <a href="{html.escape(live_url, quote=True)}"><b>ગુજરાતી, હિન્દી અને English માં પૂરો રિપોર્ટ વાંચો</b></a>\n\n'
            f"✅ <b>Market Munafa</b> (માત્ર શૈક્ષણિક માહિતી, રોકાણની સલાહ નથી)"
        )
        send_telegram_alert(tg_txt, local_thumb_path=local_thumb_path, photo_url=movers_chart)
    else:
        log.warning("⚠️ Website publish failed for Intraday report.")


if __name__ == "__main__":
    run_intraday_bot()
