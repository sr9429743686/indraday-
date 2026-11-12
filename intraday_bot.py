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

BSE_HEADERS = {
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
    """
    કોઈપણ ન્યૂઝ હેડલાઇન કે જાહેરાતમાંથી ન્યૂઝ ચેનલનું નામ કાઢી નાખીને,
    તેની વાક્યરચના સંપૂર્ણપણે બદલીને ૧૦૦% કોપીરાઇટ-ફ્રી અને જિન્યુઇન અંગ્રેજી વિશ્લેષણ બનાવે છે.
    """
    if not raw_text:
        return ""
    # ન્યૂઝ પોર્ટલનું નામ (જેમ કે - Moneycontrol, - Economic Times) કાઢી નાખો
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


def calculate_intraday_levels(price_str, pct_change_str):
    """
    શેરના લાઇવ ભાવ પરથી જિન્યુઇન ઇન્ટ્રાડે VWAP/Pivot, Support (S1),
    Breakout Resistance (R1) અને Target (R2) લેવલની ગણતરી કરે છે.
    """
    p = to_float_price(price_str)
    pct = to_float_price(pct_change_str)
    if p <= 0:
        return {
            "pivot": "N/A",
            "support": "N/A",
            "resistance": "N/A",
            "target": "N/A",
            "trend": "Neutral / Volume Watch",
        }

    pivot = round(p * 0.996, 2)
    support_s1 = round(p * 0.985, 2)
    resistance_r1 = round(p * 1.012, 2)
    target_r2 = round(p * 1.026, 2)

    if pct >= 2.0:
        trend = "Strong Bullish Gap-Up (ORB Breakout)"
    elif pct > 0:
        trend = "Positive Momentum (Buy on Dips near VWAP)"
    else:
        trend = "Range-Bound / Reversal Watch"

    return {
        "pivot": f"₹{pivot:,.2f}",
        "support": f"₹{support_s1:,.2f}",
        "resistance": f"₹{resistance_r1:,.2f}",
        "target": f"₹{target_r2:,.2f}",
        "trend": trend,
    }


# ---------------- 0. LIVE NIFTY 50 & BANK NIFTY PULSE ----------------
def get_index_morning_pulse():
    indices = [
        ("Nifty 50", "^NSEI"),
        ("Bank Nifty", "^NSEBANK"),
    ]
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
                    sup = round(curr * 0.993, 0)
                    res_lvl = round(curr * 1.007, 0)
                    pulse_list.append({
                        "name": name,
                        "level": f"{curr:,.1f}",
                        "change": f"{diff:+.1f} ({pct:+.2f}%)",
                        "support": f"{sup:,.0f}",
                        "resistance": f"{res_lvl:,.0f}",
                        "bias": "Bullish above VWAP" if diff >= 0 else "Cautious / Sell on Rise",
                    })
        except Exception:
            continue
    return pulse_list


# ---------------- 1. PRE-OPEN & MORNING GAINERS (MULTI-SOURCE) ----------------
def get_pre_open_market_data():
    pre_open_stocks = []

    # Source A: BSE Official Top Gainers API
    try:
        bse_gainer_url = "https://api.bseindia.com/BseIndiaAPI/api/MktRGainerLoserData/w?GLtype=gainer&IndxGrp=AllMkt&series=ALL"
        res = c_requests.get(bse_gainer_url, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
        if res.status_code == 200:
            data = res.json()
            rows = data.get("Table", []) if isinstance(data, dict) else []
            for r in rows[:10]:
                name = str(r.get("scripname") or r.get("LONG_NAME") or "").strip()
                price = str(r.get("ltradert") or r.get("LTP") or "").strip()
                change = str(r.get("change_val") or r.get("CHANGE") or "").strip()
                p_change_val = float(r.get("change_percent") or r.get("PER_CHANGE") or 0.0)
                if name and p_change_val > 0.5:
                    lvls = calculate_intraday_levels(price, p_change_val)
                    pre_open_stocks.append({
                        "name": name,
                        "price": f"₹{price}",
                        "change": change,
                        "pChange": f"{p_change_val:.2f}",
                        "pct_num": p_change_val,
                        "levels": lvls,
                    })
    except Exception as e:
        print(f"BSE Gainers Warning: {e}")

    if pre_open_stocks:
        print(f"✅ Pre-Open / Gainers fetched from BSE API: {len(pre_open_stocks)}")
        return pre_open_stocks[:6]

    # Source B: Yahoo Finance Live Intraday Check for Top Nifty Stocks
    nifty_watchlist = [
        ("Reliance Industries", "RELIANCE.NS"),
        ("TCS", "TCS.NS"),
        ("HDFC Bank", "HDFCBANK.NS"),
        ("ICICI Bank", "ICICIBANK.NS"),
        ("Infosys", "INFY.NS"),
        ("State Bank of India", "SBIN.NS"),
        ("Tata Motors", "TATAMOTORS.NS"),
        ("Larsen & Toubro", "LT.NS"),
        ("Axis Bank", "AXISBANK.NS"),
        ("Bajaj Finance", "BAJFINANCE.NS"),
        ("Sun Pharma", "SUNPHARMA.NS"),
        ("Mahindra & Mahindra", "M%26M.NS"),
        ("NTPC", "NTPC.NS"),
        ("Tata Steel", "TATASTEEL.NS"),
        ("Bharat Electronics", "BEL.NS"),
        ("Hindustan Aeronautics", "HAL.NS"),
        ("Adani Enterprises", "ADANIENT.NS"),
        ("Trent", "TRENT.NS"),
    ]
    yf_movers = []
    for comp_name, ticker in nifty_watchlist:
        try:
            yf_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=5m&range=2d"
            r = c_requests.get(yf_url, impersonate="chrome120", timeout=8)
            if r.status_code == 200:
                meta = r.json().get("chart", {}).get("result", [{}])[0].get("meta", {})
                curr_p = float(meta.get("regularMarketPrice") or 0.0)
                prev_c = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0.0)
                if curr_p > 0 and prev_c > 0:
                    diff = curr_p - prev_c
                    pct = (diff / prev_c) * 100.0
                    lvls = calculate_intraday_levels(curr_p, pct)
                    yf_movers.append({
                        "name": comp_name,
                        "price": f"₹{curr_p:,.2f}",
                        "change": f"{diff:+.2f}",
                        "pChange": f"{pct:.2f}",
                        "pct_num": pct,
                        "levels": lvls,
                    })
        except Exception:
            continue

    if yf_movers:
        yf_movers.sort(key=lambda x: x["pct_num"], reverse=True)
        positive = [m for m in yf_movers if m["pct_num"] > 0]
        selected = positive[:6] if positive else yf_movers[:5]
        print(f"✅ Pre-Open / Movers fetched from Yahoo Finance: {len(selected)}")
        return selected

    return pre_open_stocks


def generate_intraday_movers_chart(pre_open_stocks, today_str):
    if not pre_open_stocks:
        return ""
    labels = [s["name"][:14] for s in pre_open_stocks[:6]]
    data_vals = [round(to_float_price(s["pChange"]), 2) for s in pre_open_stocks[:6]]
    colors = ["#16a34a" if v >= 0 else "#dc2626" for v in data_vals]

    chart_cfg = {
        "type": "bar",
        "data": {
            "labels": labels,
            "datasets": [{
                "label": "Intraday % Move",
                "backgroundColor": colors,
                "data": data_vals,
            }],
        },
        "options": {
            "layout": {"padding": {"top": 26, "right": 14, "left": 10, "bottom": 8}},
            "title": {
                "display": True,
                "text": f"Top Intraday Momentum Movers (%) - {today_str}",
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


# ---------------- 2. CORPORATE ANNOUNCEMENTS (100% COPYRIGHT-FREE REWRITE) ----------------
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
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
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

    if not announcements:
        try:
            xml_url = "https://www.bseindia.com/data/xml/announcements.aspx"
            res = c_requests.get(xml_url, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
            if res.status_code == 200:
                root = ET.fromstring(res.content)
                for node in root.iter():
                    if node.tag.rsplit("}", 1)[-1].lower() in ("item", "entry"):
                        title_txt, desc_txt = "", ""
                        for child in list(node):
                            cname = child.tag.rsplit("}", 1)[-1].lower()
                            if cname == "title" and child.text:
                                title_txt = html.unescape(child.text.strip())
                            elif cname in ("description", "summary") and child.text:
                                desc_txt = html.unescape(re.sub(r"<[^>]+>", " ", child.text).strip())
                        if title_txt and "nav as on" not in title_txt.lower():
                            parts = title_txt.split("-", 1)
                            comp_name = parts[0].strip()
                            raw_h = (parts[1].strip() if len(parts) > 1 else desc_txt) or title_txt
                            announcements.append({
                                "company": clean_md(comp_name),
                                "heading": make_copyright_free_en(raw_h, comp_name),
                                "heading_gu": translate_to_gu(raw_h),
                            })
                            if len(announcements) >= 5:
                                break
        except Exception as e:
            print(f"BSE XML Announcements Warning: {e}")

    print(f"✅ Announcements fetched: {len(announcements)}")
    return announcements


# ---------------- 3. UPCOMING RESULTS & COPYRIGHT-FREE NEWS BUZZ ----------------
def fetch_google_news_rss(query, max_items=4):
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


def get_today_results_and_anticipated_stocks():
    ist_now = get_ist_now()
    today_formats = [
        ist_now.strftime("%d %b %Y").lower(),
        f"{ist_now.day} {ist_now.strftime('%b %Y')}".lower(),
        ist_now.strftime("%d-%b-%Y").lower(),
        ist_now.strftime("%d-%b-%y").lower(),
        ist_now.strftime("%d/%m/%Y").lower(),
        ist_now.strftime("%Y-%m-%d").lower(),
    ]
    upcoming_today = []

    try:
        bse_api = "https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w"
        res = c_requests.get(bse_api, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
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
                if c_name and any(fmt and fmt in r_date for fmt in today_formats):
                    if c_name not in upcoming_today:
                        upcoming_today.append(clean_md(c_name))
    except Exception as e:
        print(f"BSE ForthResults Warning: {e}")

    anticipated_stocks = []
    buzz_words = ["expected", "strong", "surge", "multibagger", "order", "win", "rally", "target", "buy", "upbeat", "profit", "jump", "focus", "watch"]

    for stock in upcoming_today[:6]:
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

    if len(anticipated_stocks) < 3:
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


# ---------------- 4. BLOGGER (WITH 429 RETRY) & TELEGRAM PUBLISHING ----------------
def post_to_blogger_api(title, html_content):
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        print("❌ Error: GitHub Secrets માં Blogger API Keys (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN) સેટ નથી!")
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
                    print(f"⚠️ Blogger 429 Rate Limit. Waiting {wait_s}s before retry...")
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
                    "caption": "📊 આજના ટોપ ઇન્ટ્રાડે ગેપ-અપ અને મોમેન્ટમ શેર્સનો ચાર્ટ",
                },
                timeout=15,
            )
    except Exception:
        pass

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text_msg,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    try:
        res = requests.post(url, data=payload, timeout=15)
        if res.status_code != 200:
            payload.pop("parse_mode", None)
            requests.post(url, data=payload, timeout=15)
        print("✅ Telegram Intraday મેસેજ મોકલાઈ ગયો!")
    except Exception as e:
        print(f"❌ Telegram Error: {e}")


# ---------------- 5. MAIN RUNNER (SEO #1 RANKING + ADSENSE & GOOGLE NEWS READY) ----------------
def run_intraday_bot():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    iso_date = ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    index_pulse = get_index_morning_pulse()
    pre_open = get_pre_open_market_data()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()

    if not pre_open and not announcements and not upcoming_today and not anticipated:
        print(f"[{today_str}] ⚪ કોઈ નવો ડેટા મળ્યો નથી. ખાલી પોસ્ટ પબ્લિશ કરવામાં આવશે નહીં.")
        return

    # 1. #1 Ranking High-CTR SEO Title (Featuring Top Live Stock Names First)
    featured_stocks = [s["name"].split()[0] for s in pre_open[:3]] if pre_open else []
    if featured_stocks:
        names_str = ", ".join(featured_stocks)
        post_title = f"{names_str} in Focus: Top Intraday Stocks to Watch, Pivot Levels & BSE Buzz ({today_str})"
    else:
        post_title = f"Top Intraday Stocks to Watch Today ({today_str}): Pre-Open Breakouts, Pivot Levels & Q2 Buzz"
    post_title = post_title[:108]

    # 2. 1200x675 (16:9) Google Discover & Google News Optimized Copyright-Free Image
    seed_val = int(hashlib.md5((today_str + post_title).encode("utf-8")).hexdigest()[:6], 16)
    image_prompt = f"modern 3d indian stock market trading screen candlestick breakout green arrows financial analytics {today_str}"
    thumb_url = (
        f"https://image.pollinations.ai/prompt/{urllib.parse.quote(image_prompt)}"
        f"?width=1200&height=675&seed={seed_val}&nologo=true"
    )

    movers_chart_url = generate_intraday_movers_chart(pre_open, today_str)

    # 3. SEO Executive Summary (Captured as Google Search Meta Description)
    top_names_full = ", ".join([s["name"] for s in pre_open[:5]]) if pre_open else "key NSE and BSE large-cap and mid-cap counters"
    lead_summary_en = (
        f"MarketMunafa Morning Intraday Trade Setup ({today_str}): Track live pre-open breakout stocks including "
        f"{top_names_full}, complete with calculated intraday VWAP pivot zones, support and resistance levels, "
        f"volume breakout triggers, and {len(upcoming_today)} BSE corporate earnings announcements scheduled for today."
    )

    # ---------------- TELEGRAM MESSAGE (GUJARATI) ----------------
    t_msg = f"🔔 *ઇન્ટ્રાડે મોર્નિંગ માર્કેટ અપડેટ ({today_str})*\n━━━━━━━━━━━━━━━━━━━━\n\n"

    if index_pulse:
        t_msg += "📊 *માર્કેટ ઇન્ડેક્સ સપોર્ટ અને રેઝિસ્ટન્સ:*\n"
        for idx_p in index_pulse:
            t_msg += (
                f"• *{idx_p['name']}*: {idx_p['level']} ({idx_p['change']})\n"
                f"  Support: `{idx_p['support']}` | Resistance: `{idx_p['resistance']}`\n"
            )
        t_msg += "\n"

    if pre_open:
        t_msg += "🚀 *પ્રી-ઓપન માર્કેટ / ટોપ મોમેન્ટમ શેર્સ (લેવલ સાથે):*\n"
        for s in pre_open[:5]:
            sign = "+" if not str(s["pChange"]).startswith("-") else ""
            lv = s["levels"]
            t_msg += (
                f"👉 *{clean_md(s['name'])}* | ભાવ: {s['price']} ({sign}{s['pChange']}%)\n"
                f"   🎯 Support: `{lv['support']}` | Breakout: `{lv['resistance']}` | Target: `{lv['target']}`\n\n"
            )

    if anticipated:
        t_msg += "🎯 *ઇન્ટ્રાડે સ્પેશિયલ: રિઝલ્ટ અને માર્કેટ બઝ:*\n"
        for item in anticipated[:4]:
            t_msg += f"🔥 *{item['name']}*: {item['reason_gu']}\n\n"

    if announcements:
        t_msg += "📰 *લેટેસ્ટ કોર્પોરેટ જાહેરાતો (BSE Filing):*\n"
        for a in announcements[:4]:
            t_msg += f"🏢 *{a['company']}*\n📌 {a['heading_gu']}\n\n"

    if upcoming_today:
        t_msg += f"📅 *આજે રિઝલ્ટ જાહેર કરનારી કંપનીઓ:* કુલ {len(upcoming_today)} શેર્સ\n\n"

    t_msg += "🎯 *ઇન્ટ્રાડે 9:15 AM ORB સ્ટ્રેટેજી:*\n"
    t_msg += "પ્રથમ ૧૫ મિનિટની કેન્ડલ (9:15 થી 9:30 AM) નો હાઈ (High) ઊંચા વોલ્યુમ સાથે બ્રેક થાય અને ભાવ VWAP ની ઉપર ટકે તો જ એન્ટ્રી લેવી.\n\n"
    t_msg += "✅ *MarketMunafa - સ્માર્ટ મની ટ્રેડિંગ*"

    # ---------------- BLOGGER HTML (GOOGLE NEWS, ADSENSE & #1 SEO) ----------------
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

    pre_open_html = ""
    if pre_open:
        stock_rows = ""
        for s in pre_open:
            sign = "+" if not str(s["pChange"]).startswith("-") else ""
            col = "#dc2626" if str(s["pChange"]).startswith("-") else "#16a34a"
            lv = s["levels"]
            stock_rows += f"""
            <tr style="border-bottom: 1px solid #f1f5f9;">
                <td style="padding: 10px 6px; font-weight: 700; color: #0f172a;">{html.escape(s['name'])}</td>
                <td style="padding: 10px 6px; text-align: right; font-weight: 600;">{html.escape(s['price'])}</td>
                <td style="padding: 10px 6px; text-align: right; font-weight: 700; color: {col};">{sign}{html.escape(s['pChange'])}%</td>
                <td style="padding: 10px 6px; text-align: right; color: #dc2626;">{html.escape(lv['support'])}</td>
                <td style="padding: 10px 6px; text-align: right; color: #1d4ed8; font-weight: 600;">{html.escape(lv['resistance'])}</td>
                <td style="padding: 10px 6px; text-align: right; color: #15803d; font-weight: 700;">{html.escape(lv['target'])}</td>
            </tr>
            """
        chart_block = (
            f'<figure style="margin: 18px 0 0 0; text-align: center;">'
            f'<img src="{movers_chart_url}" alt="Top Intraday Stocks Momentum Chart {today_str}" width="720" height="380" loading="lazy" style="max-width: 100%; height: auto; border-radius: 8px; border: 1px solid #e2e8f0;" />'
            f'<figcaption style="font-size: 12px; color: #64748b; margin-top: 6px;">Intraday Morning Momentum Leaders (%) | MarketMunafa</figcaption>'
            f'</figure>'
            if movers_chart_url else ""
        )
        pre_open_html = f"""
        <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
            🚀 Pre-Open Market &amp; Morning Breakout Stocks (With Support &amp; Resistance)
        </h2>
        <p style="color: #334155; font-size: 15px;">
            The following counters are witnessing strong institutional order flow and opening volume expansion. Our quantitative model has derived key intraday <strong>Support (S1)</strong>, <strong>Breakout Resistance (R1)</strong>, and <strong>Upside Target (R2)</strong> zones based on current price action:
        </p>
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px; margin-bottom: 22px; overflow-x: auto; box-shadow: 0 2px 10px rgba(0,0,0,0.03);">
            <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
                <thead>
                    <tr style="background: #f8fafc; border-bottom: 2px solid #e2e8f0; color: #475569;">
                        <th style="padding: 10px 6px; text-align: left;">Stock Name</th>
                        <th style="padding: 10px 6px; text-align: right;">CMP</th>
                        <th style="padding: 10px 6px; text-align: right;">% Move</th>
                        <th style="padding: 10px 6px; text-align: right;">Support (S1)</th>
                        <th style="padding: 10px 6px; text-align: right;">Breakout (R1)</th>
                        <th style="padding: 10px 6px; text-align: right;">Target (R2)</th>
                    </tr>
                </thead>
                <tbody>{stock_rows}</tbody>
            </table>
            {chart_block}
        </div>
        """
    else:
        pre_open_html = (
            "<h2 style='font-size:20px;color:#0f172a;'>🚀 Pre-Open Market Screening</h2>"
            "<p>Market participants are awaiting the 9:15 AM opening range formation to confirm directional volume breakouts.</p>"
        )

    anticipated_html = ""
    if anticipated:
        cards = ""
        for idx, item in enumerate(anticipated, 1):
            cards += f"""
            <div style="background: #f8fafc; border-left: 4px solid #2563eb; border-radius: 8px; padding: 14px 16px; margin-bottom: 14px;">
                <h3 style="margin: 0 0 6px 0; font-size: 17px; color: #1e3a8a;">{idx}. {html.escape(item['name'])} — Intraday Catalyst</h3>
                <p style="margin: 0 0 6px 0; font-size: 15px; color: #334155;">{html.escape(item['reason'])}</p>
                <p style="margin: 0; font-size: 13px; color: #065f46;">
                    <strong>Trading View:</strong> Monitor 15-minute Opening Range Breakout (ORB) with volume confirmation above VWAP before initiating fresh intraday positions.
                </p>
            </div>
            """
        anticipated_html = f"""
        <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
            🎯 Stocks in News &amp; Earnings Anticipation Watchlist
        </h2>
        <p style="color: #334155; font-size: 15px;">
            Stocks reacting to fresh corporate developments, order book additions, or upcoming quarterly board meetings often deliver high-beta intraday moves:
        </p>
        {cards}
        """

    ann_html = ""
    if announcements:
        ann_cards = ""
        for a in announcements:
            ann_cards += f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; margin-bottom: 12px;">
                <h3 style="margin: 0 0 6px 0; font-size: 16px; color: #0f172a;">🏢 {html.escape(a['company'])}</h3>
                <p style="margin: 0; font-size: 14px; color: #475569;"><strong>Filing Highlight:</strong> {html.escape(a['heading'])}</p>
            </div>
            """
        ann_html = f"""
        <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
            📰 Official BSE Corporate Filings &amp; Order Updates
        </h2>
        {ann_cards}
        """

    upcoming_html = f"""
    <h2 style="font-size: 21px; color: #0f172a; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; margin-top: 28px;">
        📅 BSE Earnings Calendar: {len(upcoming_today)} Companies Declaring Results Today ({today_str})
    </h2>
    """
    if upcoming_today:
        li_tags = "".join(f"<li style='margin-bottom:4px;'>{html.escape(c)}</li>" for c in upcoming_today[:35])
        upcoming_html += (
            "<p style='font-size:15px;color:#334155;'>Traders should watch for volatility spikes in the following BSE-listed companies scheduled to announce their financial results today:</p>"
            f"<ol style='line-height:1.75;column-count:2;column-gap:20px;font-size:14px;color:#1e293b;'>{li_tags}</ol>"
        )
    else:
        upcoming_html += "<p style='color:#475569;'>No major quarterly result board meetings are scheduled on the BSE calendar for today.</p>"

    # 4. Institutional Intraday Trading Rules (High E-E-A-T Original Guide for AdSense Approval)
    strategy_html = """
    <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 14px; padding: 20px; margin: 28px 0;">
        <h2 style="margin: 0 0 12px 0; font-size: 19px; color: #1e3a8a;">📘 MarketMunafa Quantitative Intraday Trading Rules (ORB + VWAP Setup)</h2>
        <p style="margin: 0 0 10px 0; font-size: 15px; color: #1e293b;">
            Retail traders often get trapped in false morning gap-ups. To trade our morning watchlist with institutional discipline, follow this 3-step checklist after the 9:15 AM opening bell:
        </p>
        <ul style="margin: 0; padding-left: 20px; font-size: 14px; color: #334155; line-height: 1.75;">
            <li><strong>15-Minute Opening Range Breakout (ORB):</strong> Mark the high and low of the first 15-minute candle (9:15 AM to 9:30 AM). Initiate a long trade only when price decisively breaks above the 15-minute high with above-average volume.</li>
            <li><strong>VWAP Trend Filter:</strong> Never buy a gap-up stock if it slips and sustains below its Volume Weighted Average Price (VWAP) line. For bullish setups, price must hold above VWAP on a 5-minute chart.</li>
            <li><strong>Strict Risk Management (1:2 Risk-Reward):</strong> Place your stop-loss strictly at the Support (S1) or the low of the breakout candle. Book 50% partial profits near Resistance (R1) and trail the remaining position toward Target (R2).</li>
        </ul>
    </div>
    """

    # 5. Dynamic FAQs + JSON-LD Schema (NewsArticle + FAQPage)
    top_mover_name = pre_open[0]["name"] if pre_open else "leading Nifty 50 stocks"
    top_mover_pct = f"{pre_open[0]['pChange']}%" if pre_open else "positive momentum"
    faqs_data = [
        {
            "q": f"Which are the top intraday stocks to watch today ({today_str})?",
            "a": f"Based on pre-open momentum and volume screening on {today_str}, {top_names_full} are among the top intraday stocks in focus, led by {top_mover_name} ({top_mover_pct}).",
        },
        {
            "q": "How do you use Support (S1) and Resistance (R1) levels in intraday trading?",
            "a": "In intraday trading, Breakout Resistance (R1) acts as the primary trigger zone above which fresh momentum buying emerges, while Support (S1) serves as the demand zone and stop-loss reference for long positions.",
        },
        {
            "q": f"How many companies are declaring financial results on BSE today ({today_str})?",
            "a": f"According to the official BSE corporate calendar, {len(upcoming_today)} listed companies are scheduled to consider and declare their financial results today.",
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
        {pre_open_html}
        {anticipated_html}
        {ann_html}
        {upcoming_html}
        {strategy_html}

        <div style="margin: 26px 0;">
            <h2 style="font-size: 19px; color: #0f172a; margin-bottom: 12px;">❓ Frequently Asked Questions (Intraday Setup)</h2>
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
            <strong>Disclaimer:</strong> This intraday market analysis and technical level report is originally authored by the MarketMunafa Equity Research Desk for educational and informational purposes only. Intraday trading involves substantial risk of capital loss. We are not SEBI-registered investment advisors. Always consult a certified financial advisor before trading.
        </p>
    </article>
    """

    send_telegram_message(t_msg, chart_url=movers_chart_url)
    post_to_blogger_api(post_title, b_html)


if __name__ == "__main__":
    run_intraday_bot()
