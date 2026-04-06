"""Telegram bildirim modulu — 4 tip DMCA bildirimi gonderir."""

import json
import logging

log = logging.getLogger("dmca.telegram")


def send_telegram(token: str, chat_id: str, text: str, parse_mode: str = "HTML") -> bool:
    if not token or not chat_id:
        return False
    try:
        import requests
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        return resp.status_code == 200
    except Exception as e:
        log.warning(f"Telegram gonderim hatasi: {e}")
        return False


def notify_dmca_early_warning(token, chat_id, domain, reporter, new_count, old_count, tr_link, lumen_link=None):
    """Transparency Report'tan yeni DMCA tespit edildiginde."""
    text = (
        "🚨 <b>DMCA ERKEN UYARI</b> 🚨\n\n"
        f"📋 <b>Domain:</b> {domain}\n"
        f"👤 <b>Şikayetçi:</b> {reporter or '?'}\n"
        f"📊 <b>Talep:</b> {old_count} → <b>{new_count}</b> (+{new_count - old_count})\n"
        f"🔗 <a href=\"{tr_link}\">Transparency Report</a>\n"
    )
    if lumen_link:
        text += f"🔗 <a href=\"{lumen_link}\">Lumen Database</a>\n"
    text += (
        "\n⏰ <b>Tahmini kaldırma: ~5-6 saat içinde</b>\n"
        "⚡ <a href=\"https://support.google.com/legal/contact/lr_counternotice\">İtiraz Et</a>"
    )
    return send_telegram(token, chat_id, text)


def notify_dmca_gmail(token, chat_id, domain, affected_urls, ref_id, date, form_filled=False):
    """Gmail'den DMCA maili tespit edildiginde."""
    url_list = "\n".join(f"  • {u}" for u in affected_urls[:10])
    status = "✅ Counter-notice formu dolduruldu" if form_filled else "⏳ Manuel itiraz gerekli"
    text = (
        "📩 <b>DMCA MAİL TESPİT</b> 📩\n\n"
        f"📋 <b>Domain:</b> {domain or '?'}\n"
        f"📧 <b>Gönderen:</b> sc-noreply@google.com\n"
        f"🔗 <b>Etkilenen URL'ler:</b>\n{url_list}\n"
        f"📅 <b>Tarih:</b> {date}\n"
        f"📝 <b>Ref ID:</b> {ref_id or '-'}\n\n"
        f"{status}"
    )
    return send_telegram(token, chat_id, text)


def notify_ranking_drop(token, chat_id, domain, keyword, old_pos, new_pos, affected_url, reporter=None, date=None):
    """Anahtar kelimede siralama dusus tespit edildiginde."""
    old = f"{old_pos}. sırada" if old_pos else "?"
    new = "YOK" if not new_pos else f"{new_pos}. sırada"
    text = (
        "📉 <b>SIRALAMADAN KALDIRILDI</b> 📉\n\n"
        f"🌐 <b>Domain:</b> {domain}\n"
        f"🔑 <b>Anahtar Kelime:</b> {keyword}\n"
        f"📊 <b>Önceki:</b> {old} → <b>Şimdi:</b> {new}\n"
    )
    if reporter:
        text += f"👤 <b>Şikayetçi:</b> {reporter}\n"
    if date:
        text += f"📅 <b>DMCA Tarihi:</b> {date}\n"
    if affected_url:
        text += f"🔗 <b>Etkilenen:</b> {affected_url}\n"
    text += "\n⚠️ DMCA nedeniyle sıralamadan kaldırıldı"
    return send_telegram(token, chat_id, text)


def notify_appeal_result(token, chat_id, domain, ref_id, urls, result_type, date=None):
    """Itiraz sonucu (restored/rejected/needinfo)."""
    icons = {"restored": "✅", "received": "📨", "needinfo": "❓", "rejected": "❌"}
    titles = {"restored": "İTİRAZ KABUL EDİLDİ", "received": "İTİRAZ ALINDI", "needinfo": "EK BİLGİ GEREKLİ", "rejected": "İTİRAZ REDDEDİLDİ"}
    icon = icons.get(result_type, "📋")
    title = titles.get(result_type, "İTİRAZ DURUMU")
    url_list = "\n".join(f"  • {u}" for u in (urls or [])[:5])
    text = (
        f"{icon} <b>{title}</b> {icon}\n\n"
        f"📋 <b>Domain:</b> {domain or '?'}\n"
        f"📝 <b>Ref:</b> {ref_id or '-'}\n"
        f"🔗 <b>URL'ler:</b>\n{url_list}\n"
    )
    if date:
        text += f"📅 <b>Tarih:</b> {date}\n"
    return send_telegram(token, chat_id, text)


def notify_security_issue(token, chat_id, domain, issue_text):
    """GSC guvenlik sorunu tespit edildiginde."""
    text = (
        "🔴 <b>GÜVENLİK SORUNU</b> 🔴\n\n"
        f"📋 <b>Domain:</b> {domain}\n"
        f"⚠️ <b>Sorun:</b> {issue_text}\n\n"
        "🔗 <a href=\"https://search.google.com/search-console\">GSC'de Kontrol Et</a>"
    )
    return send_telegram(token, chat_id, text)
