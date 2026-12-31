import os
import re
import json
import html
import time
import hashlib
import sqlite3
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import requests
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

from web_publisher import (
    fetch_existing_posts,
    publish_multilingual_to_website,
)

try:
    from news_photo_thumb import create_editorial_news_thumbnail
except ImportError:
    create_editorial_news_thumbnail = None

# ================= CONFIGURATION =================
IST_TZ = timezone(timedelta(hours=5, minutes=30))
ACTIVE_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip('"\' ')

SITE_BASE_URL = (
    os.environ.get("SITE_BASE_URL") or "https://marketmunafa.com"
).strip('"\' ').rstrip("/")
SITE_LOGO_URL = os.environ.get("SITE_LOGO_URL", f"{SITE_BASE_URL}/logo.png").strip('"\' ')
AUTHOR_NAME = os.environ.get("AUTHOR_NAME", "Sachin Patel").strip('"\' ')

# Default to EN + HI native SEO pages + instant full-post Google Translate for all other languages
ALL_SUPPORTED_LANGS = ("en", "gu", "hi", "ta", "te")
_env_langs = [x.strip().lower() for x in os.environ.get("PUBLISH_LANGS", "en,hi").split(",") if x.strip()]
ACTIVE_LANGS = tuple(lc for lc in ALL_SUPPORTED_LANGS if lc in _env_langs) or ALL_SUPPORTED_LANGS
if "en" not in ACTIVE_LANGS:
    ACTIVE_LANGS = ("en",) + ACTIVE_LANGS

MAX_STOCKS_IN_NEWS = int(os.environ.get("MAX_STOCKS_IN_NEWS", "8"))
SEEN_DB_FILE = "intraday_seen.sqlite3"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

LANG_UI = {
    "en": {
        "name": "English",
        "btn": "English",
        "in_lang": "en-IN",
        "font_css": "'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "Morning Market Brief • Official NSE/BSE Filings",
        "also_read": "Also Read on Market Munafa",
        "orders_lbl": "Live Corporate Order Wins Tracker",
        "results_lbl": "Quarterly Results Dashboard",
        "live_lbl": "Live Market Screener (TradingView)",
        "disclaimer_lbl": "Disclaimer",
        "disclaimer_txt": "This morning brief compiles official corporate announcements (NSE/BSE Regulation 30 filings) purely for educational and informational purposes. It is not SEBI-registered investment advice, buy/sell tips, or intraday target recommendations.",
    },
    "gu": {
        "name": "Gujarati",
        "btn": "ગુજરાતી",
        "in_lang": "gu-IN",
        "font_css": "'Noto Sans Gujarati', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "મોર્નિંગ માર્કેટ બ્રીફ • સત્તાવાર NSE/BSE ફાઈલિંગ",
        "also_read": "Market Munafa પર વધુ વાંચો",
        "orders_lbl": "લાઈવ કોર્પોરેટ ઓર્ડર ટ્રેકર",
        "results_lbl": "ક્વાર્ટરલી રિઝલ્ટ્સ ડેશબોર્ડ",
        "live_lbl": "લાઈવ માર્કેટ સ્ક્રીનર (TradingView)",
        "disclaimer_lbl": "ડિસ્ક્લેમર",
        "disclaimer_txt": "આ મોર્નિંગ બ્રીફ માત્ર સત્તાવાર NSE/BSE કોર્પોરેટ જાહેરાતો (Regulation 30) પર આધારિત શૈક્ષણિક માહિતી છે. આ કોઈ SEBI-રજિસ્ટર્ડ રોકાણ સલાહ, ઇન્ટ્રાડે ટાર્ગેટ કે ખરીદ-વેચાણની ટિપ્સ નથી.",
    },
    "hi": {
        "name": "Hindi",
        "btn": "हिन्दी",
        "in_lang": "hi-IN",
        "font_css": "'Noto Sans Devanagari', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "मॉर्निंग मार्केट ब्रीफ • आधिकारिक NSE/BSE फाइलिंग",
        "also_read": "Market Munafa पर यह भी पढ़ें",
        "orders_lbl": "लाइव कॉर्पोरेट ऑर्डर ट्रैकर",
        "results_lbl": "तिमाही नतीजे डैशबोर्ड",
        "live_lbl": "लाइव मार्केट स्क्रीनर (TradingView)",
        "disclaimer_lbl": "डिस्क्लेमर",
        "disclaimer_txt": "यह मॉर्निंग ब्रीफ केवल आधिकारिक NSE/BSE कॉर्पोरेट फाइलिंग पर आधारित जानकारी और शैक्षणिक उद्देश्य के लिए है। यह कोई SEBI-रजिस्टर्ड निवेश सलाह या इंट्राडे टारगेट नहीं है।",
    },
    "ta": {
        "name": "Tamil",
        "btn": "தமிழ்",
        "in_lang": "ta-IN",
        "font_css": "'Noto Sans Tamil', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "காலை சந்தை சுருக்கம் • அதிகாரப்பூர்வ NSE/BSE அறிவிப்புகள்",
        "also_read": "Market Munafa-வில் மேலும் படிக்க",
        "orders_lbl": "கார்ப்பரேட் ஆர்டர் டிராக்கர்",
        "results_lbl": "காலாண்டு முடிவுகள்",
        "live_lbl": "நேரலை சந்தை ஸ்கிரீனர்",
        "disclaimer_lbl": "பொறுப்புத் துறப்பு",
        "disclaimer_txt": "இது அதிகாரப்பூர்வ NSE/BSE அறிவிப்புகளின் அடிப்படையில் தகவல் நோக்கத்திற்காக மட்டுமே வழங்கப்படுகிறது. இது முதலீட்டு ஆலோசனை அல்ல.",
    },
    "te": {
        "name": "Telugu",
        "btn": "తెలుగు",
        "in_lang": "te-IN",
        "font_css": "'Noto Sans Telugu', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "మార్నింగ్ మార్కెట్ బ్రీఫ్ • అధికారిక NSE/BSE ఫైలింగ్స్",
        "also_read": "Market Munafa లో మరిన్ని వార్తలు",
        "orders_lbl": "కార్పొరేట్ ఆర్డర్ ట్రాకర్",
        "results_lbl": "త్రైమాసిక ఫలితాలు",
        "live_lbl": "లైవ్ మార్కెట్ స్క్రీనర్",
        "disclaimer_lbl": "గమనిక (Disclaimer)",
        "disclaimer_txt": "ఈ సమాచారం అధికారిక NSE/BSE కార్పొరేట్ ప్రకటనల ఆధారంగా కేవలం అవగాహన కోసం మాత్రమే. ఇది పెట్టుబడి సలహా కాదు.",
    },
}

# Material positive/noteworthy SEBI Reg 30 corporate events (100% legal public disclosures)
MATERIAL_EVENT_RE = re.compile(
    r"\b("
    r"work\s+orders?|purchase\s+orders?|supply\s+orders?|epc\s+(?:order|contract)|"
    r"letter\s+of\s+(?:award|intent|acceptance)|\bloa\b|\bloi\b|l1\s+bidder|bagged|awarded|"
    r"financial\s+results?|quarterly\s+results?|dividend|bonus\s+issue|stock\s+split|buyback|"
    r"acquisition|joint\s+venture|strategic\s+partnership|commissioning|commercial\s+production|"
    r"capacity\s+expansion|usfda|drug\s+approval|fund\s+raising|qip|preferential\s+issue|"
    r"demerger|merger|amalgamation|order\s+worth|contract\s+worth"
    r")\b",
    flags=re.I,
)

ROUTINE_NOISE_RE = re.compile(
    r"\b("
    r"loss\s+of\s+share|duplicate\s+share|trading\s+window|newspaper\s+publication|"
    r"regulation\s+74|reconciliation\s+of\s+share|scrutinizer|voting\s+results|"
    r"postal\s+ballot|notice\s+of\s+agm|notice\s+of\s+egm|esop|esos|registered\s+office|"
    r"compliance\s+certificate|investor\s+complaints|corporate\s+governance|book\s+closure|"
    r"clarification\s+on\s+price|spurt\s+in\s+volume|movement\s+in\s+price|"
    r"gst\s+order|gst\s+demand|tax\s+demand|show\s+cause|penalty|imposition\s+of\s+fine|"
    r"court\s+order|tribunal|nclt|audio\s+recording|video\s+recording|transcript|analyst\s+meet"
    r")\b",
    flags=re.I,
)

BANNED_AI_AND_SEBI_PHRASES = [
    "buy above", "sell below", "target price", "price target", "stop loss", "stoploss",
    "intraday call", "intraday tips", "guaranteed profit", "multibagger", "will surge",
    "will rally", "strong buy", "must buy", "buy now", "sell now",
    "ટાર્ગેટ પ્રાઇસ", "સ્ટોપ લોસ", "ખરીદી કરો", "શેર વધશે", "મલ્ટીબેગર",
    "टारगेट प्राइस", "स्टॉप लॉस", "खरीदारी करें", "शेयर भागेगा", "मल्टीबैगर",
    "delve into", "tapestry", "in conclusion", "in summary", "game-changer",
    "moreover,", "furthermore,", "additionally,", "notably,", "crucially,",
    "looking ahead,", "going forward,", "in this article", "let's explore",
    "વધુમાં,", "વધુમાં જણાવીએ તો", "તદુપરાંત", "આ ઉપરાંત,", "નોંધનીય છે કે",
    "ઉલ્લેખનીય છે કે", "એકંદરે,", "અંતમાં,", "આ લેખમાં", "ચાલો જાણીએ",
    "इसके अलावा", "इसके अतिरिक्त", "गौरतलब है कि", "निष्कर्ष के तौर पर",
    "संक्षेप में", "कुल मिलाकर", "इस लेख में", "आइए जानते हैं",
    "ai-generated", "automated bot", "chatgpt", "gemini ai", "બોટ દ્વારા", "बॉट द्वारा",
]

HUMAN_NEWSROOM_RULES = """
STRICT 100% HUMAN-WRITTEN & SEBI-COMPLIANT FINANCIAL JOURNALISM RULES:
- Write like a real senior Indian business journalist (Mint / Economic Times / Divya Bhaskar / Gujarat Samachar) filing a crisp morning "Stocks in Focus" brief before 9:15 AM IST.
- ZERO SEBI VIOLATIONS: NEVER write "Buy", "Sell", "Target", "Stop Loss", "Breakout call", or price predictions. Stick 100% to verified corporate disclosures (order wins, quarterly results, dividends, buybacks, USFDA approvals, capex/acquisitions).
- ZERO AI / BOT PHRASES: Strictly ban "delve", "robust", "pivotal", "moreover", "furthermore", "additionally", "notably", "in conclusion", "looking ahead", "in this article", "વધુમાં,", "તદુપરાંત", "નોંધનીય છે કે", "એકંદરે,", "અંતમાં,", "આ લેખમાં", "ચાલો જાણીએ", "इसके अलावा", "गौरतलब है कि", "कुल मिलाकर", "निष्कर्ष के तौर पर".
- NATURAL HUMAN RHYTHM: Start straight with the real news in sentence 1. Keep paragraphs short (2-3 sentences, max 70 words). At most 1 em-dash ("—") in the entire article. No numbered H2 headings ("1. ...").
- ZERO UNVERIFIED NUMBERS: Use ONLY rupee values, client names, and dates present in the verified disclosure data below.
""".strip()


# ================= CORE HELPERS =================
def get_ist_now() -> datetime:
    return datetime.now(IST_TZ)


def strip_html(s: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(s or "")).split())


def init_seen_db():
    conn = sqlite3.connect(SEEN_DB_FILE)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS published_days (day_key TEXT PRIMARY KEY, slug TEXT, created_at TEXT)"
    )
    conn.commit()
    return conn


def is_day_already_published(conn, day_key: str) -> bool:
    cur = conn.execute("SELECT 1 FROM published_days WHERE day_key = ?", (day_key,))
    return cur.fetchone() is not None


def mark_day_published(conn, day_key: str, slug: str):
    conn.execute(
        "INSERT OR REPLACE INTO published_days (day_key, slug, created_at) VALUES (?, ?, ?)",
        (day_key, slug, get_ist_now().isoformat(timespec="seconds")),
    )
    conn.commit()


def get_gemini_keys() -> list[str]:
    raw_keys = [
        os.environ.get("GEMINI_API_KEY_1", ""),
        os.environ.get("GEMINI_API_KEY_2", ""),
        os.environ.get("GEMINI_API_KEY", ""),
        os.environ.get("GEMINI_API_KEYS", ""),
    ]
    keys = []
    for rk in raw_keys:
        for k in re.split(r"[\s,;]+", rk):
            if len(k.strip()) > 10 and k.strip() not in keys:
                keys.append(k.strip())
    if not keys:
        raise ValueError("No GEMINI_API_KEY found in environment secrets.")
    return keys


def parse_json_safely(raw_text: str):
    if not raw_text:
        return None
    txt = re.sub(r"^```json\s*|\s*```$", "", str(raw_text).strip(), flags=re.I).strip()
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    cand = m.group(0) if m else txt
    for strict_mode in (True, False):
        try:
            return json.loads(cand, strict=strict_mode)
        except Exception:
            pass
    try:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", cand), strict=False)
    except Exception:
        return None


def call_gemini_json(prompt: str, temperature: float = 0.35) -> dict:
    keys = get_gemini_keys()
    last_err = None
    for attempt in range(1, 4):
        for key in keys:
            try:
                client = genai.Client(api_key=key)
                resp = client.models.generate_content(
                    model=ACTIVE_MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=temperature,
                    ),
                )
                parsed = parse_json_safely((resp.text or "").strip())
                if isinstance(parsed, dict):
                    return parsed
            except Exception as exc:
                last_err = exc
                time.sleep(1.5)
    raise RuntimeError(f"Gemini JSON generation failed: {last_err}")


# ================= 100% LEGAL PUBLIC DISCLOSURE COLLECTORS =================
def collect_recent_site_orders(hours_back: int = 48) -> list[dict]:
    """Reads verified recent corporate order wins from Market Munafa's own orders/data.json."""
    items = []
    cutoff = get_ist_now() - timedelta(hours=hours_back)
    try:
        url = f"{SITE_BASE_URL}/orders/data.json?v={int(time.time())}"
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return items
        rows = r.json()
        if not isinstance(rows, list):
            return items
        for o in rows[:40]:
            if not isinstance(o, dict):
                continue
            iso_raw = str(o.get("iso_date") or "").strip()
            if iso_raw:
                try:
                    dt = datetime.fromisoformat(iso_raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=IST_TZ)
                    if dt < cutoff:
                        continue
                except Exception:
                    continue
            comp = str(o.get("company_name") or "").strip()
            if not comp:
                continue
            val_disp = str(o.get("order_value_display") or "Undisclosed").strip()
            client = str(o.get("client_name") or "-").strip()
            summary = str(o.get("scope_summary") or "").strip()
            items.append({
                "company": comp,
                "category": "Order Win",
                "headline": f"New order worth {val_disp}" + (f" from {client}" if client not in ("-", "") else ""),
                "detail": summary or f"Order value: {val_disp}, Client: {client}",
                "source": "NSE/BSE Filing",
                "article_url": str(o.get("article_url") or "").strip(),
                "filing_url": str(o.get("filing_url") or "").strip(),
                "priority": 100 if float(o.get("order_value_cr") or 0) >= 50 else 85,
            })
    except Exception as exc:
        print(f"ℹ️ Could not read orders/data.json: {exc}")
    return items


def collect_bse_public_announcements(days_back: int = 1) -> list[dict]:
    """Reads official public BSE Regulation 30 corporate announcements (NO live price scraping)."""
    items = []
    now_ist = get_ist_now()
    prev_ymd = (now_ist - timedelta(days=days_back)).strftime("%Y%m%d")
    today_ymd = now_ist.strftime("%Y%m%d")
    hdrs = dict(HEADERS)
    hdrs.update({"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com"})

    for page_no in range(1, 5):
        api_url = (
            f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
            f"?pageno={page_no}&strCat=-1&strPrevDate={prev_ymd}&strScrip=&strSearch=P&strToDate={today_ymd}&strType=C&subcategory=-1"
        )
        try:
            r = requests.get(api_url, headers=hdrs, timeout=12)
            if r.status_code != 200:
                break
            rows = (r.json() or {}).get("Table", [])
            if not rows:
                break
            for row in rows:
                comp = str(row.get("SLONGNAME") or "").strip()
                subj = str(row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
                more = str(row.get("MORE") or "").strip()
                subcat = str(row.get("SUBCATNAME") or row.get("CATEGORYNAME") or "").strip()
                attach = str(row.get("ATTACHMENTNAME") or "").strip()
                blob = f"{subj} {more} {subcat}"
                if not comp or not subj:
                    continue
                if ROUTINE_NOISE_RE.search(blob):
                    continue
                if not MATERIAL_EVENT_RE.search(blob):
                    continue
                filing_url = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attach}" if attach else ""
                cat_lbl = "Corporate Update"
                low = blob.lower()
                if any(k in low for k in ("order", "contract", "loa", "l1")):
                    cat_lbl = "Order / Contract"
                elif "result" in low:
                    cat_lbl = "Quarterly Results"
                elif any(k in low for k in ("dividend", "buyback", "bonus", "split")):
                    cat_lbl = "Corporate Action"
                elif any(k in low for k in ("acquisition", "joint venture", "merger", "demerger")):
                    cat_lbl = "M&A / JV"
                elif any(k in low for k in ("usfda", "approval", "commissioning", "expansion")):
                    cat_lbl = "Business Expansion"
                items.append({
                    "company": comp,
                    "category": cat_lbl,
                    "headline": strip_html(subj)[:160],
                    "detail": strip_html(more or subj)[:240],
                    "source": "BSE Filing",
                    "article_url": "",
                    "filing_url": filing_url,
                    "priority": 75 if cat_lbl in ("Order / Contract", "Quarterly Results", "Corporate Action") else 65,
                })
        except Exception as exc:
            print(f"ℹ️ BSE announcements page {page_no} warning: {exc}")
            break
    return items


def _parse_rss_datetime(pub_raw: str):
    """Parses RSS/NSE dates using Python built-in libraries only."""
    raw = re.sub(r"\bIST\b", "+0530", str(pub_raw or "").strip())
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            return dt.replace(tzinfo=IST_TZ) if dt.tzinfo is None else dt.astimezone(IST_TZ)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.replace(tzinfo=IST_TZ) if dt.tzinfo is None else dt.astimezone(IST_TZ)
    except Exception:
        pass
    cleaned = re.sub(r"\s*[+-]\d{4}$", "", raw).strip()
    for fmt in (
        "%d-%b-%Y %H:%M:%S",
        "%d-%B-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d-%b-%Y",
        "%d/%m/%Y",
    ):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=IST_TZ)
        except Exception:
            continue
    return None


def _xml_child_text(node, names: set[str]) -> str:
    for ch in list(node):
        tag_local = ch.tag.rsplit("}", 1)[-1].lower()
        if tag_local in names and ch.text:
            return ch.text.strip()
    return ""


def collect_nse_rss_announcements() -> list[dict]:
    """Reads official public NSE Corporate Announcements RSS feed using Python built-in XML parser."""
    items = []
    try:
        r = requests.get(
            "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
            headers=HEADERS,
            timeout=12,
        )
        if r.status_code != 200 or not r.content:
            return items
        root = ET.fromstring(r.content)
        nodes = [n for n in root.iter() if n.tag.rsplit("}", 1)[-1].lower() in ("item", "entry")]
        cutoff = get_ist_now() - timedelta(hours=36)
        for node in nodes[:120]:
            title = strip_html(html.unescape(_xml_child_text(node, {"title"})))
            summary = strip_html(html.unescape(_xml_child_text(node, {"description", "summary"})))
            link = _xml_child_text(node, {"link"}).strip()
            if not link:
                for ch in list(node):
                    if ch.tag.rsplit("}", 1)[-1].lower() == "link" and ch.attrib.get("href"):
                        link = ch.attrib["href"].strip()
                        break
            pub_raw = _xml_child_text(node, {"pubdate", "published", "updated"})
            dt = _parse_rss_datetime(pub_raw)
            if dt is not None and dt < cutoff:
                continue
            blob = f"{title} {summary}"
            if not title or ROUTINE_NOISE_RE.search(blob) or not MATERIAL_EVENT_RE.search(blob):
                continue
            comp = re.split(r"\s[-–—:|]\s", title, maxsplit=1)[0].strip()
            items.append({
                "company": comp[:60],
                "category": "NSE Corporate Filing",
                "headline": title[:160],
                "detail": summary[:240] or title[:240],
                "source": "NSE Filing",
                "article_url": "",
                "filing_url": link,
                "priority": 70,
            })
    except Exception as exc:
        print(f"ℹ️ NSE RSS warning: {exc}")
    return items


def select_top_stocks_in_news(limit: int = MAX_STOCKS_IN_NEWS) -> list[dict]:
    """Deduplicates by company and selects up to `limit` verified, high-impact corporate disclosures."""
    pool = collect_recent_site_orders(48) + collect_bse_public_announcements(1) + collect_nse_rss_announcements()
    pool.sort(key=lambda x: x.get("priority", 0), reverse=True)

    selected = []
    seen_norm = set()
    for item in pool:
        norm = re.sub(r"[^a-z0-9]", "", item["company"].lower())[:14]
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


# ================= HUMAN-WRITTEN VALIDATION & CONTENT GENERATION =================
def validate_article_clean(data: dict, lang_code: str) -> list[str]:
    errs = []
    body = str(data.get("body_html") or "")
    title = str(data.get("seo_title") or "")
    meta = str(data.get("meta_description") or "")
    faqs = data.get("faqs") or []
    blob = f"{title} {meta} {strip_html(body)} " + " ".join(f"{f.get('q','')} {f.get('a','')}" for f in faqs if isinstance(f, dict))
    low = blob.lower()

    if len(title) < 28 or len(title) > 105:
        errs.append(f"seo_title length ({len(title)}) must be 30-95 chars.")
    if len(meta) < 85 or len(meta) > 160:
        errs.append(f"meta_description length ({len(meta)}) must be 90-155 chars.")
    if "<table" not in body.lower():
        errs.append("body_html must contain a clean HTML <table> summarizing the stocks in focus.")
    if re.match(r"^\s*<h[1-3]\b", body, flags=re.I):
        errs.append("body_html must start with an opening <p> paragraph, not a heading.")
    if blob.count("—") > 2:
        errs.append("Too many em-dashes ('—'). Keep at most 1.")
    if len(faqs) < 3:
        errs.append("Must include 3 concise factual FAQs.")

    hits = [p for p in BANNED_AI_AND_SEBI_PHRASES if p in low]
    if hits:
        errs.append(f"Banned AI/SEBI-unsafe phrases detected: {hits[:5]}")
    return errs


def generate_stocks_in_news_lang(stocks: list[dict], lang_code: str, date_display: str) -> dict:
    lang_name = LANG_UI[lang_code]["name"]
    stocks_json = json.dumps(stocks, ensure_ascii=False, indent=2)

    if lang_code == "gu":
        voice_note = (
            "દિવ્ય ભાસ્કર / ગુજરાત સમાચાર બિઝનેસ ડેસ્ક જેવી એકદમ કુદરતી, સીધી અને બોલચાલની ગુજરાતીમાં લખો. "
            "અંગ્રેજીનું શાબ્દિક ભાષાંતર બિલકુલ ન કરવું. ટેબલના હેડર અને વિગતો 100% ગુજરાતીમાં રાખવા (`કંપની`, `અપડેટ પ્રકાર`, `મુખ્ય વિગત`, `સ્ત્રોત`)."
        )
    elif lang_code == "hi":
        voice_note = (
            "दैनिक भास्कर / मिंट हिन्दी जैसी सहज, बोलचाल की बिजनेस हिन्दी में लिखें। "
            "टेबल के हेडर और विवरण 100% हिन्दी में रखें (`कंपनी`, `अपडेट प्रकार`, `मुख्य विवरण`, `स्रोत`)।"
        )
    elif lang_code == "ta":
        voice_note = "Write in crisp, contemporary Dinamalar/Dinamani Tamil business journalism style with Tamil table headers."
    elif lang_code == "te":
        voice_note = "Write in crisp, contemporary Eenadu/Sakshi Telugu business journalism style with Telugu table headers."
    else:
        voice_note = (
            "Write in plain, sharp Mint / Economic Times Mumbai morning desk English. "
            "Table headers: Company | Corporate Trigger | Key Verified Detail | Filing Source."
        )

    prompt = f"""
You are Sachin Patel, financial editor of Market Munafa, writing the daily morning "Stocks in Focus Today" brief for {date_display} in {lang_name}.

{HUMAN_NEWSROOM_RULES}

LANGUAGE & VOICE INSTRUCTION:
{voice_note}

VERIFIED OFFICIAL NSE/BSE CORPORATE FILINGS FOR TODAY ({len(stocks)} STOCKS):
{stocks_json}

REQUIREMENTS:
1. Open `body_html` directly with a crisp 2-sentence `<p>` lead highlighting the top 2-3 headline stocks (no leading `<h2>`).
2. Include ONE clean, plain HTML `<table>` (no inline border/style attributes) summarizing all {len(stocks)} stocks with their verified filing details.
3. Follow with 2 natural, non-numbered `<h2>` sections grouping the key themes (e.g., fresh order wins and key corporate announcements) in crisp 2-3 sentence paragraphs.
4. Strictly ZERO buy/sell calls, ZERO target prices, ZERO stop-losses, ZERO live stock price guesses.
5. Keep all digits in English numerals (`0-9`, e.g., `₹159`). Keep official company names and NSE/BSE/SEBI acronyms in English.
6. Put 3 factual FAQs strictly inside `faqs` (NOT inside `body_html`).

Return ONLY valid JSON:
{{
  "seo_title": "Crisp factual {lang_name} headline (42-82 chars) e.g. Stocks to Watch Today ({date_display}): Company1, Company2 & Others in Focus",
  "meta_description": "Complete 110-150 char {lang_name} summary naming top 3-4 stocks and their official NSE/BSE corporate updates.",
  "body_html": "<p>Opening lead...</p><table>...</table><h2>...</h2><p>...</p>",
  "faqs": [
    {{"q": "Question 1 in {lang_name}?", "a": "Concise 1-2 sentence factual answer."}},
    {{"q": "Question 2 in {lang_name}?", "a": "Concise 1-2 sentence factual answer."}},
    {{"q": "Question 3 in {lang_name}?", "a": "Concise 1-2 sentence factual answer."}}
  ]
}}
"""
    draft = call_gemini_json(prompt, temperature=0.4)
    errs = validate_article_clean(draft, lang_code)
    if errs:
        err_lines = "\n- ".join(errs)
        fix_prompt = f"""
Fix EVERY issue below in this {lang_name} JSON draft while keeping all verified facts 100% accurate and strictly human-written (zero AI clichés, zero buy/sell/target/stop-loss advice):
ISSUES TO FIX:
- {err_lines}

CURRENT JSON:
{json.dumps(draft, ensure_ascii=False)}

Return ONLY the fixed valid JSON with keys: seo_title, meta_description, body_html, faqs.
"""
        draft = call_gemini_json(fix_prompt, temperature=0.2)
        rem_errs = validate_article_clean(draft, lang_code)
        if rem_errs:
            raise ValueError(f"[{lang_code}] Failed quality gate: {rem_errs}")
    return draft


def wrap_tables(html_str: str) -> str:
    cleaned = re.sub(r"<table\b[^>]*>", "<table>", str(html_str or ""), flags=re.I)
    return re.sub(r"(<table\b.*?</table>)", r'<div class="mm-table-wrap">\1</div>', cleaned, flags=re.I | re.S)


# ================= FULL-POST GOOGLE TRANSLATE SWITCHER (EN + HI NATIVE + ALL INDIAN/GLOBAL LANGUAGES) =================
MM_GT_QUICK_LANGS = [
    ("gu", "ગુજરાતી"),
    ("mr", "मराठी"),
    ("bn", "বাংলা"),
    ("ta", "தமிழ்"),
    ("te", "తెలుగు"),
    ("kn", "ಕನ್ನಡ"),
    ("ml", "മലയാളം"),
    ("ur", "اردو"),
]

MM_GT_MORE_LANGS = [
    ("pa", "ਪੰਜਾਬੀ (Punjabi)"),
    ("or", "ଓଡ଼ିଆ (Odia)"),
    ("as", "অসমীয়া (Assamese)"),
    ("ne", "नेपाली (Nepali)"),
    ("gom", "कोंकणी (Konkani)"),
    ("mai", "मैथिली (Maithili)"),
    ("doi", "डोगरी (Dogri)"),
    ("sa", "संस्कृतम् (Sanskrit)"),
    ("sd", "सिंधी (Sindhi)"),
    ("bho", "भोजपुरी (Bhojpuri)"),
    ("mni-Mtei", "Manipuri (Meiteilon)"),
    ("lus", "Mizo"),
    ("ar", "العربية (Arabic)"),
    ("es", "Español (Spanish)"),
    ("fr", "Français (French)"),
    ("de", "Deutsch (German)"),
    ("ja", "日本語 (Japanese)"),
    ("zh-CN", "中文 (Chinese)"),
    ("ko", "한국어 (Korean)"),
    ("ru", "Русский (Russian)"),
    ("pt", "Português (Portuguese)"),
    ("id", "Bahasa Indonesia"),
    ("tr", "Türkçe (Turkish)"),
    ("th", "ไทย (Thai)"),
    ("vi", "Tiếng Việt (Vietnamese)"),
    ("sw", "Kiswahili (Swahili)"),
]

MM_GT_ALL_CODES = ",".join([c for c, _ in MM_GT_QUICK_LANGS + MM_GT_MORE_LANGS])

MM_GT_SCRIPT_TEMPLATE = r"""<script>
(function(){
  var SRC_LANG = __MM_SRC_LANG__;
  var INC_LANGS = __MM_INC_LANGS__;
  if(window.__MM_GT_ENGINE_INIT__) return;
  window.__MM_GT_ENGINE_INIT__ = true;

  var gtScriptLoaded = false;
  var pendingTarget = "";

  function mmProtectSiteChromeOnly(){
    document.querySelectorAll(".ticker, .ticker-bar, .market-ticker, [class*='ticker'], header.masthead, .edition-bar, .section-strip, nav.mm-langbar, .ftr-title, svg, code").forEach(function(el){
      el.classList.add("notranslate");
      el.setAttribute("translate", "no");
    });
  }

  function setCookieAll(val){
    var exp = val ? "" : "; expires=Thu, 01 Jan 1970 00:00:00 GMT";
    document.cookie = "googtrans=" + val + exp + "; path=/";
    var h = location.hostname || "";
    if(h && h.indexOf(".") !== -1){
      document.cookie = "googtrans=" + val + exp + "; path=/; domain=" + h;
      var parts = h.split(".");
      if(parts.length >= 2){
        document.cookie = "googtrans=" + val + exp + "; path=/; domain=." + parts.slice(-2).join(".");
      }
    }
  }

  function getGtCookieLang(){
    var m = document.cookie.match(/(?:^|;\s*)googtrans=\/[^\/]+\/([^;\s]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function updateActiveUi(lang){
    document.querySelectorAll(".mm-langbar .mm-gt-btn").forEach(function(el){
      el.classList.toggle("mm-gt-active", el.getAttribute("data-mm-lang") === lang);
    });
    document.querySelectorAll(".mm-gt-select, #mm-top-gt-select").forEach(function(sel){
      var foundOpt = Array.prototype.some.call(sel.options, function(o){ return o.value === lang; });
      sel.value = foundOpt ? lang : "";
    });
    var st = document.getElementById("mm-gt-status");
    var stTxt = document.getElementById("mm-gt-status-txt");
    if(st && stTxt){
      if(lang && lang !== SRC_LANG){
        stTxt.textContent = "Google Translate (" + lang.toUpperCase() + ")";
        st.style.display = "block";
      } else {
        st.style.display = "none";
      }
    }
  }

  function applyCombo(targetLang, tries){
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      combo.value = targetLang;
      combo.dispatchEvent(new Event("change", { bubbles: true }));
      updateActiveUi(targetLang);
      return;
    }
    if(tries > 0){
      setTimeout(function(){ applyCombo(targetLang, tries - 1); }, 250);
    }
  }

  window.mmGtInit = function(){
    if(window.google && google.translate && google.translate.TranslateElement){
      var host = document.getElementById("mm_gt_host");
      if(!host){
        host = document.createElement("div");
        host.id = "mm_gt_host";
        host.className = "notranslate";
        host.setAttribute("translate", "no");
        host.style.cssText = "display:none !important;position:absolute;left:-9999px;";
        document.body.appendChild(host);
      }
      new google.translate.TranslateElement({
        pageLanguage: SRC_LANG,
        includedLanguages: INC_LANGS,
        autoDisplay: false
      }, "mm_gt_host");
      if(pendingTarget){
        var t = pendingTarget;
        pendingTarget = "";
        applyCombo(t, 28);
      }
    }
  };

  function loadGtScript(){
    if(gtScriptLoaded) return;
    gtScriptLoaded = true;
    var s = document.createElement("script");
    s.src = "https://translate.google.com/translate_a/element.js?cb=mmGtInit";
    s.async = true;
    document.head.appendChild(s);
  }

  window.mmClearGtCookie = function(){
    setCookieAll("");
  };

  window.mmResetOriginalLang = function(){
    setCookieAll("");
    updateActiveUi(SRC_LANG);
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      combo.value = SRC_LANG;
      combo.dispatchEvent(new Event("change", { bubbles: true }));
    }
    if(document.documentElement.classList.contains("translated-ltr") || document.documentElement.classList.contains("translated-rtl")){
      location.reload();
    }
  };

  window.mmTranslateTo = function(targetLang){
    if(!targetLang || targetLang === SRC_LANG){
      window.mmResetOriginalLang();
      return;
    }
    mmProtectSiteChromeOnly();
    setCookieAll("/" + SRC_LANG + "/" + targetLang);
    updateActiveUi(targetLang);
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      applyCombo(targetLang, 10);
    } else {
      pendingTarget = targetLang;
      loadGtScript();
    }
  };

  var existingLang = getGtCookieLang();
  if(existingLang && existingLang !== SRC_LANG){
    if(document.readyState === "loading"){
      document.addEventListener("DOMContentLoaded", function(){ window.mmTranslateTo(existingLang); });
    } else {
      window.mmTranslateTo(existingLang);
    }
  }
})();
</script>"""


def build_mm_translator_css_and_bar(
    article_dom_id,
    lang_code,
    active_langs,
    live_langs=None,
    locked_entities=None,
    pending_uid="",
    show_pending_fn="",
):
    """
    Generates:
      1. Clean CSS hiding Google Translate's top banner & tooltips, isolating RTL numbers, and styling dark mode.
      2. `<nav class="mm-langbar notranslate" translate="no">` with:
         - Real Native SEO links for English & हिन्दी
         - 1-Click instant Google Translate pills for ગુજરાતી, मराठी, বাংলা, தமிழ், తెలుగు, ಕನ್ನಡ, മലയാളം, اردو
         - Dropdown for ALL other Indian & global spoken languages
      3. Clean JS Engine (lazy-loaded Google Translate) that translates the ENTIRE article naturally while keeping only site chrome & language buttons intact.
    """
    live_set = set(live_langs or active_langs)
    native_btns = []
    for code in active_langs:
        lbl = LANG_UI[code]["btn"]
        if code == lang_code:
            native_btns.append(
                f'<button type="button" class="mm-gt-btn mm-gt-native mm-gt-active" data-mm-lang="{code}" '
                f'aria-current="page" onclick="mmResetOriginalLang()">{html.escape(lbl)}</button>'
            )
        elif code in live_set:
            native_btns.append(
                f'<a class="mm-gt-btn mm-gt-native" data-mm-lang="{code}" href="__MM_URL_{code.upper()}__" '
                f'hreflang="{LANG_UI[code]["in_lang"]}" onclick="mmClearGtCookie()">{html.escape(lbl)}</a>'
            )
        elif show_pending_fn:
            native_btns.append(
                f'<button type="button" class="mm-gt-btn" onclick="{show_pending_fn}(\'{code}\')">{html.escape(lbl)}</button>'
            )

    quick_btns = []
    for code, lbl in MM_GT_QUICK_LANGS:
        if code in active_langs:
            continue
        quick_btns.append(
            f'<button type="button" class="mm-gt-btn mm-gt-pill" data-mm-lang="{code}" '
            f'onclick="mmTranslateTo(\'{code}\')">{html.escape(lbl)}</button>'
        )

    more_opts = ['<option value="">🌐 अन्य भाषा / More Languages ▾</option>']
    for code, lbl in MM_GT_MORE_LANGS:
        if code in active_langs:
            continue
        more_opts.append(f'<option value="{code}">{html.escape(lbl)}</option>')
    more_select = (
        '<select class="mm-gt-select" aria-label="Select Language to Translate" '
        'onchange="if(this.value){mmTranslateTo(this.value);}">'
        + "".join(more_opts)
        + "</select>"
    )

    clean_ents = []
    seen_e = set()
    for ent in (locked_entities or []):
        es = " ".join(str(ent or "").split()).strip()
        if len(es) >= 3 and es.lower() not in seen_e:
            seen_e.add(es.lower())
            clean_ents.append(es)
    clean_ents.sort(key=len, reverse=True)
    ents_json = json.dumps(clean_ents[:60], ensure_ascii=False).replace("</", "<\\/")
    src_lang_js = json.dumps("hi" if lang_code == "hi" else "en")
    art_id_js = json.dumps(str(article_dom_id or ""))
    inc_langs_js = json.dumps(MM_GT_ALL_CODES)

    gt_css = """
  .goog-te-banner-frame, iframe.goog-te-banner-frame, .VIpgJd-ZVi9od-ORHb-OEVmcd, .skiptranslate > iframe { display:none !important; visibility:hidden !important; height:0 !important; }
  body { top:0 !important; position:static !important; }
  #goog-gt-tt, .goog-te-balloon-frame, .VIpgJd-ZVi9od-aZ2wEe-wOHMyf { display:none !important; }
  .goog-text-highlight { background:transparent !important; box-shadow:none !important; }
  span.notranslate { unicode-bidi:isolate; }
  .mm-langbar { display:flex; flex-direction:column; gap:8px; align-items:center; background:#f8fafc; padding:11px 12px; border-radius:10px; border:1px solid #e2e8f0; margin-bottom:18px; }
  .mm-langbar-row { display:flex; flex-wrap:wrap; gap:7px; justify-content:center; align-items:center; width:100%; }
  .mm-gt-btn { padding:7px 13px; border:1.5px solid #cbd5e1; border-radius:7px; background:#ffffff; color:#0f172a; font-weight:700; font-size:13.5px; text-decoration:none; cursor:pointer; line-height:1.25; font-family:inherit; display:inline-flex; align-items:center; transition:all 0.15s ease; }
  .mm-gt-btn:hover { border-color:#0f172a; }
  .mm-gt-btn.mm-gt-active { background:#0f172a !important; border-color:#0f172a !important; color:#ffffff !important; }
  .mm-gt-select { padding:7px 11px; border:1.5px solid #cbd5e1; border-radius:7px; background:#ffffff; color:#0f172a; font-weight:700; font-size:13px; cursor:pointer; max-width:230px; font-family:inherit; }
  .mm-gt-status { display:none; font-size:12px; color:#475569; text-align:center; line-height:1.45; }
  .mm-gt-status button { margin-left:8px; padding:2px 8px; border-radius:5px; border:1px solid #cbd5e1; background:#ffffff; color:#b91c1c; font-weight:700; font-size:11.5px; cursor:pointer; }
  body.dark-mode .mm-langbar { background:#161d28 !important; border-color:#253041 !important; }
  body.dark-mode .mm-gt-btn, body.dark-mode .mm-gt-select { background:#0f141c !important; color:#e2e8f0 !important; border-color:#334155 !important; }
  body.dark-mode .mm-gt-btn.mm-gt-active { background:#ef4444 !important; border-color:#ef4444 !important; color:#ffffff !important; }
  body.dark-mode .mm-gt-status { color:#94a3b8 !important; }
  body.dark-mode .mm-gt-status button { background:#0f141c !important; border-color:#334155 !important; color:#f87171 !important; }
"""

    nav_html = (
        '<nav class="mm-langbar notranslate" translate="no" aria-label="Language & Translator Switcher">'
        '<div class="mm-langbar-row">'
        + "".join(native_btns)
        + "".join(quick_btns)
        + more_select
        + '</div>'
        '<div id="mm-gt-status" class="mm-gt-status notranslate" translate="no">'
        '<span id="mm-gt-status-txt"></span>'
        '<button type="button" onclick="mmResetOriginalLang()">Reset / Original</button>'
        '</div>'
        '</nav>'
        '<div id="mm_gt_host" class="notranslate" translate="no" style="display:none !important;position:absolute;left:-9999px;"></div>'
    )

    gt_script = (
        MM_GT_SCRIPT_TEMPLATE
        .replace("__MM_SRC_LANG__", src_lang_js)
        .replace("__MM_ART_ID__", art_id_js)
        .replace("__MM_LOCKED_ENTS__", ents_json)
        .replace("__MM_INC_LANGS__", inc_langs_js)
    )
    return gt_css, nav_html, gt_script


def build_final_article_html(lang_code: str, data: dict, now_ist: datetime, uid_short: str) -> str:
    ui = LANG_UI[lang_code]
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_disp = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    title = str(data["seo_title"]).strip()
    desc = str(data["meta_description"]).strip()
    body = wrap_tables(data["body_html"])
    faqs = data.get("faqs") or []
    hero_ph = "__MM_THUMB_URL__"

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title[:110],
        "description": desc[:160],
        "articleSection": "Indian Stock Market",
        "inLanguage": ui["in_lang"],
        "isAccessibleForFree": True,
        "mainEntityOfPage": {"@type": "WebPage", "@id": f"__MM_URL_{lang_code.upper()}__"},
        "image": [hero_ph],
        "datePublished": now_iso,
        "dateModified": now_iso,
        "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{SITE_BASE_URL}/about"},
        "publisher": {"@type": "Organization", "name": "Market Munafa", "url": SITE_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
    }, ensure_ascii=False)

    faq_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": str(f.get("q", "")).strip(),
                "acceptedAnswer": {"@type": "Answer", "text": str(f.get("a", "")).strip()},
            }
            for f in faqs if f.get("q") and f.get("a")
        ],
    }, ensure_ascii=False)

    gt_css, langbar_html, gt_script = build_mm_translator_css_and_bar(
        article_dom_id=f"mm-brief-{uid_short}-{lang_code}",
        lang_code=lang_code,
        active_langs=ACTIVE_LANGS,
        live_langs=ACTIVE_LANGS,
    )

    faq_cards = "".join(
        f"<div style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:10px;'>"
        f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{html.escape(str(f['q']))}</h3>"
        f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(str(f['a']))}</p></div>"
        for f in faqs if f.get("q") and f.get("a")
    )

    esc_title = html.escape(title, quote=True)
    return f"""
<script type="application/ld+json">{news_schema}</script>
<script type="application/ld+json">{faq_schema}</script>
<style>
{gt_css}
</style>
<article id="mm-brief-{uid_short}-{lang_code}" style="font-family: {ui['font_css']}; line-height: 1.85; color: #1e293b;">
  <figure style="text-align:center; margin:0 0 16px 0;">
    <img src="{hero_ph}" alt="{esc_title}" title="{esc_title}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; max-width:820px; height:auto; border-radius:12px;" />
    <figcaption style="font-size:12.5px; color:#64748b; margin-top:6px;">{esc_title} | Market Munafa</figcaption>
  </figure>
  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 14px 0;">
    <strong>{html.escape(ui['kicker'])}</strong> &nbsp;|&nbsp; <time datetime="{now_iso}">{ist_disp}</time>
  </p>
  {langbar_html}
  {body}
  <div style="margin:24px 0 18px 0;">
    <h2 style="color:#0f172a; font-size:19px; margin:0 0 12px 0; border-left:4px solid #b91c1c; padding-left:10px;">FAQs</h2>
    {faq_cards}
  </div>
  <div style="margin-top:24px; padding:15px 18px; background:#fffafa; border:1px solid #fecaca; border-left:4px solid #b91c1c; border-radius:8px;">
    <div style="font-size:16px; font-weight:800; color:#0f172a; margin-bottom:9px;">{html.escape(ui['also_read'])}</div>
    <ul style="margin:0; padding-left:20px; line-height:1.75;">
      <li><a href="{SITE_BASE_URL}/orders" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['orders_lbl'])}</a></li>
      <li><a href="{SITE_BASE_URL}/results" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['results_lbl'])}</a></li>
      <li><a href="{SITE_BASE_URL}/live-buying" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['live_lbl'])}</a></li>
    </ul>
  </div>
  <hr style="margin:22px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div style="background:#f8fafc; padding:13px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569;">
    <strong>{html.escape(ui['disclaimer_lbl'])}:</strong> {html.escape(ui['disclaimer_txt'])}
  </div>
</article>
{gt_script}
"""


def main():
    now_ist = get_ist_now()
    day_key = now_ist.strftime("%Y-%m-%d")
    date_display = now_ist.strftime("%d %b %Y")
    custom_slug = f"stocks-in-news-today-{now_ist.strftime('%d-%b-%Y').lower()}"

    conn = init_seen_db()
    if is_day_already_published(conn, day_key):
        print(f"⏭️ Morning Stocks-in-News brief already published for {day_key}. Skipping.")
        return

    recent_posts = fetch_existing_posts(limit=40)
    if any(custom_slug in str(p.get("slug") or p.get("url") or "").lower() for p in (recent_posts or [])):
        print(f"⏭️ Post '{custom_slug}' already exists on website. Marking seen & skipping.")
        mark_day_published(conn, day_key, custom_slug)
        return

    stocks = select_top_stocks_in_news(limit=MAX_STOCKS_IN_NEWS)
    if len(stocks) < 3:
        print(f"ℹ️ Only {len(stocks)} material corporate filings found for {date_display} — skipping thin brief.")
        return

    print(f"📰 Selected {len(stocks)} verified Stocks in News for {date_display}: {[s['company'] for s in stocks]}")
    uid_short = hashlib.md5(day_key.encode()).hexdigest()[:8]

    lang_payloads = {}
    for lc in ACTIVE_LANGS:
        print(f"   ✍️ [{lc.upper()}] Writing human-style Stocks in News brief...")
        draft = generate_stocks_in_news_lang(stocks, lc, date_display)
        final_html = build_final_article_html(lc, draft, now_ist, uid_short)
        lang_payloads[lc] = {
            "title": draft["seo_title"],
            "body_html": final_html,
            "description": draft["meta_description"],
        }
        time.sleep(1.2)

    local_thumb = None
    if create_editorial_news_thumbnail:
        top_names = ", ".join(s["company"].split()[0] for s in stocks[:3])
        local_thumb = create_editorial_news_thumbnail(
            company_name=f"Stocks in Focus ({date_display})",
            headline=f"{top_names} & {len(stocks)} Stocks in News Today",
            badge_text="MORNING BRIEF | NSE/BSE",
            sub_info=f"{len(stocks)} Official Corporate Filings",
            slug_id=f"brief_{uid_short}",
            exchange="NSE/BSE",
        )

    pub_res = publish_multilingual_to_website(
        lang_payloads=lang_payloads,
        labels=["INTRADAY", "MARKET NEWS"],
        thumb_url="",
        local_thumb_path=local_thumb,
        custom_slug=custom_slug,
    )
    mark_day_published(conn, day_key, custom_slug)
    print(f"✅ Published 100% Legal Stocks-in-News Morning Brief: {pub_res.get('url')}")


if __name__ == "__main__":
    main()
