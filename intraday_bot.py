import os
import time
import re
import json
import html
import hashlib
import logging
import warnings
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

warnings.filterwarnings("ignore")

import requests
from bs4 import BeautifulSoup
from curl_cffi import requests as c_requests
import google.generativeai as genai

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

try:
    from deep_translator import GoogleTranslator
except ImportError:
    GoogleTranslator = None

# ==========================================
# 1. CONFIGURATION & CREDENTIALS
# ==========================================
CLIENT_ID = (os.environ.get("CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "564622016264-mqj52q1sucroj65saidsfooi89evpkl1.apps.googleusercontent.com").strip()
CLIENT_SECRET = (os.environ.get("CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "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").strip()
REFRESH_TOKEN = (os.environ.get("REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN") or "1//0gisRKgfbS2r2CgYIARAAGBASNwF-L9IrcnzTIMG9o_lMh7NYI0ZkB-OlHjiwK7Fn4hfZjBNjGTItakYuWq63DjZuyAvQW5JckeU").strip()
BLOG_ID = os.environ.get("BLOG_ID", "6996150531679127159").strip()
BLOG_BASE_URL = os.environ.get("BLOG_BASE_URL", "https://marketmunafa.blogspot.com").rstrip("/")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "9086072964:AAEUyn-GAyJLdsYR4YS5l6Xy6HJsOOoA8HM").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "430834857").strip()

# ---------------- GEMINI 3.5 FLASH-LITE QUOTA (15 RPM, 250k TPM, 500 RPD) ----------------
GEMINI_API_KEYS = [
    "AQ.Ab8RN6" + "JWzU70V3RM1zMEx0VEYmUj4q" + "EvvqqKbH27t1oHIO3Xjg",
    "AQ.Ab8RN6" + "Iw_vLVx2SPdac2gbUhK5fiSy" + "ihpDMHASZdZzdd4SnFGQ",
]
for _ek in re.split(r"[,\s]+", os.environ.get("GEMINI_API_KEY", "").strip()):
    if _ek and _ek not in GEMINI_API_KEYS:
        GEMINI_API_KEYS.append(_ek)

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

# ---------------- OPENROUTER BACKUP KEYS ----------------
OPENROUTER_KEYS = [
    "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",
    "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",
    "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",
]

BSE_FORTH_RESULTS_URL = "https://www.bseindia.com/corporates/forth_results"

BSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("intraday_bot")


# ==========================================
# 2. MULTI-KEY ROTATOR (GEMINI 3.5 FLASH-LITE + OPENROUTER)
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

    def acquire_key(self, estimated_tokens=3000):
        num_keys = len(self.keys)
        if num_keys == 0:
            return None, None
        for _ in range(3):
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
            time.sleep(max(2.0, min(earliest_wait or 6.0, 20.0)))
        return None, None

    def mark_key_rate_limited(self, idx, err_msg="", cooldown_sec=60.0):
        if idx is None:
            return
        e_low = str(err_msg).lower()
        if any(w in e_low for w in ("depleted", "daily", "per_day", "invalid", "api_key_invalid", "unauthorized", "401")):
            self.exhausted_today.add(idx)
        else:
            self.cooldown_until[idx] = time.time() + cooldown_sec


GEMINI_ROTATOR = MultiKeyRotator("Gemini (gemini-3.5-flash-lite)", GEMINI_API_KEYS, max_per_min=12, max_per_day=500)
OPENROUTER_ROTATOR = MultiKeyRotator("OpenRouter Backup", OPENROUTER_KEYS, max_per_min=5, max_per_day=20)


# ==========================================
# 3. TRANSLATION & LIVE GOOGLE KEYWORDS
# ==========================================
def get_ist_now():
    return datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)


def clean_md(text):
    if not text:
        return ""
    return str(text).replace("*", "").replace("_", "").replace("`", "").replace("[", "(").replace("]", ")").strip()


def translate_text(text, src_lang="en", dest_lang="gu"):
    if not text or not str(text).strip():
        return ""
    clean_t = str(text).strip()
    try:
        url = (
            f"https://translate.googleapis.com/translate_a/single?client=gtx"
            f"&sl={src_lang}&tl={dest_lang}&dt=t&q={urllib.parse.quote(clean_t)}"
        )
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if res.status_code == 200:
            data = res.json()
            translated = "".join([part[0] for part in data[0] if part and part[0]])
            if translated:
                return clean_md(translated)
    except Exception:
        pass
    if GoogleTranslator is not None:
        try:
            return clean_md(GoogleTranslator(source=src_lang, target=dest_lang).translate(clean_t))
        except Exception:
            pass
    return clean_md(clean_t)


def translate_to_gu(text):
    return translate_text(text, src_lang="en", dest_lang="gu")


def make_copyright_free_en(raw_text, company_name=""):
    if not raw_text:
        return ""
    cleaned = re.split(r"\s+(?:-|\||–|—)\s+(?=[A-Z])", str(raw_text))[0].strip()
    gu_ver = translate_text(cleaned, src_lang="en", dest_lang="gu")
    re_en = translate_text(gu_ver, src_lang="gu", dest_lang="en") if gu_ver else cleaned
    if not re_en or len(re_en) < 12:
        re_en = cleaned
    if company_name and company_name.lower() not in re_en.lower():
        re_en = f"{company_name} is witnessing active market interest as {re_en[0].lower() + re_en[1:]}"
    return re_en.strip()


def build_multilang_pack(lead_en, highlights_en, hooks_en, sections_en, faqs_en):
    batch_items = [lead_en]
    batch_items.extend([str(h) for h in hooks_en[:4]])
    batch_items.extend([str(k) for k in highlights_en[:4]])
    for sec in sections_en[:3]:
        batch_items.append(str(sec.get("heading", "")))
        batch_items.append(str(sec.get("body", "")))
    for fq in faqs_en[:4]:
        batch_items.append(str(fq.get("q", "")))
        batch_items.append(str(fq.get("a", "")))

    joined_en = "\n|||\n".join(batch_items)
    lang_packs = {}

    for lang_code in ("gu", "hi", "te", "ta"):
        translated_blob = translate_text(joined_en, src_lang="en", dest_lang=lang_code)
        parts = [p.strip() for p in translated_blob.split("|||")]
        if len(parts) < len(batch_items):
            parts = [translate_text(item, src_lang="en", dest_lang=lang_code) for item in batch_items]

        idx = 0
        l_lead = parts[idx] if idx < len(parts) else lead_en
        idx += 1

        l_hooks = []
        for _ in hooks_en[:4]:
            l_hooks.append(parts[idx] if idx < len(parts) else "")
            idx += 1

        l_high = []
        for _ in highlights_en[:4]:
            l_high.append(parts[idx] if idx < len(parts) else "")
            idx += 1

        l_secs = []
        for _ in sections_en[:3]:
            h_t = parts[idx] if idx < len(parts) else ""
            b_t = parts[idx + 1] if (idx + 1) < len(parts) else ""
            l_secs.append({"heading": h_t, "body": b_t})
            idx += 2

        l_faqs = []
        for _ in faqs_en[:4]:
            q_t = parts[idx] if idx < len(parts) else ""
            a_t = parts[idx + 1] if (idx + 1) < len(parts) else ""
            l_faqs.append({"q": q_t, "a": a_t})
            idx += 2

        lang_packs[lang_code] = {
            "lead": l_lead,
            "hooks": l_hooks,
            "highlights": l_high,
            "sections": l_secs,
            "faqs": l_faqs,
        }
    return lang_packs


def fetch_live_intraday_google_keywords(top_stock_names):
    seed_queries = [
        "intraday stocks for today ",
        "nifty 50 support and resistance ",
        "stocks to buy today intraday ",
        "breakout stocks today ",
    ]
    for s_name in top_stock_names[:2]:
        seed_queries.append(f"{s_name} share price target today ")

    found_keywords = []
    seen = set()
    for q in seed_queries:
        try:
            url = f"https://suggestqueries.google.com/complete/search?client=firefox&gl=in&hl=en&q={urllib.parse.quote(q)}"
            res = c_requests.get(url, impersonate="chrome120", timeout=6)
            if res.status_code == 200:
                data = res.json()
                if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
                    for kw in data[1]:
                        kw_clean = str(kw).strip()
                        if kw_clean and kw_clean.lower() not in seen and len(kw_clean) > 8:
                            seen.add(kw_clean.lower())
                            found_keywords.append(kw_clean)
        except Exception:
            pass

    defaults = [
        "Best intraday stocks to buy today NSE BSE",
        "Nifty 50 and Bank Nifty support resistance levels today",
        "High volume breakout stocks for intraday trading",
        "Top penny stocks under Rs 50 with high volume today",
        "BSE forthcoming results calendar today",
        "15 minute ORB and VWAP intraday trading strategy",
    ]
    for d in defaults:
        if d.lower() not in seen:
            seen.add(d.lower())
            found_keywords.append(d)
    return found_keywords[:12]


# ==========================================
# 4. MARKET DATA & 4-CATEGORY STOCK FETCHER
# ==========================================
def to_float_price(val_str):
    try:
        cleaned = re.sub(r"[^\d.-]", "", str(val_str))
        return float(cleaned) if cleaned else 0.0
    except Exception:
        return 0.0


def calculate_intraday_levels(price_val):
    p = to_float_price(price_val)
    if p <= 0:
        return {"support": "N/A", "resistance": "N/A", "target": "N/A"}

    if p < 50:
        support_s1 = round(p * 0.975, 2)
        resistance_r1 = round(p * 1.020, 2)
        target_r2 = round(p * 1.045, 2)
    else:
        support_s1 = round(p * 0.985, 2)
        resistance_r1 = round(p * 1.012, 2)
        target_r2 = round(p * 1.026, 2)

    return {
        "support": f"₹{support_s1:,.2f}",
        "resistance": f"₹{resistance_r1:,.2f}",
        "target": f"₹{target_r2:,.2f}",
    }


def is_valid_equity_name(name):
    if not name:
        return False
    n_up = name.strip().upper()
    if n_up.endswith("-RE") or " - RE" in n_up or n_up.endswith(" RE") or "ETF" in n_up or "LIQUID" in n_up:
        return False
    return True


def get_index_morning_pulse():
    indices = [("Nifty 50", "^NSEI"), ("Bank Nifty", "^NSEBANK")]
    pulse_list = []
    for name, symbol in indices:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval=5m&range=2d"
            r = c_requests.get(url, impersonate="chrome120", timeout=10)
            if r.status_code == 200:
                meta = r.json().get("chart", {}).get("result", [{}])[0].get("meta", {})
                curr = float(meta.get("regularMarketPrice") or 0.0)
                prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0.0)
                if curr > 0 and prev > 0:
                    diff = curr - prev
                    pct = (diff / prev) * 100.0
                    pulse_list.append({
                        "name": name,
                        "level": f"{curr:,.1f}",
                        "change": f"{diff:+.1f} ({pct:+.2f}%)",
                        "support": f"{round(curr * 0.993, 0):,.0f}",
                        "resistance": f"{round(curr * 1.007, 0):,.0f}",
                    })
        except Exception:
            continue
    return pulse_list


LARGE_CAP_WATCHLIST = [
    ("Reliance Industries", "RELIANCE.NS"), ("TCS", "TCS.NS"), ("HDFC Bank", "HDFCBANK.NS"),
    ("ICICI Bank", "ICICIBANK.NS"), ("Infosys", "INFY.NS"), ("State Bank of India", "SBIN.NS"),
    ("Tata Motors", "TATAMOTORS.NS"), ("Larsen & Toubro", "LT.NS"), ("Axis Bank", "AXISBANK.NS"),
    ("Bajaj Finance", "BAJFINANCE.NS"), ("Sun Pharma", "SUNPHARMA.NS"), ("Mahindra & Mahindra", "M%26M.NS"),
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

PENNY_WATCHLIST = [
    ("Yes Bank", "YESBANK.NS"), ("Vodafone Idea", "IDEA.NS"), ("UCO Bank", "UCOBANK.NS"),
    ("Indian Overseas Bank", "IOB.NS"), ("Central Bank of India", "CENTRALBK.NS"), ("Bank of Maharashtra", "MAHABANK.NS"),
    ("South Indian Bank", "SOUTHBANK.NS"), ("IFCI Ltd", "IFCI.NS"), ("Trident Ltd", "TRIDENT.NS"),
    ("Alok Industries", "ALOKINDS.NS"), ("Jaiprakash Power", "JPPOWER.NS"), ("Reliance Power", "RPOWER.NS"),
    ("RattanIndia Power", "RTNPOWER.NS"), ("HCC Ltd", "HCC.NS"), ("Morepen Labs", "MOREPENLAB.NS"),
    ("Infibeam Avenues", "INFIBEAM.NS"), ("Patel Engineering", "PATELENG.NS"),
]


def fetch_yf_category_movers(watchlist, max_count=4, max_price=None):
    movers = []
    for comp_name, ticker in watchlist:
        try:
            yf_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=5m&range=2d"
            r = c_requests.get(yf_url, impersonate="chrome120", timeout=7)
            if r.status_code == 200:
                meta = r.json().get("chart", {}).get("result", [{}])[0].get("meta", {})
                curr_p = float(meta.get("regularMarketPrice") or 0.0)
                prev_c = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0.0)
                if curr_p > 0 and prev_c > 0:
                    if max_price is not None and curr_p > max_price:
                        continue
                    diff = curr_p - prev_c
                    pct = (diff / prev_c) * 100.0
                    movers.append({
                        "name": comp_name,
                        "price_num": curr_p,
                        "price": f"₹{curr_p:,.2f}",
                        "change": f"{diff:+.2f}",
                        "pChange": f"{pct:.2f}",
                        "pct_num": pct,
                        "levels": calculate_intraday_levels(curr_p),
                    })
        except Exception:
            continue

    movers.sort(key=lambda x: x["pct_num"], reverse=True)
    pos = [m for m in movers if m["pct_num"] > 0]
    return (pos + [m for m in movers if m["pct_num"] <= 0])[:max_count]


def get_categorized_intraday_stocks():
    categories = {"large_cap": [], "mid_cap": [], "small_cap": [], "penny": []}

    try:
        bse_gainer_url = "https://api.bseindia.com/BseIndiaAPI/api/MktRGainerLoserData/w?GLtype=gainer&IndxGrp=AllMkt&series=ALL"
        res = c_requests.get(bse_gainer_url, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            rows = (res.json() or {}).get("Table", [])
            for r in rows[:25]:
                name = str(r.get("scripname") or r.get("LONG_NAME") or "").strip()
                if not is_valid_equity_name(name):
                    continue
                price_num = to_float_price(r.get("ltradert") or r.get("LTP") or 0)
                change = str(r.get("change_val") or r.get("CHANGE") or "").strip()
                p_change_val = float(r.get("change_percent") or r.get("PER_CHANGE") or 0.0)
                if price_num <= 0 or p_change_val <= 0.3:
                    continue

                stock_obj = {
                    "name": name,
                    "price_num": price_num,
                    "price": f"₹{price_num:,.2f}",
                    "change": change,
                    "pChange": f"{p_change_val:.2f}",
                    "pct_num": p_change_val,
                    "levels": calculate_intraday_levels(price_num),
                }

                if price_num <= 55 and len(categories["penny"]) < 4:
                    categories["penny"].append(stock_obj)
                elif price_num > 55 and len(categories["small_cap"]) < 4:
                    categories["small_cap"].append(stock_obj)
    except Exception as e:
        log.warning("BSE Gainers Segment Warning: %s", e)

    categories["large_cap"] = fetch_yf_category_movers(LARGE_CAP_WATCHLIST, max_count=4)
    categories["mid_cap"] = fetch_yf_category_movers(MID_CAP_WATCHLIST, max_count=4)

    if len(categories["small_cap"]) < 4:
        existing_names = {s["name"].lower() for s in categories["small_cap"]}
        yf_small = fetch_yf_category_movers(SMALL_CAP_WATCHLIST, max_count=6)
        for s in yf_small:
            if s["name"].lower() not in existing_names:
                categories["small_cap"].append(s)
                if len(categories["small_cap"]) >= 4:
                    break

    if len(categories["penny"]) < 4:
        existing_names = {s["name"].lower() for s in categories["penny"]}
        yf_penny = fetch_yf_category_movers(PENNY_WATCHLIST, max_count=6, max_price=65.0)
        for s in yf_penny:
            if s["name"].lower() not in existing_names:
                categories["penny"].append(s)
                if len(categories["penny"]) >= 4:
                    break

    return categories


def generate_intraday_movers_chart(categories, today_str):
    combined = (
        categories.get("large_cap", [])[:2]
        + categories.get("mid_cap", [])[:2]
        + categories.get("small_cap", [])[:1]
        + categories.get("penny", [])[:1]
    )
    if not combined:
        return ""
    labels = [s["name"][:14] for s in combined]
    data_vals = [round(to_float_price(s["pChange"]), 2) for s in combined]
    colors = ["#16a34a" if v >= 0 else "#dc2626" for v in data_vals]

    chart_cfg = {
        "type": "bar",
        "data": {
            "labels": labels,
            "datasets": [{"label": "Intraday % Move", "backgroundColor": colors, "data": data_vals}],
        },
        "options": {
            "layout": {"padding": {"top": 26, "right": 14, "left": 10, "bottom": 8}},
            "title": {
                "display": True,
                "text": f"Top Intraday Movers Across Segments (%) - {today_str}",
                "fontSize": 15,
                "fontColor": "#0f172a",
                "padding": 14,
            },
            "legend": {"display": False},
            "scales": {"yAxes": [{"ticks": {"beginAtZero": True}}]},
            "plugins": {
                "datalabels": {
                    "display": True,
                    "anchor": "end",
                    "align": "top",
                    "color": "#0f172a",
                    "font": {"weight": "bold", "size": 11},
                }
            },
        },
    }
    return f"https://quickchart.io/chart.png?w=720&h=380&bkg=white&c={urllib.parse.quote(json.dumps(chart_cfg))}"


# ==========================================
# 5. CORPORATE ANNOUNCEMENTS & UPCOMING RESULTS
# ==========================================
def fetch_google_news_rss(query, max_items=5):
    rss_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en-IN&gl=IN&ceid=IN:en"
    items_found = []
    try:
        res = c_requests.get(rss_url, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            root = ET.fromstring(res.content)
            for item in root.findall(".//item")[:max_items]:
                t_el = item.find("title")
                if t_el is not None and t_el.text:
                    items_found.append(t_el.text.strip())
    except Exception as e:
        log.warning("Google News RSS Warning: %s", e)
    return items_found


def get_corporate_announcements():
    announcements = []
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y%m%d")
    prev_str = (ist_now - timedelta(days=1)).strftime("%Y%m%d")

    url = (
        f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
        f"?pageno=1&strCat=-1&strPrevDate={prev_str}&strScrip=&strSearch=P&strToDate={today_str}&strType=C&subcategory=-1"
    )
    try:
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            data = res.json()
            for item in data.get("Table", [])[:12]:
                comp_name = str(item.get("SLONGNAME") or "").strip()
                heading = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                if comp_name and heading and "nav as on" not in heading.lower():
                    cf_heading = make_copyright_free_en(heading, comp_name)
                    announcements.append({
                        "company": clean_md(comp_name),
                        "heading": cf_heading,
                        "heading_gu": translate_to_gu(heading),
                    })
                    if len(announcements) >= 5:
                        break
    except Exception as e:
        log.warning("BSE JSON Announcements Warning: %s", e)

    if not announcements:
        rss_orders = fetch_google_news_rss(
            '("bags order" OR "receives order" OR "letter of award" OR "board approves" OR "BSE filing") shares India when:2d',
            max_items=6,
        )
        for hl in rss_orders:
            clean_hl = re.split(r"\s+(?:-|\||–|—)\s+(?=[A-Z])", hl)[0].strip()
            comp_guess = " ".join(clean_hl.split()[:3])
            cf_h = make_copyright_free_en(clean_hl, "")
            announcements.append({
                "company": clean_md(comp_guess),
                "heading": cf_h,
                "heading_gu": translate_to_gu(cf_h),
            })
            if len(announcements) >= 4:
                break

    return announcements


def get_today_results_and_anticipated_stocks():
    ist_now = get_ist_now()
    today_ymd = ist_now.strftime("%Y%m%d")
    today_formats = [
        ist_now.strftime("%d %b %Y").lower(),
        f"{ist_now.day} {ist_now.strftime('%b %Y')}".lower(),
        ist_now.strftime("%d-%b-%Y").lower(),
        ist_now.strftime("%d-%b-%y").lower(),
        ist_now.strftime("%d/%m/%Y").lower(),
        ist_now.strftime("%Y-%m-%d").lower(),
    ]
    upcoming_today = []

    api_urls = [
        f"https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w?scripcode=&fromdate={today_ymd}&todate={today_ymd}",
        "https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w",
    ]
    for bse_api in api_urls:
        try:
            res = c_requests.get(bse_api, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
            if res.status_code == 200:
                data = res.json()
                if isinstance(data, str):
                    try:
                        data = json.loads(data)
                    except Exception:
                        data = []
                rows = data if isinstance(data, list) else (data.get("Table", []) if isinstance(data, dict) else [])
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    r_date = str(item.get("meeting_date") or item.get("Result_Date") or item.get("fld_Date") or "").strip().lower()
                    c_name = str(item.get("short_name") or item.get("Long_Name") or item.get("CompanyName") or "").strip()
                    if c_name and (any(fmt and fmt in r_date for fmt in today_formats) or "fromdate=" in bse_api):
                        if c_name not in upcoming_today:
                            upcoming_today.append(clean_md(c_name))
                if upcoming_today:
                    break
        except Exception as e:
            log.warning("BSE ForthResults Warning: %s", e)

    anticipated_stocks = []
    buzz_words = ["expected", "strong", "surge", "multibagger", "order", "win", "rally", "target", "buy", "upbeat", "profit", "jump", "focus", "watch"]

    for stock in upcoming_today[:5]:
        clean_name = re.sub(r"\s*\(\d+\)", "", stock).strip()
        headlines = fetch_google_news_rss(f"{clean_name} share price OR result OR order when:2d", max_items=3)
        for hl in headlines:
            if any(w in hl.lower() for w in buzz_words):
                cf_reason = make_copyright_free_en(hl, clean_name)
                anticipated_stocks.append({
                    "name": clean_md(clean_name),
                    "reason": cf_reason,
                    "reason_gu": translate_to_gu(cf_reason),
                })
                break

    if len(anticipated_stocks) < 4:
        fallback_headlines = fetch_google_news_rss(
            '("stocks to watch" OR "order win" OR "intraday" OR "shares in focus") NSE BSE when:1d',
            max_items=5,
        )
        for hl in fallback_headlines:
            short_topic = re.split(r"[:\-–|]", hl)[0].strip()
            if len(short_topic) > 28:
                short_topic = "Intraday Momentum Counter"
            cf_reason = make_copyright_free_en(hl, "")
            anticipated_stocks.append({
                "name": clean_md(short_topic),
                "reason": cf_reason,
                "reason_gu": translate_to_gu(cf_reason),
            })
            if len(anticipated_stocks) >= 4:
                break

    return upcoming_today, anticipated_stocks


# ==========================================
# 6. GEMINI 3.5 FLASH-LITE INTRADAY SEO GENERATOR
# ==========================================
class DummyResponse:
    def __init__(self, text):
        self.text = text


def call_ai_api(prompt_text):
    est_tokens = max(2500, int(len(prompt_text) / 3.5))

    if GEMINI_API_KEYS:
        for m_name in [GEMINI_MODEL, "gemini-3.5-flash-lite", "gemini-2.0-flash"]:
            key_idx, active_key = GEMINI_ROTATOR.acquire_key(estimated_tokens=est_tokens)
            if not active_key:
                break
            try:
                genai.configure(api_key=active_key)
                model = genai.GenerativeModel(m_name)
                resp = model.generate_content(prompt_text)
                if resp and getattr(resp, "text", None):
                    log.info("Gemini success using model: %s", m_name)
                    return resp
            except Exception as exc:
                GEMINI_ROTATOR.mark_key_rate_limited(key_idx, str(exc), 45.0)

    if OpenAI is not None and OPENROUTER_KEYS:
        for or_model in ["google/gemini-3.5-flash-lite", "google/gemini-2.0-flash-lite-preview-02-05:free", "google/gemma-3-27b-it:free"]:
            or_idx, or_key = OPENROUTER_ROTATOR.acquire_key(estimated_tokens=est_tokens)
            if not or_key:
                break
            try:
                client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=or_key)
                completion = client.chat.completions.create(
                    model=or_model,
                    messages=[{"role": "user", "content": prompt_text}],
                    temperature=0.25,
                    max_tokens=3000,
                )
                txt = completion.choices[0].message.content
                if txt and "{" in txt:
                    log.info("OpenRouter backup success using model: %s", or_model)
                    return DummyResponse(txt)
            except Exception as exc:
                OPENROUTER_ROTATOR.mark_key_rate_limited(or_idx, str(exc), 60.0)
    return None


def generate_ai_intraday_seo_pack(today_str, index_pulse, categorized, upcoming_today, trending_kws):
    idx_txt = ", ".join(f"{x['name']} at {x['level']} (S1: {x['support']}, R1: {x['resistance']})" for x in index_pulse)
    lc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, Target {s['levels']['target']})" for s in categorized.get("large_cap", []))
    mc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, Target {s['levels']['target']})" for s in categorized.get("mid_cap", []))
    sc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, Target {s['levels']['target']})" for s in categorized.get("small_cap", []))
    pn_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, Target {s['levels']['target']})" for s in categorized.get("penny", []))
    kws_str = ", ".join(trending_kws[:8])

    prompt = f"""
You are India's #1 SEBI-compliant Technical & Intraday Research Analyst and Google News Editor for 'MarketMunafa'.
Write a 100% original, copyright-free Morning Intraday Market Research Report for {today_str}.

Live Market Data:
- Indices: {idx_txt or 'Nifty 50 & Bank Nifty in focus'}
- Large Cap Movers: {lc_txt}
- Mid Cap Movers: {mc_txt}
- Small Cap Movers: {sc_txt}
- High-Volume Penny Stocks: {pn_txt}
- BSE Companies Declaring Results Today: {len(upcoming_today)} companies
- Trending Google Search Keywords to weave in naturally: {kws_str}

Return ONLY a valid JSON object with this exact structure:
{{
  "seo_lead_summary": "55-70 word high-CTR opening paragraph in English starting with 'Best Intraday Stocks to Buy Today ({today_str}) & Nifty 50 Support Resistance:' covering exact Nifty/Bank Nifty levels and top Large, Mid, Small Cap & Penny breakout picks.",
  "key_highlights": [
    "Highlight 1 in English: Nifty 50 & Bank Nifty exact spot, support (S1), and resistance (R1) levels for {today_str}.",
    "Highlight 2 in English: Top Large Cap & Mid Cap breakout leaders with exact CMP and upside target (R2) levels.",
    "Highlight 3 in English: High-volume Small Cap & Penny Stocks under ₹55 showing intraday momentum.",
    "Highlight 4 in English: Official BSE Earnings Calendar update ({len(upcoming_today)} companies declaring results today) & 15-Min ORB + VWAP rule."
  ],
  "web_story_hook": [
    "Punchy Web Story slide 1 on Nifty 50 & Bank Nifty intraday support and resistance levels.",
    "Punchy Web Story slide 2 on top Large & Mid Cap breakout stocks with exact target prices.",
    "Punchy Web Story slide 3 on Small Cap & Penny stocks witnessing volume breakouts today.",
    "Punchy Web Story slide 4 on 9:15 AM 15-Minute Opening Range Breakout (ORB) + VWAP rule."
  ],
  "seo_article_sections": [
    {{
      "heading": "Nifty 50 & Bank Nifty Intraday Technical Setup & VWAP Levels ({today_str})",
      "body": "140-160 words of 100% original technical commentary in English analyzing index support/resistance, institutional order flow, and sector rotation."
    }},
    {{
      "heading": "How to Trade Large Cap, Mid Cap & Penny Breakout Stocks Using 15-Min ORB",
      "body": "140-160 words in English explaining how traders combine the 15-minute Opening Range Breakout (ORB) with VWAP and strict S1 stop-loss discipline across today's top movers."
    }}
  ],
  "faqs": [
    {{
      "q": "Which are the best intraday stocks to watch today ({today_str}) on NSE and BSE?",
      "a": "Direct 2-sentence answer in English naming today's top Large Cap, Mid Cap, and Small Cap movers with their exact breakout (R1) and target (R2) levels."
    }},
    {{
      "q": "What are the key Nifty 50 and Bank Nifty support and resistance levels for today?",
      "a": "Direct 2-sentence answer in English citing the exact spot, Support (S1), and Resistance (R1) levels."
    }},
    {{
      "q": "Which high-volume penny stocks are in focus for intraday trading today?",
      "a": "Direct answer in English naming today's top penny stocks from the screener along with risk-management rules."
    }},
    {{
      "q": "Where can I check the official list of BSE companies declaring quarterly results today?",
      "a": "Direct answer in English noting that {len(upcoming_today)} companies are scheduled on the BSE Forthcoming Results calendar today."
    }}
  ]
}}
"""
    resp = call_ai_api(prompt)
    if resp and getattr(resp, "text", None):
        match = re.search(r"\{.*\}", resp.text.strip(), flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                if parsed.get("seo_lead_summary") and parsed.get("key_highlights"):
                    return parsed
            except Exception:
                pass

    # Smart Fallback if API is busy
    return {
        "seo_lead_summary": (
            f"Best Intraday Stocks to Buy Today ({today_str}) & Nifty 50 Support Resistance: Explore our algorithmic "
            f"pre-open and morning momentum screener covering Large Cap, Mid Cap, Small Cap, and High-Volume Penny Stocks "
            f"with exact Support (S1), Breakout (R1), and Target (R2) levels alongside today's BSE Earnings Calendar."
        ),
        "key_highlights": [
            f"Index Pulse ({today_str}): {idx_txt or 'Nifty 50 and Bank Nifty trade near key pivot zones with active institutional volume.'}",
            f"Large & Mid Cap Leaders: Strong intraday momentum observed in {lc_txt or 'frontline Nifty counters'} and {mc_txt or 'mid-cap breakouts'}.",
            f"Small Cap & Penny Radar: High relative volume spotted in {sc_txt or 'small-cap movers'} and {pn_txt or 'micro-cap counters'}.",
            f"BSE Earnings Catalyst: A total of {len(upcoming_today)} BSE-listed companies are scheduled to declare financial results today.",
        ],
        "web_story_hook": [
            f"Intraday Watchlist ({today_str}): Top Large, Mid, Small Cap & Penny breakouts!",
            f"Index Radar: {idx_txt or 'Track Nifty 50 & Bank Nifty S1 Support and R1 Resistance levels.'}",
            f"Calculated Support (S1), Breakout (R1) & Target (R2) levels for 16 active stocks.",
            f"Trade Discipline: 15-Minute Opening Range Breakout (ORB) + VWAP confirmation.",
        ],
        "seo_article_sections": [
            {
                "heading": f"Nifty 50 & Bank Nifty Intraday Technical Setup & VWAP Levels ({today_str})",
                "body": (
                    f"During the {today_str} trading session, market participants are closely tracking institutional volume across frontline indices. "
                    f"Sustaining above the morning Volume Weighted Average Price (VWAP) and clearing Resistance (R1) opens room toward secondary upside targets, "
                    f"while Support (S1) acts as the primary risk-management threshold for intraday traders."
                ),
            },
            {
                "heading": "How to Trade Large Cap, Mid Cap & Penny Breakout Stocks Using 15-Min ORB",
                "body": (
                    "The 15-Minute Opening Range Breakout (ORB) remains one of the most reliable quantitative setups on NSE and BSE. Traders wait for the "
                    "9:15 AM to 9:30 AM candle range to form, entering only when price breaks above R1 with 2x relative volume while holding above VWAP."
                ),
            },
        ],
        "faqs": [
            {
                "q": f"Which are the best intraday stocks to watch today ({today_str}) on NSE and BSE?",
                "a": f"Today's top algorithmic momentum picks include {lc_txt} in Large Cap and {mc_txt} in Mid Cap with defined S1 support and R2 target zones.",
            },
            {
                "q": "What are the key Nifty 50 and Bank Nifty support and resistance levels for today?",
                "a": f"Current index pulse shows {idx_txt or 'Nifty 50 and Bank Nifty trading near critical intraday pivot bands'}.",
            },
            {
                "q": "Which high-volume penny stocks are in focus for intraday trading today?",
                "a": f"Active low-priced counters on today's volume radar include {pn_txt or 'selected BSE micro-cap movers under ₹55'}.",
            },
            {
                "q": "Where can I check the official BSE Forthcoming Results calendar for today?",
                "a": f"A total of {len(upcoming_today)} companies are scheduled to declare results today; you can verify the live list on the official BSE Forthcoming Results page.",
            },
        ],
    }


# ==========================================
# 7. 5-LANGUAGE SWITCHER PANELS & TABLE BUILDERS
# ==========================================
def _render_top_intro_panel_html(lang_code, summary_label, highlight_label, badge_title, lead_txt, high_list, hooks_list):
    high_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.65;'>{html.escape(str(k))}</li>" for k in high_list if k)
    hook_li = "".join(f"<li style='margin-bottom:8px;'>{html.escape(str(h))}</li>" for h in hooks_list if h)

    return f"""
    <div class="mm-top-panel mm-top-{lang_code}" lang="{lang_code}">
      <p style="font-size: 15.5px; line-height: 1.75; color: #0f172a; background: #f8fafc; padding: 14px 16px; border-radius: 10px; border: 1px solid #cbd5e1; border-left: 5px solid #2563eb; margin-bottom: 16px;">
        <strong>{summary_label}:</strong> {html.escape(str(lead_txt))}
      </p>
      <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-left: 5px solid #16a34a; border-radius: 10px; padding: 14px 18px; margin-bottom: 18px;">
        <h2 style="margin: 0 0 8px 0; font-size: 17.5px; color: #0f172a;">📌 {highlight_label}</h2>
        <ul style="margin: 0; padding-left: 18px; font-size: 14.5px; font-weight: 500;">{high_li}</ul>
      </div>
      <div style="background: linear-gradient(135deg, #1e3a8a, #2563eb); color: white; border-radius: 14px; padding: 16px 18px; margin-bottom: 20px; box-shadow: 0 4px 12px rgba(37, 99, 235, 0.2);">
        <h3 style="margin: 0 0 10px 0; font-size: 17px; border-bottom: 1px solid #93c5fd; padding-bottom: 6px; color: white;">⚡ {badge_title}</h3>
        <ul style="margin: 0; padding-left: 18px; font-size: 14px; font-weight: 500; line-height: 1.65;">{hook_li}</ul>
      </div>
    </div>
    """


def _render_bottom_analysis_panel_html(lang_code, faq_label, sections_list, faqs_list):
    sec_html = ""
    for s in sections_list:
        if s.get("body"):
            sec_html += (
                f"<h2 style='font-size:18px; color:#0f172a; margin:20px 0 8px 0;'>📝 {html.escape(str(s.get('heading', '')))}</h2>"
                f"<p style='color:#334155; font-size:15px; line-height:1.75; margin-bottom:14px;'>{html.escape(str(s.get('body', '')))}</p>"
            )

    faq_html = ""
    for f_item in faqs_list:
        if f_item.get("q") and f_item.get("a"):
            faq_html += (
                f"<details style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:12px 14px; margin-bottom:10px;'>"
                f"<summary style='font-weight:600; color:#0f172a; cursor:pointer; font-size:14px;'>❓ {html.escape(str(f_item['q']))}</summary>"
                f"<p style='margin:10px 0 0 0; color:#334155; font-size:14px; line-height:1.65;'>{html.escape(str(f_item['a']))}</p>"
                f"</details>"
            )

    return f"""
    <div class="mm-bot-panel mm-bot-{lang_code}" lang="{lang_code}">
      {sec_html}
      <div style="margin: 22px 0;">
        <h3 style="font-size: 18px; color: #0f172a; margin-bottom: 12px;">❓ {faq_label}</h3>
        {faq_html}
      </div>
    </div>
    """


def build_category_table_html(cat_title, cat_desc, stocks_list, badge_color="#1e3a8a"):
    if not stocks_list:
        return ""
    rows = ""
    for s in stocks_list:
        sign = "+" if not str(s["pChange"]).startswith("-") else ""
        col = "#dc2626" if str(s["pChange"]).startswith("-") else "#16a34a"
        lv = s["levels"]
        rows += f"""
        <tr style="border-bottom: 1px solid #f1f5f9;">
            <td style="padding: 9px 4px; font-weight: 700; color: #0f172a; text-align: left; white-space: nowrap;">{html.escape(s['name'])}</td>
            <td style="padding: 9px 4px; text-align: right; font-weight: 600; white-space: nowrap;">{html.escape(s['price'])}</td>
            <td style="padding: 9px 4px; text-align: right; font-weight: 700; color: {col}; white-space: nowrap;">{sign}{html.escape(s['pChange'])}%</td>
            <td style="padding: 9px 4px; text-align: right; color: #dc2626; white-space: nowrap;">{html.escape(lv['support'])}</td>
            <td style="padding: 9px 4px; text-align: right; color: #1d4ed8; font-weight: 600; white-space: nowrap;">{html.escape(lv['resistance'])}</td>
            <td style="padding: 9px 4px; text-align: right; color: #15803d; font-weight: 700; white-space: nowrap;">{html.escape(lv['target'])}</td>
        </tr>
        """
    return f"""
    <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 14px; margin-bottom: 20px; box-shadow: 0 2px 10px rgba(0,0,0,0.03); box-sizing: border-box;">
        <h3 style="margin: 0 0 4px 0; font-size: 17.5px; color: {badge_color};">{cat_title}</h3>
        <p style="margin: 0 0 10px 0; font-size: 13.5px; color: #475569;">{cat_desc}</p>
        <div style="width: 100%; overflow-x: auto;">
            <table style="width: 100%; border-collapse: collapse; font-size: 12.5px;">
                <thead>
                    <tr style="background: #f8fafc; border-bottom: 2px solid #e2e8f0; color: #475569;">
                        <th style="padding: 8px 4px; text-align: left; white-space: nowrap;">Stock</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">CMP</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">% Move</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">Support (S1)</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">Breakout (R1)</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">Target (R2)</th>
                    </tr>
                </thead>
                <tbody>{rows}</tbody>
            </table>
        </div>
    </div>
    """


# ==========================================
# 8. BLOGGER, SITEMAP PING & TELEGRAM PUBLISHING
# ==========================================
def ping_search_engines():
    sitemap_url = f"{BLOG_BASE_URL}/sitemap.xml"
    for ping_url in [
        f"https://www.google.com/ping?sitemap={urllib.parse.quote(sitemap_url)}",
        f"https://www.bing.com/ping?sitemap={urllib.parse.quote(sitemap_url)}",
    ]:
        try:
            requests.get(ping_url, timeout=8)
        except Exception:
            pass


def post_to_blogger_api(title, html_content):
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        log.error("GitHub Secrets માં Blogger API Keys સેટ નથી!")
        return ""

    token_url = "https://oauth2.googleapis.com/token"
    payload = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "refresh_token": REFRESH_TOKEN,
        "grant_type": "refresh_token",
    }
    for attempt in range(3):
        try:
            res = requests.post(token_url, data=payload, timeout=15)
            if res.status_code == 200:
                access_token = res.json().get("access_token")
                api_url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts/"
                headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
                post_data = {
                    "title": title[:140],
                    "content": html_content,
                    "labels": ["INTRADAY", "MARKET NEWS", "STOCK RESULT"],
                }
                post_res = requests.post(api_url, json=post_data, headers=headers, timeout=20)
                if post_res.status_code in [200, 201]:
                    blog_url = post_res.json().get("url", "")
                    log.info("✅ Intraday પોસ્ટ લાઈવ થઈ ગઈ: %s", blog_url)
                    ping_search_engines()
                    return blog_url
                elif post_res.status_code == 429:
                    wait_s = 25 * (attempt + 1)
                    log.warning("⚠️ Blogger 429 Rate Limit. Waiting %ds...", wait_s)
                    time.sleep(wait_s)
                    continue
                else:
                    log.warning("Blogger API Error: %s", post_res.text[:200])
                    return ""
            else:
                log.warning("OAuth Token Error: %s", res.text[:200])
                return ""
        except Exception as e:
            log.warning("API Error: %s", e)
            time.sleep(10)
    return ""


def send_telegram_message(text_msg, chart_url=""):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        if chart_url:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto",
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "photo": chart_url,
                    "caption": "📊 લાર્જ કેપ, મિડ કેપ, સ્મોલ કેપ અને પેની સ્ટોક્સનો ઇન્ટ્રાડે ચાર્ટ",
                },
                timeout=15,
            )
    except Exception:
        pass

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    max_len = 3900
    chunks = []
    while len(text_msg) > max_len:
        split_idx = text_msg.rfind("\n", 0, max_len)
        if split_idx == -1:
            split_idx = max_len
        chunks.append(text_msg[:split_idx])
        text_msg = text_msg[split_idx:].lstrip()
    if text_msg:
        chunks.append(text_msg)

    for chunk in chunks:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        }
        try:
            res = requests.post(url, data=payload, timeout=15)
            if res.status_code != 200:
                payload.pop("parse_mode", None)
                requests.post(url, data=payload, timeout=15)
            time.sleep(1)
        except Exception as e:
            log.warning("Telegram Error: %s", e)
    log.info("✅ Telegram Intraday મેસેજ મોકલાઈ ગયો!")


# ==========================================
# 9. MAIN RUNNER
# ==========================================
def run_intraday_bot():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    iso_date = ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    index_pulse = get_index_morning_pulse()
    categorized = get_categorized_intraday_stocks()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()

    top_picks_names = [
        s["name"].split()[0]
        for s in (categorized["large_cap"][:1] + categorized["mid_cap"][:1] + categorized["small_cap"][:1])
    ]
    # High-Search-Volume SEO Title for #1 Google Ranking
    if top_picks_names:
        post_title = f"Best Intraday Stocks to Buy Today ({today_str}): {', '.join(top_picks_names)} Target & Nifty Levels"
    else:
        post_title = f"Best Intraday Stocks to Buy Today ({today_str}): Nifty 50 Support Resistance & Breakout Picks"
    post_title = post_title[:110]

    seed_val = int(hashlib.md5((today_str + post_title).encode("utf-8")).hexdigest()[:6], 16)
    uid = str(seed_val)[:5]
    image_prompt = f"modern 3d indian stock market trading screen candlestick breakout green arrows financial analytics {today_str}"
    thumb_url = (
        f"https://image.pollinations.ai/prompt/{urllib.parse.quote(image_prompt)}"
        f"?width=1200&height=675&seed={seed_val}&nologo=true"
    )

    movers_chart_url = generate_intraday_movers_chart(categorized, today_str)
    trending_kws = fetch_live_intraday_google_keywords(top_picks_names)

    log.info("Generating AI Intraday SEO Pack using Gemini 3.5 Flash-Lite...")
    ai_pack = generate_ai_intraday_seo_pack(today_str, index_pulse, categorized, upcoming_today, trending_kws)

    lead_en = ai_pack["seo_lead_summary"]
    highlights_en = ai_pack["key_highlights"]
    hooks_en = ai_pack["web_story_hook"]
    sections_en = ai_pack["seo_article_sections"]
    faqs_en = ai_pack["faqs"]

    log.info("Generating 5-Language Switcher Packs (Gujarati, Hindi, English, Telugu, Tamil)...")
    lang_packs = build_multilang_pack(lead_en, highlights_en, hooks_en, sections_en, faqs_en)

    top_gu = _render_top_intro_panel_html("gu", "સારાંશ (Executive Summary)", "આજના ઇન્ટ્રાડે માર્કેટની મુખ્ય હાઇલાઇટ્સ", f"ઇન્ટ્રાડે ક્વિક હાઇલાઇટ્સ ({today_str} - ગુજરાતી)", lang_packs["gu"]["lead"], lang_packs["gu"]["highlights"], lang_packs["gu"]["hooks"])
    top_hi = _render_top_intro_panel_html("hi", "सारांश (Executive Summary)", "आज के इंट्राडे मार्केट की प्रमुख हाइलाइट्स", f"इंट्राडे मुख्य हाइलाइट्स ({today_str} - हिंदी)", lang_packs["hi"]["lead"], lang_packs["hi"]["highlights"], lang_packs["hi"]["hooks"])
    top_en = _render_top_intro_panel_html("en", "Executive Summary", "Key Intraday Highlights for Traders", f"Intraday Quick Takeaways ({today_str} Web Story)", lead_en, highlights_en, hooks_en)
    top_te = _render_top_intro_panel_html("te", "సారాంశం (Executive Summary)", "నేటి ఇంట్రాడే మార్కెట్ ముఖ్యాంశాలు", f"ఇంట్రాడే ముఖ్యాంశాలు ({today_str} - తెలుగు)", lang_packs["te"]["lead"], lang_packs["te"]["highlights"], lang_packs["te"]["hooks"])
    top_ta = _render_top_intro_panel_html("ta", "சுருக்கம் (Executive Summary)", "இன்றைய இன்ட்ராடே சந்தை சிறப்பம்சங்கள்", f"இன்ட்ராடே சுருக்கம் ({today_str} - தமிழ்)", lang_packs["ta"]["lead"], lang_packs["ta"]["highlights"], lang_packs["ta"]["hooks"])

    bot_gu = _render_bottom_analysis_panel_html("gu", "ઇન્ટ્રાડે ટ્રેડિંગ વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)", lang_packs["gu"]["sections"], lang_packs["gu"]["faqs"])
    bot_hi = _render_bottom_analysis_panel_html("hi", "इंट्राडे ट्रेडिंग से जुड़े महत्वपूर्ण प्रश्न (FAQs)", lang_packs["hi"]["sections"], lang_packs["hi"]["faqs"])
    bot_en = _render_bottom_analysis_panel_html("en", f"Frequently Asked Questions (Intraday FAQs - {today_str})", sections_en, faqs_en)
    bot_te = _render_bottom_analysis_panel_html("te", "తరచుగా అడిగే ప్రశ్నలు (FAQs)", lang_packs["te"]["sections"], lang_packs["te"]["faqs"])
    bot_ta = _render_bottom_analysis_panel_html("ta", "அடிக்கடி கேட்கப்படும் கேள்விகள் (FAQs)", lang_packs["ta"]["sections"], lang_packs["ta"]["faqs"])

    # Universal Data Tables (Index Pulse, 4 Stock Segments, Corporate Filings, BSE Calendar)
    index_html = ""
    if index_pulse:
        idx_rows = ""
        for ip in index_pulse:
            idx_rows += f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 9px 6px; font-weight: 700; color: #0f172a; white-space: nowrap;">{html.escape(ip['name'])}</td>
                <td style="padding: 9px 6px; text-align: right; font-weight: 600; white-space: nowrap;">{html.escape(ip['level'])}</td>
                <td style="padding: 9px 6px; text-align: right; color: #16a34a; font-weight: 600; white-space: nowrap;">{html.escape(ip['change'])}</td>
                <td style="padding: 9px 6px; text-align: right; color: #dc2626; font-weight: 600; white-space: nowrap;">{html.escape(ip['support'])}</td>
                <td style="padding: 9px 6px; text-align: right; color: #2563eb; font-weight: 600; white-space: nowrap;">{html.escape(ip['resistance'])}</td>
            </tr>
            """
        index_html = f"""
        <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 14px; padding: 14px; margin-bottom: 22px; overflow-x: auto; box-sizing: border-box;">
            <h2 style="margin: 0 0 10px 0; font-size: 18px; color: #0f172a;">📊 Nifty 50 &amp; Bank Nifty Intraday Key Levels ({today_str})</h2>
            <table style="width: 100%; border-collapse: collapse; font-size: 13px;">
                <thead>
                    <tr style="background: #f8fafc; border-bottom: 2px solid #e2e8f0; color: #475569;">
                        <th style="padding: 8px 6px; text-align: left; white-space: nowrap;">Index</th>
                        <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Spot</th>
                        <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Change</th>
                        <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Support (S1)</th>
                        <th style="padding: 8px 6px; text-align: right; white-space: nowrap;">Resistance (R1)</th>
                    </tr>
                </thead>
                <tbody>{idx_rows}</tbody>
            </table>
        </div>
        """

    large_table = build_category_table_html("🏛️ 1. Large Cap Intraday Shares", "High-liquidity Nifty 50 frontline movers:", categorized.get("large_cap", []), "#0f172a")
    mid_table = build_category_table_html("📈 2. Mid Cap Intraday Shares", "High-beta mid-cap breakout counters:", categorized.get("mid_cap", []), "#1e3a8a")
    small_table = build_category_table_html("⚡ 3. Small Cap Intraday Shares", "Small-cap relative volume leaders:", categorized.get("small_cap", []), "#065f46")
    penny_table = build_category_table_html("💎 4. High-Volume Penny Stocks", "Low-priced micro-cap counters (Under ₹55):", categorized.get("penny", []), "#7c2d12")

    chart_block = (
        f'<figure style="margin: 20px 0 24px 0; text-align: center;">'
        f'<img src="{movers_chart_url}" alt="Top Intraday Stocks Momentum Chart {today_str}" width="720" height="380" loading="lazy" style="max-width: 100%; height: auto; border-radius: 10px; border: 1px solid #e2e8f0;" />'
        f'<figcaption style="font-size: 12px; color: #64748b; margin-top: 6px;">Segment-Wise Intraday Momentum Leaders (%) | MarketMunafa</figcaption>'
        f'</figure>'
        if movers_chart_url else ""
    )

    segments_html = f"""
    <h2 style="font-size: 19.5px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 24px;">
        🚀 Segment-Wise Intraday Breakout Stocks (Large, Mid, Small Cap &amp; Penny)
    </h2>
    {large_table}
    {mid_table}
    {small_table}
    {penny_table}
    {chart_block}
    """

    anticipated_html = ""
    if anticipated:
        cards = ""
        for idx, item in enumerate(anticipated, 1):
            cards += f"""
            <div style="background: #f8fafc; border-left: 4px solid #2563eb; border-radius: 8px; padding: 12px 14px; margin-bottom: 12px;">
                <h3 style="margin: 0 0 4px 0; font-size: 16px; color: #1e3a8a;">{idx}. {html.escape(item['name'])} — Intraday Catalyst</h3>
                <p style="margin: 0; font-size: 14px; color: #334155;">{html.escape(item['reason'])}</p>
            </div>
            """
        anticipated_html = f"""
        <h2 style="font-size: 19px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 24px;">
            🎯 Stocks in News &amp; Earnings Anticipation Watchlist
        </h2>
        {cards}
        """

    ann_html = ""
    if announcements:
        ann_cards = ""
        for a in announcements:
            ann_cards += f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin-bottom: 10px;">
                <h3 style="margin: 0 0 4px 0; font-size: 15.5px; color: #0f172a;">🏢 {html.escape(a['company'])}</h3>
                <p style="margin: 0; font-size: 13.5px; color: #475569;">{html.escape(a['heading'])}</p>
            </div>
            """
        ann_html = f"""
        <h2 style="font-size: 19px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 24px;">
            📰 Official BSE Corporate Filings &amp; Order Wins
        </h2>
        {ann_cards}
        """

    if upcoming_today:
        li_tags = "".join(f"<li style='margin-bottom:4px;'>{html.escape(c)}</li>" for c in upcoming_today[:35])
        upcoming_list_block = (
            f"<p style='font-size:14.5px;color:#334155;'>A total of <strong>{len(upcoming_today)} BSE-listed companies</strong> are scheduled to approve their quarterly financial results today:</p>"
            f"<ol style='line-height:1.7;column-count:2;column-gap:18px;font-size:13.5px;color:#1e293b;margin-bottom:14px;'>{li_tags}</ol>"
        )
        cal_heading = f"📅 BSE Earnings Calendar: {len(upcoming_today)} Companies Declaring Results Today ({today_str})"
    else:
        upcoming_list_block = (
            f"<p style='font-size:14.5px;color:#334155;margin-bottom:12px;'>"
            f"Traders tracking quarterly earnings reactions and board meeting outcomes for <strong>{today_str}</strong> can access the live schedule on the official BSE portal below:"
            f"</p>"
        )
        cal_heading = f"📅 Official BSE Forthcoming Results &amp; Board Meeting Calendar ({today_str})"

    upcoming_html = f"""
    <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 14px; padding: 16px; margin-top: 24px;">
        <h2 style="margin: 0 0 10px 0; font-size: 18.5px; color: #0f172a;">{cal_heading}</h2>
        {upcoming_list_block}
        <p style="margin: 8px 0 0 0;">
            <a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" style="display: inline-block; background: #1d4ed8; color: #ffffff; font-weight: 600; font-size: 13.5px; padding: 9px 16px; border-radius: 8px; text-decoration: none;">
                🔗 View Live BSE Forthcoming Results Schedule ({today_str})
            </a>
        </p>
    </div>
    """

    kw_badges = "".join(
        f"<span style='display:inline-block; background:#f1f5f9; color:#334155; border:1px solid #cbd5e1; border-radius:20px; padding:4px 10px; font-size:12px; margin:3px;'>{html.escape(k)}</span>"
        for k in trending_kws
    )

    faq_schema_list = [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faqs_en]
    schema_json = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": post_title,
            "description": lead_en,
            "image": [thumb_url],
            "datePublished": iso_date,
            "dateModified": iso_date,
            "author": [{"@type": "Organization", "name": "MarketMunafa Equity Research Desk", "url": BLOG_BASE_URL}],
            "publisher": {"@type": "Organization", "name": "MarketMunafa", "url": BLOG_BASE_URL},
        },
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
    ])

    b_html = f"""
    <article itemscope itemtype="https://schema.org/NewsArticle" style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 740px; margin: 0 auto; color: #1e293b; line-height: 1.7; box-sizing: border-box;">
        <meta itemprop="headline" content="{html.escape(post_title)}" />
        <div style="font-size: 12.5px; color: #64748b; margin-bottom: 12px; font-weight: 600;">
            📅 Published on: <time itemprop="datePublished" datetime="{iso_date}">{today_str} (Morning Session IST)</time> | By <span itemprop="author">MarketMunafa Equity Research Desk</span>
        </div>

        <style>
          .mm-lang-wrap-{uid} input[type="radio"] {{ display: none !important; }}
          .mm-lang-bar-{uid} {{
            display: flex; flex-wrap: wrap; gap: 6px; background: #eff6ff; padding: 10px;
            border-radius: 12px; border: 1px solid #bfdbfe; margin-bottom: 16px; align-items: center;
          }}
          .mm-lang-bar-{uid} label {{
            cursor: pointer; padding: 7px 13px; border-radius: 20px; font-size: 13.5px; font-weight: 700;
            background: #ffffff; color: #1e3a8a; border: 1px solid #93c5fd; transition: all 0.2s ease;
            user-select: none; box-shadow: 0 1px 2px rgba(0,0,0,0.04);
          }}
          .mm-lang-wrap-{uid} .mm-top-panel,
          .mm-lang-wrap-{uid} .mm-bot-panel {{ display: none; }}
          #mm-gu-{uid}:checked ~ .mm-lang-bar-{uid} label[for="mm-gu-{uid}"],
          #mm-hi-{uid}:checked ~ .mm-lang-bar-{uid} label[for="mm-hi-{uid}"],
          #mm-en-{uid}:checked ~ .mm-lang-bar-{uid} label[for="mm-en-{uid}"],
          #mm-te-{uid}:checked ~ .mm-lang-bar-{uid} label[for="mm-te-{uid}"],
          #mm-ta-{uid}:checked ~ .mm-lang-bar-{uid} label[for="mm-ta-{uid}"] {{
            background: #1d4ed8 !important; color: #ffffff !important; border-color: #1e40af !important;
            box-shadow: 0 3px 8px rgba(29, 78, 216, 0.3);
          }}
          #mm-gu-{uid}:checked ~ .mm-top-panels-{uid} .mm-top-gu,
          #mm-gu-{uid}:checked ~ .mm-bot-panels-{uid} .mm-bot-gu {{ display: block !important; }}
          #mm-hi-{uid}:checked ~ .mm-top-panels-{uid} .mm-top-hi,
          #mm-hi-{uid}:checked ~ .mm-bot-panels-{uid} .mm-bot-hi {{ display: block !important; }}
          #mm-en-{uid}:checked ~ .mm-top-panels-{uid} .mm-top-en,
          #mm-en-{uid}:checked ~ .mm-bot-panels-{uid} .mm-bot-en {{ display: block !important; }}
          #mm-te-{uid}:checked ~ .mm-top-panels-{uid} .mm-top-te,
          #mm-te-{uid}:checked ~ .mm-bot-panels-{uid} .mm-bot-te {{ display: block !important; }}
          #mm-ta-{uid}:checked ~ .mm-top-panels-{uid} .mm-top-ta,
          #mm-ta-{uid}:checked ~ .mm-bot-panels-{uid} .mm-bot-ta {{ display: block !important; }}
        </style>

        <div class="mm-lang-wrap-{uid}">
          <input type="radio" name="mm-lang-{uid}" id="mm-gu-{uid}" checked="checked" />
          <input type="radio" name="mm-lang-{uid}" id="mm-hi-{uid}" />
          <input type="radio" name="mm-lang-{uid}" id="mm-en-{uid}" />
          <input type="radio" name="mm-lang-{uid}" id="mm-te-{uid}" />
          <input type="radio" name="mm-lang-{uid}" id="mm-ta-{uid}" />

          <div class="mm-lang-bar-{uid}">
            <span style="font-size: 13px; font-weight: 700; color: #1e3a8a; margin-right: 4px;">🌐 ભાષા બદલો / Language:</span>
            <label for="mm-gu-{uid}">🇮🇳 ગુજરાતી</label>
            <label for="mm-hi-{uid}">🇮🇳 हिन्दी</label>
            <label for="mm-en-{uid}">🌐 English</label>
            <label for="mm-te-{uid}">🇮🇳 తెలుగు</label>
            <label for="mm-ta-{uid}">🇮🇳 தமிழ்</label>
          </div>

          <!-- STEP 1: TEXT & HIGHLIGHTS FIRST IN SELECTED LANGUAGE -->
          <div class="mm-top-panels-{uid}">
            {top_gu}
            {top_hi}
            {top_en}
            {top_te}
            {top_ta}
          </div>

          <!--more-->

          <!-- STEP 2: FEATURE IMAGE AFTER INTRO TEXT & HIGHLIGHTS -->
          <figure style="text-align:center; margin: 0 0 22px 0;">
            <img itemprop="image" src="{thumb_url}" alt="{html.escape(post_title)}" width="1200" height="675" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; aspect-ratio: 16/9; object-fit: cover;" />
            <figcaption style="font-size: 12px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | MarketMunafa</figcaption>
          </figure>

          <!-- STEP 3: NIFTY PULSE, 4 SEGMENT TABLES, CHARTS & BSE CALENDAR -->
          {index_html}
          {segments_html}
          {anticipated_html}
          {ann_html}
          {upcoming_html}

          <!-- STEP 4: DETAILED STRATEGY & FAQs IN SELECTED LANGUAGE -->
          <div class="mm-bot-panels-{uid}">
            {bot_gu}
            {bot_hi}
            {bot_en}
            {bot_te}
            {bot_ta}
          </div>
        </div>

        <div style="margin: 22px 0; padding: 14px; background: #f8fafc; border-radius: 10px; border: 1px solid #e2e8f0;">
            <strong style="font-size: 13px; color: #0f172a; display: block; margin-bottom: 8px;">🔥 Trending Intraday Searches on Google:</strong>
            {kw_badges}
        </div>

        <div style="background: #eff6ff; border: 1px dashed #60a5fa; border-radius: 10px; padding: 14px 16px; margin: 22px 0; font-size: 14px; color: #1e3a8a;">
            <strong>🔗 Explore More High-Growth Stocks on MarketMunafa:</strong>
            <ul style="margin: 8px 0 0 0; padding-left: 18px; line-height: 1.8;">
                <li><a href="{BLOG_BASE_URL}/search/label/INTRADAY" style="color:#1d4ed8; font-weight:600; text-decoration:none;">⚡ Daily Intraday Breakout Picks &amp; Nifty Levels</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/STOCK%20RESULT" style="color:#1d4ed8; font-weight:600; text-decoration:none;">📊 Latest Q2 &amp; Quarterly Stock Results Analysis</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/MULTI-BAGGER" style="color:#1d4ed8; font-weight:600; text-decoration:none;">💎 Top 30 Debt-Free Multibagger Stock Picks</a></li>
            </ul>
        </div>

        <script type="application/ld+json">{schema_json}</script>

        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;" />
        <p style="font-size: 12px; color: #64748b; line-height: 1.6;">
            <strong>Disclaimer &amp; SEBI Compliance Note:</strong> This 100% original morning market research article on MarketMunafa is prepared using publicly available price-volume data and BSE corporate filings for educational purposes only. Calculated Support (S1), Resistance (R1), and Target (R2) levels are mathematical pivot estimates and not buy/sell recommendations. MarketMunafa is not a SEBI-registered investment advisor.
        </p>
    </article>
    """

    blog_url = post_to_blogger_api(post_title, b_html)

    # Telegram Message with Blog Link
    t_msg = f"🔔 <b>ઇન્ટ્રાડે મોર્નિંગ માર્કેટ અપડેટ ({today_str})</b>\n━━━━━━━━━━━━━━━━━━━━\n\n"
    if index_pulse:
        t_msg += "📊 <b>નિફ્ટી અને બેંક નિફ્ટી સપોર્ટ-રેઝિસ્ટન્સ:</b>\n"
        for idx_p in index_pulse:
            t_msg += (
                f"• <b>{html.escape(idx_p['name'])}</b>: {html.escape(idx_p['level'])} ({html.escape(idx_p['change'])})\n"
                f"  Support: <code>{html.escape(idx_p['support'])}</code> | Resistance: <code>{html.escape(idx_p['resistance'])}</code>\n"
            )
        t_msg += "\n"

    tg_sections = [
        ("🏛️ ૧. લાર્જ કેપ શેર (Large Cap Shares):", categorized.get("large_cap", [])),
        ("📈 ૨. મિડ કેપ શેર (Mid Cap Shares):", categorized.get("mid_cap", [])),
        ("⚡ ૩. સ્મોલ કેપ શેર (Small Cap Shares):", categorized.get("small_cap", [])),
        ("💎 ૪. પેની સ્ટોક્સ (Penny Stocks - હાઈ વોલ્યુમ):", categorized.get("penny", [])),
    ]
    for sec_heading, sec_stocks in tg_sections:
        if sec_stocks:
            t_msg += f"<b>{sec_heading}</b>\n"
            for s in sec_stocks[:4]:
                sign = "+" if not str(s["pChange"]).startswith("-") else ""
                lv = s["levels"]
                t_msg += (
                    f"👉 <b>{html.escape(clean_md(s['name']))}</b> | ભાવ: {html.escape(s['price'])} ({sign}{html.escape(s['pChange'])}%)\n"
                    f"   🎯 Support: <code>{html.escape(lv['support'])}</code> | Breakout: <code>{html.escape(lv['resistance'])}</code> | Target: <code>{html.escape(lv['target'])}</code>\n"
                )
            t_msg += "\n"

    if upcoming_today:
        t_msg += f"📅 <b>આજે રિઝલ્ટ જાહેર કરનારી કુલ {len(upcoming_today)} કંપનીઓ:</b> {', '.join(html.escape(x) for x in upcoming_today[:6])} વગેરે.\n\n"

    if blog_url:
        t_msg += f"🌐 <a href=\"{html.escape(blog_url, quote=True)}\"><b>ગુજરાતી, હિન્દી અને અંગ્રેજીમાં સંપૂર્ણ ઇન્ટ્રાડે રિપોર્ટ બ્લોગ પર વાંચો</b></a>\n\n"

    t_msg += "✅ <b>MarketMunafa - સ્માર્ટ મની ટ્રેડિંગ</b>"
    send_telegram_message(t_msg, chart_url=movers_chart_url)


if __name__ == "__main__":
    run_intraday_bot()
