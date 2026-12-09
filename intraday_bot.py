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
import numpy as np
from curl_cffi import requests as c_requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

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
AUTHOR_IMAGE_CANDIDATES = ["1001185905_2.png", "author.png", "1001185905.png", "author.jpg", "author.jpeg"]

REQUIRED_TOTAL_SCORE = 200
MAX_AUDIT_FIX_ROUNDS = 4
MIN_ENGLISH_WORDS = 430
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
        "summary_lbl": "முக்கிய சுருக்கம்", "highlights_lbl": "இன்றைய இன்ட்ராடே முக்கிய அம்சங்கள்",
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
        "summary_lbl": "ముఖ్య సారాంశం", "highlights_lbl": "నేటి ఇంట్రాడే సెటప్ ముఖ్యాంశాలు",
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

THUMB_THEMES = [
    {"bg1": (9, 20, 44), "bg2": (22, 54, 102), "accent": (250, 204, 21), "accent_txt": (15, 23, 42), "badge": (15, 118, 110), "glow": (56, 189, 248), "chart": (34, 197, 94)},
    {"bg1": (7, 32, 32), "bg2": (16, 82, 78), "accent": (253, 224, 71), "accent_txt": (15, 23, 42), "badge": (234, 88, 12), "glow": (45, 212, 191), "chart": (74, 222, 128)},
    {"bg1": (24, 14, 46), "bg2": (64, 26, 114), "accent": (251, 191, 36), "accent_txt": (15, 23, 42), "badge": (225, 29, 72), "glow": (192, 132, 252), "chart": (56, 189, 248)},
    {"bg1": (18, 24, 36), "bg2": (44, 56, 82), "accent": (56, 189, 248), "accent_txt": (15, 23, 42), "badge": (22, 163, 74), "glow": (250, 204, 21), "chart": (52, 211, 153)},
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


def load_draft_cache(today_key_date):
    fresh = {"date": today_key_date, "verified_en": None, "lang_packs": {}, "gujarati_telegram_note": ""}
    if not os.path.exists(DRAFT_CACHE_FILE):
        return fresh
    try:
        with open(DRAFT_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("date") == today_key_date:
            data.setdefault("verified_en", None)
            data.setdefault("lang_packs", {})
            data.setdefault("gujarati_telegram_note", "")
            return data
    except Exception as exc:
        log.warning("Draft cache read warning: %s", exc)
    return fresh


def save_draft_cache(cache_obj):
    try:
        with open(DRAFT_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_obj, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        log.warning("Draft cache save warning: %s", exc)


def clear_draft_cache():
    try:
        with open(DRAFT_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f)
    except Exception:
        pass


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
        conn.commit()


def is_key_in_db(post_key):
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT 1 FROM intraday_posted WHERE post_key = ?", (post_key,)).fetchone() is not None


def get_total_posted_count():
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT COUNT(*) FROM intraday_posted").fetchone()
        return int(row[0]) if row else 0


def save_key_in_db(post_key, title, blog_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO intraday_posted(post_key, title, blog_url, posted_at) VALUES(?, ?, ?, ?)",
            (post_key, title, blog_url, get_ist_now().isoformat()),
        )
        conn.commit()


def build_dynamic_intraday_angle(index_pulse, preopen_buying, after_hours_orders, is_monday):
    nifty = next((x for x in (index_pulse or []) if "nifty 50" in x.get("name", "").lower()), None)
    pct = float(nifty.get("pct_num", 0.0)) if nifty else 0.0
    n_ord = len(after_hours_orders or [])
    n_po = len(preopen_buying or [])

    if is_monday and n_ord >= 3:
        return (
            f"WEEKEND ORDER FLOW & MONDAY OPEN ANGLE: {n_ord} corporate order wins came in over the weekend window. "
            "Lead with how Nifty 50 and Bank Nifty open against their pivot levels, then spotlight the fresh order-book counters and pre-open buying pockets."
        )
    if pct >= 0.65:
        return (
            f"BULLISH MOMENTUM & RESISTANCE-TEST ANGLE: Nifty 50 is up {pct:+.2f}%. "
            "Frame the piece around whether benchmark indices can hold above the central Pivot (PP) and test R1, alongside where buying depth is strongest in the NSE pre-open."
        )
    if pct <= -0.65:
        return (
            f"CAUTION & SUPPORT-DEFENSE ANGLE: Nifty 50 is trading down {pct:+.2f}%. "
            "Frame the story calmly around key S1 support zones on Nifty 50 and Bank Nifty, while highlighting stocks showing relative buying strength or fresh order backing."
        )
    if n_po >= 5:
        return (
            "RANGE-BOUND INDEX, STOCK-SPECIFIC ACTION ANGLE: Benchmark indices are hovering near their Pivot (PP), "
            f"so focus tightly on stock-specific action — {n_po} NSE pre-open high-buying counters and active Mid/Small Cap movers."
        )
    return (
        "CRISP MORNING DESK ANGLE: Write like a sharp Mumbai markets editor — lead with Nifty 50 and Bank Nifty pivot zones, "
        "followed by pre-open order-book demand, after-hours corporate orders, and active Large/Mid/Small Cap movers."
    )


# ==========================================
# 4. THUMBNAIL ENGINE
# ==========================================
def load_author_photo():
    for fname in AUTHOR_IMAGE_CANDIDATES:
        if os.path.exists(fname):
            return Image.open(fname).convert("RGBA")
    for fname in sorted(os.listdir(".")):
        if fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and not fname.startswith("thumb_"):
            return Image.open(fname).convert("RGBA")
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
        "arialbd.ttf", "arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_lines_to_px(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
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
    rng, pts, base_y = random.Random(seed_str), [], 555
    for i in range(18):
        cx = 45 + i * 44
        base_y = max(210, min(585, base_y + rng.randint(-36, 22)))
        body_h = rng.randint(24, 70)
        col = (34, 197, 94, 46) if rng.random() > 0.35 else (239, 68, 68, 38)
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


def create_local_unique_thumbnail(main_label, thumb_headline, badge_text, sub_info, slug_id, theme_index=0):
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
    canvas = Image.alpha_composite(canvas, lights.filter(ImageFilter.GaussianBlur(radius=45)))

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
            rgb_p = ImageEnhance.Sharpness(ImageEnhance.Color(ImageEnhance.Contrast(author.convert("RGB")).enhance(1.07)).enhance(1.06)).enhance(1.16)
            author_enh = rgb_p.convert("RGBA")
            author_enh.putalpha(author.getchannel("A"))
            author = author_enh
            target_h = 610
            target_w = int(author.width * (target_h / author.height))
            if target_w > 540:
                target_h = int(target_h * (540 / target_w))
                target_w = 540
            author = author.resize((target_w, target_h), Image.Resampling.LANCZOS)
            paste_x, paste_y = W - target_w - 16, H - target_h - 44
            rim_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            rim_fill = Image.new("RGBA", author.size, (*th["accent"], 210))
            rim_fill.putalpha(author.getchannel("A"))
            rim_layer.paste(rim_fill, (paste_x - 6, paste_y - 4))
            canvas = Image.alpha_composite(canvas, rim_layer.filter(ImageFilter.GaussianBlur(radius=18)))
            canvas.paste(author, (paste_x, paste_y), author)
        except Exception as exc:
            log.warning("Thumbnail author photo warning: %s", exc)

    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, W, 9], fill=(*th["accent"], 255))
    TEXT_X, MAX_W = 56, 660

    clean_badge = re.sub(r"[^A-Za-z0-9\s\-&|]", "", str(badge_text or "INTRADAY PIVOTS")).strip().upper()[:30]
    f_badge = load_thumb_font(24, bold=True)
    tb = draw.textbbox((0, 0), clean_badge, font=f_badge)
    bw = min(MAX_W, (tb[2] - tb[0]) + 56)
    draw.rounded_rectangle([TEXT_X, 46, TEXT_X + bw, 98], radius=10, fill=(*th["badge"], 255))
    draw.text((TEXT_X + 28, 57), clean_badge, font=f_badge, fill=(255, 255, 255, 255))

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

    clean_hl = " ".join(re.sub(r"[^\x20-\x7E₹%+.-]", "", str(thumb_headline)).split()).upper()
    f_hl, hl_lines = fit_text_box(draw, clean_hl, MAX_W, start_sz=44, min_sz=28, max_lines=3)
    y_cur += 10
    for line in hl_lines:
        lb = draw.textbbox((0, 0), line, font=f_hl)
        draw.text((TEXT_X + 4, y_cur + 4), line, font=f_hl, fill=(0, 0, 0, 230))
        draw.text((TEXT_X, y_cur), line, font=f_hl, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 220))
        y_cur += (lb[3] - lb[1]) + 20

    clean_sub = re.sub(r"[^\x20-\x7E₹,.%|•\-]", "", str(sub_info)).strip().upper()
    if clean_sub:
        draw.text((TEXT_X, min(H - 122, y_cur + 14)), clean_sub[:46], font=load_thumb_font(23, bold=True), fill=(203, 213, 225, 255))

    bar_y = H - 72
    draw.rectangle([0, bar_y, W, H], fill=(10, 15, 28, 248))
    draw.rectangle([0, bar_y, W, bar_y + 4], fill=(*th["accent"], 255))
    draw.rounded_rectangle([46, bar_y + 14, 326, H - 12], radius=7, fill=(*th["accent"], 255))
    draw.text((64, bar_y + 21), "MARKET MUNAFA", font=load_thumb_font(27, bold=True), fill=(15, 23, 42, 255))
    draw.text((350, bar_y + 23), f"NSE/BSE LIVE DATA   •   {get_ist_now().strftime('%d %b %Y').upper()}", font=load_thumb_font(23, bold=False), fill=(226, 232, 240, 255))

    out_path = os.path.join(THUMBNAIL_DIR, f"thumb_intra_{slug_id}.jpg")
    canvas.convert("RGB").save(out_path, "JPEG", quality=90, optimize=True)
    return out_path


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
            for or_model in ["google/gemini-2.5-flash", "google/gemma-3-27b-it:free"]:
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
        errs.append(f"{lang_name} text contains Arabic/Urdu characters ({''.join(ARABIC_URDU_RE.findall(plain)[:5])}).")
    if UNSUPPORTED_SCRIPT_RE.search(plain):
        errs.append(f"{lang_name} text contains unsupported foreign script characters.")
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
    """Google Trends India RSS + Google Suggest (gl=in) પરથી આજના ટ્રેડર્સ શું સર્ચ કરી રહ્યા છે તે SEBI-સેફ ક્વેરીઝ લાવે છે."""
    raw_queries = []
    seen_low = set()
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    def _add_q(q_txt):
        q_clean = " ".join(str(q_txt or "").split()).strip()
        if not q_clean or len(q_clean) < 4:
            return
        low = q_clean.lower()
        if low not in seen_low:
            seen_low.add(low)
            raw_queries.append(q_clean)

    try:
        r = requests.get("https://trends.google.com/trending/rss?geo=IN", headers=headers, timeout=6)
        if r.status_code == 200 and r.content:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item"):
                t_el = item.find("title")
                if t_el is not None and t_el.text:
                    t_txt = t_el.text.strip()
                    if any(k in t_txt.lower() for k in ("nifty", "sensex", "bank nifty", "share market", "stock market", "stocks to watch")):
                        _add_q(t_txt)
    except Exception:
        pass

    for seed in ("nifty 50 levels today", "bank nifty pivot today", "stocks to watch today india", "nse pre open movers"):
        try:
            ac_url = (
                "https://suggestqueries.google.com/complete/search"
                f"?client=firefox&gl=in&hl=en&q={urllib.parse.quote(seed)}"
            )
            resp = requests.get(ac_url, headers=headers, timeout=5)
            if resp.status_code == 200:
                payload = resp.json()
                suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
                for s in suggestions[:3]:
                    _add_q(s)
        except Exception:
            continue

    unsafe_terms = ("target", "buy call", "sell call", "prediction", "jackpot", "sure shot", "multibagger", "tomorrow prediction")
    safe_queries = [q for q in raw_queries if not any(u in q.lower() for u in unsafe_terms)]
    return safe_queries[:6]


def verify_intraday_numbers_en(en_bundle, context_data=None):
    """અંગ્રેજી ઇન્ટ્રાડે રિપોર્ટમાં Nifty 50 / Bank Nifty ના મુખ્ય આંકડા વેરિફાઇડ ડેટા સાથે મેચ થાય છે કે નહીં તે ચેક કરે છે."""
    errs = []
    if not context_data:
        return errs
    pack = en_bundle.get("en_pack") or {}
    flat_nc = flatten_pack({**pack, "seo_title": en_bundle.get("seo_title", ""), "meta_description": en_bundle.get("meta_description", "")}).replace(",", "")
    for idx in (context_data.get("indices") or []):
        name = str(idx.get("name") or "")
        spot = str(idx.get("level") or "").replace(",", "").split(".")[0]
        pp = str(idx.get("pivot") or "").replace(",", "").split(".")[0]
        if spot and spot.isdigit() and len(spot) >= 4:
            if spot not in flat_nc and (not pp or pp not in flat_nc):
                errs.append(f"NUMERIC PARITY: Verified {name} level ({idx.get('level')} / Pivot {idx.get('pivot')}) is missing or mismatched in the English report.")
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
        failures.append(f"English report too short ({en_words} words; minimum {MIN_ENGLISH_WORDS} required).")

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

    failures.extend(verify_intraday_numbers_en(en_bundle, context_data=context_data))

    return (100 if not failures else max(0, 100 - len(failures) * 15)), failures


def run_hard_python_gate_native(lang_pack, lang_code):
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

    return (100 if not failures else max(0, 100 - len(failures) * 15)), failures


def step1_draft_english_report(topic_label, context_data, today_str, cutoff_label, dynamic_angle, trending_queries=None):
    trends_line = ", ".join(trending_queries or []) or "Nifty 50 levels today, Bank Nifty pivot levels, NSE pre-open stocks, stocks to watch today"
    prompt = f"""
You are Sachin Patel, an Indian equity analyst and market writer sharing the morning intraday desk briefing directly with retail traders in plain, clear, 100% HUMAN language.
Write ONE original, natural, human-sounding Intraday Technical & Multi-Segment Pivot Data briefing for {today_str} — NEVER like an AI bot, corporate press release, or textbook summary.

ASSIGNED MORNING DESK ANGLE:
{dynamic_angle}

COVERAGE REQUIREMENTS:
1. Nifty 50 & Bank Nifty live levels and Previous-Day Standard Pivot Zones (S1, PP, R1).
2. NSE 9:00-9:15 AM Pre-Open High Buying Demand stocks (if present; note "Buyers Only" where sell_qty is 0).
3. Stocks in Focus with major orders announced during the off-market window ({cutoff_label}) (educational watchlist only).
4. Active Large Cap, Mid Cap & Small Cap NSE movers.

HOW A REAL HUMAN WRITES (ZERO AI / ZERO ROBOTIC TONE):
- WRITE LIKE A HUMAN, NOT A BOT: Use plain, everyday words. Mix short 8–12 word sentences with medium 18–22 word sentences. Starting an occasional sentence with "And", "But", or "Still" sounds natural and direct.
- ANSWER FIRST, NO FLUFF: Put Nifty 50 and Bank Nifty live spot + central Pivot (PP) right in the first two sentences. Every paragraph must add a fresh detail — ZERO repeating the same numbers again and again.
- NATURAL HUMAN HEADINGS: Write headings the way a trader actually checks the screen — e.g. "Where Nifty 50 and Bank Nifty Stand Today", "Pre-Open Buying Pockets and Overnight Order Wins", "Active Large, Mid and Small Cap Movers to Track" — NEVER stiff corporate headings like "Intraday Technical Overview".
- KILL ALL AI WORDS & CONNECTORS: NEVER use "moreover,", "furthermore,", "additionally,", "notably,", "crucially,", "in essence,", "ultimately,", "delve into", "testament to", "paving the way", "game-changer", "all eyes are on", "market participants tracking the counter", "remains to be seen", "in conclusion", "in summary", "looking ahead,", "operational efficiency", "growth trajectory", "showcasing", "demonstrating", "robust technical setup", "navigate the session".
- ZERO FAKE ATTRIBUTIONS: NEVER write "Market observers note", "Analysts say", "Experts believe", or "Sources say". Cite only the verified NSE/BSE figures below.
- GOOGLE TRENDS & LIVE TRADER QUERIES (POLICY-SAFE):
  Current Indian trader search queries: {trends_line}
  Directly answer these real trader questions cleanly inside your sections and 3 FAQs without keyword stuffing or buy/sell tips.
- STRICT SEBI & NUMERIC ACCURACY:
  • Zero buy/sell tips, zero trading verdict, zero price targets, zero guaranteed profit claims, zero markdown (** or ##).
  • Write "a ₹472 crore order" or "a Rs 472 crore order" — NEVER "an Rs".
  • Match EVERY single number 100% with the verified NSE/BSE data below. Total English words: 480-600 words.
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
      {{"heading": "Natural Human Heading on Nifty 50 & Bank Nifty Levels ({today_str})", "body": "140-175 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}},
      {{"heading": "Natural Human Heading on Pre-Open Buying & Off-Market Order Stocks", "body": "145-180 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}},
      {{"heading": "Natural Human Heading on Active Large, Mid & Small Cap Movers", "body": "140-175 words in plain, direct 2-3 sentence paragraphs (use \\n\\n between paragraphs)."}}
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


def audit_and_fix_english_report(en_bundle, context_data, py_failures):
    alerts = "CRITICAL PYTHON GATE ERRORS TO FIX 100%:\n- " + "\n- ".join(py_failures) if py_failures else "Python Gate passed 100/100! Now do a ruthless Chief Editor & Human-Voice audit — kill any subtle AI transitions ('moreover,', 'furthermore,', 'additionally,', 'notably,') or robotic phrasing, verify every number against NSE/BSE data, and keep tone crisp, plain, and SEBI-neutral."
    prompt = f"""
You are the Ruthless Chief Editor of 'Market Munafa'. Audit and polish this English Intraday report JSON against the Verified Live NSE/BSE Data.
{alerts}
CHECKLIST:
1. 0% NUMERIC ERROR: Every Nifty 50, Bank Nifty, S1, PP, R1, Pre-Open, and stock move figure must match the Verified Data 100%.
2. 100% HUMAN VOICE: Remove ALL AI connectors ("moreover,", "furthermore,", "additionally,", "notably,", "in conclusion", "looking ahead,", "showcasing", "demonstrating") and fake attributions ("Market observers note", "Analysts say"). Keep crisp 2-3 sentence paragraphs (`\\n\\n` between paragraphs) and plain everyday English.
3. META & SEBI CHECK: Confirm `meta_description` is a complete 115-146 char sentence (never cut off mid-phrase), never write "an Rs", and keep ZERO buy/sell calls or price targets.
Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO AI-sounding lines remain.
Return ONLY valid JSON containing all keys of the input object PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

VERIFIED DATA: {json.dumps(context_data, ensure_ascii=False)}
CURRENT ENGLISH BUNDLE: {json.dumps(en_bundle, ensure_ascii=False)}
"""
    raw = parse_json_safely(call_ai_json(prompt, temperature=0.12))
    return clean_grammar_typos(enforce_english_digits(raw), lang_hint="en") if raw else None


def _get_native_intraday_rules(lang_code):
    if lang_code == "gu":
        return (
            "Divya Bhaskar Business / Gujarat Samachar Business (natural everyday Gujarati)",
            "- PURE GUJARATI SCRIPT ONLY: ZERO Hindi (`कि`), Urdu/Arabic, Tamil, or Telugu characters.\n"
            "- Write the way a knowledgeable Gujarati trader explains today's market setup to another reader in plain, natural Gujarati — NEVER translate English word-for-word.\n"
            "- Use natural human headings like `આજે Nifty 50 અને Bank Nifty ના કયા લેવલ મહત્વના છે?`, `પ્રી-ઓપન ડિમાન્ડ અને બજાર પછીના નવા ઓર્ડર`, `આજના સક્રિય Large, Mid અને Small Cap શેર્સ`.\n"
            "- Use everyday terms: `શેરબજારમાં` (NOT `બૌર્સીસ`), `પ્રાજ ઇન્ડસ્ટ્રીઝ`, `સાંજે 4:00 વાગ્યા પછી`, `કરોડ`, `લાખ`. Avoid robotic connectors like `વધુમાં જણાવીએ તો`, `ખાસ નોંધનીય છે કે`, `અંતમાં કહીએ તો`."
        )
    if lang_code == "hi":
        return (
            "Economic Times Hindi / Mint Hindi (natural everyday Hindi)",
            "- PURE HINDI DEVANAGARI SCRIPT ONLY: ZERO Gujarati, Urdu/Arabic, Tamil, or Telugu characters.\n"
            "- Write fluent, conversational market Hindi like a real Indian trader-journalist — NEVER translate word-for-word from English.\n"
            "- Use natural human headings like `आज Nifty 50 और Bank Nifty के कौन से लेवल्स अहम हैं?`, `प्री-ओपन खरीदारी और नए ऑर्डर वाले शेयर`, `आज के सक्रिय Large, Mid और Small Cap शेयर`.\n"
            "- Use `शाम 4:00 बजे IST` (NEVER `दोपहर 4:00 PM`), `ऑर्डर` (NEVER `बाजार आदेश`), `करोड़`, `लाख`. Avoid robotic fillers like `इसके अलावा,`, `यह ध्यान देने योग्य है कि`, `निष्कर्ष के तौर पर`."
        )
    if lang_code == "ta":
        return (
            "Dinamalar Business / Dinamani / Vikatan Business (contemporary spoken-journalism Tamil)",
            "- PURE TAMIL SCRIPT ONLY: ZERO Hindi, Gujarati, Telugu, or Urdu/Arabic characters.\n"
            "- Write natural, crisp modern Tamil spoken by Chennai stock-market investors today — avoid archaic bookish Tamil or robotic word-for-word translation.\n"
            "- Use clear human headings and everyday terms: `பங்குச்சந்தை`, `ஆர்டர்`, `கோடி`, `லட்சம்`, `ஆதரவு (S1)`, `எதிர்ப்பு (R1)`."
        )
    return (
        "Eenadu Business / Sakshi Business (contemporary Telugu financial journalism)",
        "- PURE TELUGU SCRIPT ONLY: ZERO Hindi, Gujarati, Tamil, or Urdu/Arabic characters.\n"
        "- Write crisp, natural modern Telugu used by Hyderabad stock-market readers today — avoid robotic literal translation or bookish phrasing.\n"
        "- Use clear human headings and everyday terms: `స్టాక్ మార్కెట్`, `ఆర్డర్`, `కోట్లు`, `లక్షలు`, `సపోర్ట్ (S1)`, `రెసిస్టెన్స్ (R1)`."
    )


def write_native_intraday_pack(en_bundle, lang_code):
    lname = LANG_UI[lang_code]["name"]
    style, rules = _get_native_intraday_rules(lang_code)
    extra_tg = ',\n  "gujarati_telegram_note": "2 crisp neutral Gujarati sentences summarizing Nifty 50, Bank Nifty, Pre-Open buying & order stocks"' if lang_code == "gu" else ""

    prompt = f"""
You are a veteran native {lname} stock-market journalist writing in the authentic human style of {style}.
Rewrite the verified English Intraday report below into 100% fluent, human-written {lname}.

ZERO-ERROR RULES:
1. WRITE EVERY SINGLE FIELD (`seo_title`, `meta_description`, `lead`, `highlights`, EVERY section `heading` & `body`, and EVERY FAQ `q` & `a`) IN PURE {lname.upper()} SCRIPT.
2. SOUND 100% HUMAN: Express every insight naturally like a native {lname} market writer talking straight to retail traders. Mix short and medium sentences; keep paragraphs crisp (use \\n\\n between paragraphs in section `body`).
{rules}
3. Keep ALL numbers in English digits (`0-9`) matching the Verified English Master 100%, and keep stock/index names & technical symbols (`Nifty 50`, `Bank Nifty`, `NSE`, `BSE`, `Pivot`, `PP`, `S1`, `R1`, `CMP`, `IEP`) in English. Never invent fake attributions ("બજારના નિરીક્ષકો", "बाजार पर्यवेक्षकों").
4. Zero buy/sell tips, zero price targets, zero markdown (`**` or `##`). Escape any quotes inside JSON strings properly.

VERIFIED ENGLISH MASTER REPORT:
{json.dumps({"seo_title": en_bundle["seo_title"], "meta_description": en_bundle["meta_description"], "en_pack": en_bundle["en_pack"]}, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "pack": {{
    "seo_title": "Crisp high-CTR {lname} Google News headline (35-88 chars) with Nifty 50 & Bank Nifty",
    "meta_description": "Complete 95-148 char {lname} meta description sentence for Google Search",
    "lead": "Natural {lname} news lead",
    "highlights": ["H1", "H2", "H3", "H4"],
    "sections": [
      {{"heading": "Natural {lname} Heading 1", "body": "Full crisp section (use \\n\\n between paragraphs)"}},
      {{"heading": "Natural {lname} Heading 2", "body": "Full crisp section (use \\n\\n between paragraphs)"}},
      {{"heading": "Natural {lname} Heading 3", "body": "Full crisp section (use \\n\\n between paragraphs)"}}
    ],
    "faqs": [
      {{"q": "Natural {lname} Q1?", "a": "A1"}},
      {{"q": "Natural {lname} Q2?", "a": "A2"}},
      {{"q": "Natural {lname} Q3?", "a": "A3"}}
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


def audit_and_fix_native_pack(pack_obj, lang_code, en_bundle, py_failures):
    lname = LANG_UI[lang_code]["name"]
    style, rules = _get_native_intraday_rules(lang_code)
    alerts = "CRITICAL ERRORS TO FIX 100%:\n- " + "\n- ".join(py_failures) if py_failures else f"Python Gate passed 100/100! Now do a ruthless native {lname} Chief Editor check ({style}) — eliminate any machine-translated feel, grammar slips, or mixed scripts."

    prompt = f"""
You are the Ruthless Native {lname} Chief Editor of 'Market Munafa'.
Audit and polish this {lname} Intraday report JSON so it reads 100% HUMAN-WRITTEN and matches every number in the Verified English Master.
{alerts}
{rules}
Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO unnatural lines remain.
Return ONLY valid JSON containing all keys of `pack` PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

VERIFIED ENGLISH NUMBERS REFERENCE:
{json.dumps({"seo_title": en_bundle["seo_title"], "lead": en_bundle["en_pack"].get("lead")}, ensure_ascii=False)}

CURRENT {lname.upper()} PACK:
{json.dumps(pack_obj, ensure_ascii=False)}
"""
    raw = parse_json_safely(call_ai_json(prompt, temperature=0.12))
    return clean_grammar_typos(enforce_english_digits(raw), lang_hint=lang_code) if raw else None


def generate_and_verify_5_languages(topic_label, context_data, today_str, today_key_date, cutoff_label, dynamic_angle):
    cache = load_draft_cache(today_key_date)

    # 1. અંગ્રેજી માસ્ટર (જો કેશમાં હોય તો સીધું વાપરો)
    verified_en = cache.get("verified_en")
    if isinstance(verified_en, dict) and verified_en.get("en_pack") and verified_en.get("seo_title"):
        log.info("♻️ [EN] Reusing verified 200/200 English draft from today's checkpoint cache (0 API calls)!")
    else:
        trending_queries = fetch_live_intraday_trending_queries()
        if trending_queries:
            log.info("📈 Google Trends / Search Queries recovered (%d): %s", len(trending_queries), ", ".join(trending_queries[:4]))
        log.info("✍️ [EN] Drafting human-first English Intraday report...")
        en_bundle = step1_draft_english_report(topic_label, context_data, today_str, cutoff_label, dynamic_angle, trending_queries=trending_queries)
        if not en_bundle or not en_bundle.get("en_pack"):
            return None
        time.sleep(1.2)

        verified_en = None
        for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
            _, pre_fails = run_hard_python_gate_en(en_bundle, context_data=context_data)
            audited = audit_and_fix_english_report(en_bundle, context_data, pre_fails)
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
                verified_en = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
                break
            en_bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
            time.sleep(1.5)

        if not verified_en:
            log.warning("❌ [EN] Failed strict 200/200 quality gate.")
            return None

        cache["verified_en"] = verified_en
        cache["lang_packs"]["en"] = {
            "seo_title": verified_en["seo_title"],
            "meta_description": verified_en["meta_description"],
            **verified_en["en_pack"],
        }
        save_draft_cache(cache)
        log.info("💾 [EN] Saved 200/200 checkpoint to %s.", DRAFT_CACHE_FILE)

    lang_packs = dict(cache.get("lang_packs") or {})
    lang_packs["en"] = {
        "seo_title": verified_en["seo_title"],
        "meta_description": verified_en["meta_description"],
        **verified_en["en_pack"],
    }
    gu_tg_note = str(cache.get("gujarati_telegram_note") or "").strip()

    # 2. દરેક ભારતીય ભાષા (GU, HI, TA, TE) — જે કેશમાં હશે તે સીધી સ્કિપ થશે
    for lc in ACTIVE_LANGS:
        if lc == "en":
            continue
        cached_lp = lang_packs.get(lc)
        if isinstance(cached_lp, dict) and cached_lp.get("seo_title") and cached_lp.get("sections"):
            log.info("♻️ [%s] Reusing verified 200/200 %s draft from checkpoint cache (0 API calls)!", lc.upper(), LANG_UI[lc]["name"])
            continue

        log.info("✍️ [%s] Writing native %s Intraday report...", lc.upper(), LANG_UI[lc]["name"])
        res = write_native_intraday_pack(verified_en, lc)
        if not res or not res.get("pack"):
            log.warning("❌ [%s] Draft generation failed after 3 attempts (earlier languages remain saved in cache).", lc.upper())
            return None
        if lc == "gu" and res.get("gujarati_telegram_note"):
            gu_tg_note = str(res.get("gujarati_telegram_note") or "").strip()

        cur_pack = res["pack"]
        time.sleep(1.2)
        verified_native = None
        for rnd in range(1, MAX_AUDIT_FIX_ROUNDS + 1):
            _, pre_fails = run_hard_python_gate_native(cur_pack, lc)
            audited = audit_and_fix_native_pack(cur_pack, lc, verified_en, pre_fails)
            if not audited:
                time.sleep(2)
                continue
            ed_score = int(audited.get("editor_score", 0))
            ed_issues = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]
            post_py, post_fails = run_hard_python_gate_native(audited, lc)
            log.info("📊 [%s] Round %d/%d -> Py: %d/100 + Ed: %d/100 = %d/200", lc.upper(), rnd, MAX_AUDIT_FIX_ROUNDS, post_py, ed_score, post_py + ed_score)
            if post_fails:
                log.info("   ❌ [%s] Py Errors: %s", lc.upper(), post_fails[:3])
            if ed_issues:
                log.info("   📝 [%s] Ed Notes: %s", lc.upper(), ed_issues[:3])
            if (post_py + ed_score) >= REQUIRED_TOTAL_SCORE and post_py == 100 and ed_score == 100 and not post_fails and not ed_issues:
                verified_native = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
                break
            cur_pack = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
            time.sleep(1.5)

        if not verified_native:
            log.warning("❌ [%s] Failed strict 200/200 quality gate (earlier languages remain saved in cache).", lc.upper())
            return None

        lang_packs[lc] = verified_native
        cache["lang_packs"][lc] = verified_native
        if lc == "gu":
            cache["gujarati_telegram_note"] = gu_tg_note
        save_draft_cache(cache)
        log.info("💾 [%s] Saved 200/200 checkpoint to %s.", lc.upper(), DRAFT_CACHE_FILE)

    return {
        "seo_title": verified_en["seo_title"],
        "meta_description": verified_en["meta_description"],
        "thumb_headline": verified_en.get("thumb_headline", "KEY INTRADAY PIVOT LEVELS"),
        "thumb_badge": verified_en.get("thumb_badge", "INTRADAY PIVOTS"),
        "gujarati_telegram_note": gu_tg_note,
        "lang_packs": lang_packs,
    }


# ==========================================
# 8. LOCALIZED STANDALONE HTML BUILDERS (5 LANGUAGES)
# ==========================================
def build_localized_category_table_html(cat_title, cat_desc, stocks_list, th_cols):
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
              <th style="padding: 8px 6px; text-align: left;">{html.escape(th_cols[0])}</th>
              <th style="padding: 8px 6px; text-align: right;">{html.escape(th_cols[1])}</th>
              <th style="padding: 8px 6px; text-align: right;">{html.escape(th_cols[2])}</th>
              <th style="padding: 8px 6px; text-align: right;">{html.escape(th_cols[3])}</th>
              <th style="padding: 8px 6px; text-align: right;">{html.escape(th_cols[4])}</th>
              <th style="padding: 8px 6px; text-align: right;">{html.escape(th_cols[5])}</th>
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
        f"<tr style='border-bottom:1px solid #e2e8f0;'><td style='padding:9px 6px;font-weight:700;color:#0f172a;'>{html.escape(ip['name'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;font-weight:600;'>{html.escape(ip['level'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:{'#b91c1c' if ip['diff_num'] < 0 else '#0f766e'};font-weight:700;'>{html.escape(ip['change'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#b91c1c;'>{html.escape(ip['support'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#334155;font-weight:600;'>{html.escape(ip['pivot'])}</td>"
        f"<td style='padding:9px 6px;text-align:right;color:#0f766e;font-weight:700;'>{html.escape(ip['resistance'])}</td></tr>"
        for ip in index_pulse
    )
    thi = ui["th_idx"]
    idx_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; overflow-x:auto;">
      <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #1d4ed8; padding-left:10px;">{html.escape(ui['idx_title'])} ({html.escape(today_str)})</h2>
      <table style="width:100%; border-collapse:collapse; font-size:13px;">
        <thead><tr style="background:#f8fafc; border-bottom:2px solid #cbd5e1;"><th style="padding:8px 6px; text-align:left;">{html.escape(thi[0])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thi[1])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thi[2])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thi[3])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thi[4])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thi[5])}</th></tr></thead>
        <tbody>{idx_rows}</tbody>
      </table>
    </div>
    """ if idx_rows else ""

    preopen_block = ""
    if preopen_buying:
        thp = ui["th_po"]
        po_rows = "".join(
            f"<tr style='border-bottom:1px solid #e2e8f0;'><td style='padding:8px 6px;font-weight:700;color:#0f172a;'>{html.escape(p['symbol'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:600;'>{html.escape(p['price'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:700;color:{'#b91c1c' if p['pct_num'] < 0 else '#0f766e'};'>{html.escape(p['pChange'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;color:#0f766e;font-weight:700;'>{html.escape(p['buy_qty'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;color:#64748b;'>{html.escape(p['sell_qty'])}</td>"
            f"<td style='padding:8px 6px;text-align:right;font-weight:700;color:#1d4ed8;'>{html.escape(p['buy_sell_ratio'])}</td></tr>"
            for p in preopen_buying
        )
        preopen_block = f"""
        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px; overflow-x:auto;">
          <h2 style="margin:0 0 6px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(ui['po_title'])}</h2>
          <p style="margin:0 0 10px 0; font-size:13.5px; color:#475569;">{html.escape(ui['po_desc'])}</p>
          <table style="width:100%; border-collapse:collapse; font-size:13px;">
            <thead><tr style="background:#f8fafc; border-bottom:2px solid #cbd5e1;"><th style="padding:8px 6px; text-align:left;">{html.escape(thp[0])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thp[1])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thp[2])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thp[3])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thp[4])}</th><th style="padding:8px 6px; text-align:right;">{html.escape(thp[5])}</th></tr></thead>
            <tbody>{po_rows}</tbody>
          </table>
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
                f"<li style='margin-bottom:9px; padding-bottom:8px; border-bottom:1px dashed #e2e8f0;'><a href='{html.escape(o_url, quote=True)}' style='color:#1d4ed8; font-weight:700; text-decoration:none;'>{html.escape(o_title)}</a> <span style='font-size:12px; color:#64748b; display:inline-block;'>({html.escape(o['published_time'])})</span></li>"
            )
        ord_li = "".join(ord_items)
        base_hdr = ui["ord_mon"] if is_monday else ui["ord_day"]
        count_badge = f"<span style='display:inline-block; background:#fff7ed; color:#c2410c; border:1px solid #fdba74; font-size:12px; font-weight:700; padding:2px 9px; border-radius:999px; margin-left:6px; vertical-align:middle;'>{total_orders}</span>"

        if total_orders > 4:
            list_container = f"""
            <div style="font-size:12px; color:#64748b; font-weight:600; margin-bottom:6px;">&#8597; {html.escape(ui['scroll_hint'].format(n=total_orders))}</div>
            <div class="mm-orders-scroll" style="max-height:290px; overflow-y:auto; -webkit-overflow-scrolling:touch; background:#ffffff; border:1px solid #e2e8f0; border-radius:8px; padding:12px 14px 4px 14px;">
              <ul style="margin:0; padding-left:18px; font-size:14.5px; line-height:1.65;">{ord_li}</ul>
            </div>
            """
        else:
            list_container = f"<ul style='margin:0; padding-left:20px; font-size:14.5px; line-height:1.7;'>{ord_li}</ul>"

        orders_block = f"""
        <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:4px solid #ea580c; border-radius:10px; padding:15px 18px; margin-bottom:22px;">
          <h2 style="margin:0 0 6px 0; font-size:18px; color:#0f172a;">{html.escape(base_hdr)} ({html.escape(cutoff_label)}) {count_badge}</h2>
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
        f"<ol style='column-count:2; column-gap:16px; font-size:13.5px; line-height:1.7;'>{''.join(f'<li>{html.escape(c)}</li>' for c in upcoming_today[:24])}</ol>"
    ) if upcoming_today else f"<p style='font-size:14.5px; color:#334155;'>{html.escape(ui['cal_empty'])}</p>"

    cal_block = f"""
    <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:15px; margin-bottom:22px;">
      <h2 style="margin:0 0 10px 0; font-size:18px; color:#0f172a; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(ui['cal_title'])} ({html.escape(today_str)})</h2>
      {cal_inner}
      <p style="margin:10px 0 0 0;"><a href="{BSE_FORTH_RESULTS_URL}" target="_blank" rel="nofollow noopener" style="color:#1d4ed8; font-weight:700; text-decoration:none;">{html.escape(ui['cal_link'])}</a></p>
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


def build_single_lang_intraday_html(lang_code, pack, middle_data_html, chart_url, related_posts, today_str, ist_now):
    ui = LANG_UI[lang_code]
    iso_date = ist_now.isoformat(timespec="seconds")
    display_time = ist_now.strftime("%B %d, %Y, %I:%M %p IST")
    post_title = str(pack["seo_title"]).strip()
    meta_desc = clean_meta_description(pack.get("meta_description") or pack.get("lead", ""), max_len=155, lang_code=lang_code)
    uid = hashlib.md5(f"{post_title}|{iso_date}|{lang_code}".encode("utf-8")).hexdigest()[:8]
    hero_placeholder = "__MM_THUMB_URL__"
    esc_title_attr = html.escape(post_title, quote=True)

    lang_links = []
    for code in ACTIVE_LANGS:
        lbl = LANG_UI[code]["btn"]
        if code == lang_code:
            lang_links.append(
                f'<span aria-current="page" style="padding:8px 16px; border:1px solid #0f172a; border-radius:6px; background:#0f172a; color:#ffffff; font-weight:700; font-size:14px;">{html.escape(lbl)}</span>'
            )
        else:
            lang_links.append(
                f'<a href="__MM_URL_{code.upper()}__" hreflang="{LANG_UI[code]["in_lang"]}" style="padding:8px 16px; border:1px solid #cbd5e1; border-radius:6px; background:#ffffff; color:#0f172a; font-weight:700; font-size:14px; text-decoration:none;">{html.escape(lbl)}</a>'
            )

    high_li = "".join(f"<li style='margin-bottom:8px; color:#1e293b; line-height:1.7;'>{html.escape(str(k))}</li>" for k in (pack.get("highlights") or []) if k)

    sec_html = "".join(
        f"<h2 style='font-size:19px; font-weight:800; color:#0f172a; margin:24px 0 10px 0; border-left:4px solid #1d4ed8; padding-left:10px; line-height:1.4;'>{html.escape(str(s.get('heading', '')))}</h2>"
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

    chart_block = f"""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px; margin: 18px 0 22px 0; text-align: center;">
          <h3 style="margin: 0 0 10px 0; font-size: 16.5px; color: #0f172a;">{html.escape(ui['chart_lbl'])} ({html.escape(today_str)})</h3>
          <img src="{chart_url}" alt="{html.escape(ui['chart_lbl'], quote=True)} ({html.escape(today_str, quote=True)})" width="720" height="360" loading="lazy" style="max-width: 100%; height: auto; border-radius: 8px;" />
        </div>
    """ if chart_url else ""

    rel_items = []
    for rp in (related_posts or [])[:3]:
        rp_langs = rp.get("langs") if isinstance(rp.get("langs"), dict) else {}
        rp_loc = rp_langs.get(lang_code) if isinstance(rp_langs.get(lang_code), dict) else {}
        r_url = rp_loc.get("url") or rp.get("url", "")
        r_ttl = rp_loc.get("title") or rp.get("title", "")
        if r_url.startswith("/"):
            r_url = f"{SITE_BASE_URL}{r_url}"
        if r_url and r_ttl:
            rel_items.append(f"<li style='margin-bottom:7px;'><a href='{html.escape(r_url, quote=True)}' style='color:#1d4ed8; font-weight:600; text-decoration:none;'>{html.escape(r_ttl)}</a></li>")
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
            "image": [hero_placeholder],
            "datePublished": iso_date,
            "dateModified": iso_date,
            "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{SITE_BASE_URL}/about", "jobTitle": "Founder & Financial Editor, Market Munafa"},
            "publisher": {"@type": "Organization", "name": "Market Munafa", "url": SITE_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
        },
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": faq_schema_list},
    ], ensure_ascii=False)

    full_html = f"""
    <script type="application/ld+json">{schema_json}</script>
    <article id="mm-post-{uid}" style="font-family: {ui['font_css']}; max-width: 820px; margin: 0 auto; color: #1e293b; line-height: 1.85; box-sizing: border-box;">
      <style>
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar {{ width: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-track {{ background: #f1f5f9; border-radius: 6px; }}
        #mm-post-{uid} .mm-orders-scroll::-webkit-scrollbar-thumb {{ background: #94a3b8; border-radius: 6px; }}
      </style>
      <figure style="text-align:center; margin: 0 0 18px 0;">
        <img src="{hero_placeholder}" alt="{esc_title_attr}" title="{esc_title_attr}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.12);" />
        <figcaption style="font-size: 12.5px; color: #64748b; margin-top: 6px;">{html.escape(post_title)} | Market Munafa</figcaption>
      </figure>
      <div style="font-size: 13px; color: #64748b; text-align: center; margin-bottom: 14px;">
        {html.escape(ui['snapshot_lbl'])}: <time datetime="{iso_date}">{display_time}</time> &nbsp;|&nbsp; {html.escape(ui['source_lbl'])}
      </div>
      <nav class="mm-langbar" aria-label="Language Switcher" style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:center; background:#f8fafc; padding:10px 12px; border-radius:8px; border:1px solid #e2e8f0; margin-bottom:18px;">
        {"".join(lang_links)}
      </nav>
      <p style="font-size: 16px; line-height: 1.85; color: #0f172a; background: #f8fafc; padding: 15px 18px; border-radius: 8px; border: 1px solid #e2e8f0; border-left: 4px solid #1d4ed8; margin-bottom: 18px;">
        <strong>{html.escape(ui['summary_lbl'])}:</strong> {html.escape(str(pack.get('lead', '')))}
      </p>
      <div style="background: #ffffff; border: 1px solid #e2e8f0; border-left: 4px solid #0f766e; border-radius: 8px; padding: 15px 18px; margin-bottom: 20px;">
        <h2 style="margin: 0 0 10px 0; font-size: 18px; font-weight: 800; color: #0f172a;">{html.escape(ui['highlights_lbl'])}</h2>
        <ul style="margin: 0; padding-left: 20px; font-size: 15px;">{high_li}</ul>
      </div>
      {chart_block}
      {middle_data_html}
      {sec_html}
      <div style="margin: 24px 0;">
        <h2 style="font-size: 19px; font-weight: 800; color: #0f172a; margin-bottom: 12px; border-left:4px solid #0f766e; padding-left:10px;">{html.escape(ui['faq_lbl'])}</h2>
        {faq_cards}
      </div>
      <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 15px 18px; margin: 22px 0; font-size: 14.5px; color: #0f172a;">
        <strong>{html.escape(ui['also_read'])}</strong>
        <ul style="margin: 8px 0 0 0; padding-left: 20px; line-height: 1.75;">
          {rel_li}
          <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/orders" style="color:#0f766e; font-weight:700; text-decoration:none;">{html.escape(ui['tracker_link'])}</a></li>
          <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/tools#research" style="color:#0f766e; font-weight:700; text-decoration:none;">{html.escape(ui['research_link'])}</a></li>
          <li><a href="{SITE_BASE_URL}/tools" style="color:#1d4ed8; font-weight:600; text-decoration:none;">{html.escape(ui['calc_link'])}</a></li>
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
def run_intraday_bot():
    init_db()
    ist_now = get_ist_now()
    today_str = ist_now.strftime("%d %b %Y")
    today_key_date = ist_now.strftime("%Y-%m-%d")
    is_manual_run = os.environ.get("GITHUB_EVENT_NAME", "") == "workflow_dispatch"
    is_monday = ist_now.weekday() == 0

    overview_key = f"{today_key_date}|market_intraday_single_mega_report"
    if not is_manual_run and is_key_in_db(overview_key):
        log.info("⏭️ આજનો (%s) Intraday રિપોર્ટ પહેલેથી પબ્લિશ થઈ ચૂક્યો છે.", today_str)
        return

    existing_cache = load_draft_cache(today_key_date)
    cached_langs = set((existing_cache.get("lang_packs") or {}).keys())
    pending_langs = [lc for lc in ACTIVE_LANGS if lc not in cached_langs]
    if pending_langs:
        min_calls_needed = len(pending_langs) * 2
        if not GEMINI_LIMITER.can_call(min_calls_needed):
            log.warning("🛑 Daily Gemini limit too low (%d left) for remaining languages: %s.", GEMINI_LIMITER.remaining_today(), pending_langs)
            return

    log.info("🌐 Active Intraday Languages: %s | Already Cached Today: %s", ", ".join(lc.upper() for lc in ACTIVE_LANGS), ", ".join(sorted(lc.upper() for lc in cached_langs)) or "None")
    posts_fetch_limit = 250 if is_monday else 100
    recent_posts = fetch_existing_posts(limit=posts_fetch_limit)
    if not is_manual_run and is_similar_to_recent_posts(f"Nifty 50 Bank Nifty Intraday Outlook {today_str}", "Nifty 50 Bank Nifty", recent_posts):
        log.info("⏭️ આજની Intraday પોસ્ટ વેબસાઈટ પર પહેલેથી હાજર છે.")
        return

    log.info("Fetching live NSE/BSE market data, Pre-Open buying & Post-4 PM order stocks...")
    nse_sess, nse_headers = create_nse_session()
    index_pulse = get_index_morning_pulse(nse_sess, nse_headers)
    preopen_buying = get_nse_preopen_high_buying_stocks(nse_sess, nse_headers, max_count=8)
    categorized = get_categorized_intraday_stocks(nse_sess, nse_headers)
    after_hours_orders, cutoff_label = get_after_hours_order_posts(recent_posts, max_count=None)
    announcements = get_official_bse_announcements()
    upcoming_today = get_official_bse_results_calendar()

    dynamic_angle = build_dynamic_intraday_angle(index_pulse, preopen_buying, after_hours_orders, is_monday)

    overview_context = {
        "report_type": "Daily Live NSE/BSE Intraday Data, Pre-Open Buying & Order Watchlist",
        "date": today_str,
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

    try:
        verified = generate_and_verify_5_languages("Nifty 50 & Bank Nifty", overview_context, today_str, today_key_date, cutoff_label, dynamic_angle)
    except DailyGeminiQuotaExhausted as qe:
        log.warning("🛑 %s", qe)
        return
    if not verified:
        log.warning("🚫 200/200 સ્કોર પાસ ન થવાથી Intraday પોસ્ટ પબ્લિશ કરી નથી (પૂર્ણ થયેલી ભાષાઓ કેશમાં સેવ છે).")
        return

    save_key = f"{overview_key}|manual_{ist_now.strftime('%H%M%S')}" if is_manual_run else overview_key
    slug_id = hashlib.md5(save_key.encode()).hexdigest()[:10]
    nifty_sub = f"NIFTY {index_pulse[0]['level']} | S1 {index_pulse[0]['support']} | R1 {index_pulse[0]['resistance']}" if index_pulse else f"NIFTY, BANK NIFTY & PRE-OPEN • {today_str}"

    local_thumb_path = create_local_unique_thumbnail(
        "NIFTY 50 & BANK NIFTY",
        verified.get("thumb_headline", "KEY INTRADAY PIVOT LEVELS"),
        verified.get("thumb_badge", "INTRADAY PIVOTS"),
        nifty_sub,
        slug_id,
        get_total_posted_count(),
    )
    movers_chart = generate_intraday_movers_chart(categorized, today_str)

    lang_payloads = {}
    for lc in ACTIVE_LANGS:
        pack = verified["lang_packs"][lc]
        middle_html = build_localized_middle_data_html(
            lc, index_pulse, preopen_buying, after_hours_orders,
            categorized, upcoming_today, today_str, cutoff_label, is_monday,
        )
        article_html, meta_desc = build_single_lang_intraday_html(
            lc, pack, middle_html, movers_chart, recent_posts, today_str, ist_now,
        )
        lang_payloads[lc] = {
            "title": str(pack["seo_title"]).strip()[:115],
            "body_html": article_html,
            "description": meta_desc,
        }

    run_final_pre_publish_html_gate(lang_payloads)

    labels = [lb for lb in (["INTRADAY", "MARKET NEWS"] + (["STOCKS RESULT"] if upcoming_today else [])) if lb in APPROVED_LABELS][:3]
    if not POST_TO_WEBSITE:
        log.info("ℹ️ POST_TO_WEBSITE=false; skipping publish.")
        return

    try:
        pub_res = publish_multilingual_to_website(
            lang_payloads=lang_payloads,
            labels=labels,
            thumb_url="",
            local_thumb_path=local_thumb_path,
        )
    except Exception as exc:
        log.warning("⚠️ Website Publish Error (all 5 drafts stay saved in cache for next retry): %s", exc)
        return

    live_url = pub_res.get("url", "")
    all_urls = pub_res.get("urls", {"en": live_url})
    if live_url:
        save_key_in_db(save_key, verified["seo_title"], live_url)
        clear_draft_cache()
        log.info("✅ Published 5-LANGUAGE Live NSE/BSE Intraday Report in 1 Atomic Commit:")
        for lc, u in all_urls.items():
            log.info("   🔗 [%s] %s", lc.upper(), u)

        gu_url = all_urls.get("gu") or live_url
        tg_txt = (
            f"📊 <b>{html.escape(verified['seo_title'])}</b>\n\n"
            f"{html.escape(verified.get('gujarati_telegram_note', ''))}\n\n"
            f'🌐 <a href="{html.escape(gu_url, quote=True)}"><b>ગુજરાતીમાં પૂરો રિપોર્ટ વાંચો</b></a>\n'
            f'🔗 <a href="{html.escape(live_url, quote=True)}">English | हिन्दी | தமிழ் | తెలుగు</a>\n\n'
            f"✅ <b>Market Munafa</b> (માત્ર શૈક્ષણિક માહિતી, રોકાણની સલાહ નથી)"
        )
        send_telegram_alert(tg_txt, local_thumb_path=local_thumb_path, photo_url=movers_chart)
    else:
        log.warning("⚠️ Website publish failed for Intraday report (drafts preserved in cache).")


if __name__ == "__main__":
    run_intraday_bot()
