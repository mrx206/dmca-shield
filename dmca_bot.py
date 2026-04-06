""" DMCA Counter-Notice Bot v2 — FINAL Gmail'den gelen Google Counter Notice formlarını Selenium ile otomatik doldurur. """

import os
import base64
import json
import re
import time
import logging
from datetime import datetime

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.common.exceptions import TimeoutException, NoSuchElementException

from config import BotConfig

import urllib.request
import urllib.parse

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("dmca_bot.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
PROCESSED_LOG = "processed_emails.json"
FAILED_LOG    = "failed_emails.json"
STATUS_DB     = "dmca_status.json"
RESTORED_TXT  = "restored_urls.txt"
PENDING_TXT   = "pending_urls.txt"
NEEDINFO_TXT  = "needinfo_urls.txt"


# ── Gmail Auth ────────────────────────────────────────────────────────────────

def get_gmail_service():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            log.info("Token yenileniyor...")
            creds.refresh(Request())
        else:
            log.info("Tarayıcı açılıyor, Gmail hesabınıza giriş yapın...")
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())

    return build("gmail", "v1", credentials=creds)


# ── Email Helpers ─────────────────────────────────────────────────────────────

def load_processed() -> set:
    ids = set()
    if os.path.exists(PROCESSED_LOG):
        try:
            with open(PROCESSED_LOG, "r") as f:
                ids = set(json.load(f))
        except Exception:
            pass
    return ids


def save_processed(ids: set):
    with open(PROCESSED_LOG, "w") as f:
        json.dump(list(ids), f)


def load_failed() -> dict:
    if os.path.exists(FAILED_LOG):
        try:
            with open(FAILED_LOG, "r") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {i: 0 for i in data}
        except Exception:
            pass
    return {}


def save_failed(failed: dict):
    with open(FAILED_LOG, "w") as f:
        json.dump(failed, f)


# ── Status DB ─────────────────────────────────────────────────────────────────

def load_status_db() -> dict:
    if os.path.exists(STATUS_DB):
        try:
            with open(STATUS_DB, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_status_db(db: dict):
    with open(STATUS_DB, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def record_submission(ref_id: str, urls: list, form_url: str):
    db = load_status_db()
    db[ref_id] = {
        "urls": urls, "form_url": form_url, "request_id": "",
        "submitted_at": datetime.now().isoformat(),
        "status": "pending", "response_at": None,
        "response_type": None, "response_detail": None,
    }
    save_status_db(db)


# ── Backend API Bildirimi ─────────────────────────────────────────────────────

def _notify_backend(ref_id: str, affected_urls: list, submitted_at: str = "", notify_type: str = "complaint"):
    """Her etkilenen URL için backend API'ye GET isteği at."""
    if not affected_urls:
        log.warning("   ⚠️  Backend bildirim: URL listesi boş, atlandı.")
        return

    date_str = submitted_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for url in affected_urls:
        try:
            params = urllib.parse.urlencode({
                "type":         notify_type,
                "url":          url,
                "complaint_id": ref_id,
                "date":         date_str,
            })
            full_url = f"https://backend-api.zebmaster.com/dmca-counter.php?{params}"

            req = urllib.request.Request(full_url, method="GET")
            req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36")
            req.add_header("Accept", "application/json, text/plain, */*")
            req.add_header("Referer", "https://zebmaster.com/")
            with urllib.request.urlopen(req, timeout=15) as resp:
                status = resp.status
                body   = resp.read().decode("utf-8", errors="ignore")[:200]
                log.info(f"   📡 Backend [{notify_type}] [{status}] → {url} | {body}")

        except Exception as e:
            log.warning(f"   ⚠️  Backend bildirim hatası [{url}]: {e}")


# ── GitHub Gist Yayınlama ──────────────────────────────────────────────────────

GIST_META_FILE = "gist_meta.json"

def _load_gist_meta() -> dict:
    if os.path.exists(GIST_META_FILE):
        try:
            return json.load(open(GIST_META_FILE))
        except Exception:
            pass
    return {}


def _save_gist_meta(meta: dict):
    json.dump(meta, open(GIST_META_FILE, "w"), indent=2)


def _gist_publish_all(reports: dict) -> dict:
    token = getattr(BotConfig, "GITHUB_TOKEN", "")
    if not token:
        log.warning("   ⚠️  GITHUB_TOKEN ayarlanmamış — config.py'e ekleyin")
        return {}

    import json as _json

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
    }

    filenames = {
        "restored": "01_restored_urls.txt",
        "pending":  "02_pending_urls.txt",
        "needinfo": "03_needinfo_urls.txt",
    }

    files_payload = {}
    for key, txt in reports.items():
        fname = filenames.get(key, f"{key}.txt")
        files_payload[fname] = {"content": txt if txt.strip() else f"# {key} — henüz kayıt yok\n"}

    meta = _load_gist_meta()
    gist_id = meta.get("gist_id")

    try:
        if gist_id:
            payload = _json.dumps({"files": files_payload}).encode()
            req = urllib.request.Request(
                f"https://api.github.com/gists/{gist_id}",
                data=payload, method="PATCH"
            )
            for k, v in headers.items():
                req.add_header(k, v)
            resp = urllib.request.urlopen(req, timeout=20)
            data = _json.loads(resp.read().decode())
            log.info(f"   ✅ Gist güncellendi: {gist_id}")
        else:
            payload = _json.dumps({
                "description": "DMCA Counter-Notice Durum Raporu",
                "public": False,
                "files": files_payload,
            }).encode()
            req = urllib.request.Request(
                "https://api.github.com/gists",
                data=payload, method="POST"
            )
            for k, v in headers.items():
                req.add_header(k, v)
            resp = urllib.request.urlopen(req, timeout=20)
            data = _json.loads(resp.read().decode())
            gist_id = data["id"]
            log.info(f"   ✅ Gist oluşturuldu: {gist_id}")

        user = data.get("owner", {}).get("login", "")
        result = {"gist_id": gist_id, "user": user, "urls": {}}
        for key, fname in filenames.items():
            result["urls"][key] = f"https://gist.githubusercontent.com/{user}/{gist_id}/raw/{fname}"

        _save_gist_meta(result)
        return result

    except Exception as e:
        log.warning(f"   ⚠️  Gist hata: {e}")
        return {}


def _rentry_publish(title: str, content: str, edit_code: str = "") -> dict:
    return {"ok": False}


def _paste_publish(content: str, existing_url: str = "") -> dict:
    return {"ok": False}


def _save_rentry_meta(key: str, meta: dict):
    path = "rentry_meta.json"
    data = {}
    if os.path.exists(path):
        try:
            data = json.load(open(path))
        except Exception:
            pass
    data[key] = meta
    json.dump(data, open(path, "w"))


def _load_rentry_meta(key: str) -> dict:
    path = "rentry_meta.json"
    if os.path.exists(path):
        try:
            return json.load(open(path)).get(key, {})
        except Exception:
            pass
    return {}


def export_reports(db: dict):
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    restored = {k: v for k, v in db.items() if v["status"] == "restored"}
    pending  = {k: v for k, v in db.items() if v["status"] in ("pending", "received")}
    needinfo = {k: v for k, v in db.items() if v["status"] in ("rejected", "needinfo", "unknown")}

    def make_txt(title, items, mode="restored"):
        lines = [f"# {title}", f"# Güncelleme: {now_str}", f"# Toplam: {len(items)}", ""]
        now_dt = datetime.now()
        for ref, v in sorted(items.items(), key=lambda x: x[1].get("submitted_at",""), reverse=True):
            req_id = v.get("request_id") or ref
            lines.append(f"[{req_id}]")
            for u in v.get("urls", []):
                lines.append(f"  URL: {u}")
            sub_at = (v.get("submitted_at") or "")[:16].replace("T"," ")
            lines.append(f"  Gönderildi: {sub_at}")
            if mode == "restored":
                resp_at = (v.get("response_at") or "")[:16].replace("T"," ")
                lines.append(f"  Geri Açıldı: {resp_at}")
            elif mode == "pending":
                try:
                    delta = now_dt - datetime.fromisoformat(v["submitted_at"])
                    wait = f"{int(delta.total_seconds()//3600)}sa {int((delta.total_seconds()%3600)//60)}dk"
                    lines.append(f"  Bekleme: {wait}")
                except Exception:
                    pass
            elif mode == "needinfo":
                lines.append(f"  Yanıt: {(v.get('response_detail') or '')[:80]}")
            lines.append("")
        return "\n".join(lines)

    txt_r = make_txt("DMCA İtiraz — Geri Yüklenen URL'ler", restored, "restored")
    txt_p = make_txt("DMCA İtiraz — Beklemede Olan URL'ler", pending, "pending")
    txt_n = make_txt("DMCA İtiraz — Ek Bilgi Gerektiren URL'ler", needinfo, "needinfo")

    for path, txt in [(RESTORED_TXT, txt_r), (PENDING_TXT, txt_p), (NEEDINFO_TXT, txt_n)]:
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)

    log.info(f"   📄 TXT: {RESTORED_TXT}, {PENDING_TXT}, {NEEDINFO_TXT}")

    gist_result = _gist_publish_all({"restored": txt_r, "pending": txt_p, "needinfo": txt_n})
    links = {}
    if gist_result.get("urls"):
        labels = {"restored": "Geri Yüklendi", "pending": "Beklemede", "needinfo": "Ek Bilgi"}
        for key, url in gist_result["urls"].items():
            label = labels.get(key, key)
            links[label] = url
            log.info(f"   🌐 Gist [{label}]: {url}")
    return links


def _reply_with_address(service, msg_id: str, subject: str, thread_id: str,
                         to_email: str = "removals@google.com") -> bool:
    import email as _email_lib
    from email.mime.text import MIMEText

    reply_body = (
        f"Hello,\n\n"
        f"Thank you for your email. Please find the requested information below:\n\n"
        f"Full Name  : {BotConfig.FULL_NAME}\n"
        f"Title      : {BotConfig.TITLE}\n"
        f"Company    : {BotConfig.COMPANY}\n"
        f"Address    : {BotConfig.ADDRESS}\n"
        f"Phone      : {BotConfig.PHONE}\n"
        f"Email      : {BotConfig.EMAIL}\n\n"
        f"Please let me know if you need any additional information.\n\n"
        f"Regards,\n"
        f"{BotConfig.FULL_NAME}"
    )

    try:
        reply_subject = subject if subject.startswith("Re:") else f"Re: {subject}"

        msg = MIMEText(reply_body, "plain", "utf-8")
        msg["To"]      = to_email
        msg["From"]    = BotConfig.EMAIL
        msg["Subject"] = reply_subject
        msg["In-Reply-To"] = msg_id
        msg["References"]  = msg_id

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        service.users().messages().send(
            userId="me",
            body={"raw": raw, "threadId": thread_id}
        ).execute()

        log.info(f"   📤 Adres bilgisi gönderildi → {to_email} | Konu: {reply_subject[:50]}")
        return True

    except Exception as e:
        log.warning(f"   ⚠️  Mail gönderilemedi: {e}")
        return False


def check_removal_responses(service):
    REMOVAL_SENDER = "removals@google.com"
    processed = load_processed()
    db = load_status_db()
    updated = 0

    try:
        all_msgs = []
        page_token = None
        while True:
            kwargs = dict(userId="me", q=f"from:{REMOVAL_SENDER}", maxResults=100)
            if page_token:
                kwargs["pageToken"] = page_token
            results = service.users().messages().list(**kwargs).execute()
            all_msgs.extend(results.get("messages", []))
            page_token = results.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        log.warning(f"removals@ sorgusu başarısız: {e}")
        return

    for ref in all_msgs:
        msg_id = ref["id"]
        if msg_id in processed:
            continue
        try:
            msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
        except Exception:
            continue

        headers = msg["payload"].get("headers", [])
        subject = get_header(headers, "Subject")
        plain, html = decode_body_parts(msg["payload"])
        body = plain + " " + html
        body_lower = body.lower()

        req_id_match = re.search(r"\[([\d]{1,3}-[\d]{10,16})\]", subject)
        request_id = req_id_match.group(1) if req_id_match else ""
        urls_in_body = extract_affected_urls(body)

        if any(k in body_lower for k in [
            "restored access", "restored globally", "access globally",
            "we restored", "restored the content", "reinstated",
            "restored access globally", "we've had another look"
        ]):
            resp_type = "restored"
        elif any(k in body_lower for k in [
            "we have received", "in our queue", "received your request",
            "message is in our queue", "thanks for reaching out"
        ]) and "restored" not in body_lower and "need" not in body_lower:
            resp_type = "received"
        elif any(k in body_lower for k in [
            "additional information", "more information", "clarification",
            "need the following", "following information", "please reply",
            "we need", "provide us with", "missing information",
            "complete street address", "your address"
        ]):
            resp_type = "needinfo"
        elif any(k in body_lower for k in [
            "invalid", "rejected", "cannot process", "unable to process",
            "does not meet", "not eligible"
        ]):
            resp_type = "rejected"
        else:
            resp_type = "unknown"

        log.info(f"   📨 removals@ [{request_id or 'no-id'}] → {resp_type} | {subject[:50]}")

        matched_refs = []
        if request_id:
            for rid, entry in db.items():
                if entry.get("request_id") == request_id:
                    matched_refs.append(rid)
        if not matched_refs:
            for rid, entry in db.items():
                entry_urls = [u.lower().rstrip("/") for u in entry.get("urls", [])]
                for url in urls_in_body:
                    if url.lower().rstrip("/") in entry_urls:
                        matched_refs.append(rid)
                        break

        if matched_refs:
            for rid in matched_refs:
                db[rid]["status"] = resp_type
                db[rid]["response_at"] = datetime.now().isoformat()
                db[rid]["response_type"] = resp_type
                db[rid]["response_detail"] = subject
                if request_id and not db[rid].get("request_id"):
                    db[rid]["request_id"] = request_id
                updated += 1
            label = {"restored":"DMCA-Restored","received":"DMCA-Received","needinfo":"DMCA-NeedInfo","rejected":"DMCA-Rejected"}.get(resp_type,"DMCA-Response")
            add_gmail_label(service, msg_id, label)
            log.info(f"   ✅ {len(matched_refs)} eşleşme güncellendi → {resp_type}")

            # ── Restored bildirimi ────────────────────────────────────────
            if resp_type == "restored":
                notify_urls = urls_in_body or [u for rid in matched_refs for u in db[rid].get("urls", [])]
                _notify_backend(
                    ref_id=request_id or msg_id,
                    affected_urls=notify_urls,
                    submitted_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    notify_type="restored",
                )
            # ── Telegram bildirimi (sadece URL varsa) ─────────────────────
            try:
                from config import BotConfig as _cfg
                from telegram_notify import send_telegram as _tg
                _all_urls = urls_in_body or [u for rid in matched_refs for u in db[rid].get("urls", [])]
                if _all_urls:
                    _domain = ""
                    for _u in _all_urls:
                        try:
                            from urllib.parse import urlparse as _up
                            _domain = _up(_u).netloc.replace("www.", "")
                            break
                        except Exception:
                            pass
                    _url_list = "\n".join(f"  • {u}" for u in _all_urls[:5])
                    _icons = {"restored": "✅", "received": "📨", "needinfo": "❓", "rejected": "❌"}
                    _titles = {"restored": "URL GERİ YÜKLENDİ", "received": "İTİRAZ ALINDI", "needinfo": "EK BİLGİ İSTENDİ", "rejected": "İTİRAZ REDDEDİLDİ"}
                    _ic = _icons.get(resp_type, "📋")
                    _ti = _titles.get(resp_type, resp_type.upper())
                    _tg(_cfg.TELEGRAM_TOKEN, _cfg.TELEGRAM_CHAT_ID,
                        f"{_ic} <b>{_ti}</b> {_ic}\n\n"
                        f"📌 <b>Kaynak:</b> Gmail (removals@google.com)\n"
                        f"📋 <b>Domain:</b> {_domain}\n"
                        f"📝 <b>Ref:</b> {request_id or '-'}\n"
                        f"🔗 <b>URL'ler:</b>\n{_url_list}\n"
                        f"📅 <b>Tarih:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}")
            except Exception:
                pass
            # ──────────────────────────────────────────────────────────────

            if resp_type == "needinfo":
                thread_id = msg.get("threadId", msg_id)
                _reply_with_address(service, msg_id, subject, thread_id)
        else:
            if request_id or urls_in_body:
                rec_id = request_id or f"auto-{msg_id[:8]}"
                db[rec_id] = {
                    "urls": urls_in_body,
                    "form_url": "",
                    "request_id": request_id,
                    "submitted_at": datetime.now().isoformat(),
                    "status": resp_type,
                    "response_at": datetime.now().isoformat(),
                    "response_type": resp_type,
                    "response_detail": subject,
                }
                updated += 1
                label = {"restored":"DMCA-Restored","received":"DMCA-Received","needinfo":"DMCA-NeedInfo","rejected":"DMCA-Rejected"}.get(resp_type,"DMCA-Response")
                add_gmail_label(service, msg_id, label)
                log.info(f"   ➕ Yeni kayıt oluşturuldu: {rec_id} → {resp_type} | {urls_in_body}")

                # ── Restored bildirimi (yeni kayıt) ──────────────────────
                if resp_type == "restored":
                    _notify_backend(
                        ref_id=request_id or msg_id,
                        affected_urls=urls_in_body,
                        submitted_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        notify_type="restored",
                    )
                # ─────────────────────────────────────────────────────────

                if resp_type == "needinfo":
                    thread_id = msg.get("threadId", msg_id)
                    _reply_with_address(service, msg_id, subject, thread_id)
            else:
                log.info(f"   ⚠️  Eşleşme yok, ID/URL bulunamadı: {subject[:50]}")

        processed.add(msg_id)
        save_processed(processed)

    if updated:
        save_status_db(db)
        log.info(f"   📊 {updated} itiraz durumu güncellendi")

    db = load_status_db()
    if db:
        export_reports(db)


def print_status_report():
    db = load_status_db()
    if not db:
        print("\n📋 Henüz kayıtlı itiraz yok.\n")
        return

    restored = {k: v for k, v in db.items() if v["status"] == "restored"}
    received = {k: v for k, v in db.items() if v["status"] == "received"}
    pending  = {k: v for k, v in db.items() if v["status"] == "pending"}
    needinfo = {k: v for k, v in db.items() if v["status"] in ("needinfo","rejected","unknown")}

    print(f"\n{'═'*70}")
    print(f"  📊 DMCA İTİRAZ DURUM RAPORU  —  {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    print(f"{'═'*70}")
    print(f"  ✅ Geri Yüklendi        : {len(restored):>4}")
    print(f"  📨 Alındı/Kuyrukta     : {len(received):>4}")
    print(f"  ⏳ Beklemede           : {len(pending):>4}")
    print(f"  ❓ Ek Bilgi/Reddedildi : {len(needinfo):>4}")
    print(f"  📑 TOPLAM              : {len(db):>4}")
    print(f"{'─'*70}")

    if restored:
        print(f"\n✅ GERİ YÜKLENDİ ({len(restored)}):")
        for ref, v in sorted(restored.items(), key=lambda x: x[1].get("response_at",""), reverse=True):
            req_id = v.get("request_id") or ref
            print(f"   [{req_id}] {', '.join(v.get('urls',[]))}")
            print(f"      Gönderildi: {(v.get('submitted_at',''))[:16].replace('T',' ')}  |  Geri Açıldı: {(v.get('response_at',''))[:16].replace('T',' ')}")

    if pending or received:
        both = {**pending, **received}
        print(f"\n⏳ BEKLEMEDE ({len(both)}):")
        now_dt = datetime.now()
        for ref, v in sorted(both.items(), key=lambda x: x[1].get("submitted_at",""), reverse=True):
            req_id = v.get("request_id") or ref
            try:
                delta = now_dt - datetime.fromisoformat(v["submitted_at"])
                wait = f"{int(delta.total_seconds()//3600)}sa {int((delta.total_seconds()%3600)//60)}dk"
            except Exception:
                wait = "?"
            print(f"   [{req_id}] {', '.join(v.get('urls',[]))} ({wait} önce)")

    if needinfo:
        print(f"\n❓ EK BİLGİ/REDDEDİLEN ({len(needinfo)}):")
        for ref, v in sorted(needinfo.items(), key=lambda x: x[1].get("response_at",""), reverse=True):
            print(f"   [{v.get('request_id') or ref}] {', '.join(v.get('urls',[]))}")

    print(f"\n{'─'*70}")
    gist_meta = _load_gist_meta()
    if gist_meta.get("urls"):
        labels = {"restored": "Geri Yüklendi", "pending": "Beklemede", "needinfo": "Ek Bilgi"}
        for key, url in gist_meta["urls"].items():
            print(f"  🌐 Gist [{labels.get(key, key)}]: {url}")
    print(f"{'═'*70}\n")

    export_reports(db)


# ── Email Body ─────────────────────────────────────────────────────────────────

def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")


def decode_body_parts(payload) -> tuple:
    parts = []
    def collect(p):
        if "parts" in p:
            for sub in p["parts"]:
                collect(sub)
        else:
            parts.append(p)
    collect(payload)
    plain = html = ""
    for part in parts:
        data = part["body"].get("data", "")
        if not data:
            continue
        if part.get("mimeType") == "text/plain" and not plain:
            plain = _b64(data)
        elif part.get("mimeType") == "text/html" and not html:
            html = _b64(data)
    if not plain and not html:
        data = payload.get("body", {}).get("data", "")
        if data:
            plain = _b64(data)
    return plain, html


def decode_body(payload) -> str:
    plain, html = decode_body_parts(payload)
    return plain or html


def get_header(headers: list, name: str) -> str:
    for h in headers:
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def is_dmca_email(subject: str, body: str) -> bool:
    keywords = ["copyright","dmca","infringement","takedown","copyright-related",
                "counter notice","counter_notice","reportcontent.google.com","lumen"]
    combined = (subject + " " + body).lower()
    return any(kw in combined for kw in keywords)


def _clean_encoding(text: str) -> str:
    text = text.replace("&amp;","&").replace("=3D","=").replace("&#43;","+")
    text = re.sub(r"=\r?\n","",text)
    return text


def extract_counter_notice_url(plain: str, html: str = "") -> str:
    for body in [plain, html]:
        if not body:
            continue
        clean = _clean_encoding(body)
        m = re.search(r"https://reportcontent\.google\.com/forms/counter_notice\?[^\s\"'<>\]]+", clean)
        if m:
            url = m.group(0).rstrip(".")
            log.info(f"   SUCCESS Form URL (direkt): {url[:90]}")
            return url
    if html:
        clean_html = _clean_encoding(html)
        hrefs = re.findall(r'href=["\'](https?://[^"\' ]+)["\']', clean_html, re.IGNORECASE)
        for href in hrefs:
            if any(k in href.lower() for k in ["counter_notice","counter-notice","appeal","reinstate"]):
                url = href.rstrip(".")
                log.info(f"   SUCCESS Form URL (HTML href): {url[:90]}")
                return url
    combined = plain + " " + html
    ref_id = extract_reference_id(combined)
    if ref_id:
        url = f"https://reportcontent.google.com/forms/counter_notice?token={ref_id}&hl=en"
        log.info(f"   SUCCESS Form URL (ref ID): {url}")
        return url
    log.warning("   WARNING Form URL hicbir yontemle bulunamadi.")
    return ""


def _is_valid_url(url: str) -> bool:
    """URL'in gecerli bir domain icerip icermedigini kontrol et."""
    try:
        from urllib.parse import urlparse
        p = urlparse(url)
        host = p.netloc or ""
        return bool(host) and "." in host and len(host) > 4
    except Exception:
        return False


def extract_affected_urls(body: str) -> list:
    SKIP_DOMAINS = ["google.com","googleapis.com","googleusercontent.com","gstatic.com",
                    "lumendatabase.org","chillingeffects.org","goo.gl","g.co","c.gle",
                    "reportcontent","support.google","policies.google","accounts.google",
                    "fonts.google","ssl.gstatic"]
    def is_skip(url):
        return any(d in url.lower() for d in SKIP_DOMAINS)
    urls = []
    section_match = re.search(r"Here are the affected URL[s]?[^\n]*\n(.*?)(?=\n\s*\n|\Z|Need more help|Details of Original)", body, re.IGNORECASE|re.DOTALL)
    if section_match:
        for u in re.findall(r"https?://[^\s\"'<>\]]+", section_match.group(1)):
            u = u.rstrip(".,)")
            if not is_skip(u) and _is_valid_url(u):
                urls.append(u)
    if not urls:
        owner_match = re.search(r"To the owner of (https?://[^\s,<>\"']+)", body)
        if owner_match:
            u = owner_match.group(1).rstrip(".,)")
            if not is_skip(u) and _is_valid_url(u):
                urls.append(u)
    if not urls:
        for u in re.findall(r"https?://[^\s\"'<>\]]+", body):
            u = u.rstrip(".,)")
            if not is_skip(u) and len(u) < 150 and _is_valid_url(u):
                urls.append(u)
    seen, unique = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            unique.append(u)
    return unique


def extract_reference_id(body: str) -> str:
    match = re.search(r"\b(\d{1,3}-\d{10,16}-\d{7,15})\b", body)
    return match.group(1) if match else ""


# ── Selenium ──────────────────────────────────────────────────────────────────

def _kill_chrome():
    import subprocess, sys
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill","/F","/IM","chrome.exe"], capture_output=True, timeout=5)
        else:
            subprocess.run(["pkill","-f","chrome"], capture_output=True, timeout=5)
        time.sleep(2)
        log.info("   🔒 Chrome kapatıldı")
    except Exception as e:
        log.warning(f"   Chrome kapatılamadı: {e}")


def create_driver(headless: bool = False):
    try:
        import undetected_chromedriver as uc
        options = uc.ChromeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--window-size=1280,900")
        options.add_argument("--lang=tr-TR")
        if BotConfig.CHROME_PROFILE_PATH and os.path.exists(BotConfig.CHROME_PROFILE_PATH):
            profile_dir  = os.path.dirname(BotConfig.CHROME_PROFILE_PATH)
            profile_name = os.path.basename(BotConfig.CHROME_PROFILE_PATH)
            _kill_chrome()
            options.add_argument(f"--user-data-dir={profile_dir}")
            options.add_argument(f"--profile-directory={profile_name}")
            log.info(f"   🔑 Chrome profil: {profile_name} ({profile_dir})")
        driver = uc.Chrome(options=options, headless=headless, use_subprocess=True, version_main=123)
        log.info("   🕵️  undetected_chromedriver kullanılıyor")
        return driver
    except ImportError:
        log.warning("   ⚠️  undetected_chromedriver yüklü değil, normal Selenium kullanılıyor")
        log.warning("   Yüklemek için: pip install undetected-chromedriver")

    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument("--window-size=1280,900")
    opts.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36")
    if BotConfig.CHROME_PROFILE_PATH and os.path.exists(BotConfig.CHROME_PROFILE_PATH):
        profile_dir  = os.path.dirname(BotConfig.CHROME_PROFILE_PATH)
        profile_name = os.path.basename(BotConfig.CHROME_PROFILE_PATH)
        _kill_chrome()
        opts.add_argument(f"--user-data-dir={profile_dir}")
        opts.add_argument(f"--profile-directory={profile_name}")
        log.info(f"   🔑 Chrome profil: {profile_name} ({profile_dir})")
    try:
        from webdriver_manager.chrome import ChromeDriverManager
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=opts)
    except ImportError:
        driver = webdriver.Chrome(options=opts)
    driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    return driver


def screenshot(driver, tag: str):
    os.makedirs("screenshots", exist_ok=True)
    path = f"screenshots/{tag}_{datetime.now().strftime('%H%M%S')}.png"
    try:
        driver.save_screenshot(path)
        log.info(f"   📸 {path}")
    except Exception:
        pass


def _wait_app(driver, timeout=15):
    try:
        WebDriverWait(driver, timeout).until(lambda d: d.execute_script("return document.readyState") == "complete")
        WebDriverWait(driver, timeout).until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "[aria-haspopup='listbox'], input[aria-label]")) > 0)
        time.sleep(2)
    except Exception:
        time.sleep(5)


def _switch_to_form_window(driver, form_url: str):
    time.sleep(2)
    for h in driver.window_handles:
        try:
            driver.switch_to.window(h)
            if "reportcontent.google.com" in driver.current_url:
                log.info("   🪟 Form sekmesine geçildi")
                return
        except Exception:
            continue
    if "reportcontent.google.com" not in driver.current_url:
        driver.get(form_url)


def _scroll_and_click(driver, el):
    driver.execute_script("arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", el)
    time.sleep(0.4)
    driver.execute_script("arguments[0].dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true}));", el)
    time.sleep(0.2)


def _find_by_aria(driver, tag: str, aria_label: str, timeout=10):
    selector = f"{tag}[aria-label='{aria_label}']"
    try:
        return WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
    except Exception:
        selector2 = f"{tag}[aria-label*='{aria_label[:15]}']"
        try:
            return WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, selector2)))
        except Exception:
            return None


def _fill_aria(driver, aria_label: str, value: str, timeout=10) -> bool:
    for tag in ["input", "textarea"]:
        el = _find_by_aria(driver, tag, aria_label, timeout)
        if el:
            try:
                result = driver.execute_script("""
                    const el = arguments[0];
                    const value = arguments[1];
                    el.scrollIntoView({block: 'center', behavior: 'instant'});
                    el.focus(); el.click();
                    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
                    el.dispatchEvent(new Event('focus',  {bubbles: true}));
                    el.dispatchEvent(new Event('input',  {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                    el.dispatchEvent(new KeyboardEvent('keydown', {bubbles: true, key: 'End'}));
                    el.dispatchEvent(new KeyboardEvent('keyup',   {bubbles: true, key: 'End'}));
                    el.dispatchEvent(new Event('blur',   {bubbles: true}));
                    return el.value;
                """, el, value)
                if result:
                    log.info(f"   ✅ [{aria_label}]")
                    return True
            except Exception as e:
                log.debug(f"   fill_aria error {tag}/{aria_label}: {e}")
    return False


def _select_country(driver, country="Turkey", timeout=12) -> bool:
    try:
        btn = WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, "[aria-haspopup='listbox']")))
        _scroll_and_click(driver, btn)
        time.sleep(1.5)
        WebDriverWait(driver, 8).until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "[role='option']")) > 0)
        result = driver.execute_script("""
            const country = arguments[0].toLowerCase();
            const options = document.querySelectorAll("[role='option']");
            for (const opt of options) {
                const text = opt.textContent.trim().toLowerCase();
                if (text === country || text.includes(country)) {
                    opt.scrollIntoView({block: 'center'});
                    opt.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true}));
                    return opt.textContent.trim();
                }
            }
            return null;
        """, country)
        if result:
            log.info(f"   ✅ Ülke: {result}")
            return True
        log.warning(f"   ⚠️  '{country}' seçeneği bulunamadı")
        from selenium.webdriver.common.keys import Keys
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        return False
    except Exception as e:
        log.warning(f"   ⚠️  Ülke seç hatası: {e}")
        return False


def _select_urls(driver, affected_urls: list, timeout=10) -> bool:
    from selenium.webdriver.common.keys import Keys
    try:
        url_input = WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, "[aria-label='Url(s) of the content in question']")))
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", url_input)
        time.sleep(0.5)
        ActionChains(driver).move_to_element(url_input).click().perform()
        time.sleep(2.0)
        options_els = driver.find_elements(By.CSS_SELECTOR, "[role='option']")
        log.info(f"   🔍 {len(options_els)} option bulundu")
        if not options_els:
            log.warning("   ⚠️  Options yüklenmedi")
            return False
        selected_count = 0
        for opt_el in options_els:
            try:
                already = opt_el.get_attribute("aria-selected") or ""
                text    = opt_el.text.strip()[:60]
                if already == "true":
                    selected_count += 1
                    log.info(f"   ✅ Zaten seçili: {text}")
                    continue
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", opt_el)
                time.sleep(0.3)
                ActionChains(driver).move_to_element(opt_el).click().perform()
                time.sleep(0.6)
                after = opt_el.get_attribute("aria-selected") or ""
                if after == "true":
                    selected_count += 1
                    log.info(f"   ✅ Seçildi: {text}")
                else:
                    try:
                        opt_el.click()
                        time.sleep(0.4)
                        selected_count += 1
                        log.info(f"   ✅ Native click: {text}")
                    except Exception:
                        log.warning(f"   ⚠️  Seçilemedi: {text}")
            except Exception as e:
                log.debug(f"   Option hatası: {e}")
        try:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            time.sleep(0.5)
        except Exception:
            pass
        log.info(f"   ✅ URL seçimi: {selected_count}/{len(options_els)}")
        return len(options_els) > 0
    except Exception as e:
        log.warning(f"   URL seç hatası: {e}")
        return False


def _select_radio(driver, index=0, timeout=8) -> bool:
    try:
        radios = WebDriverWait(driver, timeout).until(lambda d: d.find_elements(By.CSS_SELECTOR, "material-radio[role='radio']"))
        if index < len(radios):
            _scroll_and_click(driver, radios[index])
            time.sleep(0.4)
            checked = radios[index].get_attribute("aria-checked")
            log.info(f"   ✅ Radio [{index}]: {radios[index].text.strip()[:60]} → {checked}")
            return checked == "true"
        return False
    except Exception as e:
        log.warning(f"   ⚠️  Radio hatası: {e}")
        return False


def _check_sworn_checkboxes(driver, timeout=8) -> int:
    count = 0
    try:
        result = driver.execute_script("""
            var cbs = Array.from(document.querySelectorAll("material-checkbox[role='checkbox']"))
                .filter(function(c){ return c.getAttribute('aria-hidden') !== 'true'; });
            var count = 0;
            for (var i=0; i<cbs.length; i++) {
                var cb = cbs[i];
                if (cb.getAttribute('aria-checked') === 'true') continue;
                cb.scrollIntoView({block:'center'});
                cb.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, view:window}));
                if (cb.getAttribute('aria-checked') === 'true') count++;
            }
            return {total: cbs.length, checked: count};
        """)
        count = result.get('checked', 0) if result else 0
        total = result.get('total', 0) if result else 0
        log.info(f"   ✅ {count}/{total} checkbox işaretlendi")
    except Exception as e:
        log.warning(f"   ⚠️  Checkbox hatası: {e}")
    return count


# ── reCAPTCHA ─────────────────────────────────────────────────────────────────

def _extract_sitekey(driver) -> str:
    FALLBACK = "6LeVK0AhAAAAAAM8ccCAZcaNBQbJQ-iZiZQxyG4h"
    try:
        key = driver.execute_script("""
            var el = document.querySelector('[data-sitekey]');
            if (el) return el.getAttribute('data-sitekey');
            var iframes = document.querySelectorAll('iframe[src*="recaptcha"]');
            for (var i = 0; i < iframes.length; i++) {
                var src = iframes[i].getAttribute('src') || '';
                var m = src.match(/[?&]k=([^&]+)/);
                if (m) return m[1];
            }
            return null;
        """)
        if key and len(key) > 20:
            log.info(f"   🔑 Sitekey: {key[:25]}...")
            return key
    except Exception:
        pass
    return FALLBACK


def _inject_recaptcha_token(driver, token: str) -> bool:
    try:
        result = driver.execute_script("""
            const token = arguments[0];
            let injected = false;

            document.querySelectorAll('textarea[id*="recaptcha"], #g-recaptcha-response')
                .forEach(function(ta) {
                    ta.style.display = 'block';
                    ta.style.visibility = 'visible';
                    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
                    if (setter && setter.set) setter.set.call(ta, token);
                    else ta.value = token;
                    ta.dispatchEvent(new Event('input',  {bubbles: true}));
                    ta.dispatchEvent(new Event('change', {bubbles: true}));
                    injected = true;
                });

            if (window.grecaptcha) {
                window.grecaptcha.getResponse = function() { return token; };
                if (window.grecaptcha.enterprise)
                    window.grecaptcha.enterprise.getResponse = function() { return token; };
            }

            document.querySelectorAll('[data-callback]').forEach(function(div) {
                const cb = div.getAttribute('data-callback');
                if (cb && typeof window[cb] === 'function') {
                    try { window[cb](token); injected = true; } catch(e) {}
                }
            });

            try {
                const cfg = window.___grecaptcha_cfg;
                if (cfg && cfg.clients && cfg.clients['0']) {
                    const client = cfg.clients['0'];
                    const G = client['G'];
                    if (G && G['G'] && typeof G['G'] === 'function') {
                        G['G'](token); injected = true;
                    }
                }
            } catch(e) {}

            ['onRecaptcha','onRecaptchaSuccess','captchaCallback','recaptchaCallback','onCaptchaSuccess']
                .forEach(function(name) {
                    if (typeof window[name] === 'function') {
                        try { window[name](token); injected = true; } catch(e) {}
                    }
                });

            var sub = document.querySelector('[data-test-id="submit-button"]');
            if (sub) { sub.removeAttribute('disabled'); sub.disabled = false; }

            return {injected: injected, textareas: document.querySelectorAll('#g-recaptcha-response').length};
        """, token)
        log.info(f"   ✅ Token enjekte + onRecaptcha çağrıldı + disabled kaldırıldı: {result}")
        time.sleep(2)
        return True
    except Exception as e:
        log.warning(f"   ⚠️  Token injection hatası: {e}")
        return False


def _solve_recaptcha_2captcha(driver, page_url: str, timeout=300) -> bool:
    if not BotConfig.TWOCAPTCHA_API_KEY:
        log.warning("   ⚠️  2Captcha API key ayarlanmamış")
        return False

    import json as _json
    API_KEY  = BotConfig.TWOCAPTCHA_API_KEY
    SITE_KEY = _extract_sitekey(driver)

    log.info("   🖱️  reCAPTCHA checkbox tıklanıyor...")

    def find_anchor(d):
        for f in d.find_elements(By.CSS_SELECTOR, "iframe[name]"):
            name  = f.get_attribute("name")  or ""
            title = f.get_attribute("title") or ""
            if name.startswith("a-") and "reCAPTCHA" in title:
                return f
        return None

    try:
        anchor = WebDriverWait(driver, 12).until(find_anchor)
        if anchor:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", anchor)
            time.sleep(0.6)
            driver.switch_to.frame(anchor)
            cb = WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CSS_SELECTOR, ".recaptcha-checkbox-border, #recaptcha-anchor")))
            driver.execute_script("arguments[0].click();", cb)
            driver.switch_to.default_content()
            log.info("   ✅ Checkbox tıklandı")
        else:
            driver.switch_to.default_content()
    except Exception as e:
        log.warning(f"   ⚠️  Checkbox hatası: {e}")
        try:
            driver.switch_to.default_content()
        except Exception:
            pass

    screenshot(driver, "recaptcha_checkbox_clicked")

    log.info("   ⏳ Otomatik onay bekleniyor (5sn)...")
    for i in range(10):
        time.sleep(0.5)
        try:
            anchor_el = driver.find_element(By.CSS_SELECTOR, "iframe[name^='a-']")
            driver.switch_to.frame(anchor_el)
            cb_state = driver.execute_script("const cb=document.querySelector('.recaptcha-checkbox');return cb?cb.getAttribute('aria-checked'):null;")
            driver.switch_to.default_content()
            if cb_state == "true":
                wtoken = driver.execute_script("const gc=window.grecaptcha?.enterprise||window.grecaptcha;try{return gc.getResponse(0)||'';}catch(e){return '';}")
                if wtoken and len(wtoken) > 100:
                    log.info(f"   🎯 OTOMATİK ONAY! Widget token: {len(wtoken)} karakter")
                    _inject_recaptcha_token(driver, wtoken)
                    screenshot(driver, "recaptcha_solved")
                    return True
                else:
                    log.info("   ✅ Checkbox onaylandı (token inject gerekebilir)")
                    driver.execute_script(
                        "var s=document.querySelector('[data-test-id=\"submit-button\"]');"
                        "if(s){s.removeAttribute('disabled');s.disabled=false;}"
                    )
                    screenshot(driver, "recaptcha_solved")
                    return True
        except Exception:
            try:
                driver.switch_to.default_content()
            except Exception:
                pass

    log.info("   🤖 Otomatik onay gelmedi — 2Captcha ile çözülüyor...")

    task_id = None
    try:
        params = urllib.parse.urlencode({
            "key": API_KEY, "method": "userrecaptcha",
            "enterprise": "1", "googlekey": SITE_KEY,
            "pageurl": page_url, "json": "1",
        })
        resp_data = _json.loads(urllib.request.urlopen(f"https://2captcha.com/in.php?{params}", timeout=30).read().decode())
        if resp_data.get("status") == 1:
            task_id = resp_data["request"]
        else:
            log.warning(f"   Enterprise başarısız: {resp_data}, normal deneniyor...")
            params2 = urllib.parse.urlencode({"key": API_KEY, "method": "userrecaptcha", "googlekey": SITE_KEY, "pageurl": page_url, "json": "1"})
            resp_data2 = _json.loads(urllib.request.urlopen(f"https://2captcha.com/in.php?{params2}", timeout=30).read().decode())
            if resp_data2.get("status") == 1:
                task_id = resp_data2["request"]
            else:
                log.warning(f"   ⚠️  2Captcha başarısız: {resp_data2}")
                return False
    except Exception as e:
        log.warning(f"   ⚠️  2Captcha gönderim hatası: {e}")
        return False

    log.info(f"   🔑 Task ID: {task_id}")

    token = None
    elapsed = 0
    wait_first = 60
    wait_poll  = 5
    log.info(f"   ⏳ {wait_first}s bekleniyor (2Captcha çözüm süresi)...")
    time.sleep(wait_first)

    while elapsed < timeout:
        try:
            resp = _json.loads(urllib.request.urlopen(f"https://2captcha.com/res.php?key={API_KEY}&action=get&id={task_id}&json=1", timeout=10).read().decode())
            if resp.get("status") == 1:
                token = resp["request"]
                log.info(f"   ✅ Token alındı! Uzunluk: {len(token)}")
                break
            elif resp.get("request") == "CAPCHA_NOT_READY":
                log.info(f"   ⏳ Çözülüyor... ({elapsed + wait_first}s)")
            else:
                req_val = resp.get("request", "")
                log.warning(f"   ⚠️  2Captcha yanıt: {resp}")
                if req_val in ("ERROR_WRONG_USER_KEY","ERROR_KEY_DOES_NOT_EXIST","ERROR_ZERO_BALANCE","ERROR_CAPTCHA_UNSOLVABLE"):
                    return False
                break
        except Exception as e:
            log.debug(f"   Polling hatası: {e}")
        time.sleep(wait_poll)
        elapsed += wait_poll

    if not token:
        log.warning("   ⚠️  Token alınamadı (timeout)")
        return False

    log.info("   💉 Token enjekte ediliyor...")
    ok = _inject_recaptcha_token(driver, token)
    if ok:
        screenshot(driver, "recaptcha_solved")
    return ok


def _force_submit(driver) -> bool:
    try:
        result = driver.execute_script("""
            var sub = document.querySelector('[data-test-id="submit-button"]');
            if (!sub) {
                var btns = Array.from(document.querySelectorAll('button'));
                sub = btns.find(function(b) {
                    var txt = b.textContent.trim().toLowerCase();
                    return txt === 'submit' || txt === 'gönder' || b.type === 'submit';
                });
            }
            if (!sub) return {success: false, reason: 'not_found'};
            sub.removeAttribute('disabled');
            sub.disabled = false;
            sub.setAttribute('aria-disabled', 'false');
            sub.scrollIntoView({block: 'center'});
            var rect = sub.getBoundingClientRect();
            var x = rect.left + rect.width / 2;
            var y = rect.top  + rect.height / 2;
            ['mouseover','mouseenter','mousedown','mouseup','click'].forEach(function(evt) {
                sub.dispatchEvent(new MouseEvent(evt, {
                    bubbles: true, cancelable: true, view: window,
                    clientX: x, clientY: y, screenX: x, screenY: y,
                    button: 0, buttons: evt === 'mousedown' ? 1 : 0
                }));
            });
            return {success: true, text: sub.textContent.trim().substring(0, 30)};
        """)
        if result and result.get("success"):
            log.info(f"   ✅ Submit: '{result.get('text', '')}'")
            return True
        else:
            log.warning(f"   ⚠️  Submit sonucu: {result}")
            return False
    except Exception as e:
        log.warning(f"   ⚠️  Submit hatası: {e}")
        return False


# ── Ana Form Doldurucu ────────────────────────────────────────────────────────

def fill_counter_notice_form(form_url: str, affected_urls: list, dry_run: bool = False) -> bool:
    log.info("   🌐 Form açılıyor...")
    driver = None
    try:
        driver = create_driver(headless=BotConfig.HEADLESS_BROWSER)
        driver.get(form_url)
        _switch_to_form_window(driver, form_url)
        _wait_app(driver)
        driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(0.5)
        screenshot(driver, "01_form_loaded")
        log.info(f"   📄 {driver.title}")
        if dry_run:
            log.info("   [DRY RUN] Form görüntülendi.")
            return True

        body_text = driver.find_element(By.TAG_NAME, "body").text
        if "verified" in body_text.lower() or "doğruland" in body_text.lower():
            log.info("   ✅ E-posta Google oturumu ile doğrulandı")
        _fill_aria(driver, "Contact email address", BotConfig.EMAIL)
        if not _select_country(driver, BotConfig.COUNTRY):
            log.warning("   ⚠️  Ülke seçilemedi")
        if not _fill_aria(driver, "Full legal name", BotConfig.FULL_NAME):
            log.warning("   ⚠️  Ad Soyad bulunamadı")
        _fill_aria(driver, "Your title", BotConfig.TITLE)
        _fill_aria(driver, "Your company", BotConfig.COMPANY)
        if not _fill_aria(driver, "Address", BotConfig.ADDRESS):
            log.warning("   ⚠️  Adres bulunamadı")
        if not _fill_aria(driver, "Phone number", BotConfig.PHONE):
            log.warning("   ⚠️  Telefon bulunamadı")
        if not _select_urls(driver, affected_urls):
            log.warning("   ⚠️  URL seçimi başarısız")
        if not _select_radio(driver, index=0):
            log.warning("   ⚠️  Radio seçilemedi")

        url_str = "\n".join(affected_urls) if affected_urls else BotConfig.YOUR_WEBSITE_URL
        statement = (
            "Hello,\n\nI am writing regarding the DMCA takedown notice submitted against "
            "the following URL(s):\n" + url_str + "\n\n"
            "The notice appears to be abusive and contains inaccurate claims. "
            "The content does not infringe any copyright and the complainant "
            "has provided no valid proof of ownership or infringement.\n\n"
            "Under the DMCA counter-notification provisions (17 U.S.C. §512(g)), "
            "I request that the removed content be reinstated immediately.\n\n"
            "I state under penalty of perjury that I have a good faith belief that the "
            "material was removed as a result of mistake or misidentification.\n\n"
            "Please forward this counter notice to the original complainant. "
            "If no legal action is initiated within the statutory period, "
            "the content should be restored."
        )
        if not _fill_aria(driver, "Please provide more details", statement):
            log.warning("   ⚠️  Açıklama alanı bulunamadı")

        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(1.5)
        _check_sworn_checkboxes(driver)
        if not _fill_aria(driver, "Signature", BotConfig.FULL_NAME):
            log.warning("   ⚠️  İmza alanı bulunamadı")
        screenshot(driver, "02_form_filled")
        time.sleep(1)

        captcha_ok = False
        if BotConfig.AUTO_SUBMIT and BotConfig.TWOCAPTCHA_API_KEY:
            captcha_ok = _solve_recaptcha_2captcha(driver, form_url)
            if not captcha_ok:
                log.warning("   ⚠️  reCAPTCHA çözülemedi")

        if BotConfig.AUTO_SUBMIT and captcha_ok:
            log.info("   🖱️  Submit tıklanıyor...")
            time.sleep(1.5)
            submitted = _force_submit(driver)
            if not submitted:
                log.warning("   ⚠️  Submit butonu bulunamadı!")
                screenshot(driver, "no_submit")
                if not BotConfig.HEADLESS_BROWSER:
                    input("   Submit'e bas → ENTER'a bas...")
                return False

            log.info("   ✅ Submit tıklandı!")
            log.info("   ⏳ Onay bekleniyor (max 25s)...")

            try:
                WebDriverWait(driver, 25).until(lambda d: (
                    "counter_notice" not in d.current_url
                    or any(k in d.find_element(By.TAG_NAME, "body").text.lower()
                           for k in ["teşekkür","thank","itirazınızı","raporlama kimliği","reporting id","submitted","received"])
                ))
            except Exception:
                pass

            try:
                WebDriverWait(driver, 10).until(lambda d: d.execute_script("return document.readyState") == "complete")
            except Exception:
                pass
            time.sleep(2)
            screenshot(driver, "03_after_submit")

            current_url = driver.current_url
            page_text   = driver.find_element(By.TAG_NAME, "body").text
            page_lower  = page_text.lower()

            if any(k in page_lower for k in ["teşekkür","thank","itirazınızı","raporlama kimliği","reporting id","submitted","received"]) or "counter_notice" not in current_url:
                rid = re.search(r"(?:[Rr]aporlama\s+[Kk]imli[ğg]i|[Rr]eporting\s+[Ii][Dd])[:\s]+([0-9\-]+)", page_text)
                if rid:
                    log.info(f"   🎉 Gönderildi! Raporlama Kimliği: {rid.group(1)}")
                else:
                    log.info(f"   🎉 Form başarıyla gönderildi! URL: {current_url[:80]}")
                return True

            log.warning(f"   ❌ Gönderilemedi — URL: {current_url[:80]}")
            log.warning(f"   Sayfa: {page_text[:200].strip()}")
            return False

        else:
            msg = "AUTO_SUBMIT=False" if not BotConfig.AUTO_SUBMIT else "Captcha çözülemedi"
            log.info(f"   ⏸  {msg} — manuel tamamlayın.")
            screenshot(driver, "03_ready_for_captcha")
            if not BotConfig.HEADLESS_BROWSER:
                input("   reCAPTCHA çöz → Submit'e bas → ENTER...")
            return False

    except Exception as e:
        log.error(f"   ❌ Form hatası: {e}", exc_info=True)
        if driver:
            try:
                screenshot(driver, "error")
            except Exception:
                pass
        return False
    finally:
        if driver:
            try:
                time.sleep(2)
                driver.quit()
            except Exception:
                pass


# ── Gmail Label ───────────────────────────────────────────────────────────────

def add_gmail_label(service, msg_id: str, label_name: str):
    try:
        labels = service.users().labels().list(userId="me").execute().get("labels", [])
        label_id = next((l["id"] for l in labels if l["name"] == label_name), None)
        if not label_id:
            created = service.users().labels().create(
                userId="me",
                body={"name": label_name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
            ).execute()
            label_id = created["id"]
        service.users().messages().modify(
            userId="me", id=msg_id,
            body={"addLabelIds": [label_id], "removeLabelIds": ["UNREAD"]},
        ).execute()
        log.info(f"   🏷️  Label: {label_name}")
    except HttpError as e:
        log.warning(f"   Label hatası: {e}")


# ── Ana Döngü ─────────────────────────────────────────────────────────────────

TRUSTED_SENDER = "sc-noreply@google.com"


def process_emails(service, dry_run: bool = False):
    processed = load_processed()
    failed    = load_failed()
    ok_count = fail_count = skip_count = 0
    MAX_RETRY = 3

    log.info("📬 removals@google.com yanıtları kontrol ediliyor...")
    check_removal_responses(service)

    gmail_query = f"from:{TRUSTED_SENDER}"
    log.info(f"🔎 Gmail sorgusu: [{gmail_query}]")

    try:
        all_messages = []
        page_token = None
        while True:
            kwargs = dict(userId="me", q=gmail_query, maxResults=100)
            if page_token:
                kwargs["pageToken"] = page_token
            results = service.users().messages().list(**kwargs).execute()
            all_messages.extend(results.get("messages", []))
            page_token = results.get("nextPageToken")
            if not page_token:
                break
    except HttpError as e:
        log.error(f"Mailbox okunamadı: {e}")
        return

    if not all_messages:
        log.info(f"📭 {TRUSTED_SENDER} adresinden mail bulunamadı.")
        return

    pending = [m for m in all_messages if m["id"] not in processed or (m["id"] in failed and failed[m["id"]] < MAX_RETRY)]
    retry_count = sum(1 for m in pending if m["id"] in failed)
    log.info(f"📬 {len(all_messages)} mail bulundu, {len(pending)} tanesi işlenecek ({retry_count} yeniden deneme).")

    if not pending:
        log.info("✅ Tüm mailler zaten işlenmiş.")
        return

    for ref in pending:
        msg_id = ref["id"]
        try:
            msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
        except HttpError as e:
            log.error(f"Mesaj alınamadı {msg_id}: {e}")
            continue

        headers  = msg["payload"].get("headers", [])
        subject  = get_header(headers, "Subject")
        sender   = get_header(headers, "From")
        body     = decode_body(msg["payload"])

        log.info(f"\n{'─'*55}")
        log.info(f"📧 {subject[:55]}")
        log.info(f"   Kimden: {sender}")

        if TRUSTED_SENDER not in sender.lower():
            log.warning("   ⛔ Gönderici eşleşmiyor, atlandı.")
            processed.add(msg_id); save_processed(processed); skip_count += 1; continue

        if not is_dmca_email(subject, body):
            log.info("   → DMCA değil, atlandı.")
            processed.add(msg_id); save_processed(processed); skip_count += 1; continue

        log.info("   ⚠️  DMCA tespiti!")
        plain, html   = decode_body_parts(msg["payload"])
        form_url      = extract_counter_notice_url(plain, html)
        affected_urls = extract_affected_urls(plain + " " + html)
        ref_id        = extract_reference_id(plain + " " + html)

        log.info(f"   🔗 Etkilenen URL(ler): {affected_urls}")
        log.info(f"   🔑 Ref ID: {ref_id or '-'}")

        if not form_url:
            log.warning("   ⚠️  Form URL bulunamadı.")
            add_gmail_label(service, msg_id, "DMCA-NoFormURL")
            processed.add(msg_id); save_processed(processed); skip_count += 1; continue

        success = fill_counter_notice_form(form_url, affected_urls, dry_run)
        label = "DMCA-Processed" if success else "DMCA-Failed"
        add_gmail_label(service, msg_id, label)

        if success:
            processed.add(msg_id)
            if msg_id in failed:
                del failed[msg_id]
            save_failed(failed)
            if ref_id:
                record_submission(ref_id, affected_urls, form_url)
            _notify_backend(
                ref_id=ref_id or msg_id,
                affected_urls=affected_urls,
                submitted_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                notify_type="complaint",
            )
            # ── Telegram bildirimi (sadece URL varsa) ─────────────────────
            if affected_urls:
                try:
                    from config import BotConfig as _cfg
                    from telegram_notify import send_telegram as _tg
                    _domain = ""
                    for _u in affected_urls:
                        try:
                            from urllib.parse import urlparse as _up
                            _domain = _up(_u).netloc.replace("www.", "")
                            break
                        except Exception:
                            pass
                    _url_list = "\n".join(f"  • {u}" for u in affected_urls[:10])
                    _tg(_cfg.TELEGRAM_TOKEN, _cfg.TELEGRAM_CHAT_ID,
                        "📩 <b>DMCA İTİRAZ YAPILDI</b> ✅\n\n"
                        f"📌 <b>Kaynak:</b> Gmail\n"
                        f"📋 <b>Domain:</b> {_domain}\n"
                        f"🔗 <b>Etkilenen URL'ler:</b>\n{_url_list}\n"
                        f"📝 <b>Ref ID:</b> {ref_id or '-'}\n"
                        f"📅 <b>Tarih:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                        f"✅ Counter-notice formu otomatik dolduruldu")
                except Exception:
                    pass
            # ──────────────────────────────────────────────────────────────
        else:
            failed[msg_id] = failed.get(msg_id, 0) + 1
            if failed[msg_id] >= MAX_RETRY:
                log.warning(f"   ⛔ {MAX_RETRY} deneme başarısız, atlanacak.")
                processed.add(msg_id)
                del failed[msg_id]
                save_failed(failed)
            if affected_urls:
                try:
                    from config import BotConfig as _cfg
                    from telegram_notify import send_telegram as _tg
                    _domain = ""
                    for _u in affected_urls:
                        try:
                            from urllib.parse import urlparse as _up
                            _domain = _up(_u).netloc.replace("www.", "")
                            break
                        except Exception:
                            pass
                    _tg(_cfg.TELEGRAM_TOKEN, _cfg.TELEGRAM_CHAT_ID,
                        "⚠️ <b>DMCA İTİRAZ BAŞARISIZ</b> ❌\n\n"
                        f"📌 <b>Kaynak:</b> Gmail\n"
                        f"📋 <b>Domain:</b> {_domain}\n"
                        f"🔗 <b>URL:</b> {', '.join(affected_urls[:3])}\n"
                        f"📝 <b>Ref ID:</b> {ref_id or '-'}\n"
                        f"🔄 <b>Deneme:</b> {failed.get(msg_id, MAX_RETRY)}/{MAX_RETRY}\n\n"
                        f"❌ Form doldurulamadı, manuel itiraz gerekli")
                except Exception:
                    pass

        with open("counter_notices.log", "a", encoding="utf-8") as f:
            f.write(f"\n{'='*60}\n")
            f.write(f"Tarih  : {datetime.now()}\n")
            f.write(f"Ref ID : {ref_id}\n")
            f.write(f"URL    : {form_url}\n")
            f.write(f"Sonuç  : {'✅ OK' if success else '❌ FAIL'}{' (DRY RUN)' if dry_run else ''}\n")

        if success: ok_count += 1
        else: fail_count += 1
        processed.add(msg_id)
        save_processed(processed)
        time.sleep(2)

    log.info(f"\n📊 Sonuç: {ok_count} başarılı | {fail_count} başarısız | {skip_count} atlandı")


def run(interval_minutes: int = 10, dry_run: bool = False):
    log.info("🤖 DMCA Counter-Notice Bot v2 başlatıldı.")
    if dry_run:
        log.info("⚠️  DRY RUN modu aktif.")
    service = get_gmail_service()
    while True:
        log.info(f"\n{'═'*55}")
        log.info(f"🔍 {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}")
        process_emails(service, dry_run=dry_run)
        log.info(f"⏳ {interval_minutes} dk bekleniyor...")
        time.sleep(interval_minutes * 60)


def run_gsc_from_bot():
    """GSC taramasi yapip DMCA bildirimleri icin Telegram bildirim gonder."""
    try:
        import gsc
        log.info("🌐 GSC tarama baslatiliyor...")
        gsc.main()
        log.info("✅ GSC tarama tamamlandi.")
    except Exception as e:
        log.error(f"GSC tarama hatasi: {e}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="DMCA Counter-Notice Bot v2")
    parser.add_argument("--dry-run",  action="store_true")
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--once",     action="store_true")
    parser.add_argument("--gmail",    action="store_true", help="Sadece Gmail kontrol")
    parser.add_argument("--gsc",      action="store_true", help="Sadece GSC tara")
    parser.add_argument("--status",   action="store_true", help="İtiraz durum raporunu göster")
    args = parser.parse_args()

    if args.status:
        svc = get_gmail_service()
        check_removal_responses(svc)
        print_status_report()
    elif args.gmail:
        svc = get_gmail_service()
        process_emails(svc, dry_run=args.dry_run)
    elif args.gsc:
        run_gsc_from_bot()
    elif args.once:
        svc = get_gmail_service()
        process_emails(svc, dry_run=args.dry_run)
        run_gsc_from_bot()
    else:
        svc = get_gmail_service()
        run(interval_minutes=args.interval, dry_run=args.dry_run)
