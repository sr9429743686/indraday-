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
# 1. CONFIGURATION & CREDENTIALS (FROM ENV / GITHUB SECRETS)
# ==========================================
CLIENT_ID = (os.environ.get("CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "").strip('"\' ')
CLIENT_SECRET = (os.environ.get("CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip('"\' ')
REFRESH_TOKEN = (os.environ.get("REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN") or "").strip('"\' ')
BLOG_ID = os.environ.get("BLOG_ID", "6996150531679127159").strip('"\' ')
BLOG_BASE_URL = os.environ.get("BLOG_BASE_URL", "https://marketmunafa.blogspot.com").strip('"\' ').rstrip("/")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip('"\' ')
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip('"\' ')

GEMINI_API_KEYS = [
    k.strip('"\' ') for k in re.split(r"[,\s]+", os.environ.get("GEMINI_API_KEY", "")) if k.strip('"\' ')
]
for _k_env in ("GEMINI_API_KEY_1", "GEMINI_API_KEY_2"):
    _val = os.environ.get(_k_env, "").strip('"\' ')
    if _val and _val not in GEMINI_API_KEYS:
        GEMINI_API_KEYS.append(_val)

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip('"\' ')

OPENROUTER_KEYS = [
    k.strip('"\' ') for k in re.split(r"[,\s]+", os.environ.get("OPENROUTER_API_KEY", "")) if k.strip('"\' ')
]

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
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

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


GEMINI_ROTATOR = MultiKeyRotator("Gemini", GEMINI_API_KEYS, max_per_min=12, max_per_day=500)
OPENROUTER_ROTATOR = MultiKeyRotator("OpenRouter Backup", OPENROUTER_KEYS, max_per_min=5, max_per_day=20)


# ==========================================
# 3. CLEAN 3-LANGUAGE TRANSLATION (GU, EN, HI)
# ==========================================
def get_ist_now():
    return datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)


def clean_md(text):
    if not text:
        return ""
    return html.unescape(str(text)).replace("*", "").replace("_", "").replace("`", "").strip()


def translate_text(text, src_lang="en", dest_lang="gu"):
    if not text or not str(text).strip() or src_lang == dest_lang:
        return clean_md(text)
    clean_t = clean_md(text)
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
    return clean_t


def clean_headline_en(raw_text, company_name=""):
    if not raw_text:
        return ""
    cleaned = re.split(r"\s+(?:-|\||–|—)\s+(?=[A-Z])", clean_md(raw_text))[0].strip()
    if company_name and company_name.lower() not in cleaned.lower():
        cleaned = f"{company_name}: {cleaned}"
    return cleaned


def build_multilang_pack(lead_en, highlights_en, hooks_en, sections_en, faqs_en):
    lang_packs = {
        "en": {
            "lead": clean_md(lead_en),
            "hooks": [clean_md(h) for h in hooks_en[:4]],
            "highlights": [clean_md(k) for k in highlights_en[:4]],
            "sections": [
                {"heading": clean_md(s.get("heading", "")), "body": clean_md(s.get("body", ""))}
                for s in sections_en[:3]
            ],
            "faqs": [
                {"q": clean_md(f.get("q", "")), "a": clean_md(f.get("a", ""))}
                for f in faqs_en[:4]
            ],
        }
    }

    for lang_code in ("gu", "hi"):
        lang_packs[lang_code] = {
            "lead": translate_text(lead_en, "en", lang_code),
            "hooks": [translate_text(h, "en", lang_code) for h in hooks_en[:4]],
            "highlights": [translate_text(k, "en", lang_code) for k in highlights_en[:4]],
            "sections": [
                {
                    "heading": translate_text(s.get("heading", ""), "en", lang_code),
                    "body": translate_text(s.get("body", ""), "en", lang_code),
                }
                for s in sections_en[:3]
            ],
            "faqs": [
                {
                    "q": translate_text(f.get("q", ""), "en", lang_code),
                    "a": translate_text(f.get("a", ""), "en", lang_code),
                }
                for f in faqs_en[:4]
            ],
        }
    return lang_packs


# ==========================================
# 4. MARKET DATA & 4-CATEGORY STOCK FETCHER
# ==========================================
def to_float_price(val_str):
    try:
        cleaned = re.sub(r"[^\d.-]", "", str(val_str))
        return float(cleaned) if cleaned and cleaned not in ("-", ".", "-.") else 0.0
    except Exception:
        return 0.0


def calculate_intraday_levels(price_val):
    p = to_float_price(price_val)
    if p <= 0:
        return {"support": "N/A", "resistance": "N/A", "r2": "N/A"}

    if p < 50:
        support_s1 = round(p * 0.975, 2)
        resistance_r1 = round(p * 1.020, 2)
        resistance_r2 = round(p * 1.045, 2)
    else:
        support_s1 = round(p * 0.985, 2)
        resistance_r1 = round(p * 1.012, 2)
        resistance_r2 = round(p * 1.026, 2)

    return {
        "support": f"₹{support_s1:,.2f}",
        "resistance": f"₹{resistance_r1:,.2f}",
        "r2": f"₹{resistance_r2:,.2f}",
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
                        "diff_num": diff,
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
        for s in fetch_yf_category_movers(SMALL_CAP_WATCHLIST, max_count=6):
            if s["name"].lower() not in existing_names:
                categories["small_cap"].append(s)
                if len(categories["small_cap"]) >= 4:
                    break

    if len(categories["penny"]) < 4:
        existing_names = {s["name"].lower() for s in categories["penny"]}
        for s in fetch_yf_category_movers(PENNY_WATCHLIST, max_count=6, max_price=65.0):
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
                    announcements.append({
                        "company": clean_md(comp_name),
                        "heading": clean_headline_en(heading, comp_name),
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
            clean_hl = clean_headline_en(hl)
            comp_guess = " ".join(clean_hl.split()[:3])
            announcements.append({"company": clean_md(comp_guess), "heading": clean_hl})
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
    buzz_words = ["expected", "strong", "surge", "order", "win", "rally", "earnings", "profit", "jump", "focus", "watch"]

    for stock in upcoming_today[:5]:
        clean_name = re.sub(r"\s*\(\d+\)", "", stock).strip()
        headlines = fetch_google_news_rss(f"{clean_name} share price OR result OR order when:2d", max_items=3)
        for hl in headlines:
            if any(w in hl.lower() for w in buzz_words):
                anticipated_stocks.append({
                    "name": clean_md(clean_name),
                    "reason": clean_headline_en(hl, clean_name),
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
                short_topic = "Market Momentum Watch"
            anticipated_stocks.append({"name": clean_md(short_topic), "reason": clean_headline_en(hl)})
            if len(anticipated_stocks) >= 4:
                break

    return upcoming_today, anticipated_stocks


# ==========================================
# 6. AI API CALLER (GEMINI + OPENROUTER)
# ==========================================
class DummyResponse:
    def __init__(self, text):
        self.text = text


def call_ai_api(prompt_text):
    est_tokens = max(2500, int(len(prompt_text) / 3.5))

    if GEMINI_API_KEYS:
        for m_name in [GEMINI_MODEL, "gemini-2.5-flash", "gemini-2.0-flash"]:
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
        for or_model in ["google/gemini-2.5-flash", "google/gemini-2.0-flash-lite-preview-02-05:free", "google/gemma-3-27b-it:free"]:
            or_idx, or_key = OPENROUTER_ROTATOR.acquire_key(estimated_tokens=est_tokens)
            if not or_key:
                break
            try:
                client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=or_key)
                completion = client.chat.completions.create(
                    model=or_model,
                    messages=[{"role": "user", "content": prompt_text}],
                    temperature=0.25,
                    max_tokens=2800,
                )
                txt = completion.choices[0].message.content
                if txt:
                    log.info("OpenRouter backup success using model: %s", or_model)
                    return DummyResponse(txt)
            except Exception as exc:
                OPENROUTER_ROTATOR.mark_key_rate_limited(or_idx, str(exc), 60.0)
    return None


def generate_ai_intraday_seo_pack(today_str, index_pulse, categorized, upcoming_today):
    idx_txt = ", ".join(f"{x['name']} at {x['level']} (S1: {x['support']}, R1: {x['resistance']})" for x in index_pulse)
    lc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, R2 {s['levels']['r2']})" for s in categorized.get("large_cap", []))
    mc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, R2 {s['levels']['r2']})" for s in categorized.get("mid_cap", []))
    sc_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, R2 {s['levels']['r2']})" for s in categorized.get("small_cap", []))
    pn_txt = ", ".join(f"{s['name']} ({s['price']}, {s['pChange']}%, R2 {s['levels']['r2']})" for s in categorized.get("penny", []))

    prompt = f"""
You are a SEBI-compliant Indian Technical & Market Analyst writing for 'Market Munafa' ({BLOG_BASE_URL}).
Write an original, factual Intraday Market Watchlist & Technical Pivot Report for {today_str}.
Do NOT give buy/sell calls or promise guaranteed intraday profits. Frame all numbers objectively as technical support (S1), breakout (R1), and resistance (R2) zones.

Live Market Data:
- Indices: {idx_txt or 'Nifty 50 & Bank Nifty in focus'}
- Large Cap Active Movers: {lc_txt}
- Mid Cap Active Movers: {mc_txt}
- Small Cap Active Movers: {sc_txt}
- High-Volume Micro-Cap / Penny Movers: {pn_txt}
- BSE Companies Scheduled for Results Today: {len(upcoming_today)} companies

Return ONLY a valid JSON object:
{{
  "meta_description": "140-150 char crisp SEO meta description covering Nifty 50 levels and top Large/Mid/Small Cap intraday watchlist stocks for {today_str}.",
  "seo_lead_summary": "55-70 word objective opening paragraph summarizing Nifty 50/Bank Nifty pivot zones and active Large, Mid, Small Cap & Micro-Cap stocks on {today_str}.",
  "key_highlights": [
    "Highlight 1: Nifty 50 & Bank Nifty spot, Support (S1), and Resistance (R1) levels for {today_str}.",
    "Highlight 2: Active Large Cap & Mid Cap momentum stocks with key S1/R1/R2 pivot zones.",
    "Highlight 3: Small Cap & High-Volume counters under ₹55 witnessing active trading interest.",
    "Highlight 4: Official BSE Earnings Calendar update ({len(upcoming_today)} companies scheduled today) & 15-Min ORB + VWAP context."
  ],
  "web_story_hook": [
    "Takeaway 1 on Nifty 50 & Bank Nifty intraday support and resistance levels.",
    "Takeaway 2 on top Large & Mid Cap active movers.",
    "Takeaway 3 on Small Cap & Micro-Cap volume leaders.",
    "Takeaway 4 on 15-Minute Opening Range Breakout (ORB) + VWAP discipline."
  ],
  "seo_article_sections": [
    {{
      "heading": "Nifty 50 & Bank Nifty Technical Setup and Pivot Levels ({today_str})",
      "body": "130-155 words of clear technical commentary analyzing index support/resistance, VWAP confirmation, and sector participation."
    }},
    {{
      "heading": "How Traders Read 15-Min ORB, VWAP, and Pivot Levels (S1, R1, R2)",
      "body": "130-155 words educational explanation of how traders combine 9:15-9:30 AM opening range, relative volume, and S1/R1/R2 zones while managing intraday risk."
    }}
  ],
  "faqs": [
    {{
      "q": "Which stocks are on the intraday watchlist for {today_str}?",
      "a": "Direct 2-sentence factual answer naming today's active Large Cap, Mid Cap, and Small Cap movers and noting their key S1/R1 levels."
    }},
    {{
      "q": "What are the key Nifty 50 and Bank Nifty support and resistance levels today?",
      "a": "Direct 2-sentence factual answer citing the exact spot, Support (S1), and Resistance (R1) levels."
    }},
    {{
      "q": "How many BSE companies are scheduled to announce results on {today_str}?",
      "a": "Direct factual answer stating {len(upcoming_today)} companies appear on today's BSE forthcoming results schedule."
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

    return {
        "meta_description": f"Intraday Watchlist ({today_str}): Track Nifty 50 & Bank Nifty support/resistance levels plus active Large, Mid, Small Cap & Penny stock pivot zones.",
        "seo_lead_summary": (
            f"Intraday Market Watchlist & Pivot Levels ({today_str}): Track key Support (S1), Resistance (R1), and R2 levels across "
            f"Nifty 50, Bank Nifty, and 16 active Large Cap, Mid Cap, Small Cap, and high-volume micro-cap counters alongside today's BSE earnings calendar."
        ),
        "key_highlights": [
            f"Index Pulse ({today_str}): {idx_txt or 'Nifty 50 and Bank Nifty trade near key intraday pivot zones.'}",
            f"Large & Mid Cap Active Counters: Momentum tracked in {lc_txt or 'frontline Nifty stocks'} and {mc_txt or 'active mid-caps'}.",
            f"Small Cap & Penny Watch: Active volume observed in {sc_txt or 'small-cap movers'} and {pn_txt or 'sub-₹55 counters'}.",
            f"BSE Earnings Calendar: {len(upcoming_today)} BSE-listed companies are scheduled to declare results today.",
        ],
        "web_story_hook": [
            f"Intraday Watchlist ({today_str}): 16 active stocks across Large, Mid, Small Cap & Penny segments.",
            f"Index Levels: {idx_txt or 'Track Nifty 50 & Bank Nifty S1 Support and R1 Resistance.'}",
            "Calculated S1, R1 & R2 technical pivot zones for educational tracking.",
            "Rule of Thumb: Confirm price action with 15-Min ORB and VWAP volume.",
        ],
        "seo_article_sections": [
            {
                "heading": f"Nifty 50 & Bank Nifty Technical Setup and Pivot Levels ({today_str})",
                "body": (
                    f"In today's ({today_str}) session, intraday participants monitor whether frontline indices hold above their morning "
                    f"Volume Weighted Average Price (VWAP). Holding above Resistance (R1) often reflects sustained institutional buying, "
                    f"whereas a slip below Support (S1) signals caution and potential intraday consolidation."
                ),
            },
            {
                "heading": "How Traders Read 15-Min ORB, VWAP, and Pivot Levels (S1, R1, R2)",
                "body": (
                    "The 15-Minute Opening Range Breakout (ORB) tracks the high and low formed between 9:15 AM and 9:30 AM IST. "
                    "Traders often compare this range against mathematical pivot zones (S1, R1, R2) and relative volume spikes to evaluate "
                    "momentum strength while strictly defining risk limits."
                ),
            },
        ],
        "faqs": [
            {
                "q": f"Which stocks are on the intraday watchlist for {today_str}?",
                "a": f"Active movers screened today include {lc_txt} in Large Cap and {mc_txt} in Mid Cap with defined S1 support and R1/R2 resistance levels.",
            },
            {
                "q": "What are the key Nifty 50 and Bank Nifty support and resistance levels today?",
                "a": f"Current index pulse indicates {idx_txt or 'Nifty 50 and Bank Nifty trading near key intraday pivot levels'}.",
            },
            {
                "q": f"How many BSE companies are scheduled to announce results on {today_str}?",
                "a": f"A total of {len(upcoming_today)} companies are listed on today's BSE forthcoming results calendar.",
            },
        ],
    }


# ==========================================
# 7. THEME-SYNCED 3-LANGUAGE PANELS & TABLES
# ==========================================
def _render_top_intro_panel_html(lang_code, is_default, summary_label, highlight_label, badge_title, lead_txt, high_list, hooks_list):
    disp = "block" if is_default else "none"
    hid = "" if is_default else ' hidden="hidden"'
    high_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.65;'>{html.escape(str(k))}</li>" for k in high_list if k)
    hook_li = "".join(f"<li style='margin-bottom:8px;'>{html.escape(str(h))}</li>" for h in hooks_list if h)

    return f"""
    <div class="mm-lang-sec" data-mm-lang="{lang_code}" lang="{lang_code}" style="display:{disp};"{hid}>
      <p style="font-size: 15.5px; line-height: 1.75; color: #0f172a; background: #f8fafc; padding: 14px 16px; border-radius: 10px; border: 1px solid #cbd5e1; border-left: 5px solid #2563eb; margin-bottom: 16px;">
        <strong>{html.escape(summary_label)}:</strong> {html.escape(str(lead_txt))}
      </p>
      <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-left: 5px solid #16a34a; border-radius: 10px; padding: 14px 18px; margin-bottom: 18px;">
        <h2 style="margin: 0 0 8px 0; font-size: 17.5px; color: #0f172a;">📌 {html.escape(highlight_label)}</h2>
        <ul style="margin: 0; padding-left: 18px; font-size: 14.5px; font-weight: 500;">{high_li}</ul>
      </div>
      <div style="background: linear-gradient(135deg, #1e3a8a, #2563eb); color: white; border-radius: 14px; padding: 16px 18px; margin-bottom: 20px; box-shadow: 0 4px 12px rgba(37, 99, 235, 0.2);">
        <h3 style="margin: 0 0 10px 0; font-size: 17px; border-bottom: 1px solid #93c5fd; padding-bottom: 6px; color: white;">⚡ {html.escape(badge_title)}</h3>
        <ul style="margin: 0; padding-left: 18px; font-size: 14px; font-weight: 500; line-height: 1.65;">{hook_li}</ul>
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
    <div class="mm-lang-sec" data-mm-lang="{lang_code}" lang="{lang_code}" style="display:{disp};"{hid}>
      {sec_html}
      <div style="margin: 22px 0;">
        <h2 style="font-size: 18px; color: #0f172a; margin-bottom: 12px;">❓ {html.escape(faq_label)}</h2>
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
            <td style="padding: 9px 4px; text-align: right; color: #15803d; font-weight: 700; white-space: nowrap;">{html.escape(lv['r2'])}</td>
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
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">Pivot (R1)</th>
                        <th style="padding: 8px 4px; text-align: right; white-space: nowrap;">Resistance (R2)</th>
                    </tr>
                </thead>
                <tbody>{rows}</tbody>
            </table>
        </div>
    </div>
    """


# ==========================================
# 8. SMART UNIQUE-TITLE BLOGGER PUBLISHER & TELEGRAM
# ==========================================
def _norm_title(text):
    return " ".join(re.findall(r"[a-z0-9]+", html.unescape(str(text or "")).lower()))


def is_title_similar(candidate, existing_titles):
    c_norm = _norm_title(candidate)
    c_words = set(c_norm.split())
    if not c_norm:
        return True
    for old in existing_titles:
        o_norm = _norm_title(old)
        if not o_norm:
            continue
        if c_norm == o_norm or (len(c_norm) > 25 and c_norm[:40] == o_norm[:40]):
            return True
        o_words = set(o_norm.split())
        if c_words and o_words:
            overlap = len(c_words & o_words) / max(len(c_words), len(o_words))
            if overlap >= 0.72:
                return True
    return False


def fetch_recent_blog_titles(access_token, max_results=40):
    try:
        url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts?maxResults={max_results}&fields=items(title)"
        res = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=15)
        if res.status_code == 200:
            return [item.get("title", "") for item in res.json().get("items", []) if item.get("title")]
    except Exception:
        pass
    return []


def get_session_tag():
    hr = get_ist_now().hour
    if hr < 11:
        return "Pre-Open & Morning"
    if hr < 14:
        return "Mid-Day Session"
    if hr < 16:
        return "Afternoon Breakout"
    return "Post-Market Setup"


def ensure_unique_intraday_title(proposed_title, existing_titles, top_names, today_str):
    if not is_title_similar(proposed_title, existing_titles):
        return proposed_title

    log.info("🔄 Similar title found -> generating fresh unique Intraday title...")
    session_lbl = get_session_tag()
    n_list = [str(x).strip() for x in (top_names or []) if str(x).strip()]
    s1 = n_list[0] if len(n_list) > 0 else "Nifty 50"
    s2 = n_list[1] if len(n_list) > 1 else "Bank Nifty"
    s3 = n_list[2] if len(n_list) > 2 else "Midcap Movers"

    recent_block = "\n".join(f"- {t}" for t in existing_titles[:15])
    prompt = (
        f"Write 1 completely unique, factual English intraday stock market headline (under 82 chars) "
        f"for {today_str} ({session_lbl}) featuring {s1}, {s2}, {s3} and Nifty 50 pivot levels.\n"
        f"MUST be different in wording from ALL these recent titles:\n{recent_block}\n"
        f"Return ONLY the headline, no quotes."
    )
    resp = call_ai_api(prompt)
    if resp and getattr(resp, "text", None):
        ai_t = clean_md(resp.text.replace('"', "").splitlines()[0])
        if len(ai_t) >= 20 and not is_title_similar(ai_t, existing_titles):
            return ai_t[:110]

    candidates = [
        f"Intraday Watchlist ({session_lbl}, {today_str}): {s1}, {s2} & Nifty Levels",
        f"Nifty 50 & Bank Nifty Pivot Levels ({today_str}): {s1}, {s3} in Focus",
        f"{session_lbl} Market Movers ({today_str}): {s1}, {s2}, {s3} Key S1/R1 Zones",
        f"NSE/BSE Active Stocks Radar ({today_str}): {s2}, {s3} & Large-Midcap Levels",
    ]
    for cand in candidates:
        if not is_title_similar(cand, existing_titles):
            return cand[:110]

    for num in range(2, 20):
        cand = f"Intraday Technical Watchlist — Update {num} ({today_str}): {s1}, {s2}"
        if not is_title_similar(cand, existing_titles):
            return cand[:110]
    return f"{proposed_title[:88]} ({get_ist_now().strftime('%I:%M %p')})"


def post_to_blogger_api(title, html_content, labels, meta_desc, top_names, today_str):
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        log.error("GitHub Secrets માં Blogger API Keys સેટ નથી!")
        return "", title

    clean_labels = [lb for lb in labels if lb in APPROVED_LABELS][:3] or ["INTRADAY", "MARKET NEWS"]
    clean_meta = re.sub(r"\s+", " ", html.unescape(meta_desc or "")).strip()
    if len(clean_meta) > 152:
        clean_meta = clean_meta[:149].rsplit(" ", 1)[0] + "..."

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
                existing_titles = fetch_recent_blog_titles(access_token, max_results=40)
                final_title = ensure_unique_intraday_title(title, existing_titles, top_names, today_str)

                if final_title != title:
                    html_content = html_content.replace(html.escape(title, quote=True), html.escape(final_title, quote=True))
                    html_content = html_content.replace(html.escape(title), html.escape(final_title))
                    html_content = html_content.replace(title, final_title)

                api_url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts/"
                headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
                post_data = {
                    "title": final_title[:115],
                    "content": html_content,
                    "labels": clean_labels,
                    "customMetaData": clean_meta,
                }
                post_res = requests.post(api_url, json=post_data, headers=headers, timeout=20)
                if post_res.status_code == 400 and "customMetaData" in post_res.text:
                    post_data.pop("customMetaData", None)
                    post_res = requests.post(api_url, json=post_data, headers=headers, timeout=20)

                if post_res.status_code in [200, 201]:
                    blog_url = post_res.json().get("url", "")
                    log.info("✅ Intraday પોસ્ટ લાઈવ થઈ ગઈ: %s | Title: %s | Labels: %s", blog_url, final_title, clean_labels)
                    return blog_url, final_title
                elif post_res.status_code == 429:
                    wait_s = 25 * (attempt + 1)
                    log.warning("⚠️ Blogger 429 Rate Limit. Waiting %ds...", wait_s)
                    time.sleep(wait_s)
                    continue
                else:
                    log.warning("Blogger API Error: %s", post_res.text[:250])
                    return "", final_title
            else:
                log.warning("OAuth Token Error: %s", res.text[:200])
                return "", title
        except Exception as e:
            log.warning("API Error: %s", e)
            time.sleep(10)
    return "", title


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
    display_time = ist_now.strftime("%B %d, %Y | %I:%M %p IST")

    index_pulse = get_index_morning_pulse()
    categorized = get_categorized_intraday_stocks()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()

    top_picks_names = [
        s["name"].split()[0]
        for s in (categorized["large_cap"][:1] + categorized["mid_cap"][:1] + categorized["small_cap"][:1])
    ]
    if top_picks_names:
        post_title = f"Intraday Stocks to Watch ({today_str}): {', '.join(top_picks_names)} Pivot & Nifty Levels"
    else:
        post_title = f"Intraday Stocks to Watch ({today_str}): Nifty 50 Support Resistance & Active Movers"
    post_title = post_title[:110]

    seed_val = int(hashlib.md5((today_str + post_title).encode("utf-8")).hexdigest()[:6], 16)
    uid = str(seed_val)[:6]

    movers_chart_url = generate_intraday_movers_chart(categorized, today_str)
    # Use reliable QuickChart movers chart as primary hero image if available (guarantees thumbnail never breaks on Blogger!)
    fallback_thumb = (
        f"https://image.pollinations.ai/prompt/indian%20stock%20market%20candlestick%20chart%20clean%20navy%20green%20{urllib.parse.quote(today_str)}"
        f"?width=1200&height=675&seed={seed_val}&nologo=true"
    )
    thumb_url = movers_chart_url or fallback_thumb

    log.info("Generating AI Intraday Editorial Pack...")
    ai_pack = generate_ai_intraday_seo_pack(today_str, index_pulse, categorized, upcoming_today)

    meta_desc = ai_pack.get("meta_description") or ai_pack["seo_lead_summary"]
    lead_en = ai_pack["seo_lead_summary"]
    highlights_en = ai_pack["key_highlights"]
    hooks_en = ai_pack["web_story_hook"]
    sections_en = ai_pack["seo_article_sections"]
    faqs_en = ai_pack["faqs"]

    log.info("Building clean 3-language packs (GU, EN, HI)...")
    lang_packs = build_multilang_pack(lead_en, highlights_en, hooks_en, sections_en, faqs_en)

    top_gu = _render_top_intro_panel_html("gu", True, "સારાંશ (Executive Summary)", "આજના ઇન્ટ્રાડે માર્કેટની મુખ્ય હાઇલાઇટ્સ", f"ઇન્ટ્રાડે ક્વિક હાઇલાઇટ્સ ({today_str})", lang_packs["gu"]["lead"], lang_packs["gu"]["highlights"], lang_packs["gu"]["hooks"])
    top_en = _render_top_intro_panel_html("en", False, "Executive Summary", "Key Intraday Highlights for Traders", f"Intraday Quick Takeaways ({today_str})", lang_packs["en"]["lead"], lang_packs["en"]["highlights"], lang_packs["en"]["hooks"])
    top_hi = _render_top_intro_panel_html("hi", False, "सारांश (Executive Summary)", "आज के इंट्राडे मार्केट की प्रमुख हाइलाइट्स", f"इंट्राडे मुख्य हाइलाइट्स ({today_str})", lang_packs["hi"]["lead"], lang_packs["hi"]["highlights"], lang_packs["hi"]["hooks"])

    bot_gu = _render_bottom_analysis_panel_html("gu", True, "ઇન્ટ્રાડે ટ્રેડિંગ વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)", lang_packs["gu"]["sections"], lang_packs["gu"]["faqs"])
    bot_en = _render_bottom_analysis_panel_html("en", False, f"Frequently Asked Questions (Intraday FAQs - {today_str})", lang_packs["en"]["sections"], lang_packs["en"]["faqs"])
    bot_hi = _render_bottom_analysis_panel_html("hi", False, "इंट्राडे ट्रेडिंग से जुड़े प्रश्न (FAQs)", lang_packs["hi"]["sections"], lang_packs["hi"]["faqs"])

    index_html = ""
    if index_pulse:
        idx_rows = ""
        for ip in index_pulse:
            chg_col = "#dc2626" if ip.get("diff_num", 0) < 0 else "#16a34a"
            idx_rows += f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 9px 6px; font-weight: 700; color: #0f172a; white-space: nowrap;">{html.escape(ip['name'])}</td>
                <td style="padding: 9px 6px; text-align: right; font-weight: 600; white-space: nowrap;">{html.escape(ip['level'])}</td>
                <td style="padding: 9px 6px; text-align: right; color: {chg_col}; font-weight: 600; white-space: nowrap;">{html.escape(ip['change'])}</td>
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

    large_table = build_category_table_html("🏛️ 1. Large Cap Active Movers", "High-liquidity Nifty 50 frontline counters:", categorized.get("large_cap", []), "#0f172a")
    mid_table = build_category_table_html("📈 2. Mid Cap Active Movers", "High-beta mid-cap counters:", categorized.get("mid_cap", []), "#1e3a8a")
    small_table = build_category_table_html("⚡ 3. Small Cap Active Movers", "Small-cap relative volume leaders:", categorized.get("small_cap", []), "#065f46")
    penny_table = build_category_table_html("💎 4. High-Volume Micro-Cap / Penny Stocks", "Active counters under ₹55:", categorized.get("penny", []), "#7c2d12")

    segments_html = f"""
    <h2 style="font-size: 19.5px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 24px;">
        🚀 Segment-Wise Intraday Watchlist (Large, Mid, Small Cap &amp; Penny)
    </h2>
    {large_table}
    {mid_table}
    {small_table}
    {penny_table}
    """

    anticipated_html = ""
    if anticipated:
        cards = ""
        for idx, item in enumerate(anticipated, 1):
            cards += f"""
            <div style="background: #f8fafc; border-left: 4px solid #2563eb; border-radius: 8px; padding: 12px 14px; margin-bottom: 12px;">
                <h3 style="margin: 0 0 4px 0; font-size: 16px; color: #1e3a8a;">{idx}. {html.escape(item['name'])} — Market Catalyst</h3>
                <p style="margin: 0; font-size: 14px; color: #334155;">{html.escape(item['reason'])}</p>
            </div>
            """
        anticipated_html = f"""
        <h2 style="font-size: 19px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 24px;">
            🎯 Stocks in News &amp; Earnings Watchlist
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
            📰 Official BSE Corporate Filings &amp; Announcements
        </h2>
        {ann_cards}
        """

    if upcoming_today:
        li_tags = "".join(f"<li style='margin-bottom:4px;'>{html.escape(c)}</li>" for c in upcoming_today[:35])
        upcoming_list_block = (
            f"<p style='font-size:14.5px;color:#334155;'>A total of <strong>{len(upcoming_today)} BSE-listed companies</strong> are scheduled to declare their quarterly results today:</p>"
            f"<ol style='line-height:1.7;column-count:2;column-gap:18px;font-size:13.5px;color:#1e293b;margin-bottom:14px;'>{li_tags}</ol>"
        )
        cal_heading = f"📅 BSE Earnings Calendar: {len(upcoming_today)} Companies Today ({today_str})"
    else:
        upcoming_list_block = (
            f"<p style='font-size:14.5px;color:#334155;margin-bottom:12px;'>"
            f"Verify live board meetings and quarterly earnings announcements for <strong>{today_str}</strong> on the official BSE portal below:"
            f"</p>"
        )
        cal_heading = f"📅 Official BSE Forthcoming Results Calendar ({today_str})"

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

    faq_schema_list = [
        {"@type": "Question", "name": clean_md(f["q"]), "acceptedAnswer": {"@type": "Answer", "text": clean_md(f["a"])}}
        for f in faqs_en
    ]
    schema_json = json.dumps(
        [
            {
                "@context": "https://schema.org",
                "@type": "NewsArticle",
                "headline": post_title,
                "description": clean_md(meta_desc)[:160],
                "image": [thumb_url],
                "datePublished": iso_date,
                "dateModified": iso_date,
                "author": {"@type": "Organization", "name": "Market Munafa", "url": BLOG_BASE_URL},
                "publisher": {"@type": "Organization", "name": "Market Munafa", "url": BLOG_BASE_URL},
            },
            {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
        ],
        ensure_ascii=False,
    )

    # Feature image placed BEFORE <!--more--> so Blogger ALWAYS displays a crisp thumbnail (never default 'B')
    b_html = f"""
    <article id="mm-post-{uid}" style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 760px; margin: 0 auto; color: #1e293b; line-height: 1.7; box-sizing: border-box;">
        <style>
          #mm-post-{uid} .mm-langbar {{
            display: flex; flex-wrap: wrap; gap: 7px; align-items: center;
            background: #eff6ff; padding: 10px 12px; border-radius: 10px;
            border: 1px solid #bfdbfe; margin-bottom: 16px;
          }}
          #mm-post-{uid} .mm-lbtn {{
            cursor: pointer; padding: 6px 14px; border-radius: 20px; font-size: 13.5px; font-weight: 700;
            background: #ffffff; color: #1e3a8a; border: 1px solid #93c5fd; transition: 0.2s;
          }}
          #mm-post-{uid} .mm-lbtn.active, #mm-post-{uid} .mm-lbtn:hover {{
            background: #1d4ed8; color: #ffffff; border-color: #1e40af;
          }}
        </style>

        <div style="font-size: 12.5px; color: #64748b; margin-bottom: 12px; font-weight: 600;">
            📅 Published on: <time datetime="{iso_date}">{display_time}</time> | By Market Munafa Research Desk
        </div>

        <figure style="text-align:center; margin: 0 0 18px 0;">
            <img src="{thumb_url}" alt="{html.escape(post_title, quote=True)}" width="720" height="380" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; border:1px solid #e2e8f0;" />
            <figcaption style="font-size: 12px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | Market Munafa</figcaption>
        </figure>

        <div class="mm-langbar">
            <span style="font-size: 13px; font-weight: 700; color: #1e3a8a; margin-right: 4px;">🌐 ભાષા / Language:</span>
            <button type="button" class="mm-lbtn active" onclick="mmSwitchIntraLang('{uid}','gu',this)">ગુજરાતી</button>
            <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','en',this)">English</button>
            <button type="button" class="mm-lbtn" onclick="mmSwitchIntraLang('{uid}','hi',this)">हिन्दी</button>
        </div>

        <!-- STEP 1: INTRO SUMMARY & HIGHLIGHTS -->
        {top_gu}
        {top_en}
        {top_hi}

        <!--more-->

        <!-- STEP 2: NIFTY PULSE, 4 SEGMENT TABLES & BSE CALENDAR -->
        {index_html}
        {segments_html}
        {anticipated_html}
        {ann_html}
        {upcoming_html}

        <!-- STEP 3: DETAILED STRATEGY & FAQs -->
        {bot_gu}
        {bot_en}
        {bot_hi}

        <!-- CLEAN INTERNAL LINKS (STRICT 8 APPROVED CATEGORIES) -->
        <div style="background: #eff6ff; border: 1px dashed #60a5fa; border-radius: 10px; padding: 14px 16px; margin: 22px 0; font-size: 14px; color: #1e3a8a;">
            <strong>🔗 Explore More on Market Munafa:</strong>
            <ul style="margin: 8px 0 0 0; padding-left: 18px; line-height: 1.8;">
                <li><a href="{BLOG_BASE_URL}/search/label/INTRADAY" style="color:#1d4ed8; font-weight:600; text-decoration:none;">⚡ Daily Intraday Watchlist &amp; Nifty Pivot Levels</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/STOCKS%20RESULT" style="color:#1d4ed8; font-weight:600; text-decoration:none;">📊 Latest Quarterly Stocks Results Analysis</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/TOP%2010%20STOCKS" style="color:#1d4ed8; font-weight:600; text-decoration:none;">🏆 Top 10 Stocks to Watch</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/DEBT%20FREE%2010%20STOCKS" style="color:#1d4ed8; font-weight:600; text-decoration:none;">💎 Debt-Free 10 Stocks</a></li>
            </ul>
        </div>

        <script type="application/ld+json">{schema_json}</script>
        <script>
          function mmSwitchIntraLang(uid, code, btn) {{
            var root = document.getElementById("mm-post-" + uid);
            if (!root) return;
            root.querySelectorAll(".mm-lang-sec").forEach(function(sec) {{
              var match = sec.getAttribute("data-mm-lang") === code;
              sec.style.display = match ? "block" : "none";
              sec.hidden = !match;
            }});
            root.querySelectorAll(".mm-lbtn").forEach(function(b) {{ b.classList.remove("active"); }});
            if (btn) btn.classList.add("active");
          }}
        </script>

        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;" />
        <p style="font-size: 12px; color: #64748b; line-height: 1.6;">
            <strong>Disclaimer:</strong> This intraday watchlist on Market Munafa is prepared using publicly available price-volume data and BSE filings for educational purposes only. Calculated Support (S1), Pivot (R1), and Resistance (R2) levels are mathematical estimates and not buy/sell recommendations. We are not SEBI-registered investment advisors.
        </p>
    </article>
    """

    labels_to_post = ["INTRADAY", "MARKET NEWS"]
    if upcoming_today:
        labels_to_post.append("STOCKS RESULT")

    blog_url, final_title = post_to_blogger_api(
        post_title,
        b_html,
        labels=labels_to_post,
        meta_desc=meta_desc,
        top_names=top_picks_names,
        today_str=today_str,
    )

    # Telegram Alert
    t_msg = f"🔔 <b>{html.escape(final_title)}</b>\n━━━━━━━━━━━━━━━━━━━━\n\n"
    if index_pulse:
        t_msg += "📊 <b>નિફ્ટી અને બેંક નિફ્ટી સપોર્ટ-રેઝિસ્ટન્સ:</b>\n"
        for idx_p in index_pulse:
            t_msg += (
                f"• <b>{html.escape(idx_p['name'])}</b>: {html.escape(idx_p['level'])} ({html.escape(idx_p['change'])})\n"
                f"  Support: <code>{html.escape(idx_p['support'])}</code> | Resistance: <code>{html.escape(idx_p['resistance'])}</code>\n"
            )
        t_msg += "\n"

    tg_sections = [
        ("🏛️ ૧. લાર્જ કેપ શેર (Large Cap):", categorized.get("large_cap", [])),
        ("📈 ૨. મિડ કેપ શેર (Mid Cap):", categorized.get("mid_cap", [])),
        ("⚡ ૩. સ્મોલ કેપ શેર (Small Cap):", categorized.get("small_cap", [])),
        ("💎 ૪. હાઈ-વોલ્યુમ પેની સ્ટોક્સ:", categorized.get("penny", [])),
    ]
    for sec_heading, sec_stocks in tg_sections:
        if sec_stocks:
            t_msg += f"<b>{sec_heading}</b>\n"
            for s in sec_stocks[:4]:
                sign = "+" if not str(s["pChange"]).startswith("-") else ""
                lv = s["levels"]
                t_msg += (
                    f"👉 <b>{html.escape(clean_md(s['name']))}</b> | ભાવ: {html.escape(s['price'])} ({sign}{html.escape(s['pChange'])}%)\n"
                    f"   📊 S1: <code>{html.escape(lv['support'])}</code> | R1: <code>{html.escape(lv['resistance'])}</code> | R2: <code>{html.escape(lv['r2'])}</code>\n"
                )
            t_msg += "\n"

    if upcoming_today:
        t_msg += f"📅 <b>આજે રિઝલ્ટ જાહેર કરનારી કુલ {len(upcoming_today)} કંપનીઓ:</b> {', '.join(html.escape(x) for x in upcoming_today[:6])} વગેરે.\n\n"

    if blog_url:
        t_msg += f"🌐 <a href=\"{html.escape(blog_url, quote=True)}\"><b>ગુજરાતી, English અને હિન્દીમાં સંપૂર્ણ ઇન્ટ્રાડે રિપોર્ટ બ્લોગ પર વાંચો</b></a>\n\n"

    t_msg += "✅ <b>Market Munafa</b>"
    send_telegram_message(t_msg, chart_url=movers_chart_url)


if __name__ == "__main__":
    run_intraday_bot()
