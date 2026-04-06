"""Google Transparency Report izleme — DMCA erken uyari."""

import json
import os
import time
import logging
import re
from datetime import datetime

log = logging.getLogger("dmca.transparency")


def load_tracker(path: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_tracker(path: str, data: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def check_domain_transparency(driver, domain: str) -> dict | None:
    """Tek domain icin Transparency Report kontrol et.
    
    Returns: {"count": int, "reporter": str, "link": str} veya None
    """
    tr_url = f"https://transparencyreport.google.com/copyright/domains/{domain}"
    try:
        driver.get(tr_url)
        time.sleep(4)

        page_text = driver.execute_script("return document.body ? document.body.innerText || '' : '';")
        if not page_text or len(page_text) < 50:
            return None

        count = 0
        m = re.search(r"([\d,]+)\s*(?:URL|url)", page_text)
        if m:
            count = int(m.group(1).replace(",", ""))

        if count == 0:
            m2 = re.search(r"([\d,]+)\s*(?:request|talep)", page_text, re.IGNORECASE)
            if m2:
                count = int(m2.group(1).replace(",", ""))

        reporter = ""
        rm = re.search(r"(?:reporting\s*organization|reporter|şikayetçi)[:\s]*([^\n]{3,60})", page_text, re.IGNORECASE)
        if rm:
            reporter = rm.group(1).strip()

        return {
            "count": count,
            "reporter": reporter,
            "link": tr_url,
        }
    except Exception as e:
        log.warning(f"Transparency check hatasi [{domain}]: {e}")
        return None


def check_all_domains(driver, domains: list, tracker_path: str) -> list:
    """Tum domainleri kontrol et, yeni DMCA'lari dondur.
    
    Returns: [{"domain": str, "old_count": int, "new_count": int, "reporter": str, "link": str}, ...]
    """
    tracker = load_tracker(tracker_path)
    new_dmcas = []

    for domain in domains:
        result = check_domain_transparency(driver, domain)
        if not result:
            continue

        old_count = tracker.get(domain, {}).get("count", 0)
        new_count = result["count"]

        if new_count > old_count and old_count > 0:
            new_dmcas.append({
                "domain": domain,
                "old_count": old_count,
                "new_count": new_count,
                "reporter": result["reporter"],
                "link": result["link"],
            })
            log.info(f"YENI DMCA: {domain} ({old_count} → {new_count})")

        tracker[domain] = {
            "count": new_count,
            "reporter": result.get("reporter", ""),
            "last_check": datetime.now().isoformat(),
        }

        time.sleep(2)

    save_tracker(tracker_path, tracker)
    return new_dmcas
