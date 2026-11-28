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
import subprocess
import urllib.parse
from datetime import datetime, timedelta, timezone

warnings.filterwarnings("ignore")

import requests
import numpy as np
from curl_cffi import requests as c_requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
import google.generativeai as genai

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# ==========================================
# 1. CONFIGURATION & CREDENTIALS (FROM ENV / GITHUB SECRETS)
# ==========================================
IST_TZ = timezone(timedelta(hours=5, minutes=30))

CLIENT_ID = (os.environ.get("CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "").strip('"\' ')
CLIENT_SECRET = (os.environ.get("CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip('"\' ')
REFRESH_TOKEN = (os.environ.get("REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN") or "").strip('"\' ')
BLOG_ID = os.environ.get("BLOG_ID", "6996150531679127159").strip('"\' ')
BLOG_BASE_URL = os.environ.get("BLOG_BASE_URL", "https://marketmunafa.blogspot.com").strip('"\' ').rstrip("/")
SITE_LOGO_URL = os.environ.get(
    "SITE_LOGO_URL",
    "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEgXG-GojgyTIZWy4ftRRsgpLsDMxrAEKCRb_BnZsfVTKT0_T9IELdKQYKgACOQkhus69xfx_xg-iVyLvP2-RAki8voVBwja88Dfsg_tQRQR7JvgegMGFfEQfm73oO00WeTo1vPUHghTXmXd_by6k0C-m3Y_5JhoYEjUF8Y8V3KKTbGnUn53dUY-6AN32_A/s1254/1001173067.png",
).strip('"\' ')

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

OPENROUTER_KEYS = [
    k.strip('"\' ') for k in re.split(r"[,\s;]+", os.environ.get("OPENROUTER_API_KEY", "")) if len(k.strip('"\' ')) > 10
]

# GitHub & Thumbnail Settings
GITHUB_REPO = (os.environ.get("GITHUB_REPO") or os.environ.get("GITHUB_REPOSITORY") or "").strip('"\' ')
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main").strip('"\' ')
THUMBNAIL_DIR = "thumbnails"
os.makedirs(THUMBNAIL_DIR, exist_ok=True)
AUTHOR_IMAGE_CANDIDATES = [
    "1001185905_2.png",
    "author.png",
    "1001185905.png",
    "author.jpg",
    "author.jpeg",
]

# Strict 200/200 Quality & Multi-Post Settings
MAX_POSTS_PER_RUN = int(os.environ.get("MAX_POSTS_PER_RUN", "10"))
REQUIRED_TOTAL_SCORE = 200   # 100 (Hard Python Gate) + 100 (Chief Editor Audit) = 200/200 ફરજિયાત
MAX_AUDIT_FIX_ROUNDS = 3
MIN_ENGLISH_WORDS = 480
DB_PATH = os.environ.get("INTRADAY_DB_PATH", "intraday_seen.sqlite3")
POST_TO_BLOGGER = os.environ.get("POST_TO_BLOGGER", "true").lower() == "true"
SEND_TO_TELEGRAM = os.environ.get("SEND_TO_TELEGRAM", "true").lower() == "true"

APPROVED_LABELS = [
    "STOCKS RESULT",
    "MARKET NEWS",
    "IPO",
    "INTRADAY",
    "TOP 10 STOCKS",
    "DEBT FREE 10 STOCKS",
    "GOLD",
    "SILVER",
]

BSE_FORTH_RESULTS_URL = "https://www.bseindia.com/corporates/forth_results"

BSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, text/html, */*",
    "Accept-Language": "en-IN,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

# AI ક્લિશે અને AdSense/SEBI પોલિસી વિરુદ્ધના શબ્દો (Python ગેટ તરત પકડશે)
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

# ભારતીય આંકડા (૦-૯, ०-९) ને ફરજિયાત અંગ્રેજી 0-9 માં ફેરવવા માટે
INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6]
    for d in range(10)
})

# દરેક પોસ્ટ માટે અલગ-અલગ 6 પ્રીમિયમ સ્ટુડિયો થમ્બનેલ થીમ્સ
THUMB_THEMES = [
    {"bg1": (9, 20, 44), "bg2": (22, 54, 102), "accent": (250, 204, 21), "accent_txt": (15, 23, 42), "badge": (15, 118, 110), "glow": (56, 189, 248), "chart": (34, 197, 94)},
    {"bg1": (7, 32, 32), "bg2": (16, 82, 78), "accent": (253, 224, 71), "accent_txt": (15, 23, 42), "badge": (234, 88, 12), "glow": (45, 212, 191), "chart": (74, 222, 128)},
    {"bg1": (24, 14, 46), "bg2": (64, 26, 114), "accent": (251, 191, 36), "accent_txt": (15, 23, 42), "badge": (225, 29, 72), "glow": (192, 132, 252), "chart": (56, 189, 248)},
    {"bg1": (18, 24, 36), "bg2": (44, 56, 82), "accent": (56, 189, 248), "accent_txt": (15, 23, 42), "badge": (22, 163, 74), "glow": (250, 204, 21), "chart": (52, 211, 153)},
    {"bg1": (36, 14, 22), "bg2": (96, 26, 42), "accent": (250, 204, 21), "accent_txt": (15, 23, 42), "badge": (14, 116, 144), "glow": (251, 146, 60), "chart": (250, 204, 21)},
    {"bg1": (12, 32, 22), "bg2": (24, 78, 52), "accent": (253, 224, 71), "accent_txt": (15, 23, 42), "badge": (37, 99, 235), "glow": (74, 222, 128), "chart": (134, 239, 172)},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("intraday_bot")


# ==========================================
# 2. MULTI-KEY ROTATOR (GEMINI + OPENROUTER)
# ==========================================
class MultiKeyRotator:
    def __init__(self, name, keys, max_per_min=12, max_per_day=500, max_tpm=240000):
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
                    log.info("Using %s Key #%d/%d | RPM: %d/%d", self.name, idx + 1, num_keys, curr_rpm + 1, self.max_per_min)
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


GEMINI_ROTATOR = MultiKeyRotator("Gemini", GEMINI_API_KEYS, max_per_min=12, max_per_day=500)
OPENROUTER_ROTATOR = MultiKeyRotator("OpenRouter Backup", OPENROUTER_KEYS, max_per_min=5, max_per_day=20)


# ==========================================
# 3. CORE HELPERS & SQLITE DUPLICATE LOCK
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


def to_float_price(val_str):
    try:
        cleaned = re.sub(r"[^\d.-]", "", str(val_str))
        return float(cleaned) if cleaned and cleaned not in ("-", ".", "-.") else 0.0
    except Exception:
        return 0.0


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
        row = conn.execute("SELECT 1 FROM intraday_posted WHERE post_key = ?", (post_key,)).fetchone()
        return row is not None


def save_key_in_db(post_key, title, blog_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO intraday_posted(post_key, title, blog_url, posted_at) VALUES(?, ?, ?, ?)",
            (post_key, title, blog_url, get_ist_now().isoformat()),
        )
        conn.commit()


# ==========================================
# 4. CUSTOM UNIQUE AUTO-THUMBNAIL ENGINE (PIL + AUTHOR PHOTO)
# ==========================================
def load_author_photo():
    for fname in AUTHOR_IMAGE_CANDIDATES:
        if os.path.exists(fname):
            log.info("Loaded author photo for thumbnail: %s", fname)
            return Image.open(fname).convert("RGBA")
    for fname in sorted(os.listdir(".")):
        if fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and not fname.startswith("thumb_"):
            log.info("Auto-detected author photo: %s", fname)
            return Image.open(fname).convert("RGBA")
    log.warning("Author photo (1001185905_2.png / author.png) not found in repo root.")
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
        "arialbd.ttf",
        "arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_lines_to_px(draw, text, font, max_w):
    words = text.split()
    lines, cur = [], ""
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

    rng = random.Random(seed_str)
    pts = []
    base_y = 555
    for i in range(18):
        cx = 45 + i * 44
        base_y = max(210, min(585, base_y + rng.randint(-36, 22)))
        body_h = rng.randint(24, 70)
        is_green = rng.random() > 0.35
        col = (34, 197, 94, 46) if is_green else (239, 68, 68, 38)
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


def create_and_push_unique_thumbnail(main_label, thumb_headline, badge_text, sub_info, slug_id, theme_index=0):
    """1280x720 દરેક પોસ્ટ માટે અલગ થીમ, ઓટો-ફિટ ટેક્સ્ટ અને તમારા ફોટા સાથેનું ક્લીન થમ્બનેલ."""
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
    lights = lights.filter(ImageFilter.GaussianBlur(radius=45))
    canvas = Image.alpha_composite(canvas, lights)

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

            rgb_p = author.convert("RGB")
            rgb_p = ImageEnhance.Contrast(rgb_p).enhance(1.07)
            rgb_p = ImageEnhance.Color(rgb_p).enhance(1.06)
            rgb_p = ImageEnhance.Sharpness(rgb_p).enhance(1.16)
            author_enh = rgb_p.convert("RGBA")
            author_enh.putalpha(author.getchannel("A"))
            author = author_enh

            target_h = 610
            ratio = target_h / author.height
            target_w = int(author.width * ratio)
            if target_w > 540:
                scale = 540 / target_w
                target_w = 540
                target_h = int(target_h * scale)

            author = author.resize((target_w, target_h), Image.Resampling.LANCZOS)
            paste_x = W - target_w - 16
            paste_y = H - target_h - 44

            rim_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            rim_fill = Image.new("RGBA", author.size, (*th["accent"], 210))
            rim_fill.putalpha(author.getchannel("A"))
            rim_layer.paste(rim_fill, (paste_x - 6, paste_y - 4))
            rim_layer = rim_layer.filter(ImageFilter.GaussianBlur(radius=18))
            canvas = Image.alpha_composite(canvas, rim_layer)
            canvas.paste(author, (paste_x, paste_y), author)
        except Exception as exc:
            log.warning("Thumbnail author photo warning: %s", exc)

    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, W, 9], fill=(*th["accent"], 255))

    TEXT_X = 56
    MAX_W = 660

    # 1) ટોપ બેજ
    clean_badge = re.sub(r"[^A-Za-z0-9\s\-&|]", "", str(badge_text or "INTRADAY SETUP")).strip().upper()[:30]
    f_badge = load_thumb_font(24, bold=True)
    tb = draw.textbbox((0, 0), clean_badge, font=f_badge)
    bw = min(MAX_W, (tb[2] - tb[0]) + 56)
    draw.rounded_rectangle([TEXT_X, 46, TEXT_X + bw, 98], radius=10, fill=(*th["badge"], 255))
    draw.text((TEXT_X + 28, 57), clean_badge, font=f_badge, fill=(255, 255, 255, 255))

    # 2) મુખ્ય શેર/ઇન્ડેક્સ નામ (ગોલ્ડન હાઇલાઇટ બેનરમાં ઓટો-ફિટ)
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

    # 3) પિવોટ / મૂવમેન્ટ હેડલાઇન
    clean_hl = " ".join(re.sub(r"[^\x20-\x7E₹%+.-]", "", str(thumb_headline)).split()).upper()
    f_hl, hl_lines = fit_text_box(draw, clean_hl, MAX_W, start_sz=44, min_sz=28, max_lines=3)
    y_cur += 10
    for line in hl_lines:
        lb = draw.textbbox((0, 0), line, font=f_hl)
        lh = lb[3] - lb[1]
        draw.text((TEXT_X + 4, y_cur + 4), line, font=f_hl, fill=(0, 0, 0, 230))
        draw.text((TEXT_X, y_cur), line, font=f_hl, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 220))
        y_cur += lh + 20

    # 4) સબ-લાઇન (CMP, Pivot, Date)
    clean_sub = re.sub(r"[^\x20-\x7E₹,.%|•\-]", "", str(sub_info)).strip().upper()
    if clean_sub:
        f_sub = load_thumb_font(23, bold=True)
        draw.text((TEXT_X, min(H - 122, y_cur + 14)), clean_sub[:46], font=f_sub, fill=(203, 213, 225, 255))

    # 5) નીચે ફુલ-વિડ્થ ન્યૂઝ બ્રાન્ડ બાર
    bar_y = H - 72
    draw.rectangle([0, bar_y, W, H], fill=(10, 15, 28, 248))
    draw.rectangle([0, bar_y, W, bar_y + 4], fill=(*th["accent"], 255))

    f_brand = load_thumb_font(27, bold=True)
    f_meta = load_thumb_font(23, bold=False)
    draw.rounded_rectangle([46, bar_y + 14, 326, H - 12], radius=7, fill=(*th["accent"], 255))
    draw.text((64, bar_y + 21), "MARKET MUNAFA", font=f_brand, fill=(15, 23, 42, 255))

    date_str = get_ist_now().strftime("%d %b %Y").upper()
    draw.text((350, bar_y + 23), f"INTRADAY TECHNICAL DESK   •   {date_str}", font=f_meta, fill=(226, 232, 240, 255))

    filename = f"thumb_intra_{slug_id}.jpg"
    out_path = os.path.join(THUMBNAIL_DIR, filename)
    canvas.convert("RGB").save(out_path, "JPEG", quality=92, optimize=True)
    log.info("Generated unique intraday thumbnail: %s", out_path)

    if GITHUB_REPO:
        try:
            subprocess.run(["git", "config", "--local", "user.email", "action@github.com"], check=False)
            subprocess.run(["git", "config", "--local", "user.name", "MarketMunafa Bot"], check=False)
            subprocess.run(["git", "add", out_path], check=True)
            subprocess.run(["git", "commit", "-m", f"Add intraday thumbnail {filename}"], check=False)
            push_res = subprocess.run(["git", "push"], capture_output=True, text=True)
            if push_res.returncode == 0:
                log.info("Pushed thumbnail to GitHub: %s", filename)
            else:
                log.warning("Git push thumbnail warning: %s", push_res.stderr.strip())
            time.sleep(2)
        except Exception as exc:
            log.warning("Thumbnail git push failed: %s", exc)
        return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{THUMBNAIL_DIR}/{filename}"

    return ""


# ==========================================
# 5. REAL OHLC STANDARD PIVOT MATH & LIVE MARKET DATA
# ==========================================
def calculate_standard_pivots(high_val, low_val, close_val, fallback_price=0.0):
    """અસલી OHLC (High, Low, Close) પરથી Standard Floor Pivot Points (S2, S1, PP, R1, R2) ગણે છે."""
    h, l, c = float(high_val or 0), float(low_val or 0), float(close_val or 0)
    if h <= 0 or l <= 0 or c <= 0 or h < l:
        p = float(fallback_price or c or 0)
        if p <= 0:
            return {"pp": "N/A", "s1": "N/A", "s2": "N/A", "r1": "N/A", "r2": "N/A", "pp_num": 0, "s1_num": 0, "s2_num": 0, "r1_num": 0, "r2_num": 0}
        h, l, c = p * 1.012, p * 0.988, p

    pp = (h + l + c) / 3.0
    r1 = (2.0 * pp) - l
    s1 = (2.0 * pp) - h
    r2 = pp + (h - l)
    s2 = pp - (h - l)

    def _f(v):
        return f"₹{v:,.2f}" if v < 10000 else f"{v:,.1f}"

    return {
        "pp": _f(pp), "s1": _f(s1), "s2": _f(s2), "r1": _f(r1), "r2": _f(r2),
        "pp_num": round(pp, 2), "s1_num": round(s1, 2), "s2_num": round(s2, 2),
        "r1_num": round(r1, 2), "r2_num": round(r2, 2),
    }


def fetch_yahoo_ohlc_snapshot(symbol):
    """Yahoo Finance માંથી 5 દિવસનો OHLC + વોલ્યુમ + 52W High/Low ડેટા લાવે છે."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol, safe='^.')}?interval=1d&range=5d"
        r = c_requests.get(url, impersonate="chrome120", timeout=10)
        if r.status_code != 200:
            return None
        res_arr = r.json().get("chart", {}).get("result") or []
        if not res_arr:
            return None
        data = res_arr[0]
        meta = data.get("meta") or {}
        quote = ((data.get("indicators") or {}).get("quote") or [{}])[0]

        highs = [x for x in (quote.get("high") or []) if x is not None]
        lows = [x for x in (quote.get("low") or []) if x is not None]
        closes = [x for x in (quote.get("close") or []) if x is not None]
        opens = [x for x in (quote.get("open") or []) if x is not None]
        vols = [x for x in (quote.get("volume") or []) if x is not None]

        curr = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))
        prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or (closes[-2] if len(closes) >= 2 else curr))
        if curr <= 0 or prev <= 0:
            return None

        # છેલ્લા ઉપલબ્ધ ટ્રેડિંગ સેશનનો H, L, C પિવોટ માટે લો
        ref_h = float(highs[-1]) if highs else float(meta.get("regularMarketDayHigh") or curr * 1.01)
        ref_l = float(lows[-1]) if lows else float(meta.get("regularMarketDayLow") or curr * 0.99)
        ref_c = float(closes[-1]) if closes else curr
        ref_o = float(opens[-1]) if opens else curr
        vol = float(meta.get("regularMarketVolume") or (vols[-1] if vols else 0))

        diff = curr - prev
        pct = (diff / prev) * 100.0
        pivots = calculate_standard_pivots(ref_h, ref_l, ref_c, fallback_price=curr)

        return {
            "price_num": round(curr, 2),
            "prev_close": round(prev, 2),
            "open_num": round(ref_o, 2),
            "high_num": round(ref_h, 2),
            "low_num": round(ref_l, 2),
            "volume": vol,
            "volume_str": fmt_volume(vol),
            "high_52w": float(meta.get("fiftyTwoWeekHigh") or 0.0),
            "low_52w": float(meta.get("fiftyTwoWeekLow") or 0.0),
            "diff_num": round(diff, 2),
            "pct_num": round(pct, 2),
            "pChange": f"{pct:.2f}",
            "change": f"{diff:+.2f}",
            "levels": pivots,
        }
    except Exception:
        return None


def get_index_morning_pulse():
    indices = [("Nifty 50", "^NSEI"), ("Bank Nifty", "^NSEBANK")]
    pulse_list = []
    for name, symbol in indices:
        snap = fetch_yahoo_ohlc_snapshot(symbol)
        if not snap:
            continue
        lv = snap["levels"]
        pulse_list.append({
            "name": name,
            "level": f"{snap['price_num']:,.1f}",
            "change": f"{snap['diff_num']:+.1f} ({snap['pct_num']:+.2f}%)",
            "diff_num": snap["diff_num"],
            "pct_num": snap["pct_num"],
            "pivot": lv["pp"].replace("₹", ""),
            "support": lv["s1"].replace("₹", ""),
            "s2": lv["s2"].replace("₹", ""),
            "resistance": lv["r1"].replace("₹", ""),
            "r2": lv["r2"].replace("₹", ""),
        })
    return pulse_list


LARGE_CAP_WATCHLIST = [
    ("Reliance Industries", "RELIANCE.NS"), ("TCS", "TCS.NS"), ("HDFC Bank", "HDFCBANK.NS"),
    ("ICICI Bank", "ICICIBANK.NS"), ("Infosys", "INFY.NS"), ("State Bank of India", "SBIN.NS"),
    ("Tata Motors", "TATAMOTORS.NS"), ("Larsen & Toubro", "LT.NS"), ("Axis Bank", "AXISBANK.NS"),
    ("Bajaj Finance", "BAJFINANCE.NS"), ("Sun Pharma", "SUNPHARMA.NS"), ("Mahindra & Mahindra", "M&M.NS"),
    ("NTPC", "NTPC.NS"), ("Tata Steel", "TATASTEEL.NS"), ("Bharat Electronics", "BEL.NS"),
    ("Hindustan Aeronautics", "HAL.NS"), ("ITC", "ITC.NS"), ("Bharti Airtel", "BHARTIARTL.NS"),
]

MID_CAP_WATCHLIST = [
    ("RVNL", "RVNL.NS"), ("IRCTC", "IRCTC.NS"), ("Dixon Technologies", "DIXON.NS"),
    ("Polycab India", "POLYCAB.NS"), ("Persistent Systems", "PERSISTENT.NS"), ("Suzlon Energy", "SUZLON.NS"),
    ("IREDA", "IREDA.NS"), ("Mazagon Dock", "MAZDOCK.NS"), ("Cochin Shipyard", "COCHINSHIP.NS"),
    ("KPIT Technologies", "KPITTECH.NS"), ("Federal Bank", "FEDERALBNK.NS"), ("IDFC First Bank", "IDFCFIRSTB.NS"),
    ("Ashok Leyland", "ASHOKLEY.NS"), ("Voltas", "VOLTAS.NS"), ("BHEL", "BHEL.NS"),
    ("SAIL", "SAIL.NS"), ("NMDC", "NMDC.NS"), ("Lupin", "LUPIN.NS"),
]

SMALL_CAP_WATCHLIST = [
    ("CDSL", "CDSL.NS"), ("BSE Ltd", "BSE.NS"), ("Angel One", "ANGELONE.NS"),
    ("NBCC India", "NBCC.NS"), ("HUDCO", "HUDCO.NS"), ("IRCON International", "IRCON.NS"),
    ("RITES Ltd", "RITES.NS"), ("Tejas Networks", "TEJASNET.NS"), ("HFCL", "HFCL.NS"),
    ("NCC Ltd", "NCC.NS"), ("Karur Vysya Bank", "KARURVYSYA.NS"), ("Equitas Small Finance", "EQUITASBNK.NS"),
    ("Castrol India", "CASTROLIND.NS"), ("Praj Industries", "PRAJIND.NS"), ("Data Patterns", "DATAPATTNS.NS"),
]


def fetch_category_movers(watchlist, cap_label, max_count=5):
    movers = []
    for comp_name, ticker in watchlist:
        snap = fetch_yahoo_ohlc_snapshot(ticker)
        if not snap:
            continue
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
            "high_52w_str": f"₹{snap['high_52w']:,.2f}" if snap["high_52w"] > 0 else "N/A",
            "low_52w_str": f"₹{snap['low_52w']:,.2f}" if snap["low_52w"] > 0 else "N/A",
            "volume_str": snap["volume_str"],
            "change": snap["change"],
            "pChange": snap["pChange"],
            "pct_num": snap["pct_num"],
            "levels": snap["levels"],
        })
    # સૌથી વધુ મૂવમેન્ટ (અપ કે ડાઉન) ધરાવતા લિક્વિડ શેર પહેલા
    movers.sort(key=lambda x: abs(x["pct_num"]), reverse=True)
    return movers[:max_count]


def get_categorized_intraday_stocks():
    return {
        "large_cap": fetch_category_movers(LARGE_CAP_WATCHLIST, "Large Cap", max_count=5),
        "mid_cap": fetch_category_movers(MID_CAP_WATCHLIST, "Mid Cap", max_count=5),
        "small_cap": fetch_category_movers(SMALL_CAP_WATCHLIST, "Small Cap", max_count=5),
    }


def generate_intraday_movers_chart(categories, today_str):
    combined = (
        categories.get("large_cap", [])[:2]
        + categories.get("mid_cap", [])[:2]
        + categories.get("small_cap", [])[:2]
    )
    if not combined:
        return ""
    labels = [s["name"][:14] for s in combined]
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


def generate_stock_pivot_chart(stock, today_str):
    lv = stock["levels"]
    labels = ["Support S2", "Support S1", "Pivot (PP)", "CMP", "Resistance R1", "Resistance R2"]
    vals = [lv["s2_num"], lv["s1_num"], lv["pp_num"], stock["price_num"], lv["r1_num"], lv["r2_num"]]
    if not any(vals):
        return ""
    colors = ["#dc2626", "#f97316", "#475569", "#1d4ed8", "#16a34a", "#0f766e"]
    min_y = round(min(v for v in vals if v > 0) * 0.98, 1)

    chart_cfg = {
        "type": "bar",
        "data": {"labels": labels, "datasets": [{"label": f"{stock['name']} Levels (INR)", "backgroundColor": colors, "data": vals}]},
        "options": {
            "layout": {"padding": {"top": 26, "right": 14, "left": 10, "bottom": 8}},
            "title": {"display": True, "text": f"{stock['name']} Standard Pivot Levels ({today_str})", "fontSize": 15, "fontColor": "#0f172a", "padding": 12},
            "legend": {"display": False},
            "scales": {"yAxes": [{"ticks": {"suggestedMin": min_y}}]},
            "plugins": {"datalabels": {"display": True, "anchor": "end", "align": "top", "color": "#0f172a", "font": {"weight": "bold", "size": 11}}},
        },
    }
    return f"https://quickchart.io/chart.png?w=720&h=360&bkg=white&c={urllib.parse.quote(json.dumps(chart_cfg))}"


# ==========================================
# 6. OFFICIAL BSE ANNOUNCEMENTS & EARNINGS CALENDAR (ZERO THIRD-PARTY NEWS)
# ==========================================
def get_official_bse_announcements():
    announcements = []
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y%m%d")
    prev_str = (ist_now - timedelta(days=1)).strftime("%Y%m%d")

    url = (
        f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
        f"?pageno=1&strCat=-1&strPrevDate={prev_str}&strScrip=&strSearch=P&strToDate={today_str}&strType=C&subcategory=-1"
    )
    skip_words = ("nav as on", "loss of share", "trading window", "regulation 74(5)", "duplicate share")
    try:
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            for item in (res.json() or {}).get("Table", [])[:25]:
                comp_name = str(item.get("SLONGNAME") or "").strip()
                heading = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                if not comp_name or not heading:
                    continue
                if any(sw in heading.lower() for sw in skip_words):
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
    today_formats = [
        ist_now.strftime("%d %b %Y").lower(),
        f"{ist_now.day} {ist_now.strftime('%b %Y')}".lower(),
        ist_now.strftime("%d-%b-%Y").lower(),
        ist_now.strftime("%Y-%m-%d").lower(),
    ]
    upcoming_today = []
    for bse_api in [
        f"https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w?scripcode=&fromdate={today_ymd}&todate={today_ymd}",
        "https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w",
    ]:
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
# 7. AI CALLER & STRICT 200/200 VERIFICATION ENGINE
# ==========================================
class DummyResponse:
    def __init__(self, text):
        self.text = text


def call_ai_json(prompt_text, temperature=0.25):
    est_tokens = max(3000, int(len(prompt_text) / 3.5))

    if GEMINI_API_KEYS:
        gemini_models = list(dict.fromkeys([m for m in [GEMINI_MODEL, "gemini-3.5-flash-lite"] if m]))
        for attempt_round in range(2):
            for _ in range(len(GEMINI_ROTATOR.keys)):
                key_idx, active_key = GEMINI_ROTATOR.acquire_key(estimated_tokens=est_tokens)
                if not active_key:
                    break
                try:
                    genai.configure(api_key=active_key)
                except Exception:
                    pass
                for m_name in gemini_models:
                    try:
                        model = genai.GenerativeModel(
                            m_name,
                            generation_config={"temperature": temperature, "response_mime_type": "application/json"},
                        )
                        resp = model.generate_content(prompt_text)
                        if resp and getattr(resp, "text", None):
                            return resp.text
                    except Exception as exc:
                        err_str = str(exc).lower()
                        if any(w in err_str for w in ("429", "quota", "rate", "depleted", "exhausted", "invalid", "400", "403")):
                            GEMINI_ROTATOR.mark_key_rate_limited(key_idx, str(exc), 45.0)
                            break
            if attempt_round == 0:
                time.sleep(12)

    if OpenAI is not None and OPENROUTER_KEYS:
        for _ in range(len(OPENROUTER_ROTATOR.keys)):
            or_idx, or_key = OPENROUTER_ROTATOR.acquire_key(estimated_tokens=est_tokens)
            if not or_key:
                break
            for or_model in ["google/gemini-2.5-flash", "google/gemma-3-27b-it:free"]:
                try:
                    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=or_key)
                    completion = client.chat.completions.create(
                        model=or_model,
                        messages=[{"role": "user", "content": prompt_text}],
                        temperature=temperature,
                        max_tokens=4096,
                    )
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
    """100 પોઈન્ટનો કડક Python હાર્ડ ગેટ — એક પણ ભૂલ હશે તો 100/100 નહીં મળે."""
    failures = []
    packs = bundle.get("lang_packs") or {}

    # 1) અંગ્રેજી પેક (વર્ડ કાઉન્ટ + સ્ટ્રક્ચર)
    en_pack = packs.get("en") or {}
    en_flat = flatten_lang_pack(en_pack)
    en_words = len(re.findall(r"[A-Za-z0-9]+", en_flat))
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(f"English content too short ({en_words} words; minimum {MIN_ENGLISH_WORDS} required for Google News & AdSense).")
    if len(en_pack.get("sections") or []) < 3:
        failures.append("English pack must have 3 complete sections.")
    if len(en_pack.get("faqs") or []) < 3:
        failures.append("English pack must have 3 complete FAQs.")
    if re.search(r"[\u0900-\u0D7F]", en_flat):
        failures.append("English pack contains non-English Indic characters.")

    # 2) ગુજરાતી પેક (લિપિ શુદ્ધતા અને પૂરતી લંબાઈ)
    gu_pack = packs.get("gu") or {}
    gu_lead_c, gu_lead_r = script_stats(gu_pack.get("lead", ""), r"\u0A80-\u0AFF")
    if gu_lead_c < 35 or gu_lead_r < 0.35:
        failures.append(f"Gujarati lead is not in natural Gujarati script (gu_chars={gu_lead_c}, ratio={gu_lead_r:.2f}).")
    for idx, item in enumerate((gu_pack.get("highlights") or [])[:4], 1):
        c, r = script_stats(item, r"\u0A80-\u0AFF")
        if c < 14 or r < 0.25:
            failures.append(f"Gujarati highlight #{idx} leaked into English.")
    for idx, item in enumerate((gu_pack.get("hooks") or [])[:4], 1):
        c, r = script_stats(item, r"\u0A80-\u0AFF")
        if c < 14 or r < 0.25:
            failures.append(f"Gujarati takeaway #{idx} leaked into English.")
    gu_all_c, gu_all_r = script_stats(flatten_lang_pack(gu_pack), r"\u0A80-\u0AFF")
    if gu_all_c < 900 or gu_all_r < 0.45:
        failures.append(f"Gujarati full article too short or too much English (gu_chars={gu_all_c}, ratio={gu_all_r:.2f}).")

    # 3) હિન્દી પેક (લિપિ શુદ્ધતા અને પૂરતી લંબાઈ)
    hi_pack = packs.get("hi") or {}
    hi_lead_c, hi_lead_r = script_stats(hi_pack.get("lead", ""), r"\u0900-\u097F")
    if hi_lead_c < 35 or hi_lead_r < 0.35:
        failures.append(f"Hindi lead is not in natural Devanagari Hindi script (hi_chars={hi_lead_c}, ratio={hi_lead_r:.2f}).")
    for idx, item in enumerate((hi_pack.get("highlights") or [])[:4], 1):
        c, r = script_stats(item, r"\u0900-\u097F")
        if c < 14 or r < 0.25:
            failures.append(f"Hindi highlight #{idx} leaked into English.")
    hi_all_c, hi_all_r = script_stats(flatten_lang_pack(hi_pack), r"\u0900-\u097F")
    if hi_all_c < 900 or hi_all_r < 0.45:
        failures.append(f"Hindi full article too short or too much English (hi_chars={hi_all_c}, ratio={hi_all_r:.2f}).")

    # 4) Markdown લીક + રોબોટિક AI અને AdSense/SEBI પ્રતિબંધિત શબ્દો
    all_text = " ".join([en_flat, flatten_lang_pack(gu_pack), flatten_lang_pack(hi_pack), str(bundle.get("seo_title", ""))])
    if "**" in all_text or "##" in all_text:
        failures.append("Raw markdown (** or ##) found. Remove all markdown symbols.")
    low_all = all_text.lower()
    banned_hits = [p for p in BANNED_AI_AND_POLICY_PHRASES if p in low_all]
    if banned_hits:
        failures.append(f"Robotic AI or policy-violating phrases found: {banned_hits}. Rewrite calmly and factually.")

    # 5) SEO ટાઇટલ અને થમ્બનેલ ફિટ ચેક
    seo_t = str(bundle.get("seo_title", "")).strip()
    if len(seo_t) < 42 or len(seo_t) > 92:
        failures.append(f"seo_title length ({len(seo_t)}) must be between 45 and 85 characters.")
    th_hl = str(bundle.get("thumb_headline", "")).strip()
    if not th_hl or len(th_hl.split()) > 8:
        failures.append("thumb_headline must be a crisp 3-7 word English headline for the thumbnail.")

    py_score = 100 if not failures else max(0, 100 - len(failures) * 15)
    return py_score, failures


def step1_draft_english_report(topic_label, context_data, today_str):
    prompt = f"""
You are a senior Mumbai technical market analyst and financial journalist writing in the crisp, calm, human editorial voice of Mint or Business Standard for 'Market Munafa'.
Write a 100% ORIGINAL, deeply informative, natural human-sounding Intraday Technical & Pivot Analysis report for {today_str} based STRICTLY on the verified market data below.

STRICT EDITORIAL, GOOGLE NEWS & ADSENSE RULES:
1. HUMAN ORGANIC WRITING: Write like an experienced Indian market editor—direct, specific, calm prose. Zero hype, zero robotic AI clichés ('delve', 'tapestry', 'in conclusion', 'game-changer', 'ever-evolving', 'rollercoaster', 'it is worth noting'). Zero markdown (** or ##).
2. ZERO BUY/SELL TIPS OR GUARANTEED PROFITS: Never tell readers to buy or sell, and never promise intraday profits. Frame every S2, S1, Pivot (PP), R1, and R2 level strictly as objective technical support/resistance zones for educational tracking.
3. WORD COUNT FOR GOOGLE NEWS & ADSENSE: Ensure the English sections + lead + highlights + FAQs total 550 to 720 words of genuine analytical substance.
4. EXACT NUMBER ACCURACY: Every single price, percentage move, volume, 52W High/Low, and Standard Pivot level MUST match the verified data below 100%.

VERIFIED LIVE MARKET DATA ({topic_label}):
{json.dumps(context_data, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "seo_title": "Keyword-first 54-78 char natural English Google News headline for {today_str}",
  "meta_description": "140-152 char factual English meta description with key levels",
  "thumb_headline": "Crisp 3-6 word English punchline for thumbnail (e.g., 'S1 ₹1,285 | R1 ₹1,320 PIVOT' or 'NIFTY & 15 ACTIVE PIVOTS')",
  "thumb_badge": "2-3 word English badge (e.g., 'INTRADAY PIVOT' or 'MARKET OUTLOOK')",
  "en_pack": {{
    "lead": "60-75 word crisp news lead summarizing the exact spot price, session move, and key S1/PP/R1 pivot levels.",
    "highlights": [
      "Factual highlight 1 with exact verified price/level numbers.",
      "Factual highlight 2 covering Support (S1/S2) and Resistance (R1/R2) zones.",
      "Factual highlight 3 covering session volume, OHLC range, or 52-week positioning.",
      "Factual highlight 4 covering 15-Min ORB, VWAP confirmation, and intraday risk discipline."
    ],
    "hooks": [
      "Sharp takeaway 1 with exact key level.",
      "Sharp takeaway 2 on breakout/breakdown structure around Pivot (PP).",
      "Sharp takeaway 3 on volume and broader index context.",
      "Sharp takeaway 4 on disciplined stop-loss and risk awareness (educational)."
    ],
    "sections": [
      {{"heading": "Price Action & Standard Pivot Structure ({today_str})", "body": "150-175 words analyzing exact OHLC, Pivot (PP), S1, S2, R1, R2 levels, and current trend context."}},
      {{"heading": "Volume Participation, 52-Week Context & Key Triggers", "body": "150-175 words examining session volume, distance from 52-week high/low, and official exchange triggers if any."}},
      {{"heading": "How Traders Track 15-Min ORB, VWAP & Risk Zones", "body": "130-155 words practical educational explanation of observing opening range (9:15-9:30 AM IST), VWAP, and S1/R1 confirmation without buy/sell calls."}}
    ],
    "faqs": [
      {{"q": "Natural Google search question 1 about {topic_label} intraday levels on {today_str}?", "a": "Direct 2-sentence factual answer citing exact verified numbers."}},
      {{"q": "Natural Google search question 2 about support and resistance zones?", "a": "Direct 2-sentence factual answer."}},
      {{"q": "Natural Google search question 3 about key technical factors to watch?", "a": "Direct 2-sentence factual answer."}}
    ]
  }}
}}
"""
    raw = call_ai_json(prompt, temperature=0.3)
    return parse_json_safely(raw)


def step2_write_native_indic_pack(en_pack, topic_label, lang_code, lang_name):
    """Google Translate વગર સીધું કુદરતી અખબારી ગુજરાતી કે હિન્દીમાં લખે છે."""
    style = (
        "Divya Bhaskar Business / Gujarat Samachar Business (natural everyday Gujarati used by Gujarati stock traders today, never stiff or textbook)"
        if lang_code == "gu"
        else "Mint Hindi / Economic Times Hindi (fluent contemporary Hindi used by Indian market readers today, never awkward literal translation)"
    )
    extra = (
        ',\n  "gujarati_telegram_note": "2 crisp natural Gujarati sentences summarizing the key S1/R1 levels for Telegram readers (English digits & stock name only)"'
        if lang_code == "gu" else ""
    )

    prompt = f"""
You are a veteran native {lang_name} stock market journalist writing in the crisp, natural newspaper style of {style}.
Rewrite the verified English technical report below into 100% authentic, human-sounding {lang_name}.

NON-NEGOTIABLE RULES:
1. WRITE EVERY SINGLE SENTENCE IN {lang_name} SCRIPT: `lead`, EVERY bullet in `highlights` and `hooks`, EVERY section `heading` & `body`, and EVERY FAQ `q` & `a` MUST be in fluent {lang_name} script — NEVER leave English sentences!
2. PRESERVE ENGLISH DIGITS (0-9) & STOCK/INDEX NAMES ONLY:
   - Keep ALL numbers in English Arabic digits (`0-9`, e.g., `₹1,285.50`, `+2.4%`, `9:15 AM`, `52W`).
   - Keep company/index names and standard technical terms in English (`{topic_label}`, `Nifty 50`, `Bank Nifty`, `NSE`, `BSE`, `Pivot`, `S1`, `S2`, `R1`, `R2`, `VWAP`, `ORB`, `CMP`).
3. KEEP 100% OF NUMBERS & LENGTH: Do not shorten paragraphs or change any figure. Zero markdown (`**`, `##`).

VERIFIED ENGLISH REPORT:
{json.dumps(en_pack, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "pack": {{
    "lead": "Natural {lang_name} lead paragraph",
    "highlights": ["Highlight 1", "Highlight 2", "Highlight 3", "Highlight 4"],
    "hooks": ["Takeaway 1", "Takeaway 2", "Takeaway 3", "Takeaway 4"],
    "sections": [
      {{"heading": "Heading 1", "body": "Full natural {lang_name} paragraph"}},
      {{"heading": "Heading 2", "body": "Full natural {lang_name} paragraph"}},
      {{"heading": "Heading 3", "body": "Full natural {lang_name} paragraph"}}
    ],
    "faqs": [
      {{"q": "Question 1?", "a": "Answer 1"}},
      {{"q": "Question 2?", "a": "Answer 2"}},
      {{"q": "Question 3?", "a": "Answer 3"}}
    ]
  }}{extra}
}}
"""
    raw = call_ai_json(prompt, temperature=0.3)
    parsed = parse_json_safely(raw)
    return enforce_english_digits(parsed) if parsed else None


def step3_chief_editor_audit_and_fix(bundle, context_data, py_failures):
    alerts = (
        "CRITICAL HARD ERRORS FROM PYTHON GATE (MUST FIX 100% OF THESE):\n- " + "\n- ".join(py_failures)
        if py_failures else "Automated Python Gate passed 100/100! Perform a final ruthless factual, arithmetic, grammar, and human-tone audit."
    )

    prompt = f"""
You are the Ruthless Chief Editor & SEBI-Compliance Auditor of 'Market Munafa'.
Audit this complete trilingual Intraday Technical Report JSON against the Verified Live Market Data and FIX EVERY SINGLE ERROR.

{alerts}

MANDATORY 100-POINT AUDIT CHECKLIST:
1. 100% NUMBER ACCURACY: Verify every price, % move, Pivot (PP), S1, S2, R1, R2, Volume, and 52W level in EN, GU, and HI matches the Verified Market Data below. Fix any mismatch immediately.
2. NATURAL HUMAN JOURNALISM (ZERO BOT FEEL): Ensure EN, GU, and HI read smoothly like a real human market analyst. Remove any robotic clichés or awkward phrasing.
3. STRICT SCRIPT PURITY:
   - `lang_packs.gu` + `gujarati_telegram_note` MUST be 100% Gujarati script (only stock/index names, technical acronyms & 0-9 digits in English).
   - `lang_packs.hi` MUST be 100% Devanagari Hindi script (only stock/index names, technical acronyms & 0-9 digits in English).
   - `lang_packs.en` MUST be clean Indian English (>= 480 words).
4. GOOGLE NEWS & ADSENSE COMPLIANCE: Zero buy/sell advice, zero guaranteed return claims, zero markdown (`**`, `##`).
5. HONEST SCORING: Give `"editor_score": 100` ONLY IF every single criterion is genuinely 100% flawless AFTER your fixes.

VERIFIED LIVE MARKET DATA:
{json.dumps(context_data, ensure_ascii=False)}

CURRENT BUNDLE TO AUDIT & FIX:
{json.dumps(bundle, ensure_ascii=False)}

Return ONLY valid JSON containing ALL original keys of the bundle PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list of strings).
"""
    raw = call_ai_json(prompt, temperature=0.1)
    parsed = parse_json_safely(raw)
    return enforce_english_digits(parsed) if parsed else None


def generate_and_verify_200_of_200(topic_label, context_data, today_str):
    """સીધી પોસ્ટ બંધ — Python 100/100 + Chief Editor 100/100 = 200/200 પાસ થાય તો જ પબ્લિશ થશે."""
    log.info("Step 1/3: Drafting organic English technical report for %s...", topic_label)
    en_base = step1_draft_english_report(topic_label, context_data, today_str)
    if not en_base or not en_base.get("en_pack"):
        return None
    en_pack = en_base.pop("en_pack")
    time.sleep(1.5)

    log.info("Step 2/3: Writing native Gujarati editorial report for %s...", topic_label)
    gu_res = step2_write_native_indic_pack(en_pack, topic_label, "gu", "Gujarati")
    if not gu_res or not gu_res.get("pack"):
        return None
    time.sleep(1.5)

    log.info("Step 3/3: Writing native Hindi editorial report for %s...", topic_label)
    hi_res = step2_write_native_indic_pack(en_pack, topic_label, "hi", "Hindi")
    if not hi_res or not hi_res.get("pack"):
        return None
    time.sleep(1.5)

    bundle = dict(en_base)
    bundle["lang_packs"] = {"gu": gu_res["pack"], "hi": hi_res["pack"], "en": en_pack}
    bundle["gujarati_telegram_note"] = gu_res.get("gujarati_telegram_note", "")
    bundle = enforce_english_digits(bundle)

    for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
        pre_py_score, pre_py_failures = run_hard_python_gate(bundle)
        log.info("Audit Round %d/%d [%s] | Pre-Fix Python Gate: %d/100 | Failures: %d", rnd, MAX_AUDIT_FIX_ROUNDS, topic_label, pre_py_score, len(pre_py_failures))

        audited = step3_chief_editor_audit_and_fix(bundle, context_data, pre_py_failures)
        if not audited:
            time.sleep(2)
            continue

        editor_score = int(audited.get("editor_score", 0))
        issues = audited.get("issues_found") or []

        # ઓડિટ પછી ફરીથી Python હાર્ડ ગેટ (AI ખોટો 100 સ્કોર ન આપી શકે)
        post_py_score, post_py_failures = run_hard_python_gate(audited)
        total_score = post_py_score + editor_score
        log.info("Round %d Score [%s] -> Python: %d/100 + Editor: %d/100 = %d/200", rnd, topic_label, post_py_score, editor_score, total_score)
        if post_py_failures:
            log.info("   Remaining Python Errors: %s", post_py_failures[:3])
        if issues:
            log.info("   Editor Notes: %s", issues[:3])

        if total_score >= REQUIRED_TOTAL_SCORE and post_py_score == 100 and editor_score == 100 and not post_py_failures:
            log.info("✅ PASSED 200/200 ZERO-ERROR ORGANIC QUALITY GATE for %s!", topic_label)
            return audited

        bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        time.sleep(2.5)

    log.warning("❌ REJECTED '%s': Did not achieve strict 200/200 score after %d fix rounds.", topic_label, MAX_AUDIT_FIX_ROUNDS)
    return None


# ==========================================
# 8. CLEAN NEWSPAPER-STYLE HTML BUILDERS (TOC COMPATIBLE)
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
        <h2 style="margin: 0 0 10px 0; font-size: 18px; color: #0f172a;">{html.escape(highlight_label)}</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 15px;">{high_li}</ul>
      </div>
      <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 15px 18px; margin-bottom: 20px;">
        <div style="margin: 0 0 10px 0; font-size: 16.5px; font-weight: 800; color: #0f172a; border-bottom: 1px solid #cbd5e1; padding-bottom: 6px;">{html.escape(badge_title)}</div>
        <ul style="margin: 0; padding-left: 20px; font-size: 14.5px;">{hook_li}</ul>
      </div>
    </div>
    """


def _render_bottom_analysis_panel_html(lang_code, is_default, faq_label, sections_list, faqs_list):
    disp = "block" if is_default else "none"
    hid = "" if is_default else ' hidden="hidden"'
    sec_html = ""
    for s in sections_list:
        if s.get("body"):
            sec_html += (
                f"<h2 style='font-size:19px; color:#0f172a; margin:24px 0 10px 0; border-left:4px solid #1d4ed8; padding-left:10px; line-height:1.4;'>{html.escape(str(s.get('heading', '')))}</h2>"
                f"<p style='color:#1e293b; font-size:15.5px; line-height:1.85; margin-bottom:14px;'>{html.escape(str(s.get('body', '')))}</p>"
            )

    faq_html = ""
    for f_item in faqs_list:
        if f_item.get("q") and f_item.get("a"):
            faq_html += (
                f"<div style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:11px;'>"
                f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>Q: {html.escape(str(f_item['q']))}</h3>"
                f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(str(f_item['a']))}</p>"
                f"</div>"
            )

    return f"""
    <div class="mm-lang-pane" data-lang="{lang_code}" lang="{lang_code}" style="display:{disp};"{hid}>
      {sec_html}
      <div style="margin: 24px 0;">
        <h2 style="font-size: 19px; color: #0f172a; margin-bottom: 12px; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(faq_label)}</h2>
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
              <th style="padding: 8px 6px; text-align: left; white-space: nowrap;">Stock</th>
              <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">CMP</th>
              <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">% Move</th>
              <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Support (S1)</th>
              <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Pivot (PP)</th>
              <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Resistance (R1)</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """


def build_complete_article_html(verified_data, middle_data_html, thumb_url, chart_url, related_posts, topic_label, today_str):
    ist_now = get_ist_now()
    iso_date = ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")
    display_time = ist_now.strftime("%B %d, %Y, %I:%M %p IST")

    post_title = verified_data["seo_title"]
    meta_desc = verified_data.get("meta_description") or (verified_data["lang_packs"]["en"].get("lead", ""))[:152]
    uid = hashlib.md5(f"{post_title}|{iso_date}".encode("utf-8")).hexdigest()[:8]

    lp = verified_data["lang_packs"]
    gu_p, hi_p, en_p = lp["gu"], lp["hi"], lp["en"]

    top_gu = _render_top_intro_panel_html("gu", True, "મુખ્ય સારાંશ", "આજના ઇન્ટ્રાડે સેટઅપની મુખ્ય બાબતો", f"{topic_label} એક નજરમાં", gu_p["lead"], gu_p["highlights"], gu_p["hooks"])
    top_hi = _render_top_intro_panel_html("hi", False, "मुख्य सारांश", "आज के इंट्राडे सेटअप की प्रमुख बातें", f"{topic_label} एक नज़र में", hi_p["lead"], hi_p["highlights"], hi_p["hooks"])
    top_en = _render_top_intro_panel_html("en", False, "Executive Summary", "Key Intraday Technical Highlights", f"{topic_label} at a Glance", en_p["lead"], en_p["highlights"], en_p["hooks"])

    bot_gu = _render_bottom_analysis_panel_html("gu", True, f"{topic_label} વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)", gu_p["sections"], gu_p["faqs"])
    bot_hi = _render_bottom_analysis_panel_html("hi", False, f"{topic_label} से जुड़े मुख्य प्रश्न (FAQs)", hi_p["sections"], hi_p["faqs"])
    bot_en = _render_bottom_analysis_panel_html("en", False, f"Frequently Asked Questions ({topic_label})", en_p["sections"], en_p["faqs"])

    hero_img = thumb_url or chart_url or SITE_LOGO_URL
    thumb_block = f"""
    <figure style="text-align:center; margin: 0 0 18px 0;">
      <img src="{hero_img}" alt="{html.escape(post_title, quote=True)}" title="{html.escape(post_title, quote=True)}" width="1280" height="720" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.12);" />
      <figcaption style="font-size: 12.5px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | Market Munafa</figcaption>
    </figure>
    """

    chart_block = ""
    if chart_url and chart_url != hero_img:
        chart_block = f"""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; margin: 18px 0 22px 0; text-align: center;">
          <h3 style="margin: 0 0 10px 0; font-size: 16.5px; color: #0f172a;">{html.escape(topic_label)} Intraday Visual Chart ({today_str})</h3>
          <img src="{chart_url}" alt="{html.escape(topic_label)} Pivot & Momentum Chart" width="720" height="360" loading="lazy" style="max-width: 100%; height: auto; border-radius: 8px;" />
        </div>
        """

    rel_li = "".join(
        f"<li style='margin-bottom:7px;'><a href='{html.escape(rp['url'], quote=True)}' style='color:#1d4ed8; font-weight:600; text-decoration:none;'>{html.escape(rp['title'])}</a></li>"
        for rp in (related_posts or [])[:3]
    )
    internal_links = f"""
    <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 15px 18px; margin: 22px 0; font-size: 14.5px; color: #0f172a;">
      <strong>Also Read on Market Munafa</strong>
      <ul style="margin: 8px 0 0 0; padding-left: 20px; line-height: 1.75;">
        {rel_li}
        <li style="margin-bottom:6px;"><a href="{BLOG_BASE_URL}/search/label/INTRADAY" style="color:#1d4ed8; font-weight:600; text-decoration:none;">Daily Intraday Watchlist &amp; Nifty Pivot Levels</a></li>
        <li><a href="{BLOG_BASE_URL}/search/label/STOCKS%20RESULT" style="color:#1d4ed8; font-weight:600; text-decoration:none;">Latest Quarterly Stocks Results &amp; Analysis</a></li>
      </ul>
    </div>
    """

    faq_schema_list = [
        {"@type": "Question", "name": clean_md(f["q"]), "acceptedAnswer": {"@type": "Answer", "text": clean_md(f["a"])}}
        for f in (en_p.get("faqs") or [])
    ]
    schema_json = json.dumps(
        [
            {
                "@context": "https://schema.org",
                "@type": "NewsArticle",
                "headline": post_title,
                "description": clean_md(meta_desc)[:155],
                "articleSection": "Indian Stock Market",
                "image": [hero_img],
                "datePublished": iso_date,
                "dateModified": iso_date,
                "author": {"@type": "Organization", "name": "Market Munafa Technical Desk", "url": BLOG_BASE_URL},
                "publisher": {
                    "@type": "Organization",
                    "name": "Market Munafa",
                    "url": BLOG_BASE_URL,
                    "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL},
                },
            },
            {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
        ],
        ensure_ascii=False,
    )

    full_html = f"""
    <article id="mm-post-{uid}" style="font-family: 'Noto Sans Gujarati', 'Noto Sans Devanagari', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 800px; margin: 0 auto; color: #1e293b; line-height: 1.8; box-sizing: border-box;">
      <style>
        #mm-post-{uid} .mm-langbar {{
          display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: center;
          background: #f8fafc; padding: 10px 12px; border-radius: 8px;
          border: 1px solid #e2e8f0; margin-bottom: 18px;
        }}
        #mm-post-{uid} .mm-lbtn {{
          cursor: pointer; padding: 8px 20px; border-radius: 6px; font-size: 14px; font-weight: 700;
          background: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; transition: 0.2s;
        }}
        #mm-post-{uid} .mm-lbtn.active, #mm-post-{uid} .mm-lbtn:hover {{
          background: #0f172a; color: #ffffff; border-color: #0f172a;
        }}
      </style>

      {thumb_block}

      <div style="font-size: 13px; color: #64748b; text-align: center; margin-bottom: 14px;">
        Published: <time datetime="{iso_date}">{display_time}</time> &nbsp;|&nbsp; Market Munafa Technical Research Desk
      </div>

      <div class="mm-langbar">
        <button type="button" class="mm-lbtn active" onclick="mmSwitchIntraLang('{uid}','gu',this)">ગુજરાતી</button>
        <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','hi',this)">हिन्दी</button>
        <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','en',this)">English</button>
      </div>

      {top_gu}
      {top_hi}
      {top_en}

      <!--more-->

      {chart_block}
      {middle_data_html}

      {bot_gu}
      {bot_hi}
      {bot_en}

      {internal_links}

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
        <strong>Disclaimer:</strong> This intraday technical report on Market Munafa is prepared using publicly available OHLC market data and official BSE filings strictly for educational and informational purposes. Standard Pivot Points (S2, S1, PP, R1, R2) are mathematical reference levels and not buy/sell recommendations. Please consult a SEBI-registered advisor before trading.
      </p>
    </article>
    """
    return full_html, meta_desc


# ==========================================
# 9. BLOGGER PUBLISHER & TELEGRAM SENDER
# ==========================================
def get_blogger_token():
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        raise RuntimeError("Blogger API OAuth secrets missing!")
    res = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "refresh_token": REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
        timeout=15,
    )
    res.raise_for_status()
    return res.json()["access_token"]


def fetch_recent_blog_posts(access_token, max_results=50):
    try:
        url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts?maxResults={max_results}&fetchBodies=false"
        res = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
        if res.status_code == 200:
            return [
                {
                    "title": it.get("title", ""),
                    "url": it.get("url", ""),
                    "labels": it.get("labels", []),
                    "published": it.get("published", ""),
                }
                for it in res.json().get("items", [])
                if it.get("title") and it.get("url")
            ]
    except Exception:
        pass
    return []


def is_similar_to_recent_posts(title, topic_name, recent_posts):
    new_norm = " ".join(re.findall(r"[a-z0-9]+", title.lower()))
    today_prefix = get_ist_now().strftime("%Y-%m-%d")
    topic_words = [w for w in re.findall(r"[a-z0-9]+", topic_name.lower()) if len(w) > 2][:2]

    for rp in recent_posts:
        old_norm = " ".join(re.findall(r"[a-z0-9]+", rp["title"].lower()))
        if old_norm and difflib.SequenceMatcher(None, new_norm, old_norm).ratio() >= 0.62:
            return True
        if str(rp.get("published", ""))[:10] == today_prefix and topic_words:
            if all(w in old_norm for w in topic_words):
                return True
    return False


def publish_post_to_blogger(access_token, title, html_content, labels, meta_desc):
    if not POST_TO_BLOGGER:
        return ""
    clean_labels = [lb for lb in labels if lb in APPROVED_LABELS][:3] or ["INTRADAY", "MARKET NEWS"]
    clean_meta = re.sub(r"\s+", " ", html.unescape(meta_desc or "")).strip()
    if len(clean_meta) > 152:
        clean_meta = clean_meta[:149].rsplit(" ", 1)[0] + "..."

    api_url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts/"
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    payload = {
        "title": title[:115],
        "content": html_content,
        "labels": clean_labels,
        "customMetaData": clean_meta,
    }
    for attempt in range(2):
        res = requests.post(api_url, json=payload, headers=headers, timeout=22)
        if res.status_code == 400 and "customMetaData" in res.text:
            payload.pop("customMetaData", None)
            res = requests.post(api_url, json=payload, headers=headers, timeout=22)
        if res.status_code == 429:
            if attempt == 0:
                time.sleep(25)
                continue
            log.warning("⚠️ Blogger Daily Limit (429) reached.")
            return None
        if res.status_code in (200, 201):
            return res.json().get("url", "")
        log.warning("Blogger API Error (%d): %s", res.status_code, res.text[:200])
        return ""
    return ""


def send_telegram_alert(text_msg, photo_url=""):
    if not SEND_TO_TELEGRAM or not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        if photo_url:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto",
                data={"chat_id": TELEGRAM_CHAT_ID, "photo": photo_url, "caption": "📊 Market Munafa - Intraday Technical Update"},
                timeout=15,
            )
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": text_msg[:3900], "parse_mode": "HTML", "disable_web_page_preview": False},
            timeout=15,
        )
    except Exception as exc:
        log.warning("Telegram Warning: %s", exc)


# ==========================================
# 10. MAIN RUNNER (UP TO 10 VERIFIED 200/200 POSTS PER RUN)
# ==========================================
def run_intraday_bot():
    init_db()
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    today_key_date = ist_now.strftime("%Y-%m-%d")

    access_token = get_blogger_token()
    recent_posts = fetch_recent_blog_posts(access_token, max_results=50)

    log.info("Fetching live OHLC market pulse & active stocks across Large, Mid & Small Cap...")
    index_pulse = get_index_morning_pulse()
    categorized = get_categorized_intraday_stocks()
    announcements = get_official_bse_announcements()
    upcoming_today = get_official_bse_results_calendar()

    published_count = 0

    # ---------------------------------------------------------
    # POST 1: DAILY INDEX & MULTI-SEGMENT MARKET OUTLOOK REPORT
    # ---------------------------------------------------------
    overview_key = f"{today_key_date}|market_intraday_outlook"
    if published_count < MAX_POSTS_PER_RUN and not is_key_in_db(overview_key) and not is_similar_to_recent_posts(f"Nifty 50 Bank Nifty Intraday Outlook {today_str}", "Nifty 50 Bank Nifty", recent_posts):
        overview_context = {
            "report_type": "Daily Intraday Market Outlook & Multi-Segment Pivot Watchlist",
            "date": today_str,
            "indices": index_pulse,
            "large_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["large_cap"][:4]],
            "mid_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["mid_cap"][:4]],
            "small_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["small_cap"][:4]],
            "bse_results_today_count": len(upcoming_today),
            "official_bse_filings": announcements[:4],
        }

        verified = generate_and_verify_200_of_200("Nifty 50 & Bank Nifty", overview_context, today_str)
        if verified:
            slug_id = hashlib.md5(overview_key.encode()).hexdigest()[:10]
            nifty_sub = f"NIFTY {index_pulse[0]['level']} | S1 {index_pulse[0]['support']} | R1 {index_pulse[0]['resistance']}" if index_pulse else f"NSE & BSE PIVOT WATCHLIST • {today_str}"
            thumb_url = create_and_push_unique_thumbnail(
                main_label="NIFTY 50 & BANK NIFTY",
                thumb_headline=verified.get("thumb_headline", "KEY INTRADAY PIVOT LEVELS"),
                badge_text=verified.get("thumb_badge", "MARKET OUTLOOK"),
                sub_info=nifty_sub,
                slug_id=slug_id,
                theme_index=published_count,
            )
            movers_chart = generate_intraday_movers_chart(categorized, today_str)

            # ઇન્ડેક્સ અને સેગમેન્ટ ટેબલ્સ
            idx_rows = ""
            for ip in index_pulse:
                col = "#b91c1c" if ip["diff_num"] < 0 else "#0f766e"
                idx_rows += f"""
                <tr style="border-bottom: 1px solid #e2e8f0;">
                  <td style="padding:9px 6px; font-weight:700; color:#0f172a;">{html.escape(ip['name'])}</td>
                  <td style="padding:9px 6px; text-align:right; font-weight:600;">{html.escape(ip['level'])}</td>
                  <td style="padding:9px 6px; text-align:right; color:{col}; font-weight:700;">{html.escape(ip['change'])}</td>
                  <td style="padding:9px 6px; text-align:right; color:#b91c1c;">{html.escape(ip['support'])}</td>
                  <td style="padding:9px 6px; text-align:right; color:#334155; font-weight:600;">{html.escape(ip['pivot'])}</td>
                  <td style="padding:9px 6px; text-align:right; color:#0f766e; font-weight:700;">{html.escape(ip['resistance'])}</td>
                </tr>
                """
            idx_block = f"""
            <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; overflow-x:auto;">
              <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #1d4ed8; padding-left:10px;">Nifty 50 &amp; Bank Nifty Standard Pivot Levels ({today_str})</h2>
              <table style="width:100%; border-collapse:collapse; font-size:13px;">
                <thead>
                  <tr style="background:#f8fafc; border-bottom:2px solid #cbd5e1; color:#0f172a;">
                    <th style="padding:8px 6px; text-align:left;">Index</th>
                    <th style="padding:8px 6px; text-align:right;">Spot</th>
                    <th style="padding:8px 6px; text-align:right;">Change</th>
                    <th style="padding:8px 6px; text-align:right;">S1</th>
                    <th style="padding:8px 6px; text-align:right;">Pivot (PP)</th>
                    <th style="padding:8px 6px; text-align:right;">R1</th>
                  </tr>
                </thead>
                <tbody>{idx_rows}</tbody>
              </table>
            </div>
            """ if idx_rows else ""

            seg_block = (
                build_category_table_html("1. Large Cap Active Movers", "High-liquidity frontline NSE stocks with Standard Pivot levels:", categorized["large_cap"][:4])
                + build_category_table_html("2. Mid Cap Active Movers", "Active mid-cap counters witnessing session momentum:", categorized["mid_cap"][:4])
                + build_category_table_html("3. Small Cap Active Movers", "Liquid small-cap stocks with active volume participation:", categorized["small_cap"][:4])
            )

            cal_li = "".join(f"<li>{html.escape(c)}</li>" for c in upcoming_today[:24])
            cal_block = f"""
            <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px;">
              <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">Official BSE Results Calendar ({today_str})</h2>
              {"<p style='font-size:14.5px; color:#334155;'>A total of <strong>" + str(len(upcoming_today)) + " BSE-listed companies</strong> are scheduled today:</p><ol style='column-count:2; column-gap:16px; font-size:13.5px; line-height:1.7;'>" + cal_li + "</ol>" if upcoming_today else "<p style='font-size:14.5px; color:#334155;'>Check today's official corporate earnings schedule directly on the BSE portal.</p>"}
              <p style="margin:10px 0 0 0;"><a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" style="color:#1d4ed8; font-weight:700; text-decoration:none;">View Official BSE Forthcoming Results Schedule</a></p>
            </div>
            """

            middle_html = idx_block + seg_block + cal_block
            full_html, meta_desc = build_complete_article_html(
                verified, middle_html, thumb_url, movers_chart, recent_posts, "Nifty 50 & Bank Nifty", today_str
            )

            labels = ["INTRADAY", "MARKET NEWS"] + (["STOCKS RESULT"] if upcoming_today else [])
            blog_url = publish_post_to_blogger(access_token, verified["seo_title"], full_html, labels, meta_desc)
            if blog_url is None:
                return
            if blog_url:
                save_key_in_db(overview_key, verified["seo_title"], blog_url)
                recent_posts.insert(0, {"title": verified["seo_title"], "url": blog_url, "labels": labels, "published": ist_now.isoformat()})
                published_count += 1
                log.info("✅ Published Post #%d (200/200 Verified): %s", published_count, blog_url)

                tg_txt = (
                    f"📊 <b>{html.escape(verified['seo_title'])}</b>\n\n"
                    f"{html.escape(verified.get('gujarati_telegram_note', ''))}\n\n"
                    f"🌐 <a href=\"{html.escape(blog_url, quote=True)}\"><b>ગુજરાતી, હિન્દી અને English માં પૂરો રિપોર્ટ વાંચો</b></a>\n\n✅ <b>Market Munafa</b>"
                )
                send_telegram_alert(tg_txt, photo_url=thumb_url or movers_chart)
                time.sleep(8)

    # ---------------------------------------------------------
    # POSTS 2 TO 10: INDIVIDUAL DEEP-DIVE STOCK TECHNICAL REPORTS
    # ---------------------------------------------------------
    stock_queue = []
    max_len = max(len(categorized["large_cap"]), len(categorized["mid_cap"]), len(categorized["small_cap"]))
    # Round-Robin: Large Cap, Mid Cap, Small Cap વારાફરતી જેથી બધા સેગમેન્ટ કવર થાય
    for i in range(max_len):
        for seg_key in ("large_cap", "mid_cap", "small_cap"):
            if i < len(categorized[seg_key]):
                stock_queue.append(categorized[seg_key][i])

    for stock in stock_queue:
        if published_count >= MAX_POSTS_PER_RUN:
            log.info("Reached MAX_POSTS_PER_RUN (%d). Stopping cleanly.", MAX_POSTS_PER_RUN)
            break

        s_name = stock["name"]
        s_key = f"{today_key_date}|stock|{re.sub(r'[^a-z0-9]', '', s_name.lower())}"
        if is_key_in_db(s_key) or is_similar_to_recent_posts(f"{s_name} Intraday Pivot {today_str}", s_name, recent_posts):
            continue

        # જો આ કંપનીનું આજે/ગઈકાલે કોઈ ઓફિશિયલ BSE ફાઈલિંગ હોય તો સાથે જોડો
        matching_ann = [
            a["heading"] for a in announcements
            if s_name.split()[0].lower() in a["company"].lower()
        ][:2]

        lv = stock["levels"]
        stock_context = {
            "report_type": "Single Stock Intraday Technical & Standard Pivot Analysis",
            "date": today_str,
            "company_name": s_name,
            "nse_ticker": stock["ticker"],
            "market_cap_segment": stock["cap_label"],
            "cmp": stock["price"],
            "previous_close": stock["prev_close_str"],
            "session_open": stock["open_str"],
            "session_high": stock["high_str"],
            "session_low": stock["low_str"],
            "session_move": f"{stock['change']} ({stock['pChange']}%)",
            "volume": stock["volume_str"],
            "52_week_high": stock["high_52w_str"],
            "52_week_low": stock["low_52w_str"],
            "standard_pivots": {"S2": lv["s2"], "S1": lv["s1"], "Pivot_PP": lv["pp"], "R1": lv["r1"], "R2": lv["r2"]},
            "official_bse_announcements": matching_ann or ["No fresh BSE exchange announcement in last 24 hours; technical focus based on price-volume action."],
        }

        log.info("\n🔍 Processing Stock #%d/%d: %s (%s | %s%%)", published_count + 1, MAX_POSTS_PER_RUN, s_name, stock["price"], stock["pChange"])
        verified = generate_and_verify_200_of_200(s_name, stock_context, today_str)
        if not verified:
            continue

        slug_id = hashlib.md5(s_key.encode()).hexdigest()[:10]
        sign = "+" if not str(stock["pChange"]).startswith("-") else ""
        sub_line = f"CMP {stock['price']} ({sign}{stock['pChange']}%) | S1 {lv['s1']} | R1 {lv['r1']}"

        thumb_url = create_and_push_unique_thumbnail(
            main_label=s_name,
            thumb_headline=verified.get("thumb_headline", f"S1 {lv['s1']} | R1 {lv['r1']} PIVOT"),
            badge_text=f"{stock['cap_label']} | INTRADAY",
            sub_info=sub_line,
            slug_id=slug_id,
            theme_index=published_count,
        )
        pivot_chart = generate_stock_pivot_chart(stock, today_str)

        stock_table_html = f"""
        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:16px; margin-bottom:22px;">
          <h2 style="margin:0 0 12px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(s_name)} Intraday Standard Pivot Points &amp; OHLC ({today_str})</h2>
          <table style="width:100%; border-collapse:collapse; font-size:13.5px;">
            <tbody>
              <tr style="border-bottom:1px solid #e2e8f0;"><td style="padding:8px 6px; color:#64748b;">Current Price (CMP)</td><td style="padding:8px 6px; text-align:right; font-weight:700; color:#0f172a;">{html.escape(stock['price'])} ({sign}{html.escape(stock['pChange']}%)</td><td style="padding:8px 6px; color:#64748b; border-left:1px solid #e2e8f0;">Segment</td><td style="padding:8px 6px; text-align:right; font-weight:600;">{html.escape(stock['cap_label'])}</td></tr>
              <tr style="border-bottom:1px solid #e2e8f0; background:#f8fafc;"><td style="padding:8px 6px; color:#64748b;">Open / Prev Close</td><td style="padding:8px 6px; text-align:right; font-weight:600;">{html.escape(stock['open_str'])} / {html.escape(stock['prev_close_str'])}</td><td style="padding:8px 6px; color:#64748b; border-left:1px solid #e2e8f0;">Day High / Low</td><td style="padding:8px 6px; text-align:right; font-weight:600;">{html.escape(stock['high_str'])} / {html.escape(stock['low_str'])}</td></tr>
              <tr style="border-bottom:1px solid #e2e8f0;"><td style="padding:8px 6px; color:#64748b;">Support S1 / S2</td><td style="padding:8px 6px; text-align:right; font-weight:700; color:#b91c1c;">{html.escape(lv['s1'])} / {html.escape(lv['s2'])}</td><td style="padding:8px 6px; color:#64748b; border-left:1px solid #e2e8f0;">Resistance R1 / R2</td><td style="padding:8px 6px; text-align:right; font-weight:700; color:#0f766e;">{html.escape(lv['r1'])} / {html.escape(lv['r2'])}</td></tr>
              <tr style="background:#f8fafc;"><td style="padding:8px 6px; color:#64748b;">Central Pivot (PP)</td><td style="padding:8px 6px; text-align:right; font-weight:700; color:#1d4ed8;">{html.escape(lv['pp'])}</td><td style="padding:8px 6px; color:#64748b; border-left:1px solid #e2e8f0;">52W High / Low</td><td style="padding:8px 6px; text-align:right; font-weight:600;">{html.escape(stock['high_52w_str'])} / {html.escape(stock['low_52w_str'])}</td></tr>
            </tbody>
          </table>
        </div>
        """

        full_html, meta_desc = build_complete_article_html(
            verified, stock_table_html, thumb_url, pivot_chart, recent_posts, s_name, today_str
        )

        labels = ["INTRADAY", "MARKET NEWS"]
        blog_url = publish_post_to_blogger(access_token, verified["seo_title"], full_html, labels, meta_desc)
        if blog_url is None:
            break
        if blog_url:
            save_key_in_db(s_key, verified["seo_title"], blog_url)
            recent_posts.insert(0, {"title": verified["seo_title"], "url": blog_url, "labels": labels, "published": ist_now.isoformat()})
            published_count += 1
            log.info("✅ Published Post #%d/%d (200/200 Verified): %s", published_count, MAX_POSTS_PER_RUN, blog_url)

            tg_txt = (
                f"📈 <b>{html.escape(verified['seo_title'])}</b>\n"
                f"💰 <b>CMP:</b> {html.escape(stock['price'])} ({sign}{html.escape(stock['pChange'])}%)\n"
                f"📊 <b>S1:</b> <code>{html.escape(lv['s1'])}</code> | <b>PP:</b> <code>{html.escape(lv['pp'])}</code> | <b>R1:</b> <code>{html.escape(lv['r1'])}</code>\n\n"
                f"{html.escape(verified.get('gujarati_telegram_note', ''))}\n\n"
                f"🌐 <a href=\"{html.escape(blog_url, quote=True)}\"><b>ગુજરાતી, હિન્દી અને English માં પૂરો રિપોર્ટ વાંચો</b></a>\n\n✅ <b>Market Munafa</b>"
            )
            send_telegram_alert(tg_txt, photo_url=thumb_url or pivot_chart)
            time.sleep(10)

    log.info("🎉 Intraday bot run completed. Total 200/200 verified posts published: %d", published_count)


if __name__ == "__main__":
    run_intraday_bot()
