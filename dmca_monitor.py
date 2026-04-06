"""
DMCA Birlesik Monitor — Ana orkestrasyon scripti.

Gmail ve GSC ayri ayri taranir. Telegram'a:
  - Hangi kaynaktan tespit edildigi (Gmail / GSC)
  - Itiraz yapilip yapilmadigi
  - Itiraz sonucu (restored/rejected)
  bildirilir.

Kullanim:
  python dmca_monitor.py              # Surekli calis (daemon)
  python dmca_monitor.py --once       # Tek seferlik tara
  python dmca_monitor.py --gmail      # Sadece Gmail kontrol
  python dmca_monitor.py --gsc        # Sadece GSC tara
  python dmca_monitor.py --status     # Itiraz durum raporu
"""

import os
import sys
import time
import logging
import argparse
from datetime import datetime, timedelta
from urllib.parse import urlparse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("dmca_monitor.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("dmca.monitor")

from config import BotConfig
from telegram_notify import send_telegram


def tg(text):
    return send_telegram(BotConfig.TELEGRAM_TOKEN, BotConfig.TELEGRAM_CHAT_ID, text)


def domain_from_url(url):
    try:
        return urlparse(url).netloc.replace("www.", "") or "?"
    except Exception:
        return "?"


# ══════════════════════════════════════════════════════════════════════════════
#  GMAIL TARAMA + TELEGRAM BILDIRIM
# ══════════════════════════════════════════════════════════════════════════════

def run_gmail_check():
    log.info("📬 Gmail DMCA kontrol basliyor...")
    try:
        from dmca_bot import (
            get_gmail_service, process_emails, check_removal_responses,
            load_status_db, load_processed, save_processed,
        )

        service = get_gmail_service()

        # 1) Itiraz yanitlarini kontrol et (restored/rejected/needinfo)
        old_db = load_status_db()
        check_removal_responses(service)
        new_db = load_status_db()

        for ref_id, entry in new_db.items():
            old_status = old_db.get(ref_id, {}).get("status")
            new_status = entry.get("status")
            if new_status and new_status != old_status:
                domain = domain_from_url((entry.get("urls") or [""])[0])
                urls = entry.get("urls", [])
                url_list = "\n".join(f"  • {u}" for u in urls[:5])
                icons = {"restored": "✅", "received": "📨", "needinfo": "❓", "rejected": "❌"}
                titles = {
                    "restored": "İTİRAZ KABUL — URL GERİ YÜKLENDİ",
                    "received": "İTİRAZ ALINDI — KUYRUKTA",
                    "needinfo": "EK BİLGİ İSTENDİ",
                    "rejected": "İTİRAZ REDDEDİLDİ",
                }
                icon = icons.get(new_status, "📋")
                title = titles.get(new_status, new_status.upper())
                tg(
                    f"{icon} <b>{title}</b> {icon}\n\n"
                    f"📌 <b>Kaynak:</b> Gmail (removals@google.com)\n"
                    f"📋 <b>Domain:</b> {domain}\n"
                    f"📝 <b>Ref:</b> {ref_id}\n"
                    f"🔗 <b>URL'ler:</b>\n{url_list}\n"
                    f"📅 <b>Tarih:</b> {entry.get('response_at', '')[:16]}"
                )

        # 2) Yeni DMCA mailleri isle + her biri icin Telegram bildirim
        processed_before = load_processed()

        process_emails(service)

        processed_after = load_processed()
        new_ids = processed_after - processed_before

        if new_ids:
            new_db2 = load_status_db()
            for ref_id, entry in new_db2.items():
                if entry.get("submitted_at", "")[:10] == datetime.now().strftime("%Y-%m-%d"):
                    if ref_id not in old_db:
                        domain = domain_from_url((entry.get("urls") or [""])[0])
                        urls = entry.get("urls", [])
                        url_list = "\n".join(f"  • {u}" for u in urls[:10])
                        form_ok = entry.get("status") == "pending"
                        tg(
                            "📩 <b>DMCA TESPİT — Gmail</b> 📩\n\n"
                            f"📌 <b>Kaynak:</b> Gmail (sc-noreply@google.com)\n"
                            f"📋 <b>Domain:</b> {domain}\n"
                            f"🔗 <b>Etkilenen URL'ler:</b>\n{url_list}\n"
                            f"📝 <b>Ref ID:</b> {ref_id}\n"
                            f"📅 <b>Tarih:</b> {entry.get('submitted_at', '')[:16]}\n\n"
                            f"{'✅ <b>İtiraz formu otomatik dolduruldu</b>' if form_ok else '⏳ <b>Manuel itiraz gerekli</b>'}"
                        )

        log.info("✅ Gmail kontrol tamamlandi.")
    except Exception as e:
        log.error(f"Gmail hatasi: {e}", exc_info=True)


# ══════════════════════════════════════════════════════════════════════════════
#  GSC TARAMA + TELEGRAM BILDIRIM
# ══════════════════════════════════════════════════════════════════════════════

def run_gsc_scan():
    log.info("🌐 GSC tarama basliyor...")
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import gsc

        old_dmca_lines = set()
        if os.path.exists(BotConfig.DMCA_URLS_FILE):
            with open(BotConfig.DMCA_URLS_FILE, encoding="utf-8") as f:
                old_dmca_lines = set(f.readlines())

        old_security_lines = set()
        if os.path.exists(BotConfig.SECURITY_FILE):
            with open(BotConfig.SECURITY_FILE, encoding="utf-8") as f:
                old_security_lines = set(f.readlines())

        gsc.main()

        # Yeni DMCA URL'leri tespit et
        if os.path.exists(BotConfig.DMCA_URLS_FILE):
            with open(BotConfig.DMCA_URLS_FILE, encoding="utf-8") as f:
                new_lines = set(f.readlines())
            added = new_lines - old_dmca_lines
            for line in added:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(" | ")
                if len(parts) >= 3:
                    domain, date, url = parts[0], parts[1], parts[2]
                    tg(
                        "🔔 <b>DMCA TESPİT — GSC Bildirimi</b> 🔔\n\n"
                        f"📌 <b>Kaynak:</b> Google Search Console\n"
                        f"📋 <b>Domain:</b> {domain}\n"
                        f"📅 <b>Bildirim Tarihi:</b> {date}\n"
                        f"🔗 <b>Etkilenen URL:</b> {url}\n\n"
                        f"⚡ <a href=\"https://support.google.com/legal/contact/lr_counternotice\">İtiraz Et</a>"
                    )

        # Yeni guvenlik sorunlari tespit et
        if os.path.exists(BotConfig.SECURITY_FILE):
            with open(BotConfig.SECURITY_FILE, encoding="utf-8") as f:
                new_sec = set(f.readlines())
            added_sec = new_sec - old_security_lines
            for line in added_sec:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(" | ", 1)
                if len(parts) == 2:
                    tg(
                        "🔴 <b>GÜVENLİK SORUNU — GSC</b> 🔴\n\n"
                        f"📌 <b>Kaynak:</b> Google Search Console\n"
                        f"📋 <b>Domain:</b> {parts[0]}\n"
                        f"⚠️ <b>Sorun:</b> {parts[1]}"
                    )

        log.info("✅ GSC tarama tamamlandi.")
    except Exception as e:
        log.error(f"GSC hatasi: {e}", exc_info=True)


# ══════════════════════════════════════════════════════════════════════════════
#  TRANSPARENCY REPORT (ERKEN UYARI)
# ══════════════════════════════════════════════════════════════════════════════

def run_transparency_check(driver):
    log.info("🔍 Transparency Report kontrol basliyor...")
    try:
        from transparency_checker import check_all_domains

        domains = load_domains()
        if not domains:
            log.warning("Domain listesi bos!")
            return

        new_dmcas = check_all_domains(driver, domains, BotConfig.TRACKER_FILE)

        for dmca in new_dmcas:
            diff = dmca["new_count"] - dmca["old_count"]
            tg(
                "🚨 <b>DMCA ERKEN UYARI — Transparency Report</b> 🚨\n\n"
                f"📌 <b>Kaynak:</b> Google Transparency Report\n"
                f"📋 <b>Domain:</b> {dmca['domain']}\n"
                f"👤 <b>Şikayetçi:</b> {dmca.get('reporter') or '?'}\n"
                f"📊 <b>Talep:</b> {dmca['old_count']} → <b>{dmca['new_count']}</b> (+{diff})\n"
                f"🔗 <a href=\"{dmca['link']}\">Transparency Report</a>\n\n"
                f"⏰ <b>Tahmini kaldırma: ~5-6 saat içinde</b>\n"
                f"⚡ <a href=\"https://support.google.com/legal/contact/lr_counternotice\">İtiraz Et</a>"
            )

        log.info(f"✅ Transparency kontrol tamamlandi. {len(new_dmcas)} yeni DMCA.")
    except Exception as e:
        log.error(f"Transparency hatasi: {e}", exc_info=True)


# ══════════════════════════════════════════════════════════════════════════════
#  TEST MESAJI
# ══════════════════════════════════════════════════════════════════════════════

def send_test_message():
    log.info("🧪 Test mesajı gönderiliyor...")
    domains = load_domains()
    ok = send_telegram(
        BotConfig.TELEGRAM_TOKEN,
        BotConfig.TELEGRAM_CHAT_ID,
        "🧪 <b>DMCA Monitor — Test Mesajı</b>\n\n"
        f"📅 <b>Tarih:</b> {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n"
        f"📋 <b>İzlenen Domain:</b> {len(domains)}\n"
        f"📬 Gmail kontrol: her {BotConfig.GMAIL_CHECK_MINUTES} dk\n"
        f"🌐 GSC tarama: her {BotConfig.GSC_CHECK_HOURS} saat\n\n"
        "✅ Telegram bağlantısı aktif!",
    )
    if ok:
        log.info("✅ Test mesajı başarıyla gönderildi.")
    else:
        log.error("❌ Test mesajı gönderilemedi! Token / Chat ID kontrol edin.")
    return ok


# ══════════════════════════════════════════════════════════════════════════════
#  GÜN SONU RAPORU (Gmail/GSC eşleştirme + güvenlik)
# ══════════════════════════════════════════════════════════════════════════════

def _collect_gmail_dmca() -> dict:
    """dmca_status.json → {domain: [{ref_id, urls, date, status}]}"""
    result = {}
    try:
        from dmca_bot import load_status_db
        for ref_id, entry in load_status_db().items():
            urls = list(dict.fromkeys(entry.get("urls", [])))
            if not urls:
                continue
            domain = domain_from_url(urls[0])
            if domain == "?":
                continue
            result.setdefault(domain, []).append({
                "ref_id": ref_id,
                "urls": urls,
                "date": (entry.get("submitted_at") or "")[:10],
                "status": entry.get("status", "?"),
            })
    except Exception as e:
        log.warning(f"Gmail verileri okunamadı: {e}")
    return result


def _collect_gsc_dmca() -> dict:
    """dmca_urls.txt → {domain: [{url, date}]}"""
    result = {}
    try:
        if os.path.exists(BotConfig.DMCA_URLS_FILE):
            seen = set()
            with open(BotConfig.DMCA_URLS_FILE, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split(" | ")
                    if len(parts) >= 3:
                        domain, url = parts[0].strip(), parts[2].strip()
                        if (domain, url) not in seen:
                            seen.add((domain, url))
                            result.setdefault(domain, []).append({
                                "url": url,
                                "date": parts[1].strip(),
                            })
    except Exception as e:
        log.warning(f"GSC verileri okunamadı: {e}")
    return result


def _collect_security() -> dict:
    """guvenlik_sorunlari.txt → {domain: [issue_text]}"""
    result = {}
    try:
        if os.path.exists(BotConfig.SECURITY_FILE):
            with open(BotConfig.SECURITY_FILE, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split(" | ", 1)
                    if len(parts) == 2:
                        result.setdefault(parts[0].strip(), []).append(parts[1].strip())
    except Exception as e:
        log.warning(f"Güvenlik verileri okunamadı: {e}")
    return result


def _truncate(text, limit=4000):
    if len(text) > limit:
        return text[: limit - 50] + "\n\n<i>... (kısaltıldı)</i>"
    return text


def send_daily_report():
    log.info("📊 Gün sonu raporu hazırlanıyor...")
    now_dt = datetime.now()
    date_str = now_dt.strftime("%d.%m.%Y")

    gmail_dmca = _collect_gmail_dmca()
    gsc_dmca = _collect_gsc_dmca()
    security = _collect_security()

    all_domains = set(gmail_dmca) | set(gsc_dmca)
    matched = sorted(d for d in all_domains if d in gmail_dmca and d in gsc_dmca)
    gmail_only = sorted(d for d in gmail_dmca if d not in gsc_dmca)
    gsc_only = sorted(d for d in gsc_dmca if d not in gmail_dmca)

    # ── İtiraz durum özeti ───────────────────────────────────────────────
    all_entries = {}
    for entries in gmail_dmca.values():
        for e in entries:
            all_entries[e["ref_id"]] = e
    restored = sum(1 for e in all_entries.values() if e["status"] == "restored")
    pending = sum(1 for e in all_entries.values() if e["status"] in ("pending", "received"))
    rejected = sum(1 for e in all_entries.values() if e["status"] in ("needinfo", "rejected"))

    # ── Rapor 1 — Ana gün sonu raporu (eşleşenler) ──────────────────────
    txt = f"📊 <b>GÜN SONU DMCA RAPORU — {date_str}</b>\n\n"
    txt += f"📬 Gmail DMCA: <b>{len(gmail_dmca)}</b> domain\n"
    txt += f"🌐 GSC DMCA: <b>{len(gsc_dmca)}</b> domain\n"
    txt += f"🔗 Eşleşen (her ikisinde): <b>{len(matched)}</b>\n"
    if gmail_only:
        txt += f"📬 Sadece Gmail: <b>{len(gmail_only)}</b>\n"
    if gsc_only:
        txt += f"🌐 Sadece GSC: <b>{len(gsc_only)}</b>\n"
    if security:
        txt += f"🔴 Güvenlik Sorunu: <b>{len(security)}</b> site\n"

    txt += f"\n<b>━━ İtiraz Durumu ━━</b>\n"
    txt += f"✅ Düzeltilen: <b>{restored}</b>\n"
    txt += f"⏳ Beklemede: <b>{pending}</b>\n"
    if rejected:
        txt += f"❌ Red/Ek Bilgi: <b>{rejected}</b>\n"

    if matched:
        txt += "\n<b>━━ 🔗 EŞLEŞEN DOMAİNLER (Gmail + GSC) ━━</b>\n"
        for d in matched[:15]:
            g_entries = gmail_dmca[d]
            g_statuses = ", ".join(sorted({e["status"] for e in g_entries}))
            g_refs = ", ".join(e["ref_id"][:15] for e in g_entries[:2])
            s_entries = gsc_dmca[d]
            merged_urls, seen_u = [], set()
            for e in g_entries:
                for u in e["urls"]:
                    if u not in seen_u:
                        seen_u.add(u); merged_urls.append(u)
            for e in s_entries:
                if e["url"] not in seen_u:
                    seen_u.add(e["url"]); merged_urls.append(e["url"])
            txt += (
                f"\n• <b>{d}</b>\n"
                f"  📬 Gmail: {len(g_entries)} itiraz ({g_statuses})\n"
                f"  🌐 GSC: {len(s_entries)} bildirim\n"
                f"  🔗 Toplam: {len(merged_urls)} tekil URL\n"
            )
            for u in merged_urls[:5]:
                txt += f"    → {u[:70]}\n"
            txt += f"  📝 Ref: {g_refs}\n"

    if not all_domains and not security:
        txt += "\n✅ <b>Bugün DMCA bildirimi veya güvenlik sorunu yok.</b>"

    tg(_truncate(txt))

    # ── Rapor 2 — Sadece Gmail (GSC'de yok) ─────────────────────────────
    if gmail_only:
        t2 = f"⚠️ <b>SADECE GMAİL'DE DMCA — {date_str}</b>\n"
        t2 += "<i>GSC'de bildirim olmayan domainler:</i>\n"
        for d in gmail_only[:20]:
            entries = gmail_dmca[d]
            statuses = ", ".join(sorted({e["status"] for e in entries}))
            refs = ", ".join(e["ref_id"][:20] for e in entries[:2])
            unique_urls, seen_u = [], set()
            for e in entries:
                for u in e["urls"]:
                    if u not in seen_u:
                        seen_u.add(u); unique_urls.append(u)
            t2 += f"\n• <b>{d}</b> — {statuses}\n"
            t2 += f"  📝 Ref: {refs}\n"
            for u in unique_urls[:3]:
                t2 += f"    {u[:70]}\n"
        tg(_truncate(t2))

    # ── Rapor 3 — Sadece GSC (Gmail'de yok) ─────────────────────────────
    if gsc_only:
        t3 = f"⚠️ <b>SADECE GSC'DE DMCA — {date_str}</b>\n"
        t3 += "<i>Gmail'e bildirim gelmemiş domainler:</i>\n"
        for d in gsc_only[:20]:
            entries = gsc_dmca[d]
            t3 += f"\n• <b>{d}</b> — {len(entries)} URL\n"
            for e in entries[:3]:
                t3 += f"  📅 {e['date']} → {e['url'][:70]}\n"
        tg(_truncate(t3))

    # ── Rapor 4 — Güvenlik sorunları ────────────────────────────────────
    if security:
        t4 = f"🔴 <b>GÜVENLİK SORUNLARI — {date_str}</b>\n\n"
        for d, issues in sorted(security.items()):
            t4 += f"• <b>{d}</b>\n"
            for issue in issues:
                t4 += f"  ⚠️ {issue}\n"
        tg(_truncate(t4))

    log.info("✅ Gün sonu raporu gönderildi.")


# ══════════════════════════════════════════════════════════════════════════════
#  YARDIMCI
# ══════════════════════════════════════════════════════════════════════════════

def load_domains() -> list:
    if os.path.exists(BotConfig.DOMAINS_CACHE):
        with open(BotConfig.DOMAINS_CACHE, encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]
    return []


def create_monitor_driver():
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from webdriver_manager.chrome import ChromeDriverManager

    profile_dir = BotConfig.CHROME_PROFILE_PATH
    os.makedirs(profile_dir, exist_ok=True)

    opts = Options()
    opts.add_argument(f"--user-data-dir={profile_dir}")
    opts.add_argument("--profile-directory=Default")
    opts.add_argument("--window-size=1400,900")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-extensions-except=")
    opts.add_argument("--remote-debugging-port=0")
    if BotConfig.HEADLESS_BROWSER:
        opts.add_argument("--headless=new")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)

    svc = Service(ChromeDriverManager().install())
    drv = webdriver.Chrome(service=svc, options=opts)
    drv.execute_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
    return drv


def clean_chrome_locks():
    for f in ["SingletonLock", "SingletonSocket", "SingletonCookie"]:
        try:
            os.remove(os.path.join(BotConfig.CHROME_PROFILE_PATH, f))
        except OSError:
            pass


# ══════════════════════════════════════════════════════════════════════════════
#  ANA DONGU
# ══════════════════════════════════════════════════════════════════════════════

def run_daemon():
    log.info("=" * 60)
    log.info("  DMCA BIRLESIK MONITOR BASLATILDI")
    log.info("=" * 60)

    tg(
        "🤖 <b>DMCA Monitor başlatıldı</b>\n\n"
        f"📋 {len(load_domains())} domain izleniyor\n"
        f"📬 Gmail kontrol: her {BotConfig.GMAIL_CHECK_MINUTES} dk\n"
        f"🔍 Transparency: her {BotConfig.TRANSPARENCY_CHECK_MINUTES} dk\n"
        f"🌐 GSC tarama: her {BotConfig.GSC_CHECK_HOURS} saat"
    )

    last_gmail = datetime.min
    last_transparency = datetime.min
    last_gsc = datetime.min
    daily_report_sent_today = False
    driver = None

    while True:
        now = datetime.now()

        # Gmail kontrolu
        if now - last_gmail >= timedelta(minutes=BotConfig.GMAIL_CHECK_MINUTES):
            run_gmail_check()
            last_gmail = now

        # Transparency Report kontrolu
        if now - last_transparency >= timedelta(minutes=BotConfig.TRANSPARENCY_CHECK_MINUTES):
            try:
                if not driver:
                    clean_chrome_locks()
                    driver = create_monitor_driver()
                run_transparency_check(driver)
            except Exception as e:
                log.error(f"Transparency driver hatasi: {e}")
                try:
                    driver.quit()
                except Exception:
                    pass
                driver = None
            last_transparency = now

        # GSC tarama
        if now - last_gsc >= timedelta(hours=BotConfig.GSC_CHECK_HOURS):
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass
                driver = None
            run_gsc_scan()
            clean_chrome_locks()
            last_gsc = now

        # Gunluk rapor — her gun 00:01'de
        if now.hour == 0 and now.minute < 5 and not daily_report_sent_today:
            send_daily_report()
            daily_report_sent_today = True
        if now.hour == 1:
            daily_report_sent_today = False

        time.sleep(60)


def run_once():
    log.info("Tek seferlik tarama basliyor...")
    tg("🔄 <b>Tek seferlik tarama başlatıldı</b>\n📬 Gmail + 🌐 GSC + 🔍 Transparency")
    run_gmail_check()
    clean_chrome_locks()
    driver = create_monitor_driver()
    try:
        run_transparency_check(driver)
    finally:
        try:
            driver.quit()
        except Exception:
            pass
    clean_chrome_locks()
    run_gsc_scan()
    tg("✅ <b>Tek seferlik tarama tamamlandı</b>")
    log.info("Tek seferlik tarama tamamlandi.")


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    parser = argparse.ArgumentParser(description="DMCA Birlesik Monitor")
    parser.add_argument("--once", action="store_true", help="Tek seferlik tara")
    parser.add_argument("--gmail", action="store_true", help="Sadece Gmail kontrol")
    parser.add_argument("--gsc", action="store_true", help="Sadece GSC tara")
    parser.add_argument("--transparency", action="store_true", help="Sadece Transparency kontrol")
    parser.add_argument("--status", action="store_true", help="Itiraz durum raporu")
    parser.add_argument("--test", action="store_true", help="Telegram test mesaji gonder")
    parser.add_argument("--report", action="store_true", help="Gun sonu raporu gonder")
    args = parser.parse_args()

    if args.test:
        send_test_message()
    elif args.report:
        send_daily_report()
    elif args.status:
        from dmca_bot import get_gmail_service, check_removal_responses, print_status_report
        svc = get_gmail_service()
        check_removal_responses(svc)
        print_status_report()
        send_daily_report()
    elif args.gmail:
        run_gmail_check()
    elif args.gsc:
        run_gsc_scan()
    elif args.transparency:
        clean_chrome_locks()
        drv = create_monitor_driver()
        try:
            run_transparency_check(drv)
        finally:
            drv.quit()
    elif args.once:
        run_once()
    else:
        run_daemon()
