import os
import time
import re
import json
import html
import hashlib
import requests
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from curl_cffi import requests as c_requests
from deep_translator import GoogleTranslator

# --- Blogger API Credentials ---
CLIENT_ID = (os.environ.get("CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
CLIENT_SECRET = (os.environ.get("CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
REFRESH_TOKEN = (os.environ.get("REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN") or "").strip()
BLOG_ID = os.environ.get("BLOG_ID", "6996150531679127159").strip()
BLOG_BASE_URL = os.environ.get("BLOG_BASE_URL", "https://marketmunafa.blogspot.com").rstrip("/")

# --- Telegram Credentials ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "9086072964:AAEUyn-GAyJLdsYR4YS5l6Xy6HJsOOoA8HM").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "430834857").strip()

# --- Official BSE Forthcoming Results Link ---
BSE_FORTH_RESULTS_URL = "https://www.bseindia.com/corporates/forth_results"

BSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, text/html, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}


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
        res = requests.get(url, timeout=10)
        if res.status_code == 200:
            data = res.json()
            translated = "".join([part[0] for part in data[0] if part[0]])
            if translated:
                return clean_md(translated)
    except Exception:
        pass
    try:
        return clean_md(GoogleTranslator(source=src_lang, target=dest_lang).translate(clean_t))
    except Exception:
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
    """Rights Entitlement (-RE), ETF કે સ્પામ ટીકરને બાકાત રાખે છે."""
    if not name:
        return False
    n_up = name.strip().upper()
    if n_up.endswith("-RE") or " - RE" in n_up or n_up.endswith(" RE") or "ETF" in n_up or "LIQUID" in n_up:
        return False
    return True


# ---------------- 0. LIVE NIFTY 50 & BANK NIFTY PULSE ----------------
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


# ---------------- 1. 4-CATEGORY STOCK FETCHER (LARGE, MID, SMALL, PENNY) ----------------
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
    """
    લાર્જ કેપ, મિડ કેપ, સ્મોલ કેપ અને પેની સ્ટોક્સ — ચારેય કેટેગરીના શેર્સ અલગ-અલગ તારવે છે.
    """
    categories = {
        "large_cap": [],
        "mid_cap": [],
        "small_cap": [],
        "penny": [],
    }

    # Step A: BSE API પરથી ગેઇનર્સ મેળવીને ભાવ અને ગ્રુપ પ્રમાણે વર્ગીકૃત કરો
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
        print(f"BSE Gainers Segment Warning: {e}")

    # Step B: ચારેય કેટેગરીમાં 4-4 શેર્સ પૂરા કરવા માટે Yahoo Finance Live ડેટા ઉમેરો
    categories["large_cap"] = fetch_yf_category_movers(LARGE_CAP_WATCHLIST, max_count=4)
    categories["mid_cap"] = fetch_yf_category_movers(MID_CAP_WATCHLIST, max_count=4)

    if len(categories["small_cap"]) < 4:
        need = 4 - len(categories["small_cap"])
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

    print(
        f"✅ Categorized Stocks -> Large: {len(categories['large_cap'])}, "
        f"Mid: {len(categories['mid_cap'])}, Small: {len(categories['small_cap'])}, Penny: {len(categories['penny'])}"
    )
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


# ---------------- 2. CORPORATE ANNOUNCEMENTS (WITH GOOGLE NEWS RSS BACKUP) ----------------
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
        print(f"Google News RSS Warning: {e}")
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
            for item in data.get("Table", [])[:10]:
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
        print(f"BSE JSON Announcements Warning: {e}")

    # Backup: જો GitHub Actions પરથી BSE XML ટાઇમઆઉટ થાય તો Google News RSS પરથી કોર્પોરેટ ઓર્ડર ફેચ કરો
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

    print(f"✅ Announcements fetched: {len(announcements)}")
    return announcements


# ---------------- 3. UPCOMING RESULTS (WITH DIRECT LINK FALLBACK) ----------------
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
            print(f"BSE ForthResults Warning: {e}")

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

    print(f"✅ Upcoming Results today: {len(upcoming_today)} | Anticipated Buzz: {len(anticipated_stocks)}")
    return upcoming_today, anticipated_stocks


# ---------------- 4. BLOGGER & TELEGRAM PUBLISHING ----------------
def post_to_blogger_api(title, html_content):
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        print("❌ Error: GitHub Secrets માં Blogger API Keys સેટ નથી!")
        return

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
                    print(f"✅ Intraday પોસ્ટ લાઈવ થઈ ગઈ: {post_res.json().get('url', '')}")
                    return
                elif post_res.status_code == 429:
                    wait_s = 25 * (attempt + 1)
                    print(f"⚠️ Blogger 429 Rate Limit. Waiting {wait_s}s...")
                    time.sleep(wait_s)
                    continue
                else:
                    print(f"❌ Blogger API Error: {post_res.text}")
                    return
            else:
                print(f"❌ OAuth Token Error: {res.text}")
                return
        except Exception as e:
            print(f"❌ API Error: {e}")
            time.sleep(10)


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
            "disable_web_page_preview": True,
        }
        try:
            res = requests.post(url, data=payload, timeout=15)
            if res.status_code != 200:
                payload.pop("parse_mode", None)
                requests.post(url, data=payload, timeout=15)
            time.sleep(1)
        except Exception as e:
            print(f"❌ Telegram Error: {e}")
    print("✅ Telegram Intraday મેસેજ મોકલાઈ ગયો!")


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
            <td style="padding: 10px 6px; font-weight: 700; color: #0f172a;">{html.escape(s['name'])}</td>
            <td style="padding: 10px 6px; text-align: right; font-weight: 600;">{html.escape(s['price'])}</td>
            <td style="padding: 10px 6px; text-align: right; font-weight: 700; color: {col};">{sign}{html.escape(s['pChange'])}%</td>
            <td style="padding: 10px 6px; text-align: right; color: #dc2626;">{html.escape(lv['support'])}</td>
            <td style="padding: 10px 6px; text-align: right; color: #1d4ed8; font-weight: 600;">{html.escape(lv['resistance'])}</td>
            <td style="padding: 10px 6px; text-align: right; color: #15803d; font-weight: 700;">{html.escape(lv['target'])}</td>
        </tr>
        """
    return f"""
    <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 16px; margin-bottom: 22px; overflow-x: auto; box-shadow: 0 2px 10px rgba(0,0,0,0.03);">
        <h3 style="margin: 0 0 6px 0; font-size: 18px; color: {badge_color};">{cat_title}</h3>
        <p style="margin: 0 0 12px 0; font-size: 14px; color: #475569;">{cat_desc}</p>
        <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
            <thead>
                <tr style="background: #f8fafc; border-bottom: 2px solid #e2e8f0; color: #475569;">
                    <th style="padding: 9px 6px; text-align: left;">Stock Name</th>
                    <th style="padding: 9px 6px; text-align: right;">CMP</th>
                    <th style="padding: 9px 6px; text-align: right;">% Move</th>
                    <th style="padding: 9px 6px; text-align: right;">Support (S1)</th>
                    <th style="padding: 9px 6px; text-align: right;">Breakout (R1)</th>
                    <th style="padding: 9px 6px; text-align: right;">Target (R2)</th>
                </tr>
            </thead>
            <tbody>{rows}</tbody>
        </table>
    </div>
    """


# ---------------- 5. MAIN RUNNER ----------------
def run_intraday_bot():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    iso_date = ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    index_pulse = get_index_morning_pulse()
    categorized = get_categorized_intraday_stocks()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()

    # SEO Title featuring top stocks across categories
    top_picks_names = [
        s["name"].split()[0]
        for s in (categorized["large_cap"][:1] + categorized["mid_cap"][:1] + categorized["small_cap"][:1])
    ]
    if top_picks_names:
        post_title = f"{', '.join(top_picks_names)} in Focus: Large, Mid, Small Cap & Penny Intraday Picks ({today_str})"
    else:
        post_title = f"Intraday Stocks to Watch ({today_str}): Large Cap, Mid Cap, Small Cap & Penny Breakouts"
    post_title = post_title[:108]

    seed_val = int(hashlib.md5((today_str + post_title).encode("utf-8")).hexdigest()[:6], 16)
    image_prompt = f"modern 3d indian stock market trading screen candlestick breakout green arrows financial analytics {today_str}"
    thumb_url = (
        f"https://image.pollinations.ai/prompt/{urllib.parse.quote(image_prompt)}"
        f"?width=1200&height=675&seed={seed_val}&nologo=true"
    )

    movers_chart_url = generate_intraday_movers_chart(categorized, today_str)

    lead_summary_en = (
        f"MarketMunafa Morning Intraday Research ({today_str}): Explore segment-wise intraday breakout setups across "
        f"Large Cap, Mid Cap, Small Cap, and Penny Stocks with calculated Support (S1), Resistance (R1), and Target (R2) "
        f"levels, alongside live BSE corporate order announcements and the official BSE Forthcoming Results schedule."
    )

    # ---------------- TELEGRAM MESSAGE (GUJARATI - 4 CATEGORIES + DIRECT BSE LINK) ----------------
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

    if anticipated:
        t_msg += "🎯 <b>ઇન્ટ્રાડે સ્પેશિયલ: રિઝલ્ટ અને માર્કેટ બઝ:</b>\n"
        for item in anticipated[:3]:
            t_msg += f"🔥 <b>{html.escape(item['name'])}</b>: {html.escape(item['reason_gu'])}\n\n"

    if announcements:
        t_msg += "📰 <b>લેટેસ્ટ કોર્પોરેટ જાહેરાતો (Order / Filing):</b>\n"
        for a in announcements[:3]:
            t_msg += f"🏢 <b>{html.escape(a['company'])}</b>: {html.escape(a['heading_gu'])}\n\n"

    # BSE Results Calendar Section in Telegram (Never shows 0 awkwardly; always gives direct link!)
    t_msg += "📅 <b>આજે રિઝલ્ટ જાહેર કરનારી કંપનીઓ (BSE Calendar):</b>\n"
    if upcoming_today:
        t_msg += f"• આજે કુલ <b>{len(upcoming_today)} કંપનીઓ</b> તેમના પરિણામ જાહેર કરશે ({', '.join(html.escape(x) for x in upcoming_today[:6])} વગેરે).\n"
    t_msg += f"🔗 <a href=\"{BSE_FORTH_RESULTS_URL}\"><b>આજનું સંપૂર્ણ BSE રિઝલ્ટ લિસ્ટ અહીં ક્લિક કરીને લાઈવ જુઓ</b></a>\n\n"

    t_msg += "🎯 <b>ઇન્ટ્રાડે 9:15 AM ORB સ્ટ્રેટેજી:</b>\n"
    t_msg += "પ્રથમ ૧૫ મિનિટની કેન્ડલનો High ઊંચા વોલ્યુમ સાથે બ્રેક થાય અને ભાવ VWAP ની ઉપર ટકે તો જ એન્ટ્રી લેવી.\n\n"
    t_msg += "✅ <b>MarketMunafa - સ્માર્ટ મની ટ્રેડિંગ</b>"

    # ---------------- BLOGGER HTML (4 SEPARATE TABLES + DIRECT BSE LINK) ----------------
    index_html = ""
    if index_pulse:
        idx_rows = ""
        for ip in index_pulse:
            idx_rows += f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 10px 8px; font-weight: 700; color: #0f172a;">{html.escape(ip['name'])}</td>
                <td style="padding: 10px 8px; text-align: right; font-weight: 600;">{html.escape(ip['level'])}</td>
                <td style="padding: 10px 8px; text-align: right; color: #16a34a; font-weight: 600;">{html.escape(ip['change'])}</td>
                <td style="padding: 10px 8px; text-align: right; color: #dc2626; font-weight: 600;">{html.escape(ip['support'])}</td>
                <td style="padding: 10px 8px; text-align: right; color: #2563eb; font-weight: 600;">{html.escape(ip['resistance'])}</td>
            </tr>
            """
        index_html = f"""
        <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 16px; margin-bottom: 24px; overflow-x: auto;">
            <h2 style="margin: 0 0 12px 0; font-size: 19px; color: #0f172a;">📊 Nifty 50 &amp; Bank Nifty Intraday Key Levels ({today_str})</h2>
            <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
                <thead>
                    <tr style="background: #f8fafc; border-bottom: 2px solid #e2e8f0; color: #475569;">
                        <th style="padding: 10px 8px; text-align: left;">Index</th>
                        <th style="padding: 10px 8px; text-align: right;">Spot Level</th>
                        <th style="padding: 10px 8px; text-align: right;">Change</th>
                        <th style="padding: 10px 8px; text-align: right;">Key Support (S1)</th>
                        <th style="padding: 10px 8px; text-align: right;">Resistance (R1)</th>
                    </tr>
                </thead>
                <tbody>{idx_rows}</tbody>
            </table>
        </div>
        """

    large_table = build_category_table_html(
        "🏛️ 1. Large Cap Shares (Blue-Chip Intraday Setups)",
        "High-liquidity Nifty 50 & Sensex leaders showing institutional accumulation and low-slippage intraday setups:",
        categorized.get("large_cap", []),
        badge_color="#0f172a",
    )
    mid_table = build_category_table_html(
        "📈 2. Mid Cap Shares (High-Momentum Swing & Intraday Picks)",
        "Mid-cap counters witnessing strong FII/DII volume expansion and sector tailwinds today:",
        categorized.get("mid_cap", []),
        badge_color="#1e3a8a",
    )
    small_table = build_category_table_html(
        "⚡ 3. Small Cap Shares (Breakout & Order-Flow Watchlist)",
        "High-beta small-cap stocks breaking out of consolidation ranges with strong opening volume:",
        categorized.get("small_cap", []),
        badge_color="#065f46",
    )
    penny_table = build_category_table_html(
        "💎 4. Penny Stocks (Under ₹50 High-Volume Momentum Watch)",
        "Low-priced micro/penny counters showing unusual volume spikes (Trade with strict stop-loss discipline):",
        categorized.get("penny", []),
        badge_color="#7c2d12",
    )

    chart_block = (
        f'<figure style="margin: 20px 0 26px 0; text-align: center;">'
        f'<img src="{movers_chart_url}" alt="Top Intraday Stocks Momentum Chart {today_str}" width="720" height="380" loading="lazy" style="max-width: 100%; height: auto; border-radius: 10px; border: 1px solid #e2e8f0;" />'
        f'<figcaption style="font-size: 12px; color: #64748b; margin-top: 6px;">Segment-Wise Intraday Momentum Leaders (%) | MarketMunafa</figcaption>'
        f'</figure>'
        if movers_chart_url else ""
    )

    segments_html = f"""
    <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
        🚀 Segment-Wise Intraday Breakout Stocks (Large Cap, Mid Cap, Small Cap &amp; Penny)
    </h2>
    <p style="color: #334155; font-size: 15px;">
        To help traders match stocks to their risk profile, our quantitative screener categorizes today's top movers into four distinct market-cap segments with calculated <strong>Support (S1)</strong>, <strong>Breakout (R1)</strong>, and <strong>Upside Target (R2)</strong> levels:
    </p>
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
            <div style="background: #f8fafc; border-left: 4px solid #2563eb; border-radius: 8px; padding: 14px 16px; margin-bottom: 14px;">
                <h3 style="margin: 0 0 6px 0; font-size: 17px; color: #1e3a8a;">{idx}. {html.escape(item['name'])} — Intraday Catalyst</h3>
                <p style="margin: 0 0 6px 0; font-size: 15px; color: #334155;">{html.escape(item['reason'])}</p>
                <p style="margin: 0; font-size: 13px; color: #065f46;">
                    <strong>Trading View:</strong> Wait for a 15-minute Opening Range Breakout (ORB) above VWAP before taking fresh positions.
                </p>
            </div>
            """
        anticipated_html = f"""
        <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
            🎯 Stocks in News &amp; Earnings Anticipation Watchlist
        </h2>
        {cards}
        """

    ann_html = ""
    if announcements:
        ann_cards = ""
        for a in announcements:
            ann_cards += f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; margin-bottom: 12px;">
                <h3 style="margin: 0 0 6px 0; font-size: 16px; color: #0f172a;">🏢 {html.escape(a['company'])}</h3>
                <p style="margin: 0; font-size: 14px; color: #475569;"><strong>Corporate Update:</strong> {html.escape(a['heading'])}</p>
            </div>
            """
        ann_html = f"""
        <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
            📰 Official Corporate Filings &amp; Order Wins
        </h2>
        {ann_cards}
        """

    # BSE Earnings Calendar HTML (Never prints "0 Companies"; always shows direct link button!)
    if upcoming_today:
        li_tags = "".join(f"<li style='margin-bottom:4px;'>{html.escape(c)}</li>" for c in upcoming_today[:35])
        upcoming_list_block = (
            f"<p style='font-size:15px;color:#334155;'>A total of <strong>{len(upcoming_today)} BSE-listed companies</strong> are scheduled to consider and approve their quarterly financial results today:</p>"
            f"<ol style='line-height:1.75;column-count:2;column-gap:20px;font-size:14px;color:#1e293b;margin-bottom:16px;'>{li_tags}</ol>"
        )
        cal_heading = f"📅 BSE Earnings Calendar: {len(upcoming_today)} Companies Declaring Results Today ({today_str})"
    else:
        upcoming_list_block = (
            f"<p style='font-size:15px;color:#334155;margin-bottom:14px;'>"
            f"Traders tracking quarterly earnings reactions and board meeting outcomes for <strong>{today_str}</strong> can access the live, real-time company schedule directly on the official BSE Forthcoming Results portal below:"
            f"</p>"
        )
        cal_heading = f"📅 Official BSE Forthcoming Results &amp; Board Meeting Calendar ({today_str})"

    upcoming_html = f"""
    <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 14px; padding: 18px; margin-top: 28px;">
        <h2 style="margin: 0 0 10px 0; font-size: 20px; color: #0f172a;">{cal_heading}</h2>
        {upcoming_list_block}
        <p style="margin: 10px 0 0 0;">
            <a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" style="display: inline-block; background: #1d4ed8; color: #ffffff; font-weight: 600; font-size: 14px; padding: 10px 18px; border-radius: 8px; text-decoration: none;">
                🔗 View Live BSE Forthcoming Results Schedule ({today_str})
            </a>
        </p>
    </div>
    """

    strategy_html = """
    <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 14px; padding: 20px; margin: 28px 0;">
        <h2 style="margin: 0 0 12px 0; font-size: 19px; color: #1e3a8a;">📘 MarketMunafa Quantitative Intraday Trading Rules (ORB + VWAP Setup)</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 14px; color: #334155; line-height: 1.75;">
            <li><strong>15-Minute Opening Range Breakout (ORB):</strong> Mark the high and low of the first 15-minute candle (9:15 AM to 9:30 AM). Enter long only when price breaks above the 15-minute high with strong volume.</li>
            <li><strong>VWAP Trend Filter:</strong> For bullish setups across Large, Mid, or Small Cap stocks, price must sustain above the Volume Weighted Average Price (VWAP) line on a 5-minute chart.</li>
            <li><strong>Penny Stock Discipline:</strong> In Penny Stocks (under ₹50), avoid chasing upper-circuit traps and strictly maintain a tight stop-loss at Support (S1).</li>
        </ul>
    </div>
    """

    l_top = categorized["large_cap"][0]["name"] if categorized["large_cap"] else "Nifty heavyweights"
    m_top = categorized["mid_cap"][0]["name"] if categorized["mid_cap"] else "Mid-cap leaders"
    s_top = categorized["small_cap"][0]["name"] if categorized["small_cap"] else "Small-cap breakouts"
    p_top = categorized["penny"][0]["name"] if categorized["penny"] else "active low-priced stocks"

    faqs_data = [
        {
            "q": f"Which are the top Large Cap and Mid Cap intraday stocks to watch today ({today_str})?",
            "a": f"In today's quantitative screening, {l_top} leads the Large Cap watchlist while {m_top} tops the Mid Cap momentum table.",
        },
        {
            "q": f"Which Small Cap and Penny Stocks are showing intraday volume breakouts on {today_str}?",
            "a": f"Among high-beta segments, {s_top} is in focus in the Small Cap category and {p_top} is witnessing active volume in the Penny Stocks watchlist.",
        },
        {
            "q": "Where can I check the official BSE Forthcoming Financial Results calendar for today?",
            "a": f"You can verify the complete list of companies declaring financial results today on the official BSE Forthcoming Results portal ({BSE_FORTH_RESULTS_URL}).",
        },
    ]

    faq_html = ""
    faq_schema_list = []
    for f in faqs_data:
        faq_html += f"""
        <details style="background:#ffffff; border:1px solid #e2e8f0; border-radius:8px; padding:12px 16px; margin-bottom:10px;">
            <summary style="font-weight:600; color:#0f172a; cursor:pointer; font-size:15px;">{html.escape(f['q'])}</summary>
            <p style="margin:10px 0 0 0; color:#334155; font-size:14px;">{html.escape(f['a'])}</p>
        </details>
        """
        faq_schema_list.append({
            "@type": "Question",
            "name": f["q"],
            "acceptedAnswer": {"@type": "Answer", "text": f["a"]},
        })

    schema_json = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": post_title,
            "description": lead_summary_en,
            "image": [thumb_url],
            "datePublished": iso_date,
            "dateModified": iso_date,
            "author": [{"@type": "Organization", "name": "MarketMunafa Equity Research Desk", "url": BLOG_BASE_URL}],
            "publisher": {"@type": "Organization", "name": "MarketMunafa", "url": BLOG_BASE_URL},
        },
        {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": faq_schema_list,
        },
    ])

    b_html = f"""
    <article class="market-update-post" style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 740px; margin: 0 auto; color: #1e293b; line-height: 1.7;">
        <p style="font-size: 16px; color: #0f172a; background: #f8fafc; padding: 14px 18px; border-radius: 10px; border-left: 4px solid #16a34a; margin-bottom: 16px;">
            <strong>Executive Summary:</strong> {html.escape(lead_summary_en)}
        </p>

        <div style="font-size: 13px; color: #64748b; margin-bottom: 14px;">
            <span><strong>By MarketMunafa Equity Research Desk</strong></span> | 
            <time datetime="{iso_date}">Published: {today_str} (Morning Session IST)</time>
        </div>

        <figure style="text-align:center; margin: 0 0 22px 0;">
            <img src="{thumb_url}" alt="{html.escape(post_title)}" width="1200" height="675" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; aspect-ratio: 16/9; object-fit: cover;" />
            <figcaption style="font-size: 13px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | MarketMunafa</figcaption>
        </figure>
        <!--more-->

        {index_html}
        {segments_html}
        {anticipated_html}
        {ann_html}
        {upcoming_html}
        {strategy_html}

        <div style="margin: 26px 0;">
            <h2 style="font-size: 19px; color: #0f172a; margin-bottom: 12px;">❓ Frequently Asked Questions (FAQs)</h2>
            {faq_html}
        </div>

        <div style="background: #f8fafc; border: 1px dashed #60a5fa; border-radius: 10px; padding: 14px 18px; margin: 22px 0; font-size: 14px;">
            <strong style="color: #1e3a8a;">🔗 Explore More on MarketMunafa:</strong>
            <ul style="margin: 8px 0 0 0; padding-left: 18px; line-height: 1.8;">
                <li><a href="{BLOG_BASE_URL}/search/label/INTRADAY" style="color:#1d4ed8; font-weight:600; text-decoration:none;">📈 Daily Morning Intraday Stock Setups &amp; Pivot Levels</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/STOCK%20RESULT" style="color:#1d4ed8; font-weight:600; text-decoration:none;">📊 Latest Q2 &amp; Quarterly Consolidated Stock Results</a></li>
                <li><a href="{BLOG_BASE_URL}/search/label/SHARE%20ORDER" style="color:#1d4ed8; font-weight:600; text-decoration:none;">🏆 Corporate Order Wins &amp; Contract Announcements</a></li>
            </ul>
        </div>

        <script type="application/ld+json">{schema_json}</script>

        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;" />
        <p style="font-size: 12px; color: #64748b; line-height: 1.6;">
            <strong>Disclaimer:</strong> This segment-wise intraday analysis and technical level report is originally authored by the MarketMunafa Equity Research Desk for educational and informational purposes only. Intraday trading and penny stocks involve substantial risk of capital loss. We are not SEBI-registered investment advisors.
        </p>
    </article>
    """

    send_telegram_message(t_msg, chart_url=movers_chart_url)
    post_to_blogger_api(post_title, b_html)


if __name__ == "__main__":
    run_intraday_bot()
