import os
import time
import re
import json
import html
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


def translate_to_gu(text):
    if not text or not str(text).strip():
        return ""
    clean_t = str(text).strip()
    try:
        url = (
            "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=gu&dt=t&q="
            + urllib.parse.quote(clean_t)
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
        return clean_md(GoogleTranslator(source="en", target="gu").translate(clean_t))
    except Exception:
        return clean_md(clean_t)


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
                    pre_open_stocks.append({
                        "name": name,
                        "price": f"₹{price}",
                        "change": change,
                        "pChange": f"{p_change_val:.2f}",
                    })
    except Exception as e:
        print(f"BSE Gainers Warning: {e}")

    if pre_open_stocks:
        print(f"✅ Pre-Open / Gainers fetched from BSE API: {len(pre_open_stocks)}")
        return pre_open_stocks[:6]

    # Source B: Yahoo Finance Live Intraday Check for Top Nifty Stocks (Works 24x7 from GitHub Actions)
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
                    yf_movers.append({
                        "name": comp_name,
                        "price": f"₹{curr_p:,.2f}",
                        "change": f"{diff:+.2f}",
                        "pChange": f"{pct:.2f}",
                        "pct_num": pct,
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


# ---------------- 2. CORPORATE ANNOUNCEMENTS (JSON API + XML BACKUP) ----------------
def get_corporate_announcements():
    announcements = []
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%Y%m%d")
    prev_str = (ist_now - timedelta(days=1)).strftime("%Y%m%d")

    # Source A: BSE Official JSON API with required dates
    url = (
        f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
        f"?pageno=1&strCat=-1&strPrevDate={prev_str}&strScrip=&strSearch=P&strToDate={today_str}&strType=C&subcategory=-1"
    )
    try:
        res = c_requests.get(url, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
        if res.status_code == 200:
            data = res.json()
            for item in data.get("Table", [])[:8]:
                comp_name = str(item.get("SLONGNAME") or "").strip()
                heading = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                if comp_name and heading and "nav as on" not in heading.lower():
                    announcements.append({
                        "company": clean_md(comp_name),
                        "heading": heading,
                        "heading_gu": translate_to_gu(heading),
                    })
                    if len(announcements) >= 5:
                        break
    except Exception as e:
        print(f"BSE JSON Announcements Warning: {e}")

    # Source B: BSE Official XML Feed Backup (Works reliably on GitHub Actions)
    if not announcements:
        try:
            xml_url = "https://www.bseindia.com/data/xml/announcements.aspx"
            res = c_requests.get(xml_url, headers=BSE_HEADERS, impersonate="chrome120", timeout=15)
            if res.status_code == 200:
                root = ET.fromstring(res.content)
                for node in root.iter():
                    if node.tag.rsplit("}", 1)[-1].lower() in ("item", "entry"):
                        title_txt = ""
                        desc_txt = ""
                        for child in list(node):
                            cname = child.tag.rsplit("}", 1)[-1].lower()
                            if cname == "title" and child.text:
                                title_txt = html.unescape(child.text.strip())
                            elif cname in ("description", "summary") and child.text:
                                desc_txt = html.unescape(re.sub(r"<[^>]+>", " ", child.text).strip())
                        if title_txt and "nav as on" not in title_txt.lower():
                            parts = title_txt.split("-", 1)
                            comp_name = parts[0].strip()
                            heading = (parts[1].strip() if len(parts) > 1 else desc_txt) or title_txt
                            announcements.append({
                                "company": clean_md(comp_name),
                                "heading": heading,
                                "heading_gu": translate_to_gu(heading),
                            })
                            if len(announcements) >= 5:
                                break
        except Exception as e:
            print(f"BSE XML Announcements Warning: {e}")

    print(f"✅ Announcements fetched: {len(announcements)}")
    return announcements


# ---------------- 3. UPCOMING RESULTS & GOOGLE NEWS RSS BUZZ ----------------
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
                r_date = str(
                    item.get("meeting_date") or item.get("Result_Date") or item.get("fld_Date") or ""
                ).strip().lower()
                c_name = str(
                    item.get("short_name") or item.get("Long_Name") or item.get("CompanyName") or ""
                ).strip()
                if c_name and any(fmt and fmt in r_date for fmt in today_formats):
                    if c_name not in upcoming_today:
                        upcoming_today.append(clean_md(c_name))
    except Exception as e:
        print(f"BSE ForthResults Warning: {e}")

    anticipated_stocks = []
    buzz_words = ["expected", "strong", "surge", "multibagger", "order", "win", "rally", "target", "buy", "upbeat", "profit", "jump", "focus", "watch"]

    # Check buzz for companies declaring results today via Google News RSS
    for stock in upcoming_today[:6]:
        clean_name = re.sub(r"\s*\(\d+\)", "", stock).strip()
        headlines = fetch_google_news_rss(f"{clean_name} share price OR result OR order when:2d", max_items=3)
        for hl in headlines:
            if any(w in hl.lower() for w in buzz_words):
                anticipated_stocks.append({
                    "name": clean_md(clean_name),
                    "reason": clean_md(hl),
                })
                break

    # Fallback: If fewer than 3 anticipated stocks found, pull today's top Stocks to Watch / Order Win buzz
    if len(anticipated_stocks) < 3:
        fallback_headlines = fetch_google_news_rss(
            '("stocks to watch" OR "order win" OR "intraday" OR "shares in focus") NSE BSE when:1d',
            max_items=5,
        )
        for hl in fallback_headlines:
            short_topic = hl.split("-")[0].strip()
            if len(short_topic) > 25:
                short_topic = "Market Buzz"
            anticipated_stocks.append({
                "name": clean_md(short_topic),
                "reason": clean_md(hl),
            })
            if len(anticipated_stocks) >= 4:
                break

    print(f"✅ Upcoming Results today: {len(upcoming_today)} | Anticipated Buzz: {len(anticipated_stocks)}")
    return upcoming_today, anticipated_stocks


# ---------------- 4. BLOGGER & TELEGRAM PUBLISHING ----------------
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
    try:
        res = requests.post(token_url, data=payload, timeout=15)
        if res.status_code == 200:
            access_token = res.json().get("access_token")
            api_url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts/"
            headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
            post_data = {
                "title": title,
                "content": html_content,
                "labels": ["INTRADAY", "MARKET NEWS", "STOCK RESULT"],
            }
            post_res = requests.post(api_url, json=post_data, headers=headers, timeout=15)
            if post_res.status_code in [200, 201]:
                print(f"✅ Intraday પોસ્ટ લાઈવ થઈ ગઈ: {post_res.json().get('url', '')}")
            else:
                print(f"❌ Blogger API Error: {post_res.text}")
        else:
            print(f"❌ OAuth Token Error: {res.text}")
    except Exception as e:
        print(f"❌ API Error: {e}")


def send_telegram_message(text_msg):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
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
            # Fallback without Markdown if special characters cause 400 Bad Request
            payload.pop("parse_mode", None)
            requests.post(url, data=payload, timeout=15)
        print("✅ Telegram Intraday મેસેજ મોકલાઈ ગયો!")
    except Exception as e:
        print(f"❌ Telegram Error: {e}")


# ---------------- 5. MAIN RUNNER ----------------
def run_intraday_bot():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")

    pre_open = get_pre_open_market_data()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()

    if not pre_open and not announcements and not upcoming_today and not anticipated:
        print(f"[{today_str}] ⚪ કોઈ નવો ડેટા મળ્યો નથી (માર્કેટ બંધ હોઈ શકે છે). ખાલી પોસ્ટ પબ્લિશ કરવામાં આવશે નહીં.")
        return

    post_title = f"Intraday Stock Picks, Q2 Buzz & Pre-Open Market ({today_str}) | MarketMunafa"
    image_prompt = "Stock market opening bell green arrows trading financial intraday"
    thumb_url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(image_prompt)}?width=800&height=450&nologo=true"

    # --- Telegram Message (Gujarati) ---
    t_msg = f"🔔 *ઇન્ટ્રાડે મોર્નિંગ માર્કેટ અપડેટ ({today_str})*\n━━━━━━━━━━━━━━━━━━━━\n\n"

    if pre_open:
        t_msg += "🚀 *પ્રી-ઓપન માર્કેટ / ટોપ મુવર્સ (ગેપ-અપ શેર્સ):*\n"
        for s in pre_open[:5]:
            sign = "+" if not str(s["pChange"]).startswith("-") else ""
            t_msg += f"👉 *{clean_md(s['name'])}* | ભાવ: {s['price']} | 📈 {sign}{s['pChange']}%\n"
        t_msg += "\n"

    if anticipated:
        t_msg += "🎯 *ઇન્ટ્રાડે સ્પેશિયલ: રિઝલ્ટ અને માર્કેટ બઝ (Anticipation Strategy):*\n"
        for item in anticipated[:4]:
            guj_reason = translate_to_gu(item["reason"])
            t_msg += f"🔥 *{item['name']}*: {guj_reason}\n\n"

    if announcements:
        t_msg += "📰 *લેટેસ્ટ કોર્પોરેટ જાહેરાતો (Order Win / Updates):*\n"
        for a in announcements[:4]:
            t_msg += f"🏢 *{a['company']}*\n📌 {a['heading_gu']}\n\n"

    if upcoming_today:
        t_msg += f"📅 *આજે રિઝલ્ટ જાહેર કરનારી કંપનીઓ:* {len(upcoming_today)} શેર્સ\n\n"

    t_msg += "🎯 *ઇન્ટ્રાડે સ્ટ્રેટેજી (9:15 AM):*\n"
    t_msg += "જો શેર 2% થી 3% ગેપ-અપ ઓપન થાય અને પહેલા 5 મિનિટમાં ગઈકાલના વોલ્યુમ કરતા વધુ વોલ્યુમ દેખાય, તો જ એન્ટ્રી લેવી.\n\n"
    t_msg += "✅ *MarketMunafa - સ્માર્ટ મની ટ્રેડિંગ*"

    # --- Blogger HTML (SEO & AdSense Friendly) ---
    b_html = f"""
    <div class="market-update-post">
        <figure style="text-align:center; margin-bottom:20px;">
            <img src="{thumb_url}" alt="{html.escape(post_title)}" style="max-width:100%; border-radius:8px; aspect-ratio: 16/9; object-fit: cover;" />
            <figcaption style="display:none;">{html.escape(post_title)}</figcaption>
        </figure>
        <p>Welcome to <strong>MarketMunafa</strong>. Here is the morning intraday analysis, pre-open market breakouts, Q2 result anticipations, and latest corporate announcements for {today_str}.</p>
    """

    b_html += "<h3>🚀 Pre-Open Market & Morning Breakout Stocks</h3>"
    if pre_open:
        b_html += "<p>These stocks are showing strong momentum and volume in the opening session, indicating active Smart Money (FII/DII) participation.</p>"
        b_html += "<ul style='line-height: 1.8;'>"
        for s in pre_open:
            sign = "+" if not str(s["pChange"]).startswith("-") else ""
            color = "#dc2626" if str(s["pChange"]).startswith("-") else "#10b981"
            b_html += f"<li><strong>{html.escape(s['name'])}</strong>: Price <strong>{html.escape(s['price'])}</strong> | Change: <span style='color: {color}; font-weight: bold;'>{sign}{html.escape(s['pChange'])}%</span></li>"
        b_html += "</ul><hr>"
    else:
        b_html += "<p>No significant pre-open breakouts detected at this moment.</p><hr>"

    b_html += "<h3>🎯 Special Intraday Picks: Result & News Buzz Strategy</h3>"
    if anticipated:
        b_html += "<p>Stocks in focus today with strong market anticipation, recent order wins, or expected upbeat numbers.</p>"
        b_html += "<ul style='line-height: 1.8;'>"
        for item in anticipated:
            b_html += f"<li><strong>{html.escape(item['name'])}</strong>: {html.escape(item['reason'])}</li>"
        b_html += "</ul><hr>"
    else:
        b_html += "<p>No special anticipated stocks found for today's session.</p><hr>"

    b_html += "<h3>📰 Early Morning Corporate Announcements (BSE)</h3>"
    if announcements:
        for a in announcements:
            b_html += f"""
            <article style="margin-bottom: 15px; padding-bottom: 10px; border-bottom: 1px solid #eee;">
                <h4 style="margin-bottom: 5px; color: #2c3e50;">{html.escape(a['company'])}</h4>
                <p style="margin-top: 0; line-height: 1.6;">{html.escape(a['heading'])}</p>
            </article>
            """
        b_html += "<hr>"
    else:
        b_html += "<p>No major corporate announcements reported yet.</p><hr>"

    b_html += "<h3>📅 Companies Declaring Financial Results Today (BSE)</h3>"
    if upcoming_today:
        b_html += "<ol style='line-height: 1.6;'>"
        for comp in upcoming_today[:30]:
            b_html += f"<li>{html.escape(comp)}</li>"
        b_html += "</ol><hr>"
    else:
        b_html += "<p>No major company results scheduled on BSE for today.</p><hr>"

    b_html += "<h3>🎯 Intraday Trading Strategy (NR7 & Volume Breakout)</h3>"
    b_html += "<ul>"
    b_html += "<li><strong>Volume Check:</strong> Enter only if the stock shows 3x to 5x higher volume in the first 5 minutes compared to the previous day's average.</li>"
    b_html += "<li><strong>NR7 Strategy:</strong> Look for stocks breaking out of a narrow 7-day consolidation range after 9:15 AM.</li>"
    b_html += "</ul>"
    b_html += "<hr><p><small><b>Disclaimer:</b> Information provided for educational purposes only. Intraday trading involves high risk. MarketMunafa is not SEBI registered.</small></p></div>"

    send_telegram_message(t_msg)
    post_to_blogger_api(post_title, b_html)


if __name__ == "__main__":
    run_intraday_bot()
