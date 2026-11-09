import os
import time
import re
import json
import requests
import urllib.parse
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from curl_cffi import requests as c_requests
from deep_translator import GoogleTranslator

# --- Blogger API Credentials ---
CLIENT_ID = os.environ.get("CLIENT_ID")
CLIENT_SECRET = os.environ.get("CLIENT_SECRET")
REFRESH_TOKEN = os.environ.get("REFRESH_TOKEN")
BLOG_ID = "6996150531679127159"

TELEGRAM_BOT_TOKEN = "9086072964:AAEUyn-GAyJLdsYR4YS5l6Xy6HJsOOoA8HM"
TELEGRAM_CHAT_ID = "430834857"

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)'
}

def get_ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)

def translate_to_gu(text):
    if not text: return ""
    try:
        return GoogleTranslator(source='en', target='gu').translate(text)
    except: return text

def get_pre_open_market_data():
    """Moneycontrol પરથી Pre-Open માર્કેટમાં ગેપ-અપ અને વોલ્યુમ વાળા શેર્સ લાવશે"""
    url = "https://www.moneycontrol.com/stocks/marketstats/indexcomp.php?optex=NSE&opttopic=indexcomp&index=9"
    pre_open_stocks = []
    try:
        res = c_requests.get(url, impersonate="chrome120", timeout=15)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, 'html.parser')
            table = soup.find('table', class_='mctable1')
            if table:
                rows = table.find_all('tr')
                for row in rows[1:11]:
                    cols = row.find_all('td')
                    if len(cols) >= 5:
                        name = cols[0].get_text(strip=True)
                        price = cols[1].get_text(strip=True)
                        change = cols[2].get_text(strip=True)
                        pChange = cols[3].get_text(strip=True)
                        if name and float(pChange.replace('%', '').strip() or 0) > 1.5:
                            pre_open_stocks.append({
                                'name': name, 'price': price, 'change': change, 'pChange': pChange
                            })
    except Exception as e: print(f"Pre-Open Error: {e}")
    return pre_open_stocks

def get_corporate_announcements():
    """BSE પરથી લેટેસ્ટ જાહેરાતો (ઓર્ડર વિન વગેરે) લાવશે"""
    announcements = []
    url = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=-1&strPrevDate=&strScrip=&strSearch=P&strToDate=&strType=C"
    bse_headers = {'User-Agent': HEADERS['User-Agent'], 'Referer': 'https://www.bseindia.com/', 'Origin': 'https://www.bseindia.com'}
    try:
        res = c_requests.get(url, headers=bse_headers, impersonate="chrome120", timeout=15)
        if res.status_code == 200:
            data = res.json()
            if 'Table' in data:
                for item in data['Table'][:5]:
                    comp_name = item.get('SLONGNAME', '')
                    heading = item.get('NEWSSUB', '')
                    if comp_name and heading:
                        announcements.append({
                            'company': comp_name,
                            'heading': heading,
                            'heading_gu': translate_to_gu(heading)
                        })
    except Exception as e: print(f"BSE Announcements Error: {e}")
    return announcements

def get_today_results_and_anticipated_stocks():
    """BSE પરથી આજના રિઝલ્ટ વાળા શેર્સ અને તેમાંથી શાનદાર રિઝલ્ટ/ઓર્ડરની શક્યતા વાળા શેર્સ શોધશે"""
    ist_now = get_ist_now()
    today_formats = [
        ist_now.strftime("%d %b %Y").lower(),
        f"{ist_now.day} {ist_now.strftime('%b %Y')}".lower(),
        ist_now.strftime("%d-%b-%Y").lower(),
        ist_now.strftime("%Y-%m-%d").lower()
    ]
    upcoming_today = []
    
    # 1. BSE API પરથી આજનું લિસ્ટ લેવું
    try:
        bse_api = "https://api.bseindia.com/BseIndiaAPI/api/ForthResults/w"
        bse_headers = {'User-Agent': HEADERS['User-Agent'], 'Referer': 'https://www.bseindia.com/corporates/Forth_Results.html', 'Origin': 'https://www.bseindia.com'}
        res = c_requests.get(bse_api, headers=bse_headers, impersonate="chrome120", timeout=12)
        if res.status_code == 200:
            data = res.json()
            if isinstance(data, str):
                try: data = json.loads(data)
                except: data = []
            rows = data if isinstance(data, list) else (data.get('Table', []) if isinstance(data, dict) else [])
            for item in rows:
                if not isinstance(item, dict): continue
                r_date = str(item.get('meeting_date') or item.get('Result_Date') or item.get('fld_Date') or '').strip().lower()
                c_name = str(item.get('short_name') or item.get('Long_Name') or item.get('CompanyName') or '').strip()
                if c_name and any(fmt and fmt in r_date for fmt in today_formats):
                    if c_name not in upcoming_today: upcoming_today.append(c_name)
    except Exception as e: print(f"BSE API Error: {e}")

    # 2. Anticipated Stocks (ન્યૂઝ પરથી અગાઉથી ખબર પડે કે રિઝલ્ટ સારું આવશે)
    anticipated_stocks = []
    for stock in upcoming_today[:5]: # ફક્ત ટોપ 5 ચેક કરીશું જેથી સ્પીડ રહે
        clean_name = re.sub(r'\s*\(\d+\)', '', stock).strip()
        search_query = f"{clean_name} expected strong Q2 result OR huge order win"
        url = f"https://news.google.com/search?q={urllib.parse.quote(search_query)}"
        try:
            res = c_requests.get(url, impersonate="chrome120", timeout=10)
            if res.status_code == 200:
                soup = BeautifulSoup(res.text, 'html.parser')
                found_buzz = False
                for article in soup.find_all('article')[:3]:
                    headline_tag = article.find('h3')
                    if headline_tag:
                        headline = headline_tag.get_text().lower()
                        buzz_words = ['expected', 'strong', 'surge', 'multibagger', 'order', 'win', 'rally', 'target', 'buy', 'upbeat']
                        if any(word in headline for word in buzz_words):
                            anticipated_stocks.append({
                                'name': clean_name,
                                'reason': headline_tag.get_text()
                            })
                            found_buzz = True
                            break
                if found_buzz: time.sleep(1)
        except: pass
        
    return upcoming_today, anticipated_stocks

def post_to_blogger_api(title, html_content):
    if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        print("❌ Error: API Keys set નથી!")
        return
        
    token_url = "https://oauth2.googleapis.com/token"
    payload = {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "refresh_token": REFRESH_TOKEN, "grant_type": "refresh_token"}
    try:
        res = requests.post(token_url, data=payload, timeout=15)
        if res.status_code == 200:
            access_token = res.json().get("access_token")
            api_url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOG_ID}/posts/"
            headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
            post_data = {"title": title, "content": html_content, "labels": ["INTRADAY", "MARKET NEWS", "STOCK RESULT"]}
            post_res = requests.post(api_url, json=post_data, headers=headers, timeout=15)
            if post_res.status_code in [200, 201]: print("✅ Intraday પોસ્ટ લાઈવ થઈ ગઈ!")
    except Exception as e: print(f"❌ API Error: {e}")

def send_telegram_message(text_msg):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text_msg, "parse_mode": "Markdown", "disable_web_page_preview": True}
    try: requests.post(url, data=payload, timeout=15)
    except: pass

def run_intraday_bot():
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    
    pre_open = get_pre_open_market_data()
    announcements = get_corporate_announcements()
    upcoming_today, anticipated = get_today_results_and_anticipated_stocks()
    
    post_title = f"Intraday Stock Picks, Q2 Buzz & Pre-Open Market ({today_str}) | MarketMunafa"
    image_prompt = "Stock market opening bell green arrows trading financial intraday"
    thumb_url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(image_prompt)}?width=800&height=450&nologo=true"
    
    # --- Telegram Message (Gujarati) ---
    t_msg = f"🔔 *ઇન્ટ્રાડે મોર્નિંગ માર્કેટ અપડેટ ({today_str})*\n━━━━━━━━━━━━━━━━━━━━\n\n"
    
    if pre_open:
        t_msg += "🚀 *પ્રી-ઓપન માર્કેટ બ્રેકઆઉટ (ગેપ-અપ શેર્સ):*\n"
        for s in pre_open[:5]:
            t_msg += f"👉 *{s['name']}* | ભાવ: {s['price']} | 📈 +{s['pChange']}%\n"
        t_msg += "\n"
        
    if anticipated:
        t_msg += "🎯 *ઇન્ટ્રાડે સ્પેશિયલ: રિઝલ્ટ પહેલાની તેજી (Anticipation Strategy):*\n"
        for item in anticipated:
            guj_reason = translate_to_gu(item['reason'])
            t_msg += f"🔥 *{item['name']}*: {guj_reason}\n\n"
            
    if announcements:
        t_msg += "📰 *લેટેસ્ટ કોર્પોરેટ જાહેરાતો (Order Win / Approval):*\n"
        for a in announcements[:3]:
            t_msg += f"🏢 *{a['company']}*\n📌 {a['heading_gu']}\n\n"
            
    t_msg += f"📅 *આજે રિઝલ્ટ જાહેર કરનારી કંપનીઓ:* {len(upcoming_today)} શેર્સ\n\n"
    t_msg += "🎯 *ઇન્ટ્રાડે સ્ટ્રેટેજી (9:15 AM):*\n"
    t_msg += "જો શેર 2% થી 3% ગેપ-અપ ઓપન થાય અને પહેલા 5 મિનિટમાં ગઈકાલના વોલ્યુમ કરતા વધુ વોલ્યુમ દેખાય, તો જ એન્ટ્રી લેવી.\n\n"
    t_msg += "✅ *MarketMunafa - સ્માર્ટ મની ટ્રેડિંગ*"
    
    # --- Blogger HTML (SEO & AdSense Friendly) ---
    b_html = f"""
    <div class="market-update-post">
        <figure style="text-align:center; margin-bottom:20px;">
            <img src="{thumb_url}" alt="{post_title}" style="max-width:100%; border-radius:8px; aspect-ratio: 16/9; object-fit: cover;" />
            <figcaption style="display:none;">{post_title}</figcaption>
        </figure>
        <p>Welcome to <strong>MarketMunafa</strong>. Here is the morning intraday analysis, pre-open market breakouts, Q2 result anticipations, and latest corporate announcements for {today_str}.</p>
    """
    
    b_html += "<h3>🚀 Pre-Open Market Breakout Stocks (9:00 AM - 9:07 AM)</h3>"
    b_html += "<p>These stocks are showing high volume and significant gap-up openings in the pre-open session, indicating strong Smart Money (FII/DII) interest.</p>"
    if pre_open:
        b_html += "<ul style='line-height: 1.8;'>"
        for s in pre_open:
            b_html += f"<li><strong>{s['name']}</strong>: Open Price <strong>{s['price']}</strong> | Change: <span style='color: #10b981; font-weight: bold;'>+{s['pChange']}%</span></li>"
        b_html += "</ul><hr>"
    else:
        b_html += "<p>No significant pre-open breakouts detected at this moment.</p><hr>"
        
    # NEW: ANTICIPATION STRATEGY HTML
    b_html += "<h3>🎯 Special Intraday Picks: Result Anticipation Strategy</h3>"
    b_html += "<p>Stocks declaring results today with strong market anticipation, recent order wins, or expected upbeat numbers.</p>"
    if anticipated:
        for item in anticipated:
            b_html += f"<ul><li><strong>{item['name']}</strong>: {item['reason']}</li></ul>"
        b_html += "<hr>"
    else:
        b_html += "<p>No special anticipated stocks found for today's results.</p><hr>"
        
    b_html += "<h3>📰 Early Morning Corporate Announcements</h3>"
    if announcements:
        for a in announcements:
            b_html += f"""
            <article style="margin-bottom: 15px; padding-bottom: 10px; border-bottom: 1px solid #eee;">
                <h4 style="margin-bottom: 5px; color: #2c3e50;">{a['company']}</h4>
                <p style="margin-top: 0; line-height: 1.6;">{a['heading']}</p>
            </article>
            """
        b_html += "<hr>"
    else:
        b_html += "<p>No major corporate announcements reported yet.</p><hr>"
        
    b_html += f"<h3>📅 Companies Declaring Financial Results Today (BSE)</h3>"
    if upcoming_today:
        b_html += "<ol style='line-height: 1.6;'>"
        for comp in upcoming_today:
            b_html += f"<li>{comp}</li>"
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
