"""
DMCA Shield — Örnek Konfigürasyon
Bu dosyayı config.py olarak kopyalayıp kendi bilgilerinizi girin.
"""
import os

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


class BotConfig:

    # ── KİŞİSEL BİLGİLER (itiraz formunda kullanılır) ─────────────────────────
    FULL_NAME    = "Ad Soyad"
    TITLE        = "Webmaster"
    COMPANY      = "Sirket Adi"
    EMAIL        = "email@example.com"
    ADDRESS      = "Adres satır 1\nSatır 2\nŞehir / İl\nPosta Kodu\nÜlke"
    PHONE        = "+905xxxxxxxxx"
    COUNTRY      = "Turkey"
    COUNTRY_CODE = "TR"
    YOUR_WEBSITE_URL = "https://siteniz.com"

    # ── TELEGRAM ──────────────────────────────────────────────────────────────
    TELEGRAM_TOKEN   = ""
    TELEGRAM_CHAT_ID = ""

    # ── SELENIUM / CHROME ─────────────────────────────────────────────────────
    HEADLESS_BROWSER = False
    AUTO_SUBMIT      = True
    CHROME_PROFILE_PATH = ""

    # ── 2CAPTCHA ──────────────────────────────────────────────────────────────
    TWOCAPTCHA_API_KEY = ""

    # ── GITHUB ────────────────────────────────────────────────────────────────
    GITHUB_TOKEN = ""

    # ── ZAMANLAMA ─────────────────────────────────────────────────────────────
    GMAIL_CHECK_MINUTES        = 10
    TRANSPARENCY_CHECK_MINUTES = 15
    GSC_CHECK_HOURS            = 2
    DELAY_PER_SITE             = 5
    DELAY_RATE_LIMIT           = 120
    MAX_RETRIES                = 3

    # ── DOSYALAR ──────────────────────────────────────────────────────────────
    DOMAINS_CACHE    = os.path.join(SCRIPT_DIR, "domains_cache.txt")
    MESSAGES_FILE    = os.path.join(SCRIPT_DIR, "gsc_mesajlar.txt")
    DMCA_URLS_FILE   = os.path.join(SCRIPT_DIR, "dmca_urls.txt")
    DMCA_GOOGLE_FILE = os.path.join(SCRIPT_DIR, "dmca_google_check.txt")
    SECURITY_FILE    = os.path.join(SCRIPT_DIR, "guvenlik_sorunlari.txt")
    TRACKER_FILE     = os.path.join(SCRIPT_DIR, "dmca_tracker.json")

    ALLOWED_SENDERS = []
