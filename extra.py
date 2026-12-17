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
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone

warnings.filterwarnings("ignore")

import requests
from curl_cffi import requests as c_requests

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

from web_publisher import fetch_existing_posts, publish_multilingual_to_website
from news_photo_thumb import create_editorial_news_thumbnail

# ==========================================
# 1. CONFIGURATION & CREDENTIALS
# ==========================================
IST_TZ = timezone(timedelta(hours=5, minutes=30))
SITE_BASE_URL = (
    os.environ.get("SITE_BASE_URL")
    or "https://marketmunafa.com"
).strip('"\' ').rstrip("/")
SITE_LOGO_URL = os.environ.get("SITE_LOGO_URL", f"{SITE_BASE_URL}/logo.png").strip('"\' ')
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

REQUIRED_TOTAL_SCORE = 200
MAX_AUDIT_FIX_ROUNDS = 4
MIN_ENGLISH_WORDS = 420
DB_PATH = os.environ.get("INTRADAY_DB_PATH", "intraday_seen.sqlite3")
DRAFT_CACHE_FILE = os.environ.get("INTRADAY_DRAFT_CACHE", ".intraday_draft_cache.json")
POST_TO_WEBSITE = os.environ.get("POST_TO_WEBSITE", "true").lower() == "true"
SEND_TO_TELEGRAM = os.environ.get("SEND_TO_TELEGRAM", "true").lower() == "true"

ALL_SUPPORTED_LANGS = ("en", "gu", "hi", "ta", "te")
_env_langs = [x.strip().lower() for x in os.environ.get("PUBLISH_LANGS", "en,gu,hi,ta,te").split(",") if x.strip()]
ACTIVE_LANGS = tuple(lc for lc in ALL_SUPPORTED_LANGS if lc in _env_langs) or ALL_SUPPORTED_LANGS
if "en" not in ACTIVE_LANGS:
    ACTIVE_LANGS = ("en",) + ACTIVE_LANGS

SCRIPT_RANGES = {
    "gu": r"\u0A80-\u0AFF",
    "hi": r"\u0900-\u097F",
    "ta": r"\u0B80-\u0BFF",
    "te": r"\u0C00-\u0C7F",
}

# ભારતીય ભાષાઓના સ્ક્રિપ્ટ-રેશિયો ચેકમાં જરૂરી માર્કેટ શબ્દોને અંગ્રેજી લીકેજ ન ગણવા માટે
ALLOWED_MARKET_LATIN_RE = re.compile(
    r"\b(nifty|bank|nse|bse|pre[\s-]*open|large|mid|small|cap|midcap|smallcap|pivot|pivots|"
    r"pp|s1|s2|r1|r2|cmp|iep|ist|yoy|qoq|ipo|sebi|psu|gst|pe|roe|roce|eps|buy|sell|qty|ratio|"
    r"index|indices|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|am|pm|cr|rs|inr|ltp|ohlc|"
    r"etf|fii|dii|top|movers|intraday|session|stocks?|orders?|watchlist|focus|demand|high|low|spot|buyers?|sellers?|only)\b",
    flags=re.I,
)

LANG_UI = {
    "en": {
        "name": "English", "btn": "English", "in_lang": "en-IN",
        "font_css": "'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "snapshot_lbl": "Market Data Snapshot", "source_lbl": "Source: NSE & BSE Official Data",
        "summary_lbl": "Quick Take", "highlights_lbl": "Key Levels & Movers to Watch",
        "glance_lbl": "Session Setup at a Glance", "faq_lbl": "Frequently Asked Questions",
        "chart_lbl": "Active NSE Movers: Large, Mid & Small Cap Visual Chart",
        "idx_title": "Nifty 50 & Bank Nifty Standard Pivot Levels",
        "po_title": "NSE Pre-Open High Buying Demand (9:00 AM – 9:15 AM IST)",
        "po_desc": "Stocks witnessing higher Buy Quantity compared to Sell Quantity during today's official NSE pre-open session:",
        "ord_mon": "Stocks in Focus: Weekend & Pre-Market Order Wins",
        "ord_day": "Stocks in Focus: Order Wins Announced After Previous Close",
        "ord_desc": "Companies that disclosed new orders/contracts after market hours (track opening price action & volume; educational study only):",
        "scroll_hint": "Scroll inside the box below to view all {n} orders:",
        "lc_title": "1. Large Cap Active Movers (Top 5)", "lc_desc": "Active NIFTY 50 stocks with Standard Pivot levels:",
        "mc_title": "2. Mid Cap Active Movers (Top 5)", "mc_desc": "Active NIFTY Midcap 100 counters:",
        "sc_title": "3. Small Cap Active Movers (Top 5)", "sc_desc": "Active NIFTY Smallcap 100 stocks:",
        "cal_title": "Official BSE Results Calendar",
        "cal_count": "A total of <strong>{n} BSE-listed companies</strong> are scheduled today:",
        "cal_empty": "Check today's official corporate earnings schedule directly on the BSE portal.",
        "cal_link": "View Official BSE Forthcoming Results Schedule",
        "also_read": "Also Read on Market Munafa",
        "tracker_link": "Live Corporate Order Wins Tracker (1M, 3M, 6M, 1Y & Debt-Free)",
        "research_link": "Free Stock Research Tool & Live Fundamental Data",
        "calc_link": "Free Pivot Point, Stock Average, Fundamental Scorecard & SIP Calculators",
        "disclaimer_lbl": "Disclaimer",
        "disclaimer_txt": "This intraday technical data report on Market Munafa is prepared using publicly available NSE/BSE market data and official exchange filings strictly for educational and informational purposes. It is not SEBI-registered investment advice; please consult a SEBI-registered advisor before trading.",
        "th_idx": ("Index", "Spot", "Change", "S1", "Pivot (PP)", "R1"),
        "th_po": ("Symbol", "IEP / Price", "% Move", "Buy Qty", "Sell Qty", "Buy/Sell"),
        "th_stk": ("Stock", "CMP", "% Move", "S1", "Pivot (PP)", "R1"),
        "q_prefix": "Q:",
    },
    "gu": {
        "name": "Gujarati", "btn": "ગુજરાતી", "in_lang": "gu-IN",
        "font_css": "'Noto Sans Gujarati', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "snapshot_lbl": "માર્કેટ ડેટા સમય", "source_lbl": "સ્ત્રોત: NSE અને BSE સત્તાવાર ડેટા",
        "summary_lbl": "ટૂંકમાં", "highlights_lbl": "આજે ધ્યાનમાં રાખવા જેવા મુખ્ય લેવલ્સ",
        "glance_lbl": "એક નજરમાં આજનું બજાર", "faq_lbl": "વારંવાર પૂછાતા પ્રશ્નો (FAQs)",
        "chart_lbl": "સક્રિય NSE શેર્સ: Large, Mid અને Small Cap ચાર્ટ",
        "idx_title": "Nifty 50 અને Bank Nifty સ્ટાન્ડર્ડ પિવોટ લેવલ્સ",
        "po_title": "NSE પ્રી-ઓપન હાઈ બાયિંગ ડિમાન્ડ (સવારે 9:00 – 9:15 IST)",
        "po_desc": "આજના સત્તાવાર NSE પ્રી-ઓપન સેશનમાં વેચવાલી કરતાં વધુ ખરીદી (Buy Qty > Sell Qty) ધરાવતા શેર્સ:",
        "ord_mon": "ફોકસમાં રહેનારા શેર્સ: વીકેન્ડ અને પ્રી-માર્કેટ ઓર્ડર",
        "ord_day": "ફોકસમાં રહેનારા શેર્સ: બજાર બંધ થયા પછી જાહેર થયેલા ઓર્ડર",
        "ord_desc": "બજારના કલાકો પછી નવા ઓર્ડર/કોન્ટ્રાક્ટ જાહેર કરનાર કંપનીઓ (માત્ર શૈક્ષણિક અભ્યાસ માટે):",
        "scroll_hint": "બધા {n} ઓર્ડર જોવા માટે નીચેના બોક્સમાં સ્ક્રોલ કરો:",
        "lc_title": "1. Large Cap સક્રિય શેર્સ (Top 5)", "lc_desc": "સ્ટાન્ડર્ડ પિવોટ લેવલ સાથે NIFTY 50 ના મુખ્ય શેર્સ:",
        "mc_title": "2. Mid Cap સક્રિય શેર્સ (Top 5)", "mc_desc": "NIFTY Midcap 100 ના સક્રિય શેર્સ:",
        "sc_title": "3. Small Cap સક્રિય શેર્સ (Top 5)", "sc_desc": "NIFTY Smallcap 100 ના સક્રિય શેર્સ:",
        "cal_title": "સત્તાવાર BSE પરિણામોનું કેલેન્ડર",
        "cal_count": "આજે કુલ <strong>{n} BSE-લિસ્ટેડ કંપનીઓના</strong> પરિણામો નિર્ધારિત છે:",
        "cal_empty": "આજના કંપની પરિણામોનું સત્તાવાર સમયપત્રક સીધું BSE પોર્ટલ પર જુઓ.",
        "cal_link": "સત્તાવાર BSE પરિણામ સમયપત્રક જુઓ",
        "also_read": "Market Munafa પર વધુ વાંચો",
        "tracker_link": "લાઈવ કોર્પોરેટ ઓર્ડર ટ્રેકર (1M, 3M, 6M, 1Y અને દેવામુક્ત કંપનીઓ)",
        "research_link": "ફ્રી સ્ટોક રિસર્ચ ટૂલ અને લાઈવ ફંડામેન્ટલ ડેટા",
        "calc_link": "ફ્રી પિવોટ પોઈન્ટ, સ્ટોક એવરેજ, સ્કોરકાર્ડ અને SIP કેલ્ક્યુલેટર",
        "disclaimer_lbl": "ડિસ્ક્લેમર",
        "disclaimer_txt": "Market Munafa પરનો આ ઇન્ટ્રાડે ટેકનિકલ ડેટા રિપોર્ટ માત્ર શૈક્ષણિક અને માહિતીના હેતુ માટે સત્તાવાર NSE/BSE ડેટા પર આધારિત છે. આ કોઈ SEBI-રજિસ્ટર્ડ રોકાણ કે ટ્રેડિંગ સલાહ નથી.",
        "th_idx": ("ઈન્ડેક્સ", "સ્પોટ", "ફેરફાર", "S1", "Pivot (PP)", "R1"),
        "th_po": ("સિમ્બોલ", "ભાવ (IEP)", "% ફેરફાર", "ખરીદી (Buy)", "વેચાણ (Sell)", "Buy/Sell"),
        "th_stk": ("શેર", "ભાવ (CMP)", "% ફેરફાર", "S1", "Pivot (PP)", "R1"),
        "q_prefix": "પ્ર:",
    },
    "hi": {
        "name": "Hindi", "btn": "हिन्दी", "in_lang": "hi-IN",
        "font_css": "'Noto Sans Devanagari', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "snapshot_lbl": "मार्केट डेटा समय", "source_lbl": "स्रोत: NSE और BSE आधिकारिक डेटा",
        "summary_lbl": "संक्षेप में", "highlights_lbl": "आज के मुख्य लेवल्स और शेयर",
        "glance_lbl": "एक नज़र में आज का बाज़ार", "faq_lbl": "अक्सर पूछे जाने वाले सवाल (FAQs)",
        "chart_lbl": "सक्रिय NSE शेयर: Large, Mid और Small Cap चार्ट",
        "idx_title": "Nifty 50 और Bank Nifty स्टैंडर्ड पिवट लेवल्स",
        "po_title": "NSE प्री-ओपन हाई बाइंग डिमांड (सुबह 9:00 – 9:15 IST)",
        "po_desc": "आज के आधिकारिक NSE प्री-ओपन सत्र में बिकवाली की तुलना में अधिक खरीदारी (Buy Qty > Sell Qty) वाले शेयर:",
        "ord_mon": "फोकस में रहने वाले शेयर: वीकेंड और प्री-मार्केट ऑर्डर",
        "ord_day": "फोकस में रहने वाले शेयर: बाज़ार बंद होने के बाद मिले ऑर्डर",
        "ord_desc": "बाज़ार समय के बाद नए ऑर्डर/कॉन्ट्रैक्ट घोषित करने वाली कंपनियां (केवल शैक्षणिक अध्ययन के लिए):",
        "scroll_hint": "सभी {n} ऑर्डर देखने के लिए नीचे बॉक्स में स्क्रॉल करें:",
        "lc_title": "1. Large Cap सक्रिय शेयर (Top 5)", "lc_desc": "स्टैंडर्ड पिवट लेवल्स के साथ NIFTY 50 के प्रमुख शेयर:",
        "mc_title": "2. Mid Cap सक्रिय शेयर (Top 5)", "mc_desc": "NIFTY Midcap 100 के सक्रिय शेयर:",
        "sc_title": "3. Small Cap सक्रिय शेयर (Top 5)", "sc_desc": "NIFTY Smallcap 100 के सक्रिय शेयर:",
        "cal_title": "आधिकारिक BSE नतीजों का कैलेंडर",
        "cal_count": "आज कुल <strong>{n} BSE-लिस्टेड कंपनियों</strong> के नतीजे तय हैं:",
        "cal_empty": "आज के कॉर्पोरेट नतीजों का आधिकारिक शेड्यूल सीधे BSE पोर्टल पर देखें।",
        "cal_link": "आधिकारिक BSE नतीजों का शेड्यूल देखें",
        "also_read": "Market Munafa पर यह भी पढ़ें",
        "tracker_link": "लाइव कॉर्पोरेट ऑर्डर ट्रैकर (1M, 3M, 6M, 1Y और कर्ज-मुक्त कंपनियां)",
        "research_link": "फ्री स्टॉक रिसर्च टूल और लाइव फंडामेंटल डेटा",
        "calc_link": "फ्री पिवट पॉइंट, स्टॉक एवरेज, स्कोरकार्ड और SIP कैलकुलेटर",
        "disclaimer_lbl": "डिस्क्लेमर",
        "disclaimer_txt": "Market Munafa पर यह इंट्राडे टेक्निकल डेटा रिपोर्ट केवल शैक्षणिक और जानकारी के उद्देश्य से आधिकारिक NSE/BSE डेटा पर आधारित है। यह कोई SEBI-रजिस्टर्ड निवेश या ट्रेडिंग सलाह नहीं है।",
        "th_idx": ("इंडेक्स", "स्पॉट", "बदलाव", "S1", "Pivot (PP)", "R1"),
        "th_po": ("सिंबल", "भाव (IEP)", "% बदलाव", "खरीद (Buy)", "बिक्री (Sell)", "Buy/Sell"),
        "th_stk": ("शेयर", "भाव (CMP)", "% बदलाव", "S1", "Pivot (PP)", "R1"),
        "q_prefix": "प्र:",
    },
    "ta": {
        "name": "Tamil", "btn": "தமிழ்", "in_lang": "ta-IN",
        "font_css": "'Noto Sans Tamil', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "snapshot_lbl": "சந்தை தரவு நேரம்", "source_lbl": "ஆதாரம்: NSE & BSE அதிகாரப்பூர்வ தரவு",
        "summary_lbl": "சுருக்கமாக", "highlights_lbl": "இன்று கவனிக்க வேண்டிய முக்கிய நிலைகள்",
        "glance_lbl": "இன்றைய சந்தை ஒரு பார்வையில்", "faq_lbl": "அடிக்கடி கேட்கப்படும் கேள்விகள் (FAQs)",
        "chart_lbl": "செயலில் உள்ள NSE பங்குகள்: Large, Mid & Small Cap விளக்கப்படம்",
        "idx_title": "Nifty 50 & Bank Nifty முக்கிய பிவோட் நிலைகள்",
        "po_title": "NSE ப்ரீ-ஓபன் அதிக வாங்கும் தேவை (காலை 9:00 – 9:15 IST)",
        "po_desc": "இன்றைய அதிகாரப்பூர்வ NSE ப்ரீ-ஓபன் அமர்வில் விற்பனையை விட அதிக வாங்கும் ஆர்டர்கள் பதிவான பங்குகள்:",
        "ord_mon": "கவனத்தில் உள்ள பங்குகள்: வார இறுதி & ப்ரீ-மார்க்கெட் ஆர்டர்கள்",
        "ord_day": "கவனத்தில் உள்ள பங்குகள்: சந்தை முடிந்த பிறகு அறிவிக்கப்பட்ட ஆர்டர்கள்",
        "ord_desc": "சந்தை நேரத்திற்குப் பிறகு புதிய ஆர்டர்களை அறிவித்த நிறுவனங்கள் (கல்வி ஆய்வுக்காக மட்டுமே):",
        "scroll_hint": "அனைத்து {n} ஆர்டர்களையும் பார்க்க கீழே ஸ்க்ரோல் செய்யவும்:",
        "lc_title": "1. Large Cap முக்கிய பங்குகள் (Top 5)", "lc_desc": "பிவோட் நிலைகளுடன் கூடிய NIFTY 50 பங்குகள்:",
        "mc_title": "2. Mid Cap முக்கிய பங்குகள் (Top 5)", "mc_desc": "NIFTY Midcap 100 பங்குகள்:",
        "sc_title": "3. Small Cap முக்கிய பங்குகள் (Top 5)", "sc_desc": "NIFTY Smallcap 100 பங்குகள்:",
        "cal_title": "அதிகாரப்பூர்வ BSE நிதி முடிவுகள் பட்டியல்",
        "cal_count": "இன்று மொத்தம் <strong>{n} BSE நிறுவனங்களின்</strong> நிதி முடிவுகள் அறிவிக்கப்பட உள்ளன:",
        "cal_empty": "இன்றைய நிறுவன நிதி முடிவுகள் அட்டவணையை BSE தளத்தில் நேரடியாகப் பார்க்கலாம்.",
        "cal_link": "அதிகாரப்பூர்வ BSE முடிவுகள் அட்டவணையைப் பார்க்க",
        "also_read": "Market Munafa-வில் மேலும் படிக்க",
        "tracker_link": "நேரடி கார்ப்பரேட் ஆர்டர் டிராக்கர் (1M, 3M, 6M, 1Y & கடன் இல்லாத பங்குகள்)",
        "research_link": "இலவச பங்கு ஆராய்ச்சி கருவி & அடிப்படைத் தரவு",
        "calc_link": "இலவச பிவோட் பாயிண்ட், பங்கு சராசரி & SIP கால்குலேட்டர்கள்",
        "disclaimer_lbl": "பொறுப்புத் துறப்பு",
        "disclaimer_txt": "Market Munafa-வின் இந்த இன்ட்ராடே தரவு அறிக்கை அதிகாரப்பூர்வ NSE/BSE தரவுகளின் அடிப்படையில் கல்வி மற்றும் தகவல் நோக்கத்திற்காக மட்டுமே. இது SEBI பதிவு செய்யப்பட்ட முதலீட்டு ஆலோசனை அல்ல.",
        "th_idx": ("குறியீடு", "நிலை", "மாற்றம்", "S1", "Pivot (PP)", "R1"),
        "th_po": ("பங்கு", "விலை (IEP)", "% மாற்றம்", "வாங்கல் (Buy)", "விற்பனை (Sell)", "Buy/Sell"),
        "th_stk": ("பங்கு", "விலை (CMP)", "% மாற்றம்", "S1", "Pivot (PP)", "R1"),
        "q_prefix": "கே:",
    },
    "te": {
        "name": "Telugu", "btn": "తెలుగు", "in_lang": "te-IN",
        "font_css": "'Noto Sans Telugu', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "snapshot_lbl": "మార్కెట్ డేటా సమయం", "source_lbl": "మూలం: NSE & BSE అధికారిక డేటా",
        "summary_lbl": "సంక్షిప్తంగా", "highlights_lbl": "నేడు గమనించాల్సిన ముఖ్య స్థాయిలు",
        "glance_lbl": "ఒక్క చూపులో నేటి మార్కెట్", "faq_lbl": "తరచుగా అడిగే ప్రశ్నలు (FAQs)",
        "chart_lbl": "యాక్టివ్ NSE షేర్లు: Large, Mid & Small Cap చార్ట్",
        "idx_title": "Nifty 50 & Bank Nifty స్టాండర్డ్ పివోట్ స్థాయిలు",
        "po_title": "NSE ప్రీ-ఓపెన్ అధిక కొనుగోలు డిమాండ్ (ఉదయం 9:00 – 9:15 IST)",
        "po_desc": "నేటి అధికారిక NSE ప్రీ-ఓపెన్ సెషన్‌లో అమ్మకాల కంటే ఎక్కువ కొనుగోలు ఆర్డర్లు నమోదైన షేర్లు:",
        "ord_mon": "ఫోకస్‌లో ఉన్న షేర్లు: వీకెండ్ & ప్రీ-మార్కెట్ ఆర్డర్లు",
        "ord_day": "ఫోకస్‌లో ఉన్న షేర్లు: మార్కెట్ ముగిసిన తర్వాత వచ్చిన ఆర్డర్లు",
        "ord_desc": "మార్కెట్ వేళల తర్వాత కొత్త ఆర్డర్లు ప్రకటించిన కంపెనీలు (కేవలం విద్యాపరమైన పరిశీలన కోసం మాత్రమే):",
        "scroll_hint": "మొత్తం {n} ఆర్డర్లను చూడటానికి క్రింది బాక్స్‌లో స్క్రోల్ చేయండి:",
        "lc_title": "1. Large Cap యాక్టివ్ షేర్లు (Top 5)", "lc_desc": "పివోట్ స్థాయిలతో NIFTY 50 ప్రధాన షేర్లు:",
        "mc_title": "2. Mid Cap యాక్టివ్ షేర్లు (Top 5)", "mc_desc": "NIFTY Midcap 100 యాక్టివ్ షేర్లు:",
        "sc_title": "3. Small Cap యాక్టివ్ షేర్లు (Top 5)", "sc_desc": "NIFTY Smallcap 100 యాక్టివ్ షేర్లు:",
        "cal_title": "అధికారిక BSE ఫలితాల క్యాలెండర్",
        "cal_count": "నేడు మొత్తం <strong>{n} BSE-లిస్టెడ్ కంపెనీల</strong> ఫలితాలు వెలువడనున్నాయి:",
        "cal_empty": "నేటి కార్పొరేట్ ఫలితాల షెడ్యూల్‌ను నేరుగా BSE పోర్టల్‌లో చూడండి.",
        "cal_link": "అధికారిక BSE ఫలితాల షెడ్యూల్ చూడండి",
        "also_read": "Market Munafa లో మరిన్ని వార్తలు",
        "tracker_link": "లైవ్ కార్పొరేట్ ఆర్డర్ ట్రాకర్ (1M, 3M, 6M, 1Y & రుణ రహిత కంపెనీలు)",
        "research_link": "ఉచిత స్టాక్ రీసెర్చ్ టూల్ & లైవ్ ఫండమెంటల్ డేటా",
        "calc_link": "ఉచిత పివోట్ పాయింట్, స్టాక్ యావరేజ్ & SIP కాలిక్యులేటర్లు",
        "disclaimer_lbl": "గమనిక (Disclaimer)",
        "disclaimer_txt": "Market Munafa లోని ఈ ఇంట్రాడే టెక్నికల్ డేటా నివేదిక అధికారిక NSE/BSE డేటా ఆధారంగా కేవలం సమాచారం మరియు అవగాహన కోసం మాత్రమే. ఇది SEBI-నమోదిత పెట్టుబడి సలహా కాదు.",
        "th_idx": ("ఇండెక్స్", "స్పాట్", "మార్పు", "S1", "Pivot (PP)", "R1"),
        "th_po": ("సింబల్", "ధర (IEP)", "% మార్పు", "కొనుగోలు (Buy)", "అమ్మకం (Sell)", "Buy/Sell"),
        "th_stk": ("షేర్", "ధర (CMP)", "% మార్పు", "S1", "Pivot (PP)", "R1"),
        "q_prefix": "ప్ర:",
    },
}

PENDING_LANG_MESSAGES = {
    "en": "⏳ Please wait — the English article is currently being written and verified. Please check back in a few minutes.",
    "gu": "⏳ ઉભા રહો — ગુજરાતી આર્ટિકલ હાલ લખાઈ રહ્યો છે. થોડી જ મિનિટોમાં અહીં ઉપલબ્ધ થઈ જશે.",
    "hi": "⏳ कृपया थोड़ा रुकें — हिन्दी आर्टिकल अभी लिखा जा रहा है। कुछ ही मिनटों में यहाँ उपलब्ध हो जाएगा।",
    "ta": "⏳ சற்று காத்திருக்கவும் — தமிழ் கட்டுரை தற்போது எழுதப்பட்டு வருகிறது. சில நிமிடங்களில் இங்கே கிடைக்கும்.",
    "te": "⏳ దయచేసి కొంచెం ఆగండి — తెలుగు ఆర్టికల్ ప్రస్తుతం రాయబడుతోంది. కొద్ది నిమిషాల్లో ఇక్కడ అందుబాటులో ఉంటుంది.",
}

BANNED_TEMPLATE_HEADINGS = [
    "intraday technical overview",
    "market summary",
    "executive summary",
    "key takeaways",
    "conclusion",
    "looking ahead",
    "market overview",
    "નાણાકીય સારાંશ",
    "બજારનો સારાંશ",
    "निष्कर्ष",
    "बाजार का सारांश",
]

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
    "delve into", "tapestry", "in conclusion", "in summary", "game-changer", "testament to",
    "ever-evolving", "rollercoaster", "pivotal moment", "underscores the importance",
    "double-edged sword", "landscape of", "in today's fast-paced", "it is worth noting",
    "it is crucial to note", "paving the way", "all eyes are on", "only time will tell",
    "market participants tracking the counter", "remains to be seen",
    "in a significant development", "in a major development", "further cementing",
    "marks a major milestone", "serving as a catalyst", "looking ahead,", "poised to benefit",
    "guaranteed profit", "guaranteed return", "sure shot", "jackpot call",
    "buy now", "strong buy call", "sell now", "target price", "price target",
    "100% profit", "risk-free profit", "multibagger guaranteed",
    "विकास ऑर्डर", "बाजार आदेश", "यह ध्यान देने योग्य है", "निष्कर्ष के तौर पर",
    "इस काउंटर पर नजर रखने वाले", "तार्किक चुनौती",
    "અંતમાં કહીએ તો", "એ નોંધવું મહત્વપૂર્ણ છે", "ગેરંટીડ નફો",
    "આ કાઉન્ટર પર નજર રાખતા", "બૌર્સીસ", "formal ઘોષણા",
    "முடிவாக கூறினால்", "குறிப்பிடத்தக்கது என்னவென்றால்",
    "ముగింపులో", "గమనించదగిన విషయం ఏమిటంటే",
    # Fake / unverified attributions (zero hallucination policy)
    "market observers note", "market observers say", "market observers point out",
    "analysts say", "analysts note", "experts say", "experts believe", "sources say",
    "બજારના નિરીક્ષકો", "નિષ્ણાતોનું માનવું છે",
    "बाजार पर्यवेक्षकों", "विशेषज्ञों का मानना है",
    # Subtle AI connectors & corporate fillers that make text feel bot-written
    "moreover,", "furthermore,", "additionally,", "notably,", "crucially,",
    "in essence,", "ultimately,", "to sum up,", "key takeaways", "executive summary",
    "let's dive", "dive into", "vibrant", "synergy", "cutting-edge", "seamless",
    "unlock the potential", "in the realm of", "spearhead", "boasts",
    "operational efficiency", "growth trajectory", "healthy momentum",
    "showcasing its", "demonstrating its", "underscoring its", "amidst a",
    "robust technical setup", "navigate the session",
    "વધુમાં જણાવીએ તો", "ખાસ નોંધનીય છે કે", "એકંદરે જોઈએ તો", "સરવાળે કહીએ તો",
    "इसके अलावा,", "अधिक महत्वपूर्ण बात यह है", "संक्षेप में कहें तो", "कुल मिलाकर देखें तो",
    # Extra robotic market clichés
    "crucial level to watch", "pivotal session", "cautious optimism", "heightened volatility",
    "awaits fresh triggers", "market participants", "remains crucial", "it is important to note",
    "in this context", "on the other hand", "as we head into", "traders should closely monitor",
    "એક મહત્વપૂર્ણ સ્તર", "બજારના સહભાગીઓ", "મહત્વની ભૂમિકા ભજવશે",
    "बाजार के प्रतिभागियों", "महत्वपूर्ण भूमिका निभाएगा", "यह देखना दिलचस्प होगा",
]

DANGLING_META_ENDINGS = {
    "for", "of", "the", "a", "an", "to", "in", "on", "at", "by", "from", "with",
    "and", "or", "worth", "under", "as", "into", "over", "across", "via", "about",
    "key", "major", "fresh", "latest", "official", "technical", "intraday", "strong",
    "active", "indian", "domestic", "global", "various", "multiple", "several",
}

AUTO_REPLACE_CLICHES = [
    (r"\btestament to\b", "reflection of"),
    (r"\bpaving the way for\b", "opening room for"),
    (r"\bgame-changer\b", "key trigger"),
    (r"\bdelve into\b", "look at"),
    (r"\bin a significant development,?\s*", ""),
    (r"\bin a major development,?\s*", ""),
    (r"\bit is worth noting that\b", ""),
    (r"\bit is crucial to note that\b", ""),
    (r"\bin conclusion,?\s*", ""),
    (r"\bin summary,?\s*", ""),
    (r"\blooking ahead,?\s*", ""),
    (r"\ball eyes are on\b", "traders are watching"),
    (r"\bonly time will tell\b", "opening-hour price action will decide"),
    (r"\blandscape of\b", "setup of"),
    (r"\bmoreover,\s*", "Also, "),
    (r"\bfurthermore,\s*", "On top of that, "),
    (r"\badditionally,\s*", "Also, "),
    (r"\bnotably,\s*", ""),
    (r"\bamidst\b", "amid"),
    (r"\bshowcasing\b", "showing"),
    (r"\bdemonstrating\b", "showing"),
    (r"\boperational efficiency\b", "better cost control"),
    (r"\bgrowth trajectory\b", "growth pace"),
]

ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
UNSUPPORTED_SCRIPT_RE = re.compile(r"[\u0980-\u0A7F\u0B00-\u0B7F\u0C80-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]")
INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6, 0x0BE6, 0x0C66]
    for d in range(10)
})


# 5 અલગ-અલગ માનવીય લેખન શૈલી અને પેજ લેઆઉટ (જેથી રોજની ઇન્ટ્રાડે પોસ્ટ એકસરખા AI ટેમ્પલેટ જેવી ન લાગે)
HUMAN_WRITING_STYLES = [
    {
        "id": "WIRE_DISPATCH",
        "name": "Direct Morning Desk Dispatch (Wire-Service Reporter)",
        "theme_idx": 0,
        "en_voice": (
            "STYLE 1 — WIRE-SERVICE MARKET DESK: Write like a sharp Mumbai market reporter filing the 9:15 AM opening note. "
            "Put exact Nifty 50 and Bank Nifty spot levels plus central Pivot (PP) in the first 20 words. "
            "Keep sentences crisp (10-18 words), zero commentary fluff, let verified NSE/BSE numbers do the work."
        ),
        "en_h2_examples": (
            "Craft 3 thoughtful, story-specific human headings — e.g. "
            "'Nifty 50 and Bank Nifty Setup at Today\\'s Open ({today_str})', "
            "'Pre-Open Buying Pockets and Overnight Order Disclosures', "
            "'Where Action Is Building Across Large, Mid and Small Cap Counters'."
        ),
        "gu_voice": "સીધો ન્યૂઝરૂમ રિપોર્ટર અંદાજ — કોઈ લાંબી પ્રસ્તાવના વગર પહેલા જ વાક્યમાં Nifty 50, Bank Nifty ના સ્પોટ અને પિવોટ લેવલની સીધી વાત.",
        "gu_h2_examples": "દા.ત. `આજના ઓપનિંગમાં Nifty 50 અને Bank Nifty ના મુખ્ય લેવલ`, `પ્રી-ઓપન ખરીદી અને બજાર પછીના નવા ઓર્ડર`, `Large, Mid અને Small Cap માં કયા શેર્સ સક્રિય છે?`",
        "hi_voice": "सीधा न्यूज़रूम रिपोर्टर अंदाज — बिना लंबी भूमिका के पहले ही वाक्य में Nifty 50 और Bank Nifty के स्पॉट और पिवट लेवल्स की सीधी बात।",
        "hi_h2_examples": "जैसे: `आज के ओपन में Nifty 50 और Bank Nifty के अहम लेवल्स`, `प्री-ओपन खरीदारी और बाजार के बाद मिले नए ऑर्डर`, `Large, Mid और Small Cap में कहां हलचल है?`",
        "ta_voice": "நேரடி சந்தை செய்தி அறை நடை — முதல் வரியிலேயே Nifty 50 மற்றும் Bank Nifty பிவோட் நிலைகளைத் தெளிவாகக் கூறுங்கள்.",
        "te_voice": "నేరుగా మార్కెట్ న్యూస్‌రూమ్ శైలి — మొదటి వాక్యంలోనే Nifty 50 మరియు Bank Nifty పివోట్ స్థాయిలను సూటిగా చెప్పండి.",
    },
    {
        "id": "TRADER_NOTEBOOK",
        "name": "Thoughtful Desk Trader Notebook (Grounded Analyst)",
        "theme_idx": 1,
        "en_voice": (
            "STYLE 2 — THOUGHTFUL TRADER NOTEBOOK: Write like a seasoned Indian equity trader jotting down practical pre-session notes. "
            "Explain calmly how Nifty 50 and Bank Nifty sit relative to their S1 support and R1 resistance, and what pre-open order depth implies for opening-hour volatility. "
            "Use grounded, human transitions ('What stands out on the screen this morning is...', 'Beyond the headline indices, the real activity sits in...')."
        ),
        "en_h2_examples": (
            "Craft 3 reflective, human-thoughtful headings — e.g. "
            "'Reading Nifty 50 and Bank Nifty Pivot Zones Before the Bell', "
            "'What NSE Pre-Open Order Depth and Off-Market Deals Signal', "
            "'Tracking Breadth Across Large, Mid and Small Cap Movers'."
        ),
        "gu_voice": "અનુભવી ટ્રેડરની નોટબુક જેવો વિચારશીલ અંદાજ — S1 સપોર્ટ, R1 રેઝિસ્ટન્સ અને પ્રી-ઓપન ઓર્ડર ડેપ્થનું પ્રેક્ટિકલ અર્થઘટન સમજાવતો ટોન.",
        "gu_h2_examples": "દા.ત. `સ્ક્રીન પર આજના Nifty 50 અને Bank Nifty પિવોટ ઝોનની સમજ`, `પ્રી-ઓપન બાયિંગ અને ઓફ-માર્કેટ ઓર્ડર શું સંકેત આપે છે?`, `Large, Mid અને Small Cap શેર્સમાં બજારની દિશા`",
        "hi_voice": "अनुभवी ट्रेडर की नोटबुक जैसा विचारशील अंदाज — S1 सपोर्ट, R1 रेजिस्टेंस और प्री-ओपन ऑर्डर डेप्थ का व्यावहारिक मतलब समझाने वाला टोन।",
        "hi_h2_examples": "जैसे: `स्क्रीन पर आज के Nifty 50 और Bank Nifty पिवट जोन की समझ`, `प्री-ओपन खरीदारी और ऑफ-मार्केट ऑर्डर क्या संकेत दे रहे हैं?`, `Large, Mid और Small Cap शेयरों में आज का रुझान`",
        "ta_voice": "அனுபவமுள்ள டிரேடரின் சிந்தனைக் குறிப்பு நடை — S1 ஆதரவு, R1 எதிர்ப்பு மற்றும் ப்ரீ-ஓபன் தேவையை நிதானமாக விளக்குங்கள்.",
        "te_voice": "అనుభవజ్ఞుడైన ట్రేడర్ నోట్‌బుక్ శైలి — S1 సపోర్ట్, R1 రెసిస్టెన్స్ మరియు ప్రీ-ఓపెన్ డిమాండ్ అర్థాన్ని స్పష్టంగా వివరించండి.",
    },
    {
        "id": "QA_EXPLAINER",
        "name": "Conversational Morning Q&A Briefing",
        "theme_idx": 2,
        "en_voice": (
            "STYLE 3 — CONVERSATIONAL MORNING Q&A: Write as if you are answering the exact three questions an Indian retail trader asks over morning tea "
            "before the NSE opening bell. Phrase the 3 section headings as natural trader questions and answer each directly in the first sentence underneath."
        ),
        "en_h2_examples": (
            "Craft 3 natural question-style headings — e.g. "
            "'Where Are Nifty 50 and Bank Nifty Support and Resistance Today?', "
            "'Which Counters Show Strong Pre-Open Demand and Fresh Order Flow?', "
            "'Which Large, Mid and Small Cap Stocks Are Seeing Sharp Moves?'."
        ),
        "gu_voice": "સવારની ચા સાથે સામાન્ય ટ્રેડરના મનમાં ઊઠતા સવાલોના સીધા જવાબ આપતો સંવાદ અંદાજ — ત્રણેય હેડિંગ્સ જાણે ટ્રેડર પોતે પૂછતો હોય તેવા રાખો.",
        "gu_h2_examples": "દા.ત. `આજે Nifty 50 અને Bank Nifty ના કયા સપોર્ટ-રેઝિસ્ટન્સ ધ્યાનમાં રાખવા?`, `પ્રી-ઓપનમાં કયા શેર્સમાં ખરીદીનું જોર અને નવા ઓર્ડર છે?`, `Large, Mid અને Small Cap માં કયા શેર્સમાં મોટી હલચલ છે?`",
        "hi_voice": "सुबह की चाय पर आम ट्रेडर के मन में उठने वाले सवालों के सीधे जवाब देने वाली संवादात्मक शैली — तीनों हेडिंग सवालों के रूप में हों।",
        "hi_h2_examples": "जैसे: `आज Nifty 50 और Bank Nifty के कौन से सपोर्ट और रेजिस्टेंस अहम हैं?`, `प्री-ओपन में किन शेयरों में खरीदारी का जोर और नए ऑर्डर हैं?`, `Large, Mid और Small Cap में किन शेयरों में तेज हलचल है?`",
        "ta_voice": "சாமானிய முதலீட்டாளரின் காலை நேரக் கேள்விகளுக்கு நேரடியாகப் பதிலளிக்கும் உரையாடல் நடை.",
        "te_voice": "ఉదయం మార్కెట్ ప్రారంభానికి ముందు ట్రేడర్ మనసులో వచ్చే ప్రశ్నలకు సూటిగా సమాధానమిచ్చే సంభాషణ శైలి.",
    },
    {
        "id": "SECTOR_PULSE",
        "name": "Market Breadth & Segment Pulse Report",
        "theme_idx": 3,
        "en_voice": (
            "STYLE 4 — MARKET BREADTH & SEGMENT PULSE: Frame today's session through market breadth — start with index spot vs pivot positioning, "
            "then compare where momentum is concentrated across Large Cap, Mid Cap, Small Cap, and pre-open buying counters, alongside fresh corporate orders."
        ),
        "en_h2_examples": (
            "Craft 3 breadth-focused headings — e.g. "
            "'Benchmark Index Positioning: Nifty 50 & Bank Nifty Levels ({today_str})', "
            "'Stock-Specific Triggers: NSE Pre-Open Demand & Post-Close Orders', "
            "'Segment Breakdown Across Large, Mid and Small Cap Movers'."
        ),
        "gu_voice": "માર્કેટ બ્રેડ્થ અને સેગમેન્ટ પલ્સ અંદાજ — બેન્ચમાર્ક ઇન્ડેક્સની સાથે Large, Mid અને Small Cap માં ક્યાં વોલ્યુમ અને ડિમાન્ડ છે તે સ્પષ્ટ સમજાવો.",
        "gu_h2_examples": "દા.ત. `બેન્ચમાર્ક ઇન્ડેક્સની સ્થિતિ: Nifty 50 અને Bank Nifty લેવલ્સ`, `સ્ટોક-સ્પેસિફિક ટ્રિગર્સ: પ્રી-ઓપન ડિમાન્ડ અને નવા ઓર્ડર`, `Large, Mid અને Small Cap સેગમેન્ટમાં આજની ચાલ`",
        "hi_voice": "मार्केट ब्रेथ और सेगमेंट पल्स अंदाज — बेंचमार्क इंडेक्स के साथ Large, Mid और Small Cap में कहां वॉल्यूम और डिमांड है, इसे साफ बताएं।",
        "hi_h2_examples": "जैसे: `बेंचमार्क इंडेक्स की स्थिति: Nifty 50 और Bank Nifty लेवल्स`, `स्टॉक-स्पेसिफिक ट्रिगर्स: प्री-ओपन डिमांड और नए ऑर्डर`, `Large, Mid और Small Cap सेगमेंट में आज की चाल`",
        "ta_voice": "சந்தை அகலம் மற்றும் Large, Mid, Small Cap பிரிவுகளின் செயல்பாட்டை ஒப்பிட்டு விளக்கும் நடை.",
        "te_voice": "మార్కెట్ బ్రెడ్త్ మరియు Large, Mid, Small Cap విభాగాల కదలికలను పోల్చి వివరించే శైలి.",
    },
    {
        "id": "COMPACT_BULLETIN",
        "name": "Crisp Morning Market Bulletin (Zero-Fluff)",
        "theme_idx": 4,
        "en_voice": (
            "STYLE 5 — CRISP MORNING MARKET BULLETIN: Write for a busy trader who wants complete clarity in 90 seconds before 9:15 AM. "
            "Use tight 2-sentence paragraphs packed with verified S1/PP/R1 numbers, pre-open demand ratios, and off-market order names — zero extra padding."
        ),
        "en_h2_examples": (
            "Craft 3 crisp, direct headings — e.g. "
            "'Nifty 50 & Bank Nifty Numbers on the Desk ({today_str})', "
            "'Pre-Open Buying Depth and Fresh Corporate Orders', "
            "'Active Movers Across NIFTY 50, Midcap and Smallcap'."
        ),
        "gu_voice": "વ્યસ્ત ટ્રેડર માટે ૯૦ સેકન્ડમાં પૂરી સ્પષ્ટતા આપતું મુદ્દાસર માર્કેટ બુલેટિન — ટૂંકા ૨-વાક્યના ફકરા અને સીધા આંકડા.",
        "gu_h2_examples": "દા.ત. `આજના સેશન માટે Nifty 50 અને Bank Nifty ના ચોક્કસ આંકડા`, `પ્રી-ઓપન બાયિંગ ડેપ્થ અને નવા કોર્પોરેટ ઓર્ડર`, `NIFTY 50, Midcap અને Smallcap ના સક્રિય શેર્સ`",
        "hi_voice": "व्यस्त ट्रेडर के लिए 90 सेकंड में पूरी स्पष्टता देने वाला संक्षिप्त मार्केट बुलेटिन — छोटे 2-वाक्य वाले पैराग्राफ और सीधे आंकड़े।",
        "hi_h2_examples": "जैसे: `आज के सत्र के लिए Nifty 50 और Bank Nifty के सटीक आंकड़े`, `प्री-ओपन बाइंग डेप्थ और नए कॉर्पोरेट ऑर्डर`, `NIFTY 50, Midcap और Smallcap के सक्रिय शेयर`",
        "ta_voice": "சுருக்கமான, நேரடியான காலை சந்தை அறிக்கை — சிறிய பத்திகள் மற்றும் துல்லியமான எண்கள்.",
        "te_voice": "బిజీ ట్రేడర్ల కోసం సూటిగా, తక్కువ మాటల్లో స్పష్టమైన ఉదయపు మార్కెట్ బులెటిన్.",
    },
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

    def can_call(self, min_needed=1):
        return self.remaining_today() >= min_needed

    def wait_and_record(self):
        if not self.can_call(1):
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
# 3. CORE HELPERS, CHECKPOINT CACHE & SQLITE LOCK
# ==========================================
def get_ist_now():
    return datetime.now(IST_TZ)


def load_published_state(today_key_date):
    """
    માત્ર આજના ખરેખર પબ્લિશ થઈ ગયેલા ભાષાના સ્ટેટસ જ લોડ કરે છે.
    જૂના અન-પબ્લિશ્ડ ડ્રાફ્ટ ક્યારેય રીયુઝ થતા નથી — જે ભાષા બાકી હોય તે હંમેશા નવા લાઈવ NSE ડેટાથી જ બને છે.
    """
    fresh = {
        "date": today_key_date,
        "slug": "",
        "thumb_url": "",
        "writing_style": "",
        "published_langs": [],
        "published_pages": {},
        "gujarati_telegram_note": "",
        "telegram_sent": False,
    }
    if not os.path.exists(DRAFT_CACHE_FILE):
        return fresh
    try:
        with open(DRAFT_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("date") == today_key_date and isinstance(data.get("published_langs"), list):
            return {
                "date": today_key_date,
                "slug": str(data.get("slug") or ""),
                "thumb_url": str(data.get("thumb_url") or ""),
                "writing_style": str(data.get("writing_style") or ""),
                "published_langs": [lc for lc in ALL_SUPPORTED_LANGS if lc in data.get("published_langs", [])],
                "published_pages": dict(data.get("published_pages") or {}),
                "gujarati_telegram_note": str(data.get("gujarati_telegram_note") or ""),
                "telegram_sent": bool(data.get("telegram_sent", False)),
            }
    except Exception as exc:
        log.warning("Published state read warning: %s", exc)
    return fresh


def save_published_state(state_obj):
    try:
        with open(DRAFT_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(state_obj, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        log.warning("Published state save warning: %s", exc)


def clean_md(text):
    if not text:
        return ""
    return html.unescape(str(text)).replace("**", "").replace("##", "").replace("`", "").strip()


def strip_html(html_str):
    txt = re.sub(r"<[^>]+>", " ", str(html_str or ""))
    return " ".join(txt.split())


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
    return obj


def clean_meta_description(text, max_len=155, lang_code="en"):
    s = " ".join(str(text or "").split()).strip()
    end_punct = "।" if lang_code == "hi" else "."
    if len(s) <= max_len:
        if s and s[-1] not in ".!?।":
            s += end_punct
        return s
    sentence_cut = re.split(r"(?<=[.!?।])\s+", s)
    if sentence_cut and 90 <= len(sentence_cut[0]) <= max_len:
        return sentence_cut[0].strip()
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
    if lang_code == "en":
        parts = cut.split()
        while parts and re.sub(r"[^a-z]", "", parts[-1].lower()) in DANGLING_META_ENDINGS:
            parts.pop()
        cut = " ".join(parts).rstrip(" ,;:-–—")
    if not cut:
        cut = s[:max_len].strip().rstrip(" ,;:-–—")
    if cut and cut[-1] not in ".!?।":
        cut += end_punct
    return cut


def clean_grammar_typos(obj, lang_hint=""):
    if isinstance(obj, str):
        s = obj
        s = re.sub(r"\ban\s+(Rs\.?|₹)", r"a \1", s)
        s = re.sub(r"\bAn\s+(Rs\.?|₹)", r"A \1", s)
        for pat, rep in AUTO_REPLACE_CLICHES:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)
        if lang_hint == "hi" or re.search(r"[\u0900-\u097F]", s):
            s = s.replace("दोपहर 4:00 PM IST", "शाम 4:00 बजे IST")
            s = s.replace("दोपहर 4:00 PM", "शाम 4:00 बजे")
            s = s.replace("दोपहर 4 बजे", "शाम 4 बजे")
            s = s.replace("टिके हुए है", "टिका हुआ है")
            s = s.replace("बाजार आदेश", "नया ऑर्डर")
            s = s.replace("तार्किक चुनौती", "लॉजिस्टिक्स से जुड़ी चुनौती")
            s = s.replace("यह ध्यान देने योग्य है कि", "खास बात यह है कि")
            s = s.replace("निष्कर्ष के तौर पर", "संक्षेप में")
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 करोड़", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 लाख", s, flags=re.IGNORECASE)
        if lang_hint == "gu" or re.search(r"[\u0A80-\u0AFF]", s):
            s = s.replace("પ્રજ ઇન્ડસ્ટ્રીઝ", "પ્રાજ ઇન્ડસ્ટ્રીઝ")
            s = s.replace("બૌર્સીસ પર", "શેરબજારમાં")
            s = s.replace("બૌર્સીસ", "શેરબજાર")
            s = s.replace("formal ઘોષણા", "સત્તાવાર જાહેરાત")
            s = s.replace("અંતમાં કહીએ તો", "ટૂંકમાં")
            s = s.replace("એ નોંધવું મહત્વપૂર્ણ છે કે", "ખાસ વાત એ છે કે")
            s = re.sub(r"\bપ\s+(પોઝિટિવ)", r"\1", s)
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 કરોડ", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 લાખ", s, flags=re.IGNORECASE)
        if lang_hint == "ta" or re.search(r"[\u0B80-\u0BFF]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 கோடி", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 லட்சம்", s, flags=re.IGNORECASE)
        if lang_hint == "te" or re.search(r"[\u0C00-\u0C7F]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 కోట్లు", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 లక్షలు", s, flags=re.IGNORECASE)
        return s
    if isinstance(obj, list):
        return [clean_grammar_typos(x, lang_hint=lang_hint) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_grammar_typos(v, lang_hint=lang_hint) for k, v in obj.items()}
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
        conn.execute("""
            CREATE TABLE IF NOT EXISTS intraday_posted_langs (
                date_key TEXT NOT NULL,
                lang_code TEXT NOT NULL,
                slug TEXT,
                title TEXT,
                live_url TEXT,
                posted_at TEXT,
                PRIMARY KEY (date_key, lang_code)
            )
        """)
        conn.commit()


def is_key_in_db(post_key):
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT 1 FROM intraday_posted WHERE post_key = ?", (post_key,)).fetchone() is not None


def get_published_langs_in_db(today_key_date):
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT lang_code, slug, title, live_url FROM intraday_posted_langs WHERE date_key = ?",
            (today_key_date,),
        ).fetchall()
    return {r[0]: {"slug": r[1] or "", "title": r[2] or "", "url": r[3] or ""} for r in rows}


def save_published_lang_in_db(today_key_date, lang_code, slug, title, live_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO intraday_posted_langs(date_key, lang_code, slug, title, live_url, posted_at) VALUES(?, ?, ?, ?, ?, ?)",
            (today_key_date, lang_code, slug, title, live_url, get_ist_now().isoformat()),
        )
        conn.commit()


def get_total_posted_count():
    try:
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT COUNT(*) FROM intraday_posted").fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def save_key_in_db(post_key, title, blog_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO intraday_posted(post_key, title, blog_url, posted_at) VALUES(?, ?, ?, ?)",
            (post_key, title, blog_url, get_ist_now().isoformat()),
        )
        conn.commit()


def select_human_writing_style(today_key_date="", recent_posts=None):
    """રોજની ઇન્ટ્રાડે પોસ્ટમાં 5 અલગ-અલગ માનવીય લેખન અને લેઆઉટ સ્ટાઇલ રોટેટ કરે છે જેથી રોજ એકસરખું ન લાગે."""
    last_intraday_style = ""
    for rp in (recent_posts or []):
        if not isinstance(rp, dict):
            continue
        lbls = " ".join(str(x).lower() for x in (rp.get("labels") or []))
        t_low = str(rp.get("title") or "").lower()
        slug_l = str(rp.get("slug") or rp.get("url") or "").lower()
        if "market pulse" not in lbls and "pre-market" not in slug_l and "closing-bell" not in slug_l and ("intraday-levels" in slug_l or ("nifty" in t_low and "pivot" in t_low)):
            st_val = str(rp.get("writing_style") or "").strip()
            if st_val:
                last_intraday_style = st_val
                break

    seed_num = get_total_posted_count()
    if today_key_date:
        try:
            seed_num += datetime.strptime(today_key_date, "%Y-%m-%d").toordinal()
        except Exception:
            seed_num += int(hashlib.md5(today_key_date.encode()).hexdigest()[:4], 16)

    chosen = HUMAN_WRITING_STYLES[seed_num % len(HUMAN_WRITING_STYLES)]
    if last_intraday_style and chosen["id"] == last_intraday_style:
        chosen = HUMAN_WRITING_STYLES[(seed_num + 1) % len(HUMAN_WRITING_STYLES)]
    return chosen


def build_dynamic_intraday_angle(index_pulse, preopen_buying, after_hours_orders, is_monday, style_cfg=None, today_str=""):
    nifty = next((x for x in (index_pulse or []) if "nifty 50" in x.get("name", "").lower()), None)
    pct = float(nifty.get("pct_num", 0.0)) if nifty else 0.0
    n_ord = len(after_hours_orders or [])
    n_po = len(preopen_buying or [])

    style_obj = style_cfg or HUMAN_WRITING_STYLES[0]
    h2_guide = style_obj["en_h2_examples"].replace("{today_str}", today_str or get_ist_now().strftime("%d %b %Y"))

    if is_monday and n_ord >= 3:
        data_hook = (
            f"DATA HOOK (WEEKEND ORDER FLOW): {n_ord} corporate order wins came in over the weekend window. "
            "Lead with Nifty 50 and Bank Nifty pivot levels, then spotlight the fresh order-book counters and pre-open buying pockets."
        )
    elif pct >= 0.65:
        data_hook = (
            f"DATA HOOK (BULLISH MOMENTUM): Nifty 50 is up {pct:+.2f}%. "
            "Frame the piece around whether benchmark indices hold above central Pivot (PP) and test R1, alongside strongest NSE pre-open buying depth."
        )
    elif pct <= -0.65:
        data_hook = (
            f"DATA HOOK (SUPPORT DEFENSE): Nifty 50 is down {pct:+.2f}%. "
            "Frame the story calmly around key S1 support zones on Nifty 50 and Bank Nifty, while highlighting stocks showing relative buying strength or fresh order backing."
        )
    elif n_po >= 5:
        data_hook = (
            f"DATA HOOK (STOCK-SPECIFIC ACTION): Benchmark indices sit close to central Pivot (PP), "
            f"so spotlight the {n_po} NSE pre-open high-buying counters and active Mid/Small Cap movers."
        )
    else:
        data_hook = (
            "DATA HOOK (MORNING DESK): Lead with Nifty 50 and Bank Nifty pivot zones, "
            "followed by pre-open order-book demand, after-hours corporate orders, and active Large/Mid/Small Cap movers."
        )

    return (
        f"ASSIGNED HUMAN PERSONA [{style_obj['id']}]: {style_obj['en_voice']}\n"
        f"{data_hook}\n"
        f"HEADING CRAFT INSTRUCTION: {h2_guide}"
    )


# ==========================================
# 4. EDITORIAL REAL-PHOTO NEWS THUMBNAIL ENGINE
# ==========================================
def create_local_unique_thumbnail(main_label, thumb_headline, badge_text, sub_info, slug_id, theme_index=0):
    clean_badge = str(badge_text or "INTRADAY PIVOTS").strip()
    # Keep live Nifty S1/R1 levels intact (never truncated at 68 chars!)
    sub_clean = str(sub_info or thumb_headline or "NIFTY & BANK NIFTY PIVOT LEVELS").strip().replace("•", "|")
    return create_editorial_news_thumbnail(
        company_name=main_label or "Nifty 50 & Bank Nifty",
        headline=f"{main_label} {thumb_headline} {sub_clean}".strip(),
        badge_text=clean_badge,
        sub_info=sub_clean,
        slug_id=f"intra_{slug_id}",
        exchange="NSE/BSE",
    )
# ==========================================
# 5. NSE LIVE SESSION (PRIMARY) + PREVIOUS-DAY PIVOTS & YAHOO FALLBACK
# ==========================================
def calculate_standard_pivots(high_val, low_val, close_val, fallback_price=0.0, is_index=False):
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
    ist_now = get_ist_now()
    is_monday = ist_now.weekday() == 0
    if is_monday:
        cutoff_dt = (ist_now - timedelta(days=3)).replace(hour=16, minute=0, second=0, microsecond=0)
        end_dt = ist_now.replace(hour=9, minute=0, second=0, microsecond=0)
        cutoff_label = f"{cutoff_dt.strftime('%a %d %b, 4:00 PM')} to {end_dt.strftime('%a %d %b, 9:00 AM IST')}"
    else:
        cutoff_dt = (ist_now - timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0)
        end_dt = None
        cutoff_label = cutoff_dt.strftime("%d %b, 4:00 PM IST")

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
                    url = f"{SITE_BASE_URL}{url}"
                norm_url = url.rstrip("/").lower()
                if norm_url in seen_urls:
                    continue
                seen_urls.add(norm_url)
                order_posts.append({
                    "title": title,
                    "url": url,
                    "langs": rp.get("langs") if isinstance(rp.get("langs"), dict) else {},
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
            if res.status_code == 200 and res.text and res.text.strip():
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
# 7. AI CALLER & RESUMABLE 5-LANGUAGE 200/200 GATE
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
            for or_model in ["meta-llama/llama-3.3-70b-instruct:free", "google/gemma-3-27b-it:free"]:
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
    candidate = m.group(0)
    for strict_mode in (True, False):
        try:
            return json.loads(candidate, strict=strict_mode)
        except Exception:
            pass
    try:
        cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
        return json.loads(cleaned, strict=False)
    except Exception:
        return None


def script_stats(text, unicode_range, ignore_market_terms=True):
    """ભારતીય ભાષાના અક્ષરો ગણે છે; Nifty/Bank/NSE/Large Cap જેવા જરૂરી માર્કેટ શબ્દોને ખોટી ભૂલ નથી ગણતું."""
    plain = strip_html(text)
    target_chars = len(re.findall(f"[{unicode_range}]", plain))
    latin_src = ALLOWED_MARKET_LATIN_RE.sub(" ", plain) if ignore_market_terms else plain
    latin_chars = len(re.findall(r"[A-Za-z]", latin_src))
    total = target_chars + latin_chars
    return target_chars, (target_chars / total if total > 0 else 0.0)


def check_cross_script_contamination(text, lang_code):
    plain = strip_html(text)
    lang_name = LANG_UI[lang_code]["name"]
    errs = []
    if ARABIC_URDU_RE.search(plain):
        bad_ar = re.findall(r"\S*[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+\S*", plain)[:5]
        errs.append(f"{lang_name} text contains Arabic/Urdu characters in: {bad_ar}. Replace strictly with pure {lang_name} script.")
    if UNSUPPORTED_SCRIPT_RE.search(plain):
        bad_unsup = re.findall(r"\S*[\u0980-\u0A7F\u0B00-\u0B7F\u0C80-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]+\S*", plain)[:5]
        errs.append(f"{lang_name} text contains unsupported foreign script characters in: {bad_unsup}. Replace strictly with pure {lang_name} script.")
    if lang_code == "en":
        for other_c, rng in SCRIPT_RANGES.items():
            hits = re.findall(f"[{rng}]+", plain)
            if hits:
                errs.append(f"English text contains non-English ({other_c}) characters: {hits[:4]}.")
    else:
        for other_c, rng in SCRIPT_RANGES.items():
            if other_c == lang_code:
                continue
            hits = re.findall(f"[{rng}]+", plain)
            if hits:
                errs.append(f"{lang_name} text leaked {LANG_UI[other_c]['name']} script words: {hits[:5]}.")
    return errs


def flatten_pack(pack):
    parts = [str(pack.get("seo_title", "")), str(pack.get("meta_description", "")), str(pack.get("lead", ""))]
    parts.extend(str(x) for x in (pack.get("highlights") or []))
    parts.extend(str(x) for x in (pack.get("hooks") or []))
    for sec in (pack.get("sections") or []):
        parts.append(str(sec.get("heading", "")))
        parts.append(str(sec.get("body", "")))
    for fq in (pack.get("faqs") or []):
        parts.append(str(fq.get("q", "")))
        parts.append(str(fq.get("a", "")))
    return " ".join(parts)


def fetch_live_intraday_trending_queries() -> list[str]:
    """
    લાસ્ટ 1 કલાક (Last-Hour / Realtime) માં ભારતમાં લોકો ઇન્ટ્રાડે (Intraday) વિશે સૌથી વધુ
    જે કીવૉર્ડ સર્ચ કરી રહ્યા હોય તે શોધીને સ્કોરિંગ સાથે SEBI-સેફ યાદી લાવે છે:
      1) Google Trends India Realtime Business/Finance (Last-Hour rising queries)
      2) Google Trends India RSS (Last 1–3 hours pubDate + highest approx_traffic priority)
      3) Google India Live Search Suggest (gl=in) Intraday-focused seeds
    """
    scored_candidates = []  # (score, query_text)
    seen_low = set()
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    now_utc = datetime.now(timezone.utc)

    unsafe_terms = (
        "target", "buy call", "sell call", "prediction", "jackpot", "sure shot",
        "multibagger", "tomorrow prediction", "tips", "telegram", "guaranteed",
        "whatsapp", "free call", "operator", "upper circuit",
    )
    intraday_core_terms = (
        "intraday", "nifty 50", "bank nifty", "nifty", "pivot", "pre open",
        "stocks to watch", "stocks for today", "share market today", "stock market today",
    )

    def _add_scored(q_txt, base_score=50):
        q_clean = " ".join(str(q_txt or "").split()).strip()
        if not q_clean or len(q_clean) < 5 or len(q_clean) > 75:
            return
        low = q_clean.lower()
        if any(u in low for u in unsafe_terms):
            return
        if not any(k in low for k in intraday_core_terms):
            return
        if low in seen_low:
            return
        seen_low.add(low)
        sc = int(base_score)
        # ઇન્ટ્રાડે કીવૉર્ડને સૌથી વધુ પ્રાથમિકતા (user preference)
        if "intraday" in low:
            sc += 45
        if "nifty" in low or "bank nifty" in low:
            sc += 20
        if "today" in low or "levels" in low or "pivot" in low or "stocks" in low:
            sc += 15
        scored_candidates.append((sc, q_clean))

    # 1. Google Trends India Realtime Business/Finance (Last-Hour rising stories & queries)
    try:
        rt_url = "https://trends.google.com/trends/api/realtimetrends?hl=en-IN&tz=-330&cat=b&fi=0&fs=0&geo=IN&ri=300&rs=20&sort=0"
        r_rt = requests.get(rt_url, headers=headers, timeout=7)
        if r_rt.status_code == 200 and r_rt.text:
            body_rt = re.sub(r"^\)\]\}'\s*,?\s*", "", r_rt.text.strip())
            rt_data = json.loads(body_rt)
            stories = ((rt_data.get("storySummaries") or {}).get("trendingStories") or [])
            for st in stories[:25]:
                for ent in (st.get("entityNames") or []):
                    _add_scored(ent, base_score=115)
                st_title = str(st.get("title") or "").strip()
                if st_title:
                    _add_scored(st_title, base_score=110)
    except Exception:
        pass

    # 2. Google Trends India RSS — Last 1–3 hours & highest approx_traffic boost
    try:
        r = requests.get("https://trends.google.com/trending/rss?geo=IN", headers=headers, timeout=7)
        if r.status_code == 200 and r.content:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item"):
                t_el = item.find("title")
                if t_el is None or not t_el.text:
                    continue
                t_txt = t_el.text.strip()
                # Check pubDate age (prioritize Last 1 Hour!)
                pub_el = item.find("pubDate")
                recency_bonus = 70
                if pub_el is not None and pub_el.text:
                    try:
                        from email.utils import parsedate_to_datetime
                        p_dt = parsedate_to_datetime(pub_el.text.strip())
                        if p_dt.tzinfo is None:
                            p_dt = p_dt.replace(tzinfo=timezone.utc)
                        age_hrs = max(0.0, (now_utc - p_dt.astimezone(timezone.utc)).total_seconds() / 3600.0)
                        if age_hrs <= 1.5:
                            recency_bonus = 130  # Last-hour top priority!
                        elif age_hrs <= 4.0:
                            recency_bonus = 105
                    except Exception:
                        pass
                # Parse approximate search traffic volume if present
                traffic_bonus = 0
                for ch in list(item):
                    if ch.tag.lower().endswith("approx_traffic") and ch.text:
                        digits = re.sub(r"[^0-9]", "", ch.text)
                        if digits:
                            tv = int(digits)
                            traffic_bonus = 25 if tv >= 50000 else (15 if tv >= 10000 else 5)
                _add_scored(t_txt, base_score=recency_bonus + traffic_bonus)
    except Exception:
        pass

    # 3. Google India Live Search Suggest (Intraday-first seeds)
    intraday_seeds = (
        "intraday stocks for today",
        "nifty 50 intraday levels today",
        "bank nifty intraday levels today",
        "best intraday stocks today",
        "intraday pivot points today",
        "nse pre open intraday stocks",
    )
    for seed_idx, seed in enumerate(intraday_seeds):
        try:
            ac_url = (
                "https://suggestqueries.google.com/complete/search"
                f"?client=firefox&gl=in&hl=en&q={urllib.parse.quote(seed)}"
            )
            resp = requests.get(ac_url, headers=headers, timeout=5)
            if resp.status_code == 200:
                payload = resp.json()
                suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
                for rank_i, s in enumerate(suggestions[:4]):
                    _add_scored(s, base_score=max(60, 95 - (seed_idx * 4) - (rank_i * 3)))
        except Exception:
            continue

    scored_candidates.sort(key=lambda x: x[0], reverse=True)
    return [q for _sc, q in scored_candidates[:8]]


def _extract_verified_context_number_pool(context_data):
    """વેરિફાઇડ લાઈવ NSE/BSE ડેટામાંથી બધા સાચા આંકડાઓ (ઇન્ડેક્સ + શેર ભાવ + ઓર્ડર રકમ) નો સેટ બનાવે છે."""
    raw_json = json.dumps(context_data or {}, ensure_ascii=False).replace(",", "")
    all_nums = set()
    index_5digit_nums = set()
    for m in re.findall(r"\d+(?:\.\d+)?", raw_json):
        all_nums.add(m)
        all_nums.add(m.split(".")[0])
        try:
            fv = float(m)
            all_nums.add(str(int(round(fv))))
            all_nums.add(f"{fv:.1f}".rstrip("0").rstrip("."))
            all_nums.add(f"{fv:.2f}".rstrip("0").rstrip("."))
        except Exception:
            pass
    for idx in (context_data or {}).get("indices") or []:
        for k in ("level", "pivot", "support", "s2", "resistance", "r2"):
            s = str(idx.get(k) or "").replace(",", "")
            for m in re.findall(r"\d+(?:\.\d+)?", s):
                try:
                    fv = float(m)
                    if fv >= 10000:
                        index_5digit_nums.add(int(fv))
                        index_5digit_nums.add(int(round(fv)))
                except Exception:
                    pass
    return all_nums, index_5digit_nums


def verify_intraday_numbers(pack, lang_code, context_data=None, seo_title="", meta_desc=""):
    """
    0% આંકડાકીય ભૂલ માટે કડક વેરિફાયર (અંગ્રેજી + 4 ભારતીય ભાષા બંને માટે):
    1) Nifty 50 / Bank Nifty ના વેરિફાઇડ સ્પોટ અથવા પિવોટ લેવલ આર્ટિકલમાં ચોક્કસ હોવા જોઈએ.
    2) આર્ટિકલમાં કોઈ પણ 5-અંકનું ઇન્ડેક્સ લેવલ (15,000–99,999) આવે તો તે વેરિફાઇડ ડેટા (Spot/S1/S2/PP/R1/R2) સાથે ±2 પોઇન્ટ અંદર મેચ થવું જ જોઈએ.
    3) આર્ટિકલમાં લખાયેલ દરેક ₹ / Rs. આંકડો વેરિફાઇડ NSE/BSE ડેટામાં હાજર હોવો જ જોઈએ (કોઈ કાલ્પનિક ભાવ કે રકમ નહીં).
    """
    errs = []
    if not context_data:
        return errs
    lname = LANG_UI[lang_code]["name"]
    flat = flatten_pack({**(pack or {}), "seo_title": seo_title or (pack or {}).get("seo_title", ""), "meta_description": meta_desc or (pack or {}).get("meta_description", "")})
    flat_nc = flat.replace(",", "")
    all_nums, idx_5d = _extract_verified_context_number_pool(context_data)

    # 1. Nifty 50 & Bank Nifty presence check
    for idx in (context_data.get("indices") or []):
        name = str(idx.get("name") or "")
        spot = str(idx.get("level") or "").replace(",", "").split(".")[0]
        pp = str(idx.get("pivot") or "").replace(",", "").split(".")[0]
        if spot and spot.isdigit() and len(spot) >= 4:
            if spot not in flat_nc and (not pp or pp not in flat_nc):
                errs.append(f"NUMERIC PARITY: Verified {name} level ({idx.get('level')} / Pivot {idx.get('pivot')}) is missing or mismatched in {lname} report.")

    # 2. Reject any hallucinated 5-digit index level (15,000 - 99,999) not matching verified indices or order/volume numbers
    if idx_5d:
        for m in re.finditer(r"(?<![₹\d])(\d{2},\d{3}(?:\.\d+)?|\b[1-9]\d{4}(?:\.\d+)?)\b", flat):
            raw_tok = m.group(1)
            clean_tok = raw_tok.replace(",", "")
            if clean_tok in all_nums or clean_tok.split(".")[0] in all_nums:
                continue
            try:
                val = float(clean_tok)
                if 15000 <= val <= 99999:
                    if not any(abs(val - v) <= 2.0 for v in idx_5d):
                        errs.append(f"NUMERIC ERROR ({lname}): Unverified 5-digit index level '{raw_tok}' does not match live NSE/BSE index data.")
                        break
            except Exception:
                pass

    # 3. Reject any hallucinated ₹ / Rs. rupee figure not present in verified NSE/BSE context
    for m in re.finditer(r"(?:₹|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", flat, flags=re.I):
        raw_r = m.group(1)
        clean_r = raw_r.replace(",", "")
        int_r = clean_r.split(".")[0]
        if clean_r in all_nums or int_r in all_nums:
            continue
        try:
            rv = float(clean_r)
            if str(int(round(rv))) in all_nums or f"{rv:.1f}".rstrip("0").rstrip(".") in all_nums:
                continue
        except Exception:
            pass
        errs.append(f"NUMERIC ERROR ({lname}): Rupee figure '₹{raw_r}' is NOT present in the verified live NSE/BSE data. Use ONLY exact verified figures.")
        break
    return errs


def run_hard_python_gate_en(en_bundle, context_data=None):
    failures = []
    pack = en_bundle.get("en_pack") or {}
    seo_t = str(en_bundle.get("seo_title", "")).strip()
    if en_bundle.get("meta_description") and len(str(en_bundle["meta_description"]).strip()) > 155:
        en_bundle["meta_description"] = clean_meta_description(en_bundle["meta_description"], max_len=152, lang_code="en")
    meta_d = " ".join(str(en_bundle.get("meta_description") or "").split()).strip()
    if len(seo_t) < 40 or len(seo_t) > 82:
        failures.append(f"seo_title length ({len(seo_t)}) must be 44-78 chars for Google Discover/News CTR.")
    if len(meta_d) < 105 or len(meta_d) > 155 or meta_d[-1] not in ".!?":
        failures.append(f"meta_description ({len(meta_d)} chars) must be a complete 110-148 char sentence ending with a period.")
    else:
        last_word = re.sub(r"[^a-z]", "", meta_d.split()[-1].lower())
        if last_word in DANGLING_META_ENDINGS:
            failures.append(f"meta_description ends abruptly on an incomplete word ('...{meta_d[-30:]}'). Rewrite as a complete sentence under 148 chars.")
    flat = flatten_pack({**pack, "seo_title": seo_t, "meta_description": meta_d})
    en_words = len(re.findall(r"[A-Za-z0-9]+", flat))
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(f"English report too short ({en_words} words; add concrete context to reach 450-560 words, minimum {MIN_ENGLISH_WORDS}).")
    if len(pack.get("highlights") or []) < 4:
        failures.append("English highlights must have 4 crisp factual points.")
    if len(pack.get("sections") or []) < 3:
        failures.append("English pack must have 3 distinct, non-repetitive sections.")
    if len(pack.get("faqs") or []) < 3:
        failures.append("English pack must have 3 complete FAQs.")
    failures.extend(check_cross_script_contamination(flat, "en"))
    if "**" in flat or "##" in flat:
        failures.append("Raw markdown (** or ##) found in English report.")
    banned = [p for p in BANNED_AI_AND_POLICY_PHRASES if p in flat.lower()]
    if banned:
        failures.append(f"AI clichés or policy-violating phrases found in English: {banned}.")
    for idx_s, sec in enumerate(pack.get("sections") or [], 1):
        h_low = str(sec.get("heading") or "").strip().lower()
        if any(bh in h_low for bh in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"Section #{idx_s} uses a generic/robotic heading ('{sec.get('heading')}'). Write a natural human heading.")
        paras = [p.strip() for p in re.split(r"\n\s*\n", str(sec.get("body") or "").strip()) if p.strip()]
        if any(len(p.split()) > 95 for p in paras):
            failures.append(f"Section #{idx_s} has an overly long paragraph (>95 words). Split into crisp 2-3 sentence paragraphs.")
    failures.extend(verify_intraday_numbers(pack, "en", context_data=context_data, seo_title=seo_t, meta_desc=meta_d))
    return (100 if not failures else max(0, 100 - len(failures) * 15)), failures


def run_hard_python_gate_native(lang_pack, lang_code, context_data=None):
    failures = []
    rng = SCRIPT_RANGES[lang_code]
    lname = LANG_UI[lang_code]["name"]
    if lang_pack.get("meta_description") and len(str(lang_pack["meta_description"]).strip()) > 155:
        lang_pack["meta_description"] = clean_meta_description(lang_pack["meta_description"], max_len=152, lang_code=lang_code)
    seo_t = str(lang_pack.get("seo_title") or "").strip()
    meta_d = str(lang_pack.get("meta_description") or "").strip()
    t_c, t_r = script_stats(seo_t, rng, ignore_market_terms=True)
    if len(seo_t) < 25 or len(seo_t) > 110 or t_c < 8 or t_r < 0.30:
        failures.append(f"{lname} seo_title ('{seo_t[:45]}') must be 30-100 chars and written naturally in {lname} script (chars={t_c}, ratio={t_r:.2f}).")
    m_c, m_r = script_stats(meta_d, rng, ignore_market_terms=True)
    if len(meta_d) < 70 or len(meta_d) > 160 or m_c < 20 or m_r < 0.40:
        failures.append(f"{lname} meta_description ({len(meta_d)} chars) must be a complete 80-155 char sentence in {lname} script (chars={m_c}, ratio={m_r:.2f}).")
    lead_c, lead_r = script_stats(lang_pack.get("lead", ""), rng, ignore_market_terms=True)
    if lead_c < 25 or lead_r < 0.35:
        failures.append(f"{lname} lead must be written naturally in {lname} script (chars={lead_c}, ratio={lead_r:.2f}).")
    if len(lang_pack.get("highlights") or []) < 4:
        failures.append(f"{lname} highlights must have 4 crisp factual points.")
    secs = lang_pack.get("sections") or []
    if len(secs) < 3:
        failures.append(f"{lname} pack must have 3 complete sections.")
    for idx, sec in enumerate(secs, 1):
        hc, hr = script_stats(sec.get("heading", ""), rng, ignore_market_terms=True)
        if hc < 5 or hr < 0.30:
            failures.append(f"{lname} section #{idx} heading ('{str(sec.get('heading', ''))[:40]}') must be in {lname} script (chars={hc}, ratio={hr:.2f}).")
        bc, br = script_stats(sec.get("body", ""), rng, ignore_market_terms=True)
        if bc < 90 or br < 0.40:
            failures.append(f"{lname} section #{idx} body is too short or leaked into English (chars={bc}, ratio={br:.2f}).")
    faqs = lang_pack.get("faqs") or []
    if len(faqs) < 3:
        failures.append(f"{lname} pack must have 3 FAQs.")
    for idx, fq in enumerate(faqs, 1):
        fc, fr = script_stats(f"{fq.get('q', '')} {fq.get('a', '')}", rng, ignore_market_terms=True)
        if fc < 16 or fr < 0.35:
            failures.append(f"{lname} FAQ #{idx} must be fully in {lname} script (chars={fc}, ratio={fr:.2f}).")
    flat = flatten_pack(lang_pack)
    all_c, all_r = script_stats(flat, rng, ignore_market_terms=True)
    if all_c < 750 or all_r < 0.45:
        failures.append(f"{lname} full report too short or too much English (chars={all_c}, ratio={all_r:.2f}).")
    failures.extend(check_cross_script_contamination(flat, lang_code))
    if "**" in flat or "##" in flat:
        failures.append(f"Raw markdown (** or ##) found in {lname} report.")
    banned = [p for p in BANNED_AI_AND_POLICY_PHRASES if p in flat.lower()]
    if banned:
        failures.append(f"Banned AI/policy phrases found in {lname}: {banned}.")
    for idx_s, sec in enumerate(secs, 1):
        h_low = str(sec.get("heading") or "").strip().lower()
        if any(bh in h_low for bh in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"{lname} section #{idx_s} uses a generic/robotic heading ('{sec.get('heading')}'). Write a natural human heading.")
    failures.extend(verify_intraday_numbers(lang_pack, lang_code, context_data=context_data, seo_title=seo_t, meta_desc=meta_d))
    return (100 if not failures else max(0, 100 - len(failures) * 15)), failures


def step1_draft_english_report(topic_label, context_data, today_str, cutoff_label, dynamic_angle, trending_queries=None):
    trends_line = ", ".join(trending_queries or []) or "Nifty 50 levels today, Bank Nifty pivot levels, NSE pre-open stocks, stocks to watch today"
    prompt = f"""
You are Sachin Patel, an Indian equity analyst and market writer sharing the morning intraday desk briefing directly with retail traders in plain, clear, 100% HUMAN language.
Write ONE original, natural, human-sounding Intraday Technical & Multi-Segment Pivot Data briefing for {today_str} — NEVER like an AI bot, corporate press release, or textbook summary.

ASSIGNED MORNING DESK PERSONA & ANGLE:
{dynamic_angle}

COVERAGE REQUIREMENTS:
1. Nifty 50 & Bank Nifty live levels and Previous-Day Standard Pivot Zones (S1, PP, R1).
2. NSE 9:00-9:15 AM Pre-Open High Buying Demand stocks (if present; note "Buyers Only" where sell_qty is 0).
3. Stocks in Focus with major orders announced during the off-market window ({cutoff_label}) (educational watchlist only).
4. Active Large Cap, Mid Cap & Small Cap NSE movers.

HOW A REAL HUMAN WRITES (ZERO AI / ZERO ROBOTIC TONE):
- WRITE LIKE A HUMAN, NOT A BOT: Follow the Assigned Human Persona closely. Use plain, everyday words. Mix short 8–12 word sentences with medium 18–22 word sentences. Starting an occasional sentence with "And", "But", or "Still" sounds natural and direct.
- ANSWER FIRST, NO FLUFF: Put Nifty 50 and Bank Nifty live spot + central Pivot (PP) right in the first two sentences. Every paragraph must add a fresh detail — ZERO repeating the same numbers again and again.
- NATURAL HUMAN HEADINGS: Follow the Heading Craft Instruction above so today's headings sound fresh, thoughtful, and distinct from yesterday — NEVER stiff corporate headings like "Intraday Technical Overview" or "Key Takeaways".
- KILL ALL AI WORDS & CONNECTORS: NEVER use "moreover,", "furthermore,", "additionally,", "notably,", "crucially,", "in essence,", "ultimately,", "delve into", "testament to", "paving the way", "game-changer", "all eyes are on", "market participants tracking the counter", "remains to be seen", "in conclusion", "in summary", "looking ahead,", "operational efficiency", "growth trajectory", "showcasing", "demonstrating", "robust technical setup", "navigate the session".
- ZERO FAKE ATTRIBUTIONS: NEVER write "Market observers note", "Analysts say", "Experts believe", or "Sources say". Cite only the verified NSE/BSE figures below.
- GOOGLE TRENDS & LIVE TRADER QUERIES (POLICY-SAFE):
  Current Indian trader search queries: {trends_line}
  Directly answer these real trader questions cleanly inside your sections and 3 FAQs without keyword stuffing or buy/sell tips.
- HIGH-CTR GOOGLE DISCOVER TITLE & STRICT SEBI / NUMERIC ACCURACY:
  • `seo_title`: 48-74 chars, factual Google Discover style starting with Nifty 50, Bank Nifty + exact pivot/movers hook, zero clickbait.
  • Zero buy/sell tips, zero trading verdict, zero price targets, zero guaranteed profit claims, zero markdown (** or ##).
  • Write "a ₹472 crore order" or "a Rs 472 crore order" — NEVER "an Rs".
  • Match EVERY single number 100% with the verified NSE/BSE data below. Total English words: 450-560 words.
  • Write `meta_description` as ONE complete 115-145 character sentence ending cleanly with a period.

VERIFIED LIVE NSE/BSE DATA ({topic_label}):
{json.dumps(context_data, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "seo_title": "Crisp 48-74 char factual Google Discover/News headline for {today_str} starting with Nifty 50, Bank Nifty",
  "meta_description": "Complete 115-146 char English sentence summarizing Nifty 50, Bank Nifty pivot levels and stocks in focus, ending cleanly with a period.",
  "thumb_headline": "Crisp 3-6 word factual English headline for thumbnail",
  "thumb_badge": "INTRADAY PIVOTS",
  "en_pack": {{
    "lead": "55-75 word crisp newsroom lead covering Nifty 50, Bank Nifty, Pre-Open demand, and off-market order stocks.",
    "highlights": ["Fact-rich highlight 1", "Highlight 2", "Highlight 3", "Highlight 4"],
    "sections": [
      {{"heading": "Natural Human Heading 1 matching assigned persona ({today_str})", "body": "135-170 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}},
      {{"heading": "Natural Human Heading 2 on Pre-Open Buying & Off-Market Order Stocks", "body": "140-175 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}},
      {{"heading": "Natural Human Heading 3 on Active Large, Mid & Small Cap Movers", "body": "135-170 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}}
    ],
    "faqs": [
      {{"q": "What are the key Nifty 50 and Bank Nifty pivot levels for {today_str}?", "a": "Direct 2-sentence factual answer."}},
      {{"q": "Which stocks saw strong buying demand in today's NSE pre-open session?", "a": "Direct 2-sentence factual answer."}},
      {{"q": "Which order-win stocks announced during ({cutoff_label}) are in focus today?", "a": "Direct 2-sentence factual answer."}}
    ]
  }}
}}
"""
    for attempt in range(1, 4):
        raw = parse_json_safely(call_ai_json(prompt, temperature=0.45))
        if raw and raw.get("en_pack"):
            return clean_grammar_typos(enforce_english_digits(raw), lang_hint="en")
        log.warning("   ⚠️ [EN] Draft JSON attempt %d/3 failed; retrying...", attempt)
        time.sleep(2.0)
    return None


def audit_and_fix_english_report(en_bundle, context_data, py_failures, dynamic_angle=""):
    alerts = (
        "CRITICAL PYTHON GATE ERRORS TO FIX 100%:\n- " + "\n- ".join(py_failures)
        if py_failures else
        "Python Gate passed 100/100! Now do a ruthless Chief Editor & Human-Voice audit — kill any subtle AI transitions ('moreover,', 'furthermore,', 'additionally,', 'notably,') or robotic phrasing, verify every number against NSE/BSE data, and keep the assigned human persona intact."
    )
    prompt = f"""
You are the Ruthless Chief Editor of 'Market Munafa'. Audit and polish this English Intraday report JSON against the Verified Live NSE/BSE Data.

ASSIGNED HUMAN WRITING STYLE (PRESERVE THIS VOICE & HEADING TONE):
{dynamic_angle}

{alerts}

CHECKLIST:
1. 0% NUMERIC ERROR: Every Nifty 50, Bank Nifty, S1, PP, R1, Pre-Open, and stock move figure must match the Verified Data 100%.
2. 100% HUMAN VOICE: Remove ALL AI connectors ("moreover,", "furthermore,", "additionally,", "notably,", "in conclusion", "looking ahead,", "showcasing", "demonstrating") and fake attributions ("Market observers note", "Analysts say"). Keep crisp 2-3 sentence paragraphs (`\\n\\n` between paragraphs) and plain everyday English.
3. META, DISCOVER & SEBI CHECK: Keep `seo_title` 48-74 chars (Google Discover ready), `meta_description` a complete 115-146 char sentence (never cut off mid-phrase), never write "an Rs", and keep ZERO buy/sell calls or price targets.
Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO AI-sounding lines remain.

Return ONLY valid JSON containing all keys of the input object PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

VERIFIED DATA: {json.dumps(context_data, ensure_ascii=False)}
CURRENT ENGLISH BUNDLE: {json.dumps(en_bundle, ensure_ascii=False)}
"""
    raw = parse_json_safely(call_ai_json(prompt, temperature=0.12))
    return clean_grammar_typos(enforce_english_digits(raw), lang_hint="en") if raw else None


def _get_native_intraday_rules(lang_code, style_id="WIRE_DISPATCH"):
    st_obj = next((s for s in HUMAN_WRITING_STYLES if s["id"] == style_id), HUMAN_WRITING_STYLES[0])
    if lang_code == "gu":
        return (
            "Divya Bhaskar Business / Gujarat Samachar Business (natural everyday Gujarati)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['gu_voice']}\n"
            "- PURE GUJARATI SCRIPT ONLY: ZERO Hindi (`कि`), Urdu/Arabic, Tamil, or Telugu characters.\n"
            "- Write the way a knowledgeable Gujarati trader explains today's market setup to another reader in plain, natural Gujarati — NEVER translate English word-for-word.\n"
            f"- Craft 3 fresh, story-specific human headings matching this tone ({st_obj['gu_h2_examples']}) — vary wording every day.\n"
            "- Use everyday terms: `શેરબજારમાં` (NOT `બૌર્સીસ`), `પ્રાજ ઇન્ડસ્ટ્રીઝ`, `સાંજે 4:00 વાગ્યા પછી`, `કરોડ`, `લાખ`. Avoid robotic connectors like `વધુમાં જણાવીએ તો`, `ખાસ નોંધનીય છે કે`, `અંતમાં કહીએ તો`."
        )
    if lang_code == "hi":
        return (
            "Economic Times Hindi / Mint Hindi (natural everyday Hindi)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['hi_voice']}\n"
            "- PURE HINDI DEVANAGARI SCRIPT ONLY: ZERO Gujarati, Urdu/Arabic, Tamil, or Telugu characters.\n"
            "- Write fluent, conversational market Hindi like a real Indian trader-journalist — NEVER translate word-for-word from English.\n"
            f"- Craft 3 fresh, story-specific human headings matching this tone ({st_obj['hi_h2_examples']}) — vary wording every day.\n"
            "- Use `शाम 4:00 बजे IST` (NEVER `दोपहर 4:00 PM`), `ऑर्डर` (NEVER `बाजार आदेश`), `करोड़`, `लाख`. Avoid robotic fillers like `इसके अलावा,`, `यह ध्यान देने योग्य है कि`, `निष्कर्ष के तौर पर`."
        )
    if lang_code == "ta":
        return (
            "Dinamalar Business / Dinamani / Vikatan Business (contemporary spoken-journalism Tamil)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['ta_voice']}\n"
            "- PURE TAMIL SCRIPT ONLY: ZERO Hindi, Gujarati, Telugu, or Urdu/Arabic characters.\n"
            "- Write natural, crisp modern Tamil spoken by Chennai stock-market investors today — avoid archaic bookish Tamil or robotic word-for-word translation.\n"
            "- Use clear human headings tailored to today's session and everyday terms: `பங்குச்சந்தை`, `ஆர்டர்`, `கோடி`, `லட்சம்`, `ஆதரவு (S1)`, `எதிர்ப்பு (R1)`."
        )
    return (
        "Eenadu Business / Sakshi Business (contemporary Telugu financial journalism)",
        f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['te_voice']}\n"
        "- PURE TELUGU SCRIPT ONLY: ZERO Hindi, Gujarati, Tamil, or Urdu/Arabic characters.\n"
        "- Write crisp, natural modern Telugu used by Hyderabad stock-market readers today — avoid robotic literal translation or bookish phrasing.\n"
        "- Use clear human headings tailored to today's session and everyday terms: `స్టాక్ మార్కెట్`, `ఆర్డర్`, `కోట్లు`, `లక్షలు`, `సపోర్ట్ (S1)`, `రెసిస్టెన్స్ (R1)`."
    )


def write_native_intraday_pack(context_data, lang_code, today_str, cutoff_label, dynamic_angle, trending_queries=None, style_id="WIRE_DISPATCH"):
    """તાજા લાઈવ NSE/BSE ડેટા પરથી સીધો નેટિવ માનવીય ઇન્ટ્રાડે રિપોર્ટ લખે છે (કોઈ જૂના ડ્રાફ્ટ પર આધાર રાખતો નથી)."""
    lname = LANG_UI[lang_code]["name"]
    style, rules = _get_native_intraday_rules(lang_code, style_id=style_id)
    trends_line = ", ".join(trending_queries or []) or "Nifty 50 levels today, Bank Nifty pivot levels, NSE pre-open stocks, stocks to watch today"
    extra_tg = ',\n  "gujarati_telegram_note": "2 crisp neutral Gujarati sentences summarizing Nifty 50, Bank Nifty, Pre-Open buying & order stocks"' if lang_code == "gu" else ""
    prompt = f"""
You are a veteran native {lname} stock-market journalist writing in the authentic human style of {style}.
Write ONE original, 100% fluent, human-written {lname} Intraday Technical & Multi-Segment Pivot briefing for {today_str} directly from the FRESH LIVE NSE/BSE DATA below.

ASSIGNED MORNING DESK ANGLE:
{dynamic_angle}

LIVE TRADER SEARCH QUERIES TO ANSWER NATURALLY (NO KEYWORD STUFFING, NO BUY/SELL TIPS):
{trends_line}

ZERO-ERROR RULES:
1. WRITE EVERY SINGLE FIELD (`seo_title`, `meta_description`, `lead`, `highlights`, EVERY section `heading` & `body`, and EVERY FAQ `q` & `a`) IN PURE {lname.upper()} SCRIPT. ZERO stray characters from any other Indic or foreign script (no Kannada/Malayalam/Bengali/CJK/Arabic/other-language characters).
2. SOUND 100% HUMAN: Write directly in natural {lname} like a real market desk writer talking straight to retail traders. Mix short and medium sentences; keep paragraphs crisp (2-3 sentences, use \\n\\n between paragraphs in section `body`).
{rules}
3. 0% NUMERIC ERROR: Match EVERY Nifty 50, Bank Nifty, S1, PP, R1, Pre-Open, order-win ({cutoff_label}), and mover number 100% with the FRESH LIVE NSE/BSE DATA below. Keep ALL numbers in English digits (`0-9`) and stock/index symbols (`Nifty 50`, `Bank Nifty`, `NSE`, `BSE`, `Pivot`, `PP`, `S1`, `R1`, `CMP`, `IEP`) in English. Never invent fake attributions ("બજારના નિરીક્ષકો", "बाजार पर्यवेक्षकों").
4. Zero buy/sell tips, zero price targets, zero markdown (`**` or `##`). Escape any quotes inside JSON strings properly.

FRESH LIVE NSE/BSE DATA ({today_str}):
{json.dumps(context_data, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "pack": {{
    "seo_title": "Crisp high-CTR {lname} Google Discover/News headline (35-88 chars) with Nifty 50 & Bank Nifty for {today_str}",
    "meta_description": "Complete 95-148 char {lname} meta description sentence for Google Search",
    "lead": "Natural {lname} news lead with exact Nifty 50 & Bank Nifty live levels and pivots",
    "highlights": ["H1", "H2", "H3", "H4"],
    "sections": [
      {{"heading": "Natural {lname} Heading 1 matching assigned tone on Nifty 50 & Bank Nifty Levels", "body": "135-170 words crisp section (use \\n\\n between paragraphs)"}},
      {{"heading": "Natural {lname} Heading 2 on Pre-Open Demand & Off-Market Orders", "body": "140-175 words crisp section (use \\n\\n between paragraphs)"}},
      {{"heading": "Natural {lname} Heading 3 on Active Large, Mid & Small Cap Movers", "body": "135-170 words crisp section (use \\n\\n between paragraphs)"}}
    ],
    "faqs": [
      {{"q": "Natural {lname} Q1 about Nifty 50 & Bank Nifty pivot levels?", "a": "A1"}},
      {{"q": "Natural {lname} Q2 about NSE pre-open buying stocks?", "a": "A2"}},
      {{"q": "Natural {lname} Q3 about order-win stocks in focus?", "a": "A3"}}
    ]
  }}{extra_tg}
}}
"""
    for attempt in range(1, 4):
        raw = parse_json_safely(call_ai_json(prompt, temperature=0.46))
        if raw and raw.get("pack"):
            return clean_grammar_typos(enforce_english_digits(raw), lang_hint=lang_code)
        log.warning("   ⚠️ [%s] Draft JSON attempt %d/3 failed; retrying...", lang_code.upper(), attempt)
        time.sleep(2.0)
    return None


def audit_and_fix_native_pack(pack_obj, lang_code, context_data, py_failures, style_id="WIRE_DISPATCH"):
    lname = LANG_UI[lang_code]["name"]
    style, rules = _get_native_intraday_rules(lang_code, style_id=style_id)
    alerts = (
        "CRITICAL ERRORS TO FIX 100%:\n- " + "\n- ".join(py_failures)
        if py_failures else
        f"Python Gate passed 100/100! Now do a ruthless native {lname} Chief Editor check ({style}) — eliminate any machine-translated feel, grammar slips, or mixed scripts while preserving the assigned human tone."
    )
    prompt = f"""
You are the Ruthless Native {lname} Chief Editor of 'Market Munafa'.
Audit and polish this {lname} Intraday report JSON so it reads 100% HUMAN-WRITTEN and matches every exact number in the FRESH LIVE NSE/BSE DATA.
{alerts}
{rules}
- STRICT PURE SCRIPT CHECK: Remove EVERY stray character from any other script (including Kannada, Malayalam, Bengali, Hindi/Gujarati cross-leaks, CJK, Cyrillic, or Arabic/Urdu).
- Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO unnatural lines remain.

Return ONLY valid JSON containing all keys of `pack` PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

FRESH LIVE NSE/BSE DATA:
{json.dumps(context_data, ensure_ascii=False)}
CURRENT {lname.upper()} PACK:
{json.dumps(pack_obj, ensure_ascii=False)}
"""
    raw = parse_json_safely(call_ai_json(prompt, temperature=0.12))
    return clean_grammar_typos(enforce_english_digits(raw), lang_hint=lang_code) if raw else None


def generate_and_verify_single_language(lc, topic_label, context_data, today_str, cutoff_label, dynamic_angle, trending_queries=None, style_id="WIRE_DISPATCH"):
    """
    એક જ ભાષા માટે તાજા લાઈવ NSE/BSE ડેટા પરથી 200/200 વેરિફાઇડ આર્ટિકલ બનાવે છે.
    """
    if lc == "en":
        log.info("✍️ [EN] Drafting fresh human-first English Intraday report [%s] from live NSE/BSE data...", style_id)
        en_bundle = step1_draft_english_report(topic_label, context_data, today_str, cutoff_label, dynamic_angle, trending_queries=trending_queries)
        if not en_bundle or not en_bundle.get("en_pack"):
            return None
        time.sleep(1.2)
        for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
            _, pre_fails = run_hard_python_gate_en(en_bundle, context_data=context_data)
            audited = audit_and_fix_english_report(en_bundle, context_data, pre_fails, dynamic_angle=dynamic_angle)
            if not audited:
                time.sleep(2)
                continue
            ed_score = int(audited.get("editor_score", 0))
            ed_issues = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]
            post_py, post_fails = run_hard_python_gate_en(audited, context_data=context_data)
            log.info("📊 [EN] Round %d/%d -> Py: %d/100 + Ed: %d/100 = %d/200", rnd, MAX_AUDIT_FIX_ROUNDS, post_py, ed_score, post_py + ed_score)
            if post_fails:
                log.info("   ❌ [EN] Py Errors: %s", post_fails[:3])
            if ed_issues:
                log.info("   📝 [EN] Ed Notes: %s", ed_issues[:3])
            if (post_py + ed_score) >= REQUIRED_TOTAL_SCORE and post_py == 100 and ed_score == 100 and not post_fails and not ed_issues:
                clean_en = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
                pack = {
                    "seo_title": clean_en["seo_title"],
                    "meta_description": clean_en["meta_description"],
                    **clean_en["en_pack"],
                }
                return {
                    "pack": pack,
                    "thumb_headline": clean_en.get("thumb_headline", "KEY INTRADAY PIVOT LEVELS"),
                    "thumb_badge": clean_en.get("thumb_badge", "INTRADAY PIVOTS"),
                    "gujarati_telegram_note": "",
                }
            en_bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
            time.sleep(1.5)
        log.warning("❌ [EN] Failed strict 200/200 quality gate in this run.")
        return None

    lname = LANG_UI[lc]["name"]
    log.info("✍️ [%s] Writing fresh native %s Intraday report [%s] from live NSE/BSE data...", lc.upper(), lname, style_id)
    res = write_native_intraday_pack(context_data, lc, today_str, cutoff_label, dynamic_angle, trending_queries=trending_queries, style_id=style_id)
    if not res or not res.get("pack"):
        log.warning("❌ [%s] Draft generation failed after 3 attempts.", lc.upper())
        return None
    gu_tg_note = str(res.get("gujarati_telegram_note") or "").strip() if lc == "gu" else ""
    cur_pack = res["pack"]
    time.sleep(1.2)
    for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
        _, pre_fails = run_hard_python_gate_native(cur_pack, lc, context_data=context_data)
        audited = audit_and_fix_native_pack(cur_pack, lc, context_data, pre_fails, style_id=style_id)
        if not audited:
            time.sleep(2)
            continue
        ed_score = int(audited.get("editor_score", 0))
        ed_issues = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]
        post_py, post_fails = run_hard_python_gate_native(audited, lc, context_data=context_data)
        log.info("📊 [%s] Round %d/%d -> Py: %d/100 + Ed: %d/100 = %d/200", lc.upper(), rnd, MAX_AUDIT_FIX_ROUNDS, post_py, ed_score, post_py + ed_score)
        if post_fails:
            log.info("   ❌ [%s] Py Errors: %s", lc.upper(), post_fails[:3])
        if ed_issues:
            log.info("   📝 [%s] Ed Notes: %s", lc.upper(), ed_issues[:3])
        if (post_py + ed_score) >= REQUIRED_TOTAL_SCORE and post_py == 100 and ed_score == 100 and not post_fails and not ed_issues:
            clean_pack = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
            return {
                "pack": clean_pack,
                "thumb_headline": "",
                "thumb_badge": "",
                "gujarati_telegram_note": gu_tg_note,
            }
        cur_pack = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        time.sleep(1.5)
    log.warning("❌ [%s] Failed strict 200/200 quality gate in this run — continuing to next language!", lc.upper())
    return None


# ==========================================
# 8. LOCALIZED STANDALONE HTML BUILDERS (5 LANGUAGES x 5 HUMAN LAYOUTS)
# ==========================================
def build_localized_category_table_html(cat_title, cat_desc, stocks_list, th_cols):
    if not stocks_list:
        return ""
    rows = ""
    for i, s in enumerate(stocks_list):
        sign = "+" if not str(s["pChange"]).startswith("-") else ""
        col = "#b91c1c" if str(s["pChange"]).startswith("-") else "#15803d"
        row_bg = "#f8fafc" if i % 2 == 1 else "#ffffff"
        lv = s["levels"]
        rows += f"""
        <tr style="background:{row_bg}; border-bottom:1px solid #e2e8f0;">
          <td style="padding:10px; border:1px solid #e2e8f0; font-weight:700; color:#0f172a; text-align:left; white-space:nowrap;">{html.escape(s['name'])}</td>
          <td style="padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;">{html.escape(s['price'])}</td>
          <td style="padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:700; color:{col}; white-space:nowrap;">{sign}{html.escape(s['pChange'])}%</td>
          <td style="padding:10px; border:1px solid #e2e8f0; text-align:right; color:#b91c1c; font-weight:600; white-space:nowrap;">{html.escape(lv['s1'])}</td>
          <td style="padding:10px; border:1px solid #e2e8f0; text-align:right; color:#111827; font-weight:700; white-space:nowrap;">{html.escape(lv['pp'])}</td>
          <td style="padding:10px; border:1px solid #e2e8f0; text-align:right; color:#15803d; font-weight:700; white-space:nowrap;">{html.escape(lv['r1'])}</td>
        </tr>
        """
    return f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:20px; box-sizing:border-box;">
      <h3 style="margin:0 0 6px 0; font-size:17px; font-weight:800; color:#0f172a; border-left:4px solid #b91c1c; padding-left:10px; line-height:1.35;">{html.escape(cat_title)}</h3>
      <p style="margin:0 0 12px 0; font-size:13.5px; color:#475569;">{html.escape(cat_desc)}</p>
      <div class="mm-table-wrap" style="width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; border:1px solid #cbd5e1; border-radius:8px; background:#ffffff;">
        <table class="mm-data-table" style="width:100%; min-width:500px; border-collapse:collapse; font-size:13.5px; margin:0;">
          <thead>
            <tr style="background:#111827; border-bottom:2.5px solid #b91c1c; color:#ffffff;">
              <th style="padding:10px; border:1px solid #334155; text-align:left; font-weight:700; white-space:nowrap;">{html.escape(th_cols[0])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(th_cols[1])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(th_cols[2])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(th_cols[3])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(th_cols[4])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(th_cols[5])}</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """

def build_localized_middle_data_html(lang_code, index_pulse, preopen_buying, after_hours_orders, categorized, upcoming_today, today_str, cutoff_label, is_monday):
    ui = LANG_UI[lang_code]
    idx_rows = "".join(
        f"<tr style='background:{'#f8fafc' if idx_i % 2 == 1 else '#ffffff'}; border-bottom:1px solid #e2e8f0;'>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; font-weight:700; color:#0f172a; text-align:left; white-space:nowrap;'>{html.escape(ip['name'])}</td>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;'>{html.escape(ip['level'])}</td>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:{'#b91c1c' if ip['diff_num'] < 0 else '#15803d'}; font-weight:700; white-space:nowrap;'>{html.escape(ip['change'])}</td>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:#b91c1c; font-weight:600; white-space:nowrap;'>{html.escape(ip['support'])}</td>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:#111827; font-weight:700; white-space:nowrap;'>{html.escape(ip['pivot'])}</td>"
        f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:#15803d; font-weight:700; white-space:nowrap;'>{html.escape(ip['resistance'])}</td></tr>"
        for idx_i, ip in enumerate(index_pulse)
    )
    thi = ui["th_idx"]
    idx_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; box-sizing:border-box;">
      <h2 style="margin:0 0 12px 0; font-size:18px; font-weight:800; color:#0f172a; border-left:4px solid #b91c1c; padding-left:10px; line-height:1.35;">{html.escape(ui['idx_title'])} ({html.escape(today_str)})</h2>
      <div class="mm-table-wrap" style="width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; border:1px solid #cbd5e1; border-radius:8px; background:#ffffff;">
        <table class="mm-data-table" style="width:100%; min-width:500px; border-collapse:collapse; font-size:13.5px; margin:0;">
          <thead>
            <tr style="background:#111827; border-bottom:2.5px solid #b91c1c; color:#ffffff;">
              <th style="padding:10px; border:1px solid #334155; text-align:left; font-weight:700; white-space:nowrap;">{html.escape(thi[0])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thi[1])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thi[2])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thi[3])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thi[4])}</th>
              <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thi[5])}</th>
            </tr>
          </thead>
          <tbody>{idx_rows}</tbody>
        </table>
      </div>
    </div>
    """ if idx_rows else ""

    preopen_block = ""
    if preopen_buying:
        thp = ui["th_po"]
        po_rows = "".join(
            f"<tr style='background:{'#f8fafc' if po_i % 2 == 1 else '#ffffff'}; border-bottom:1px solid #e2e8f0;'>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; font-weight:700; color:#0f172a; text-align:left; white-space:nowrap;'>{html.escape(p['symbol'])}</td>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:600; color:#0f172a; white-space:nowrap;'>{html.escape(p['price'])}</td>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:700; color:{'#b91c1c' if p['pct_num'] < 0 else '#15803d'}; white-space:nowrap;'>{html.escape(p['pChange'])}</td>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:#111827; font-weight:700; white-space:nowrap;'>{html.escape(p['buy_qty'])}</td>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; color:#64748b; white-space:nowrap;'>{html.escape(p['sell_qty'])}</td>"
            f"<td style='padding:10px; border:1px solid #e2e8f0; text-align:right; font-weight:700; color:#b91c1c; white-space:nowrap;'>{html.escape(p['buy_sell_ratio'])}</td></tr>"
            for po_i, p in enumerate(preopen_buying)
        )
        preopen_block = f"""
        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; box-sizing:border-box;">
          <h2 style="margin:0 0 6px 0; font-size:18px; font-weight:800; color:#0f172a; border-left:4px solid #b91c1c; padding-left:10px; line-height:1.35;">{html.escape(ui['po_title'])}</h2>
          <p style="margin:0 0 12px 0; font-size:13.5px; color:#475569;">{html.escape(ui['po_desc'])}</p>
          <div class="mm-table-wrap" style="width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; border:1px solid #cbd5e1; border-radius:8px; background:#ffffff;">
            <table class="mm-data-table" style="width:100%; min-width:500px; border-collapse:collapse; font-size:13.5px; margin:0;">
              <thead>
                <tr style="background:#111827; border-bottom:2.5px solid #b91c1c; color:#ffffff;">
                  <th style="padding:10px; border:1px solid #334155; text-align:left; font-weight:700; white-space:nowrap;">{html.escape(thp[0])}</th>
                  <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thp[1])}</th>
                  <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thp[2])}</th>
                  <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thp[3])}</th>
                  <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thp[4])}</th>
                  <th style="padding:10px; border:1px solid #334155; text-align:right; font-weight:700; white-space:nowrap;">{html.escape(thp[5])}</th>
                </tr>
              </thead>
              <tbody>{po_rows}</tbody>
            </table>
          </div>
        </div>
        """

    orders_block = ""
    if after_hours_orders:
        total_orders = len(after_hours_orders)
        ord_items = []
        for o in after_hours_orders:
            loc = (o.get("langs") or {}).get(lang_code) if isinstance(o.get("langs"), dict) else None
            o_url = (loc.get("url") if isinstance(loc, dict) else None) or o["url"]
            o_title = (loc.get("title") if isinstance(loc, dict) else None) or o["title"]
            ord_items.append(
                f"<li style='margin-bottom:9px; padding-bottom:8px; border-bottom:1px dashed #e2e8f0;'><a href='{html.escape(o_url, quote=True)}' class='mm-theme-link' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(o_title)}</a> <span style='font-size:12px; color:#64748b; display:inline-block;'>({html.escape(o['published_time'])})</span></li>"
            )
        ord_li = "".join(ord_items)
        base_hdr = ui["ord_mon"] if is_monday else ui["ord_day"]
        count_badge = f"<span style='display:inline-block; background:#fef2f2; color:#b91c1c; border:1px solid #fecaca; font-size:12px; font-weight:700; padding:2px 9px; border-radius:999px; margin-left:6px; vertical-align:middle;'>{total_orders}</span>"
        if total_orders > 4:
            list_container = f"""
            <div style="font-size:12px; color:#64748b; font-weight:600; margin-bottom:6px;">&#8597; {html.escape(ui['scroll_hint'].format(n=total_orders))}</div>
            <div class="mm-orders-scroll" style="max-height:290px; overflow-y:auto; -webkit-overflow-scrolling:touch; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px; padding:12px 14px 4px 14px;">
              <ul style="margin:0; padding-left:22px; font-size:14.5px; line-height:1.65;">{ord_li}</ul>
            </div>
            """
        else:
            list_container = f"<ul style='margin:0; padding-left:22px; font-size:14.5px; line-height:1.7;'>{ord_li}</ul>"
        orders_block = f"""
        <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:4px solid #b91c1c; border-radius:10px; padding:15px 18px; margin-bottom:22px;">
          <h2 style="margin:0 0 6px 0; font-size:18px; font-weight:800; color:#0f172a;">{html.escape(base_hdr)} ({html.escape(cutoff_label)}) {count_badge}</h2>
          <p style="margin:0 0 10px 0; font-size:13.5px; color:#475569;">{html.escape(ui['ord_desc'])}</p>
          {list_container}
        </div>
        """

    ths = ui["th_stk"]
    seg_block = (
        build_localized_category_table_html(ui["lc_title"], ui["lc_desc"], categorized["large_cap"][:5], ths)
        + build_localized_category_table_html(ui["mc_title"], ui["mc_desc"], categorized["mid_cap"][:5], ths)
        + build_localized_category_table_html(ui["sc_title"], ui["sc_desc"], categorized["small_cap"][:5], ths)
    )

    cal_inner = (
        f"<p style='font-size:14.5px; color:#334155;'>{ui['cal_count'].format(n=len(upcoming_today))}</p>"
        f"<ol style='column-count:2; column-gap:16px; font-size:13.5px; line-height:1.7; padding-left:26px;'>{''.join(f'<li>{html.escape(c)}</li>' for c in upcoming_today[:24])}</ol>"
    ) if upcoming_today else f"<p style='font-size:14.5px; color:#334155;'>{html.escape(ui['cal_empty'])}</p>"
    cal_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px;">
      <h2 style="margin:0 0 10px 0; font-size:18px; font-weight:800; color:#0f172a; border-left:4px solid #b91c1c; padding-left:10px;">{html.escape(ui['cal_title'])} ({html.escape(today_str)})</h2>
      {cal_inner}
      <p style="margin:10px 0 0 0;"><a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['cal_link'])}</a></p>
    </div>
    """
    return idx_block + preopen_block + orders_block + seg_block + cal_block

def _paragraphs_html(body_text):
    chunks = [p.strip() for p in re.split(r"\n\s*\n", str(body_text or "").strip()) if p.strip()]
    if not chunks:
        return ""
    return "".join(
        f"<p style='color:#1e293b; font-size:15.5px; line-height:1.85; margin-bottom:14px;'>{html.escape(ch)}</p>"
        for ch in chunks
    )


def build_single_lang_intraday_html(lang_code, pack, middle_data_html, chart_url, related_posts, today_str, ist_now, available_langs=None, style_id="WIRE_DISPATCH"):
    ui = LANG_UI[lang_code]
    iso_date = ist_now.isoformat(timespec="seconds")
    display_time = ist_now.strftime("%B %d, %Y, %I:%M %p IST")
    post_title = str(pack["seo_title"]).strip()
    meta_desc = clean_meta_description(pack.get("meta_description") or pack.get("lead", ""), max_len=155, lang_code=lang_code)
    uid = hashlib.md5(f"{post_title}|{iso_date}|{lang_code}".encode("utf-8")).hexdigest()[:8]
    hero_placeholder = "__MM_THUMB_URL__"
    esc_title_attr = html.escape(post_title, quote=True)

    live_set = set(available_langs or ACTIVE_LANGS)
    pending_codes = [c for c in ACTIVE_LANGS if c not in live_set]
    lang_links = []
    for code in ACTIVE_LANGS:
        lbl = LANG_UI[code]["btn"]
        if code == lang_code:
            lang_links.append(
                f'<span aria-current="page" style="padding:9px 18px; border:1.5px solid #0f172a; border-radius:8px; background:#0f172a; color:#ffffff; font-weight:700; font-size:14.5px;">{html.escape(lbl)}</span>'
            )
        elif code in live_set:
            lang_links.append(
                f'<a href="__MM_URL_{code.upper()}__" hreflang="{LANG_UI[code]["in_lang"]}" style="padding:9px 18px; border:1.5px solid #cbd5e1; border-radius:8px; background:#ffffff; color:#0f172a; font-weight:700; font-size:14.5px; text-decoration:none;">{html.escape(lbl)}</a>'
            )
        else:
            lang_links.append(
                f'<button type="button" onclick="mmShowPending_{uid}(\'{code}\')" style="padding:9px 18px; border:1.5px solid #cbd5e1; border-radius:8px; background:#ffffff; color:#334155; font-weight:700; font-size:14.5px; font-family:inherit; cursor:pointer;">{html.escape(lbl)}</button>'
            )

    pending_notice_html = ""
    if pending_codes:
        pending_map_json = json.dumps({c: PENDING_LANG_MESSAGES.get(c, PENDING_LANG_MESSAGES["en"]) for c in pending_codes}, ensure_ascii=False)
        pending_notice_html = f"""
      <div id="mm-pending-{uid}" role="status" aria-live="polite" style="display:none; background:#fef2f2; border:1.5px solid #fecaca; border-left:4px solid #b91c1c; color:#991b1b; border-radius:8px; padding:12px 16px; margin:-8px 0 18px 0; font-size:14.5px; font-weight:700; text-align:center; line-height:1.6;"></div>
      <script>
        (function(){{
          var m = {pending_map_json};
          window["mmShowPending_{uid}"] = function(lc){{
            var box = document.getElementById("mm-pending-{uid}");
            if (!box) return;
            box.textContent = m[lc] || "";
            box.style.display = "block";
          }};
        }})();
      </script>"""

    # 5 અલગ-અલગ સ્ટાઇલ પ્રમાણે બોક્સના મથાળા અને FAQ હેડિંગ (જેથી રોજ એક જ ટેમ્પલેટ ન લાગે)
    style_labels = {
        "WIRE_DISPATCH": {
            "en": ("Morning Brief", "Opening Session Highlights", "Frequently Asked Questions"),
            "gu": ("સવારનો સાર", "આજના સેશનના મુખ્ય મુદ્દા", "વારંવાર પૂછાતા પ્રશ્નો (FAQs)"),
            "hi": ("मॉर्निंग ब्रीफ", "आज के सत्र की मुख्य बातें", "अक्सर पूछे जाने वाले सवाल (FAQs)"),
            "ta": ("காலை சுருக்கம்", "இன்றைய அமர்வின் முக்கிய அம்சங்கள்", "அடிக்கடி கேட்கப்படும் கேள்விகள் (FAQs)"),
            "te": ("మార్నింగ్ బ్రీఫ్", "నేటి సెషన్ ముఖ్యాంశాలు", "తరచుగా అడిగే ప్రశ్నలు (FAQs)"),
        },
        "TRADER_NOTEBOOK": {
            "en": ("Desk Trader Note", "Key Levels & Movers on Radar", "Common Trader Questions Today"),
            "gu": ("ટ્રેડર ડેસ્ક નોટ", "રડાર પરના મુખ્ય લેવલ અને શેર્સ", "આજના સેશન અંગે સામાન્ય પ્રશ્નો"),
            "hi": ("ट्रेडर डेस्क नोट", "रडार पर प्रमुख लेवल्स और शेयर", "आज के सत्र से जुड़े आम सवाल"),
            "ta": ("டிரேடர் குறிப்பு", "கவனத்தில் உள்ள முக்கிய நிலைகள்", "இன்றைய பொதுவான கேள்விகள்"),
            "te": ("ట్రేడర్ డెస్క్ నోట్", "రాడార్‌లో ఉన్న ముఖ్య స్థాయిలు", "నేటి సెషన్‌పై సాధారణ ప్రశ్నలు"),
        },
        "QA_EXPLAINER": {
            "en": ("At a Glance", "What Traders Should Check First", "Quick Morning Q&A"),
            "gu": ("એક નજરમાં", "ટ્રેડર્સે પહેલા શું જોવું જોઈએ?", "ટૂંકા સવાલ-જવાબ (Quick Q&A)"),
            "hi": ("एक नजर में", "ट्रेडर्स को सबसे पहले क्या देखना चाहिए?", "फटाफट सवाल-जवाब (Quick Q&A)"),
            "ta": ("ஒரு பார்வையில்", "முதலில் பார்க்க வேண்டியவை", "சுருக்கமான கேள்வி-பதில்"),
            "te": ("ఒక చూపులో", "ట్రేడర్లు ముందుగా చూడాల్సినవి", "త్వరిత ప్రశ్నలు-సమాధానాలు"),
        },
        "SECTOR_PULSE": {
            "en": ("Session Pulse", "Breadth & Order Watchlist", "Session Q&A & Pivot Queries"),
            "gu": ("માર્કેટ પલ્સ", "બ્રેડ્થ અને ઓર્ડર વોચલિસ્ટ", "પિવોટ અને બજાર અંગેના પ્રશ્નો"),
            "hi": ("मार्केट पल्स", "ब्रेथ और ऑर्डर वॉचलिस्ट", "पिवट और बाजार से जुड़े सवाल"),
            "ta": ("சந்தை நாடி", "பிரிவுகள் & ஆர்டர் பட்டியல்", "பிவோட் & சந்தை கேள்விகள்"),
            "te": ("మార్కెట్ పల్స్", "బ్రెడ్త్ & ఆర్డర్ వాచ్‌లిస్ట్", "పివోట్ & మార్కెట్ ప్రశ్నలు"),
        },
        "COMPACT_BULLETIN": {
            "en": ("Market Bulletin", "9:15 AM Checkpoints", "Quick Answers for Today's Open"),
            "gu": ("માર્કેટ બુલેટિન", "9:15 AM ના મુખ્ય ચેકપોઇન્ટ્સ", "આજના ઓપનિંગ માટે ઝડપી જવાબો"),
            "hi": ("मार्केट बुलेटिन", "9:15 AM के मुख्य चेकपॉइंट्स", "आज के ओपन के लिए फटाफट जवाब"),
            "ta": ("சந்தை செய்தி", "காலை 9:15 முக்கிய குறிப்புகள்", "இன்றைய விரைவான பதில்கள்"),
            "te": ("మార్కెట్ బులెటిన్", "9:15 AM ముఖ్య అంశాలు", "నేటి త్వరిత సమాధానాలు"),
        },
    }
    st_key = style_id if style_id in style_labels else "WIRE_DISPATCH"
    sum_lbl_dyn, hi_lbl_dyn, faq_lbl_dyn = style_labels[st_key].get(lang_code, style_labels[st_key]["en"])

    high_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.7;'>{html.escape(str(k))}</li>" for k in (pack.get("highlights") or []) if k)
    sec_html = "".join(
        f"<h2 style='font-size:19px; font-weight:800; color:#0f172a; margin:24px 0 10px 0; border-left:4px solid #b91c1c; padding-left:10px; line-height:1.4;'>{html.escape(str(s.get('heading', '')))}</h2>"
        f"{_paragraphs_html(s.get('body', ''))}"
        for s in (pack.get("sections") or []) if s.get("body")
    )

    faq_cards = ""
    faq_schema_list = []
    for f_item in (pack.get("faqs") or []):
        q_raw, a_raw = str(f_item.get("q", "")).strip(), str(f_item.get("a", "")).strip()
        if q_raw and a_raw:
            q_clean = re.sub(r"^(?:Q|પ્ર|प्र|கே|ప్ర)\s*[:：]\s*", "", q_raw, flags=re.I)
            faq_cards += (
                f"<div style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:11px;'>"
                f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{ui['q_prefix']} {html.escape(q_clean)}</h3>"
                f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(a_raw)}</p>"
                f"</div>"
            )
            faq_schema_list.append({"@type": "Question", "name": clean_md(q_clean), "acceptedAnswer": {"@type": "Answer", "text": clean_md(a_raw)}})

    lead_box_html = f"""
      <p style="font-size: 16px; line-height: 1.85; color: #0f172a; background: #f8fafc; padding: 15px 18px; border-radius: 8px; border: 1px solid #e2e8f0; border-left:4px solid #b91c1c; margin-bottom: 18px;">
        <strong>{html.escape(sum_lbl_dyn)}:</strong> {html.escape(str(pack.get('lead', '')))}
      </p>"""

    highlights_box_html = f"""
      <div style="background: #ffffff; border: 1px solid #e2e8f0; border-left:4px solid #b91c1c; border-radius: 8px; padding: 15px 18px; margin-bottom: 20px;">
        <h2 style="margin: 0 0 10px 0; font-size: 18px; font-weight: 800; color: #0f172a;">{html.escape(hi_lbl_dyn)}</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 15px;">{high_li}</ul>
      </div>"""

    chart_block = f"""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; margin: 18px 0 22px 0; text-align: center;">
          <h3 style="margin: 0 0 10px 0; font-size: 16.5px; color: #0f172a;">{html.escape(ui['chart_lbl'])} ({html.escape(today_str)})</h3>
          <img src="{chart_url}" alt="{html.escape(ui['chart_lbl'], quote=True)} ({html.escape(today_str, quote=True)})" width="720" height="360" loading="lazy" style="max-width: 100%; height: auto; border-radius: 8px;" />
        </div>
    """ if chart_url else ""

    faq_block_html = f"""
      <div style="margin: 24px 0;">
        <h2 style="font-size: 19px; font-weight: 800; color: #0f172a; margin-bottom: 12px; border-left:4px solid #b91c1c; padding-left:10px;">{html.escape(faq_lbl_dyn)}</h2>
        {faq_cards}
      </div>""" if faq_cards else ""

    # 5 અલગ-અલગ પેજ લેઆઉટ ક્રમ (FAQPage JSON-LD સાથે સુસંગતતા માટે બધી 5 સ્ટાઇલમાં FAQ વિભાગ સ્પષ્ટ દેખાશે)
    if st_key == "WIRE_DISPATCH":
        main_sections_html = f"""
      {lead_box_html}
      {sec_html}
      {highlights_box_html}
      {chart_block}
      {middle_data_html}
      {faq_block_html}"""
    elif st_key == "TRADER_NOTEBOOK":
        main_sections_html = f"""
      {lead_box_html}
      {chart_block}
      {middle_data_html}
      {sec_html}
      {highlights_box_html}
      {faq_block_html}"""
    elif st_key == "QA_EXPLAINER":
        main_sections_html = f"""
      {highlights_box_html}
      {sec_html}
      {faq_block_html}
      {chart_block}
      {middle_data_html}"""
    elif st_key == "SECTOR_PULSE":
        main_sections_html = f"""
      {lead_box_html}
      {sec_html}
      {chart_block}
      {highlights_box_html}
      {middle_data_html}
      {faq_block_html}"""
    else:
        # COMPACT_BULLETIN
        main_sections_html = f"""
      {lead_box_html}
      {highlights_box_html}
      {chart_block}
      {middle_data_html}
      {sec_html}
      {faq_block_html}"""

    rel_items = []
    for rp in (related_posts or [])[:3]:
        rp_langs = rp.get("langs") if isinstance(rp.get("langs"), dict) else {}
        rp_loc = rp_langs.get(lang_code) if isinstance(rp_langs.get(lang_code), dict) else {}
        r_url = rp_loc.get("url") or rp.get("url", "")
        r_ttl = rp_loc.get("title") or rp.get("title", "")
        if r_url.startswith("/"):
            r_url = f"{SITE_BASE_URL}{r_url}"
        if r_url and r_ttl:
            rel_items.append(f"<li style='margin-bottom:7px;'><a href='{html.escape(r_url, quote=True)}' class='mm-theme-link' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(r_ttl)}</a></li>")
    rel_li = "".join(rel_items)

    schema_json = json.dumps([
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": post_title[:110],
            "description": clean_md(meta_desc)[:155],
            "articleSection": "Indian Stock Market",
            "inLanguage": ui["in_lang"],
            "isAccessibleForFree": True,
            "mainEntityOfPage": {
                "@type": "WebPage",
                "@id": f"__MM_URL_{lang_code.upper()}__",
            },
            "url": f"__MM_URL_{lang_code.upper()}__",
            "image": [
                {
                    "@type": "ImageObject",
                    "url": hero_placeholder,
                    "width": 1280,
                    "height": 720,
                    "representativeOfPage": True,
                },
                hero_placeholder,
            ],
            "datePublished": iso_date,
            "dateModified": iso_date,
            "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{SITE_BASE_URL}/about", "jobTitle": "Founder & Financial Editor, Market Munafa"},
            "publisher": {"@type": "Organization", "name": "Market Munafa", "url": SITE_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
        },
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
    ], ensure_ascii=False)

    full_html = f"""
    <script type="application/ld+json">{schema_json}</script>
    <article id="mm-post-{uid}" data-writing-style="{html.escape(st_key)}" style="font-family: {ui['font_css']}; max-width: 820px; margin: 0 auto; color: #1e293b; line-height: 1.85; box-sizing: border-box;">
      <style>
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar {{ width: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-track {{ background: #f1f5f9; border-radius: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-thumb {{ background: #94a3b8; border-radius: 6px; }}
        #mm-post-{uid} .mm-table-wrap {{ width: 100% !important; overflow-x: auto !important; -webkit-overflow-scrolling: touch; border: 1px solid #cbd5e1 !important; border-radius: 8px !important; background: #ffffff; }}
        #mm-post-{uid} .mm-data-table {{ width: 100% !important; min-width: 480px; border-collapse: collapse !important; margin: 0 !important; font-size: 13.5px !important; line-height: 1.45 !important; }}
        #mm-post-{uid} .mm-data-table th {{ background: #111827 !important; color: #ffffff !important; padding: 10px !important; border: 1px solid #334155 !important; font-weight: 700 !important; white-space: nowrap !important; }}
        #mm-post-{uid} .mm-data-table td {{ padding: 10px !important; border: 1px solid #e2e8f0 !important; vertical-align: middle !important; }}
        #mm-post-{uid} .mm-data-table tbody tr:nth-child(even) td {{ background: #f8fafc !important; }}
        #mm-post-{uid} .mm-theme-link {{ color: #b91c1c !important; text-decoration: none; }}
        #mm-post-{uid} .mm-theme-link:hover {{ color: #991b1b !important; text-decoration: underline !important; }}
        #mm-post-{uid} ul, #mm-post-{uid} ol {{ padding-left: 26px !important; list-style-position: outside !important; }}
        body.dark-mode #mm-post-{uid} .mm-data-table td {{ border-color: #253041 !important; color: #e5e7eb !important; background: #0f141c !important; }}
        body.dark-mode #mm-post-{uid} .mm-data-table tbody tr:nth-child(even) td {{ background: #161d28 !important; }}
        body.dark-mode #mm-post-{uid} .mm-theme-link {{ color: #f87171 !important; }}
      </style>
      <figure style="text-align:center; margin: 0 0 18px 0;">
        <img src="{hero_placeholder}" alt="{esc_title_attr}" title="{esc_title_attr}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.12);" />
        <figcaption style="font-size: 12.5px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | Market Munafa</figcaption>
      </figure>
      <div style="font-size: 13px; color: #64748b; text-align: center; margin-bottom: 14px;">
        {html.escape(ui['snapshot_lbl'])}: <time datetime="{iso_date}">{display_time}</time> &nbsp;|&nbsp; {html.escape(ui['source_lbl'])}
      </div>
      <nav class="mm-langbar" aria-label="Language Switcher" style="display:flex; flex-wrap:wrap; gap:10px; align-items:center; justify-content:center; background:#f8fafc; padding:12px 14px; border-radius:10px; border:1px solid #e2e8f0; margin-bottom:18px;">
        {"".join(lang_links)}
      </nav>{pending_notice_html}
      {main_sections_html}
      <div class="mm-also-read" style="background: #fffafa; border: 1px solid #fecaca; border-left:4px solid #b91c1c; border-radius: 8px; padding: 15px 18px; margin: 22px 0; font-size: 14.5px; color: #0f172a;">
        <strong>{html.escape(ui['also_read'])}</strong>
        <ul style="margin: 8px 0 0 0; padding-left: 20px; line-height: 1.75;">
          {rel_li}
          <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/orders" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['tracker_link'])}</a></li>
          <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/tools#research" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['research_link'])}</a></li>
          <li><a href="{SITE_BASE_URL}/tools" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['calc_link'])}</a></li>
        </ul>
      </div>
      <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 22px 0;" />
      <p style="font-size: 12.5px; color: #64748b; line-height: 1.65;">
        <strong>{html.escape(ui['disclaimer_lbl'])}:</strong> {html.escape(ui['disclaimer_txt'])}
      </p>
    </article>
    """
    return full_html, meta_desc


def run_final_pre_publish_html_gate(lang_payloads):
    errors = []
    for lc, item in lang_payloads.items():
        body = str(item.get("body_html") or "")
        if ARABIC_URDU_RE.search(body):
            errors.append(f"[{lc}] Arabic/Urdu characters leaked into final HTML.")
        if lc != "en":
            no_bar = re.sub(r'<nav\s+class="mm-langbar".*?</nav>', " ", body, flags=re.I | re.S)
            no_ld = re.sub(r'<script[^>]*>.*?</script>', " ", no_bar, flags=re.I | re.S)
            for other_c, rng in SCRIPT_RANGES.items():
                if other_c != lc and re.search(f"[{rng}]", strip_html(no_ld)):
                    errors.append(f"[{lc}] Cross-script leak from '{other_c}' detected in final HTML.")
        ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', body, flags=re.S)
        if not ld_blocks:
            errors.append(f"[{lc}] Missing JSON-LD schema.")
        for idx, blk in enumerate(ld_blocks, 1):
            try:
                json.loads(blk)
            except Exception as je:
                errors.append(f"[{lc}] Invalid JSON-LD #{idx}: {je}")
    if errors:
        raise ValueError("FINAL PRE-PUBLISH HTML GATE BLOCKED POST -> " + " | ".join(errors))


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
def _find_todays_intraday_post_on_site(recent_posts, today_key_date):
    """
    Matches ONLY today's dedicated `intraday_bot.py` post (slug `nifty-50-bank-nifty-intraday-levels-YYYY-MM-DD`).
    STRICTLY IGNORES `market_pulse_bot.py` posts like Pre-Market Outlook (`gift-nifty-pre-market-...`),
    Closing Bell Wrap (`market-closing-bell-...`), or any `MARKET PULSE` post even if they carry the `INTRADAY` label!
    """
    expected_slug = f"nifty-50-bank-nifty-intraday-levels-{today_key_date}"
    pulse_skip_re = re.compile(
        r"(gift[-_ ]?nifty|pre[-_ ]?market|closing[-_ ]?bell|closing[-_ ]?wrap|market[-_ ]?pulse|fii[-_ ]?dii|corporate[-_ ]?actions)",
        flags=re.I,
    )
    for rp in (recent_posts or []):
        if not isinstance(rp, dict):
            continue
        slug_raw = str(rp.get("slug") or "").strip().lower()
        url_raw = str(rp.get("url") or "").strip().lower()
        # 1. Exact slug/URL match for today's intraday_bot.py post (100% reliable regardless of timezone!)
        if slug_raw == expected_slug or expected_slug in url_raw:
            return rp

        iso_d = str(rp.get("iso_date") or rp.get("published") or "")[:10]
        if iso_d != today_key_date:
            continue

        t_low = str(rp.get("title") or "").lower()
        lbls = " ".join(str(x).lower() for x in (rp.get("labels") or []))
        meta_blob = f"{slug_raw} {url_raw} {t_low} {lbls}"

        # 2. NEVER match Market Pulse Pre-Market / Closing Wrap posts!
        if pulse_skip_re.search(meta_blob):
            continue

        # 3. Fallback match ONLY for genuine Intraday / Pivot posts created by intraday_bot.py
        if (
            "intraday" in slug_raw
            or "intraday" in url_raw
            or ("nifty" in t_low and "pivot" in t_low)
        ):
            return rp
    return None


def _make_today_intraday_slug(en_title, today_key_date, trending_queries=None):
    """
    લાસ્ટ 1 કલાક (Last-Hour) માં સૌથી વધુ સર્ચ થતા Intraday કીવૉર્ડના આધારે SEO-ફ્રેન્ડલી URL Slug બનાવે છે.
    દિવસમાં એક જ વાર બનીને `pub_state["slug"]` માં લોક થાય છે જેથી 5 ભાષાઓ માટે એક જ URL રહે.
    """
    use_trends_slug = os.environ.get("USE_GOOGLE_TRENDS_SLUG", "true").lower() == "true"
    if use_trends_slug and trending_queries:
        # ઇન્ટ્રાડે કીવૉર્ડને પ્રથમ પ્રાથમિકતા
        ordered = [q for q in trending_queries if "intraday" in str(q).lower()] + [
            q for q in trending_queries if "intraday" not in str(q).lower()
        ]
        for kw in ordered:
            kw_clean = re.sub(r"\b20\d{2}\b", "", str(kw or "")).strip()
            sl = re.sub(r"[^a-z0-9]+", "-", kw_clean.lower()).strip("-")
            sl = re.sub(r"-+", "-", sl)[:52].strip("-")
            if len(sl) >= 10 and any(k in sl for k in ("intraday", "nifty", "bank-nifty", "pivot", "stocks")):
                if "intraday" not in sl and len(sl) <= 42:
                    sl = f"{sl}-intraday"
                log.info("🔗 Selected Last-Hour Trending Intraday URL Slug: %s-%s (from '%s')", sl, today_key_date, kw)
                return f"{sl}-{today_key_date}"
    return f"nifty-50-bank-nifty-intraday-levels-{today_key_date}"


def _publish_passed_languages_now(
    pub_state,
    newly_passed_pages,
    labels,
    recent_posts,
    today_key_date,
    today_str,
    ist_now,
    index_pulse,
    movers_chart,
    thumb_headline,
    thumb_badge,
    overview_key,
    style_cfg=None,
    trending_queries=None,
):
    """
    જે ભાષાઓ આ રનમાં 200/200 પાસ થઈ છે તેને અગાઉ પબ્લિશ થયેલી ભાષાઓ સાથે જોડીને
    તરત જ વેબસાઈટ પર પબ્લિશ કરે છે (અગાઉ પબ્લિશ થયેલી ભાષાઓનો ટેક્સ્ટ અને URL અકબંધ રહે છે).
    """
    if not newly_passed_pages:
        return False
    merged_pages = dict(pub_state.get("published_pages") or {})
    merged_pages.update(newly_passed_pages)
    if "en" not in merged_pages:
        log.warning("⚠️ English (EN) primary page not yet passed/published — cannot publish native-only pages without EN root URL.")
        return False

    ready_langs = [lc for lc in ACTIVE_LANGS if lc in merged_pages]
    en_title = str(merged_pages["en"]["pack"]["seo_title"]).strip()
    custom_slug = pub_state.get("slug") or _make_today_intraday_slug(en_title, today_key_date, trending_queries=trending_queries)
    active_style_id = (style_cfg or {}).get("id") or pub_state.get("writing_style") or "WIRE_DISPATCH"
    theme_idx = (style_cfg or {}).get("theme_idx", get_total_posted_count())

    # પ્રથમ વખત પબ્લિશ થાય ત્યારે જ થમ્બનેલ બનાવો; પછીના રનમાં એ જ થમ્બનેલ રીયુઝ કરો
    existing_thumb_url = str(pub_state.get("thumb_url") or "").strip()
    local_thumb_path = None
    if not existing_thumb_url:
        slug_id = hashlib.md5(f"{today_key_date}|{custom_slug}".encode()).hexdigest()[:10]
        nifty_sub = f"NIFTY {index_pulse[0]['level']} | S1 {index_pulse[0]['support']} | R1 {index_pulse[0]['resistance']}" if index_pulse else f"NIFTY, BANK NIFTY & PRE-OPEN | {today_str}"
        local_thumb_path = create_local_unique_thumbnail(
            "NIFTY 50 & BANK NIFTY",
            thumb_headline or "KEY INTRADAY PIVOT LEVELS",
            thumb_badge or "INTRADAY PIVOTS",
            nifty_sub,
            slug_id,
            theme_idx,
        )

    lang_payloads = {}
    for lc in ready_langs:
        pg = merged_pages[lc]
        pg_dt = ist_now
        if pg.get("ist_iso"):
            try:
                pg_dt = datetime.fromisoformat(pg["ist_iso"])
            except Exception:
                pg_dt = ist_now
        article_html, meta_desc = build_single_lang_intraday_html(
            lc,
            pg["pack"],
            pg["middle_html"],
            pg.get("chart_url", movers_chart),
            recent_posts,
            pg.get("today_str", today_str),
            pg_dt,
            available_langs=ready_langs,
            style_id=active_style_id,
        )
        lang_payloads[lc] = {
            "title": str(pg["pack"]["seo_title"]).strip()[:115],
            "body_html": article_html,
            "description": meta_desc,
        }

    run_final_pre_publish_html_gate(lang_payloads)

    if not POST_TO_WEBSITE:
        log.info("ℹ️ POST_TO_WEBSITE=false; skipping publish.")
        return False

    try:
        pub_res = publish_multilingual_to_website(
            lang_payloads=lang_payloads,
            labels=labels,
            thumb_url=existing_thumb_url,
            local_thumb_path=local_thumb_path,
            custom_slug=custom_slug,
        )
    except Exception as exc:
        log.warning("⚠️ Website Publish Error: %s", exc)
        return False

    live_url = pub_res.get("url", "")
    all_urls = pub_res.get("urls", {"en": live_url})
    final_thumb = pub_res.get("thumbnail") or existing_thumb_url
    if not live_url:
        log.warning("⚠️ Website publish returned empty URL.")
        return False

    # પબ્લિશ થયેલી દરેક ભાષાને સ્ટેટ અને SQLite માં સેવ કરો જેથી આગળના રનમાં સ્કિપ થાય
    pub_state["slug"] = custom_slug
    pub_state["thumb_url"] = final_thumb
    pub_state["writing_style"] = active_style_id
    pub_state["published_langs"] = ready_langs
    pub_state["published_pages"] = merged_pages
    for lc in newly_passed_pages:
        save_published_lang_in_db(
            today_key_date,
            lc,
            custom_slug,
            lang_payloads[lc]["title"],
            all_urls.get(lc, live_url),
        )
    if all(lc in ready_langs for lc in ACTIVE_LANGS):
        save_key_in_db(overview_key, en_title, live_url)

    newly_tag = ", ".join(lc.upper() for lc in newly_passed_pages)
    all_tag = ", ".join(lc.upper() for lc in ready_langs)
    log.info("✅ Published NEW languages [%s] immediately! Total Live Today [%s]:", newly_tag, all_tag)
    for lc, u in all_urls.items():
        log.info("   🔗 [%s] %s", lc.upper(), u)

    # Telegram અલર્ટ (દિવસમાં ૧ વાર — GU અથવા EN લાઈવ થતાં તરત)
    if not pub_state.get("telegram_sent") and ("gu" in ready_langs or "en" in ready_langs):
        gu_url = all_urls.get("gu") or live_url
        live_labels = " | ".join(LANG_UI[c]["btn"] for c in ready_langs if c != "gu") or "English"
        tg_txt = (
            f"📊 <b>{html.escape(en_title)}</b>\n\n"
            f"{html.escape(pub_state.get('gujarati_telegram_note', ''))}\n\n"
            f'🌐 <a href="{html.escape(gu_url, quote=True)}"><b>ગુજરાતીમાં પૂરો રિપોર્ટ વાંચો</b></a>\n'
            f'🔗 <a href="{html.escape(live_url, quote=True)}">{html.escape(live_labels)}</a>\n\n'
            f"✅ <b>Market Munafa</b> (માત્ર શૈક્ષણિક માહિતી, રોકાણની સલાહ નથી)"
        )
        send_telegram_alert(tg_txt, local_thumb_path=local_thumb_path or "", photo_url=final_thumb or movers_chart)
        pub_state["telegram_sent"] = True

    save_published_state(pub_state)
    return True


FIXED_INDIA_MARKET_HOLIDAYS_MMDD = {
    "01-26": "Republic Day",
    "08-15": "Independence Day",
    "10-02": "Mahatma Gandhi Jayanti",
    "12-25": "Christmas",
}


def is_indian_market_closed_today(ist_dt=None):
    """
    Returns (is_closed: bool, reason: str) for NSE/BSE Equity Market:
      - Saturday (weekday == 5) -> Closed
      - Sunday   (weekday == 6) -> Closed
      - Fixed National Holidays -> Closed
      - Official NSE Trading Holiday Master (CM segment) -> Closed
    """
    if os.environ.get("FORCE_RUN", "false").lower() == "true":
        return False, ""
    dt = ist_dt or get_ist_now()
    if dt.weekday() == 5:
        return True, "Saturday (શનિવાર — NSE/BSE શેરબજાર બંધ)"
    if dt.weekday() == 6:
        return True, "Sunday (રવિવાર — NSE/BSE શેરબજાર બંધ)"
    mmdd = dt.strftime("%m-%d")
    if mmdd in FIXED_INDIA_MARKET_HOLIDAYS_MMDD:
        return True, f"National Holiday: {FIXED_INDIA_MARKET_HOLIDAYS_MMDD[mmdd]}"
    today_nse_formats = {
        dt.strftime("%d-%b-%Y").lower(),
        f"{dt.day}-{dt.strftime('%b-%Y')}".lower(),
        dt.strftime("%d-%B-%Y").lower(),
    }
    try:
        nse_sess, nse_hdrs = create_nse_session()
        r = nse_sess.get("https://www.nseindia.com/api/holiday-master?type=trading", headers=nse_hdrs, timeout=10)
        if r.status_code == 200 and r.content:
            payload = r.json() or {}
            cm_rows = payload.get("CM") or payload.get("CBM") or []
            for row in cm_rows:
                t_date = str(row.get("tradingDate") or "").strip().lower()
                if t_date in today_nse_formats:
                    desc = str(row.get("description") or "NSE/BSE Trading Holiday").strip()
                    return True, f"NSE/BSE Holiday: {desc}"
    except Exception as exc:
        log.warning("NSE holiday-master check warning: %s", exc)
    return False, ""


def run_intraday_bot():
    init_db()
    ist_now = get_ist_now()
    closed, closed_reason = is_indian_market_closed_today(ist_now)
    if closed:
        log.info("🛑 Market Holiday Guard: આજે %s (%s) — શેરબજાર બંધ હોવાથી Intraday રિપોર્ટ સ્કિપ કર્યો (0 API calls).", ist_now.strftime("%A, %d %b %Y"), closed_reason)
        return
    today_str = ist_now.strftime("%d %b %Y")
    today_key_date = ist_now.strftime("%Y-%m-%d")
    is_monday = ist_now.weekday() == 0
    overview_key = f"{today_key_date}|market_intraday_single_mega_report"

    # 1. આજે કઈ-કઈ ભાષાઓ ખરેખર પબ્લિશ થઈ ચૂકી છે તે સ્ટેટ + DB + વેબસાઈટ પરથી ચેક કરો
    pub_state = load_published_state(today_key_date)
    db_pub_langs = get_published_langs_in_db(today_key_date)
    posts_fetch_limit = 250 if is_monday else 100
    recent_posts = fetch_existing_posts(limit=posts_fetch_limit)
    site_today_post = _find_todays_intraday_post_on_site(recent_posts, today_key_date)

    published_set = set(pub_state.get("published_langs") or []) | set(db_pub_langs.keys())
    if site_today_post:
        if not pub_state.get("slug") and site_today_post.get("slug"):
            pub_state["slug"] = str(site_today_post["slug"]).strip()
        if not pub_state.get("thumb_url") and (site_today_post.get("thumb") or site_today_post.get("thumbnail")):
            pub_state["thumb_url"] = str(site_today_post.get("thumb") or site_today_post.get("thumbnail")).strip()
        if not pub_state.get("writing_style") and site_today_post.get("writing_style"):
            pub_state["writing_style"] = str(site_today_post["writing_style"]).strip()
        site_langs = site_today_post.get("langs")
        if isinstance(site_langs, dict):
            published_set.update(k for k in site_langs.keys() if k in ACTIVE_LANGS)

    # જો સ્થાનિક રીતે EN પેજ ડેટા ઉપલબ્ધ ન હોય (દા.ત. કેશ ડિલીટ થયું હોય) તો બાકી ભાષા સાથે EN પણ ફ્રેશ બનાવી લો
    pending_langs = [lc for lc in ACTIVE_LANGS if lc not in published_set]
    if pending_langs and "en" not in (pub_state.get("published_pages") or {}) and "en" not in pending_langs:
        log.info("ℹ️ Local EN page snapshot missing; including EN with pending languages to preserve root index.")
        pending_langs = ["en"] + pending_langs

    if site_today_post:
        log.info("🔎 Found today's existing Intraday Pivot post on site: %s", site_today_post.get("slug") or site_today_post.get("url") or site_today_post.get("title", "")[:60])
    log.info(
        "🌐 Active Languages: %s | Already Published Today (SKIP): %s (Cache=%d, DB=%d, Site=%s) | Pending (FRESH NSE DATA): %s",
        ", ".join(lc.upper() for lc in ACTIVE_LANGS),
        ", ".join(lc.upper() for lc in ACTIVE_LANGS if lc in published_set) or "None",
        len(pub_state.get("published_langs") or []),
        len(db_pub_langs),
        "YES" if site_today_post else "NO",
        ", ".join(lc.upper() for lc in pending_langs) or "None",
    )
    if not pending_langs:
        log.info("✅ આજની (%s) બધી %d ભાષાઓ પહેલેથી પબ્લિશ થઈ ચૂકી છે — સ્કિપ કર્યું.", today_str, len(ACTIVE_LANGS))
        return
    if not GEMINI_LIMITER.can_call(2):
        log.warning("🛑 Daily Gemini limit too low (%d left) to generate even 1 language.", GEMINI_LIMITER.remaining_today())
        return

    # 2. દરેક રનમાં હંમેશા NSE અને BSE પરથી 100% નવો લાઈવ ડેટા લાવો (ક્યારેય જૂનો કેશ ડેટા નહીં!)
    log.info("🔄 Fetching FRESH LIVE NSE/BSE market data, Pre-Open buying & Post-4 PM order stocks...")
    nse_sess, nse_headers = create_nse_session()
    index_pulse = get_index_morning_pulse(nse_sess, nse_headers)
    preopen_buying = get_nse_preopen_high_buying_stocks(nse_sess, nse_headers, max_count=8)
    categorized = get_categorized_intraday_stocks(nse_sess, nse_headers)
    after_hours_orders, cutoff_label = get_after_hours_order_posts(recent_posts, max_count=None)
    announcements = get_official_bse_announcements()
    upcoming_today = get_official_bse_results_calendar()

    saved_style_id = str(pub_state.get("writing_style") or "").strip()
    style_cfg = (
        next((s for s in HUMAN_WRITING_STYLES if s["id"] == saved_style_id), None)
        or select_human_writing_style(today_key_date=today_key_date, recent_posts=recent_posts)
    )
    pub_state["writing_style"] = style_cfg["id"]
    log.info("🎨 Selected Today's Human Writing & Layout Style: %s (%s)", style_cfg["id"], style_cfg["name"])

    dynamic_angle = build_dynamic_intraday_angle(
        index_pulse, preopen_buying, after_hours_orders, is_monday,
        style_cfg=style_cfg, today_str=today_str,
    )
    trending_queries = fetch_live_intraday_trending_queries()
    if trending_queries:
        log.info("📈 Google Trends / Search Queries recovered (%d): %s", len(trending_queries), ", ".join(trending_queries[:4]))

    overview_context = {
        "report_type": "Daily Live NSE/BSE Intraday Data, Pre-Open Buying & Order Watchlist",
        "date": today_str,
        "snapshot_time_ist": ist_now.strftime("%I:%M %p IST"),
        "pivot_calculation_basis": "Previous Completed Trading Day High, Low, Close",
        "indices": index_pulse,
        "nse_preopen_high_buying_900_to_915": preopen_buying,
        "after_previous_close_cutoff": cutoff_label,
        "after_4pm_order_stocks_total_count": len(after_hours_orders),
        "after_4pm_order_stocks_to_watch": [{"title": o["title"], "published_time": o["published_time"]} for o in after_hours_orders],
        "large_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["large_cap"][:5]],
        "mid_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["mid_cap"][:5]],
        "small_cap_movers": [{"name": s["name"], "cmp": s["price"], "move": s["pChange"] + "%", "s1": s["levels"]["s1"], "pp": s["levels"]["pp"], "r1": s["levels"]["r1"]} for s in categorized["small_cap"][:5]],
        "bse_results_today_count": len(upcoming_today),
        "official_bse_filings": announcements[:5],
    }
    movers_chart = generate_intraday_movers_chart(categorized, today_str)
    labels = [lb for lb in (["INTRADAY", "MARKET NEWS"] + (["STOCKS RESULT"] if upcoming_today else [])) if lb in APPROVED_LABELS][:3]

    # 3. જેમ જેમ દરેક ભાષા 200/200 પાસ થાય તેમ તેમ તરત જ એ જ એક પોસ્ટમાં સ્વિચર સાથે પબ્લિશ થાય!
    #    જે ભાષા બાકી હશે તે સ્વિચરમાં "ઉભા રહો પોસ્ટ લખાઈ રહી છે" મેસેજ બતાવશે અને આગળના રનમાં નવા NSE ડેટાથી ગોઠવાઈ જશે.
    published_any_this_run = False
    thumb_headline = "KEY INTRADAY PIVOT LEVELS"
    thumb_badge = "INTRADAY PIVOTS"
    for lc in ACTIVE_LANGS:
        if lc not in pending_langs:
            log.info("⏭️ [%s] Already published today — skipping (0 API calls)!", lc.upper())
            continue
        # જો EN હજી સુધી પબ્લિશ ન થયું હોય અને EN સિવાયની ભાષા આવે, તો પહેલા EN લાઈવ થવું જરૂરી છે
        if lc != "en" and "en" not in (pub_state.get("published_pages") or {}):
            log.warning("⚠️ Skipping [%s] until English (EN) primary post is live.", lc.upper())
            break
        if not GEMINI_LIMITER.can_call(2):
            log.warning("🛑 Daily Gemini quota (%d left) insufficient for [%s]. Stopping cleanly.", GEMINI_LIMITER.remaining_today(), lc.upper())
            break
        res = None
        max_fresh_tries = 2 if lc == "en" else 1
        for fresh_try in range(1, max_fresh_tries + 1):
            try:
                res = generate_and_verify_single_language(
                    lc,
                    "Nifty 50 & Bank Nifty",
                    overview_context,
                    today_str,
                    cutoff_label,
                    dynamic_angle,
                    trending_queries=trending_queries,
                    style_id=style_cfg["id"],
                )
            except DailyGeminiQuotaExhausted as qe:
                log.warning("🛑 %s — stopping cleanly (already published languages remain live).", qe)
                return
            except Exception as exc:
                log.warning("⚠️ [%s] Unexpected error (%s) — continuing to next language!", lc.upper(), exc)
                res = None
            if res and res.get("pack"):
                break
            if fresh_try < max_fresh_tries and GEMINI_LIMITER.can_call(2):
                log.info("🔄 [%s] Retrying with a fresh draft (%d/%d)...", lc.upper(), fresh_try + 1, max_fresh_tries)
        if not res or not res.get("pack"):
            log.warning("⚠️ [%s] Did not pass 200/200 in this run — switcher will show pending message; continuing to next language!", lc.upper())
            continue
        if lc == "en":
            thumb_headline = res.get("thumb_headline") or thumb_headline
            thumb_badge = res.get("thumb_badge") or thumb_badge
        if lc == "gu" and res.get("gujarati_telegram_note"):
            pub_state["gujarati_telegram_note"] = res["gujarati_telegram_note"]

        middle_html = build_localized_middle_data_html(
            lc, index_pulse, preopen_buying, after_hours_orders,
            categorized, upcoming_today, today_str, cutoff_label, is_monday,
        )
        single_page = {
            lc: {
                "pack": res["pack"],
                "middle_html": middle_html,
                "chart_url": movers_chart,
                "today_str": today_str,
                "ist_iso": ist_now.isoformat(timespec="seconds"),
            }
        }
        log.info("✅ [%s] Passed 200/200! Publishing immediately into today's single post...", lc.upper())
        ok = _publish_passed_languages_now(
            pub_state=pub_state,
            newly_passed_pages=single_page,
            labels=labels,
            recent_posts=recent_posts,
            today_key_date=today_key_date,
            today_str=today_str,
            ist_now=ist_now,
            index_pulse=index_pulse,
            movers_chart=movers_chart,
            thumb_headline=thumb_headline,
            thumb_badge=thumb_badge,
            overview_key=overview_key,
            style_cfg=style_cfg,
            trending_queries=trending_queries,
        )
        if ok:
            published_any_this_run = True

    if not published_any_this_run:
        log.warning("🚫 આ રનમાં કોઈ નવી ભાષા પબ્લિશ થઈ નથી — આગળના રનમાં ફરી નવા NSE ડેટાથી પ્રયાસ થશે.")


if __name__ == "__main__":
    run_intraday_bot()
