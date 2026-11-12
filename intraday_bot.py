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
from bs4 import BeautifulSoup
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
        return {"support": f"₹{p * 0.975:,.2f}", "resistance": f"₹{p * 1.020:,.2f}", "target": f"₹{p * 1.045:,.2f}"}
    return {"support": f"₹{p * 0.985:,.2f}", "resistance": f"₹{p * 1.012:,.2f}", "target": f"₹{p * 1.026:,.2f}"}


def is_valid_equity_name(name):
    if not name:
        return False
    n_up = name.strip().upper()
    if n_up.endswith("-RE") or " - RE" in n_up or n_up.endswith(" RE") or "ETF" in n_up or "LIQUID" in n_up:
        return False
    return True


# ---------------- 0. LIVE NIFTY & BANK NIFTY PULSE ----------------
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


# ---------------- 1. 4-CATEGORY STOCK FETCHER ----------------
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
                    "name": name, "price_num": price_num, "price": f"₹{price_num:,.2f}",
                    "change": change, "pChange": f"{p_change_val:.2f}", "pct_num": p_change_val,
                    "levels": calculate_intraday_levels(price_num),
                }
                if price_num <= 55 and len(categories["penny"]) < 4:
                    categories["penny"].append(stock_obj)
                elif price_num > 55 and len(categories["small_cap"]) < 4:
                    categories["small_cap"].append(stock_obj)
    except Exception as e:
        print(f"BSE Gainers Warning: {e}")

    categories["large_cap"] = fetch_yf_category_movers(LARGE_CAP_WATCHLIST, max_count=4)
    categories["mid_cap"] = fetch_yf_category_movers(MID_CAP_WATCHLIST, max_count=4)

    if len(categories["small_cap"]) < 4:
        ex = {s["name"].lower() for s in categories["small_cap"]}
        for s in fetch_yf_category_movers(SMALL_CAP_WATCHLIST, max_count=6):
            if s["name"].lower() not in ex:
                categories["small_cap"].append(s)
                if len(categories["small_cap"]) >= 4:
                    break
    if len(categories["penny"]) < 4:
        ex = {s["name"].lower() for s in categories["penny"]}
        for s in fetch_yf_category_movers(PENNY_WATCHLIST, max_count=6, max_price=65.0):
            if s["name"].lower() not in ex:
                categories["penny"].append(s)
                if len(categories["penny"]) >= 4:
                    break
    return categories


def generate_intraday_movers_chart(categories, today_str):
    combined = categories.get("large_cap", [])[:2] + categories.get("mid_cap", [])[:2] + categories.get("small_cap", [])[:1] + categories.get("penny", [])[:1]
    if not combined:
        return ""
    labels = [s["name"][:14] for s in combined]
    data_vals = [round(to_float_price(s["pChange"]), 2) for s in combined]
    colors = ["#16a34a" if v >= 0 else "#dc2626" for v in data_vals]
    chart_cfg = {
        "type": "bar",
        "data": {"labels": labels, "datasets": [{"label": "Intraday % Move", "backgroundColor": colors, "data": data_vals}]},
        "options": {
            "layout": {"padding": {"top": 26, "right": 14, "left": 10, "bottom": 8}},
            "title": {"display": True, "text": f"Top Intraday Movers Across Segments (%) - {today_str}", "fontSize": 15, "fontColor": "#0f172a", "padding": 14},
            "legend": {"display": False},
            "scales": {"yAxes": [{"ticks": {"beginAtZero": True}}]},
            "plugins": {"datalabels": {"display": True, "anchor": "end", "align": "top", "color": "#0f172a", "font": {"weight": "bold", "size": 11}}},
        },
    }
    return f"https://quickchart.io/chart.png?w=720&h=380&bkg=white&c={urllib.parse.quote(json.dumps(chart_cfg))}"


# ---------------- 2. CORPORATE ANNOUNCEMENTS & POSITIVE NEWS CATALYSTS ----------------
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
    """
    કોર્પોરેટ જાહેરાતોની સાથે-સાથે માર્કેટના લેટેસ્ટ પૉઝિટિવ ન્યૂઝ (Positive News / Catalysts) પણ ફેચ કરે છે.
    """
    announcements = []
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y%m%d")
    prev_str = (ist_now - timedelta(days=1)).strftime("%Y%m%d")

    # Source A: BSE Official Announcements
    url = (
        f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
        f"?pageno=1&strCat=-1&strPrevDate={prev_str}&strScrip=&strSearch=P&strToDate={today_str}&strType=C&subcategory=-1"
    )
    try:
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            data = res.json()
            for item in data.get("Table", [])[:8]:
                comp_name = str(item.get("SLONGNAME") or "").strip()
                heading = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                if comp_name and heading and "nav as on" not in heading.lower():
                    cf_heading = make_copyright_free_en(heading, comp_name)
                    announcements.append({
                        "company": clean_md(comp_name),
                        "heading": cf_heading,
                        "heading_gu": translate_to_gu(heading),
                    })
                    if len(announcements) >= 4:
                        break
    except Exception as e:
        print(f"BSE JSON Announcements Warning: {e}")

    # Source B: Positive News & Order Catalyst RSS Search (Ensures rich positive news coverage)
    positive_news_queries = [
        '("bags order" OR "receives order" OR "wins contract" OR "expansion" OR "stake buy" OR "block deal") NSE BSE when:1d',
    ]
    for q in positive_news_queries:
        rss_pos = fetch_google_news_rss(q, max_items=5)
        for hl in rss_pos:
            clean_hl = re.split(r"\s+(?:-|\||–|—)\s+(?=[A-Z])", hl)[0].strip()
            comp_guess = " ".join(clean_hl.split()[:3])
            cf_h = make_copyright_free_en(clean_hl, "")
            # ડુપ્લિકેટ ટાળો
            if not any(a["heading"] == cf_h for a in announcements):
                announcements.append({
                    "company": clean_md(comp_guess),
                    "heading": cf_h,
                    "heading_gu": translate_to_gu(cf_h),
                })
            if len(announcements) >= 6:
                break

    print(f"✅ Announcements & Positive Catalysts fetched: {len(announcements)}")
    return announcements


# ---------------- 3. UPCOMING RESULTS ----------------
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
            if res.status_code != 20
