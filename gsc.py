"""
gsc_mesaj_final.py — GSC Mesaj + DMCA URL Okuyucu

KURULUM : pip install selenium webdriver-manager
KULLANIM: calistir.bat'a cift tiklayin
          (ilk calistirmada Google girisi gerekir, sonraki calistirmalarda otomatik)
"""

import time, json, sys, os
from datetime import datetime

# ══════════════════════════════════════════
#  AYARLAR
# ══════════════════════════════════════════
DOMAINS_FILE    = "domains.txt"
DOMAINS_CACHE   = "domains_cache.txt"
MESSAGES_FILE   = "gsc_mesajlar.txt"
DMCA_URLS_FILE  = "dmca_urls.txt"
DMCA_GOOGLE_FILE = "dmca_google_check.txt"
SECURITY_FILE   = "guvenlik_sorunlari.txt"
DELAY_PER_SITE  = 5        # her site arasi bekleme (saniye)
DELAY_RATE_LIMIT = 120     # 429 hatasi sonrasi bekleme (saniye)
MAX_RETRIES     = 3        # 429 sonrasi tekrar deneme sayisi
# ══════════════════════════════════════════

G="\033[92m"; R="\033[91m"; Y="\033[93m"
C="\033[96m"; E="\033[90m"; B="\033[1m"; X="\033[0m"

def ts():  return datetime.now().strftime("%H:%M:%S")
def dts(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
def _log(lv, col, msg):
    print(f"{E}{ts()}{X} {col}[{lv:<8}]{X} {msg}")
    with open("gsc.log","a",encoding="utf-8") as f:
        f.write(f"{dts()} [{lv}] {msg}\n")
def info(m):  _log("INFO",  C, m)
def ok(m):    _log("OK",    G, f"{G}{m}{X}")
def warn(m):  _log("WARN",  Y, f"{Y}{m}{X}")
def err(m):   _log("ERROR", R, f"{R}{m}{X}")
def sub(m):   _log("DEBUG", E, f"   └─ {m}")
def header(t):
    print(f"\n{C}{B}{'='*60}\n  {t}\n{'='*60}{X}\n")

def read_domains_from_gsc(driver):
    """GSC hesabindaki tum property'leri oku."""
    import re as _re

    # Onbellekte varsa dogrudan kullan
    if os.path.exists(DOMAINS_CACHE):
        with open(DOMAINS_CACHE, encoding="utf-8") as f:
            cached = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        if len(cached) > 1:
            info(f"Onbellekten {len(cached)} site yuklendi ({DOMAINS_CACHE})")
            return cached

    info("GSC'deki siteler okunuyor...")
    driver.get("https://search.google.com/search-console")
    time.sleep(4)
    wait_for_gsc(driver, timeout=15)

    # 'Got it' tooltip varsa kapat
    driver.execute_script(r"""
        Array.from(document.querySelectorAll('button,[role=button]'))
            .find(b => (b.innerText||'').trim() === 'Got it')?.click();
    """)
    time.sleep(0.5)

    # Property selector'in koordinatlarini bul
    coords = driver.execute_script(r"""
        const els = Array.from(document.querySelectorAll('*'));
        for (const el of els) {
            const r = el.getBoundingClientRect();
            if (r.top > 45 && r.top < 90 && r.left < 200 && r.width > 60 && r.height > 20 && r.height < 50) {
                return JSON.stringify({x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2)});
            }
        }
        return null;
    """)

    if not coords:
        warn("Property selector bulunamadi, domains.txt kullaniliyor...")
        return read_domains_from_file()

    c = json.loads(coords)

    # CDP ile property selector'a tikla
    driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": c["x"], "y": c["y"], "button": "left", "clickCount": 1
    })
    time.sleep(0.1)
    driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": c["x"], "y": c["y"], "button": "left"
    })
    time.sleep(2)

    # Dropdown acildi -- once en uste scroll yap
    for _ in range(10):
        driver.execute_script(r"""
            document.querySelectorAll('*').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.left < 250 && r.width > 100 && r.height > 200 && el.scrollHeight > el.clientHeight) {
                    el.scrollTop = 0;
                }
            });
            document.querySelectorAll('[role=listbox],[role=list],ul,ol').forEach(el => {
                el.scrollTop = 0;
            });
        """)
    time.sleep(1)

    # Scroll ederek tum domain'leri oku
    all_domains = set()
    domain_re = _re.compile(r'[a-z0-9][-a-z0-9]*\.[a-z]{2,}', _re.IGNORECASE)
    skip_re = _re.compile(r'google|gstatic|angular|schema|youtube|googleapis')

    for scroll_pass in range(50):
        visible = driver.execute_script(r"""
            const items = [];
            document.querySelectorAll('*').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.left > 250 || r.width < 60 || r.width > 300) return;
                if (r.height < 10 || r.height > 55) return;
                if (r.top < 60 || r.top > 800) return;
                const t = (el.innerText || '').trim().split('\n')[0].trim();
                if (t.length > 3 && t.length < 80 && /[a-z0-9][-a-z0-9]*\.[a-z]{2,}/i.test(t)) {
                    items.push(t);
                }
            });
            return JSON.stringify([...new Set(items)]);
        """)
        found = json.loads(visible) if visible else []
        for item in found:
            m = domain_re.search(item)
            if m and not skip_re.search(item):
                all_domains.add(m.group(0).lower())

        prev_count = len(all_domains)

        # Dropdown listesini asagi kaydir
        driver.execute_script(r"""
            document.querySelectorAll('[role=listbox],[role=list],ul,ol,.property-list').forEach(el => {
                el.scrollTop += 300;
            });
            // Genel fallback: sol taraftaki scrollable container
            document.querySelectorAll('*').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.left < 250 && r.width > 100 && r.height > 200 && el.scrollHeight > el.clientHeight) {
                    el.scrollTop += 300;
                }
            });
        """)
        time.sleep(0.8)

        # Scroll sonrasi tekrar oku
        visible2 = driver.execute_script(r"""
            const items = [];
            document.querySelectorAll('*').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.left > 250 || r.width < 60 || r.width > 300) return;
                if (r.height < 10 || r.height > 55) return;
                if (r.top < 60 || r.top > 800) return;
                const t = (el.innerText || '').trim().split('\n')[0].trim();
                if (t.length > 3 && t.length < 80 && /[a-z0-9][-a-z0-9]*\.[a-z]{2,}/i.test(t)) {
                    items.push(t);
                }
            });
            return JSON.stringify([...new Set(items)]);
        """)
        found2 = json.loads(visible2) if visible2 else []
        for item in found2:
            m = domain_re.search(item)
            if m and not skip_re.search(item):
                all_domains.add(m.group(0).lower())

        if len(all_domains) == prev_count and scroll_pass > 2:
            break

    # Dropdown'u kapat
    driver.execute_script("document.body.click();")
    time.sleep(0.5)

    domains = sorted(all_domains)

    if not domains:
        warn("GSC'de site bulunamadi, domains.txt kullaniliyor...")
        return read_domains_from_file()

    # Onbellege kaydet
    with open(DOMAINS_CACHE, "w", encoding="utf-8") as f:
        f.write(f"# GSC domain listesi - {dts()}\n")
        for d in domains:
            f.write(d + "\n")
    ok(f"{len(domains)} site onbellege kaydedildi ({DOMAINS_CACHE})")

    return domains


def read_domains_from_file():
    """Yedek: domains.txt'den oku."""
    if not os.path.exists(DOMAINS_FILE):
        err(f"'{DOMAINS_FILE}' bulunamadi!"); sys.exit(1)
    domains = []
    with open(DOMAINS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"): continue
            d = line.lower().removeprefix("http://").removeprefix("https://") \
                    .removeprefix("www.").rstrip("/").split("/")[0]
            if d and d not in domains:
                domains.append(d)
    return domains

def init_driver():
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from webdriver_manager.chrome import ChromeDriverManager

        # config.py varsa oradan profil yolunu al
        try:
            from config import BotConfig
            profile_path = BotConfig.CHROME_PROFILE_PATH
        except ImportError:
            profile_path = ""

        if profile_path and os.path.exists(os.path.dirname(profile_path)):
            profile_dir  = os.path.dirname(profile_path)
            profile_name = os.path.basename(profile_path)
        else:
            script_dir   = os.path.dirname(os.path.abspath(__file__))
            profile_dir  = os.path.join(script_dir, "chrome_profile")
            profile_name = "Default"
            os.makedirs(profile_dir, exist_ok=True)

        sub(f"Profil klasoru: {profile_dir} / {profile_name}")

        opts = Options()
        opts.add_argument(f"--user-data-dir={profile_dir}")
        opts.add_argument(f"--profile-directory={profile_name}")
        opts.add_argument("--window-size=1400,900")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--no-first-run")
        opts.add_argument("--no-default-browser-check")
        opts.add_argument("--disable-gpu")                          # uzak masaustu icin
        opts.add_argument("--disable-software-rasterizer")         # uzak masaustu icin
        opts.add_argument("--disable-blink-features=AutomationControlled")
        opts.add_argument("--disable-extensions-except=")
        opts.add_argument("--remote-debugging-port=0")             # bos port otomatik sec
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)

        svc = Service(ChromeDriverManager().install())
        drv = webdriver.Chrome(service=svc, options=opts)
        drv.execute_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        return drv
    except ImportError:
        err("pip install selenium webdriver-manager"); sys.exit(1)
    except Exception as e:
        err(f"Chrome baslatılamadi: {e}"); sys.exit(1)

READ_MSGS_JS = r"""
return (function(){
  const norm = s => s.normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  const dateRe = /\d{1,2}\s+\w{3,4}\s+\d{4}/;
  const yearRe = /20[12]\d/;
  const skipRe = /^(tum turler|iletiler|messages|all types|mesajlar)$/i;

  const candidates = [];
  document.querySelectorAll('*').forEach(el => {
    try {
      const r = el.getBoundingClientRect();
      if (r.width < 120 || r.height < 20 || r.height > 250) return;
      if (r.width > window.innerWidth * 0.75) return;
      if (r.top < 0 && r.bottom < 0) return;

      const t = (el.innerText || '').trim();
      if (!t || t.length < 15 || t.length > 500) return;

      const tn = norm(t);
      if (skipRe.test(tn.split('\n')[0].trim())) return;
      if (!dateRe.test(t) && !yearRe.test(t)) return;
      if (t.split('\n').filter(l => l.trim()).length > 8) return;

      candidates.push({el, t, r});
    } catch(e) {}
  });

  const leaves = candidates.filter(c =>
    !candidates.some(o => o.el !== c.el && c.el.contains(o.el))
  );

  const msgs = [], seen = new Set();
  for (const {t} of leaves) {
    if (seen.has(t)) continue;
    seen.add(t);

    const tn = norm(t);
    let cat = 'GENEL';
    if (/telif|copyright|removal|dmca|kaldirma|url kaldirma/.test(tn))   cat = 'DMCA';
    else if (/security|malware|hacked|guvenlik|sosyal|phish/.test(tn))   cat = 'GUVENLIK';
    else if (/index|dizin|indexing|eklenmesi|crawl|tarama/.test(tn))     cat = 'DIZIN';
    else if (/owner|izin|sahip|permission|dogrulama/.test(tn))           cat = 'IZIN';

    msgs.push({cat, text: t.replace(/\n/g,' | ')});
  }

  return JSON.stringify(msgs);
})()
"""

FIND_NTH_DMCA_JS = r"""
    const norm = s => s.normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
    const n = arguments[0];

    const textEls = [];
    document.querySelectorAll('*').forEach(el => {
        try {
            const r = el.getBoundingClientRect();
            if (r.width < 100 || r.height < 15 || r.height > 200) return;
            if (r.width > window.innerWidth * 0.75) return;
            const t = norm((el.innerText || '').trim());
            if ((t.includes('copyright') || t.includes('telif')) && /20[12]\d/.test(t)) {
                textEls.push(el);
            }
        } catch(e) {}
    });

    const clickTargets = new Map();
    for (const el of textEls) {
        let target = el;
        let p = el;
        for (let i = 0; i < 15; i++) {
            p = p.parentElement;
            if (!p) break;
            const role = (p.getAttribute('role') || '').toLowerCase();
            const tag = p.tagName.toLowerCase();
            const ti = p.getAttribute('tabindex');
            if (tag === 'a' || tag === 'button' || ti !== null ||
                ['listitem','option','button','link','menuitem','row'].includes(role)) {
                target = p;
                break;
            }
        }
        if (!clickTargets.has(target)) {
            clickTargets.set(target, {el: target, top: target.getBoundingClientRect().top});
        }
    }

    const targets = [...clickTargets.values()].sort((a, b) => a.top - b.top);
    if (n < targets.length) return targets[n].el;
    return null;
"""

READ_DMCA_URLS_JS = r"""
return (function(){
    const urls = new Set();
    const urlRe = /https?:\/\/[^\s<>"'}{)(\]\[,]+/g;
    const noise = /w3\.org|angular|gstatic|googleapis|google\.com|google\.co\.|lumen|g\.co|goo\.gl|youtube|creativecommons|schema\.org|fonts\.|cdn\./;

    document.querySelectorAll('*').forEach(el => {
        try {
            if (el.tagName === 'SCRIPT' || el.tagName === 'STYLE' || el.tagName === 'SVG') return;
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return;

            const t = (el.innerText || '').trim();
            if (!t || t.length < 10) return;

            const matches = t.match(urlRe);
            if (matches) {
                for (let u of matches) {
                    u = u.replace(/[.,;)}\]>]+$/, '');
                    if (!noise.test(u) && u.length > 15) urls.add(u);
                }
            }
        } catch(e) {}
    });

    document.querySelectorAll('a[href]').forEach(a => {
        try {
            const r = a.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return;
            const h = (a.href || '').trim();
            if (h.startsWith('http') && !noise.test(h) && h.length > 15) urls.add(h);
        } catch(e) {}
    });

    return JSON.stringify([...urls]);
})()
"""

def wait_for_gsc(driver, timeout=30):
    """GSC sayfasinin yuklendigini bekle."""
    for _ in range(timeout):
        time.sleep(1)
        btns = driver.execute_script("""
            return Array.from(document.querySelectorAll('button,[role=button]'))
              .map(b => b.getAttribute('aria-label')||'').filter(Boolean);
        """)
        if btns and len(btns) > 5:
            return True
    return False

def check_rate_limit(driver):
    """429 rate limit hatasini kontrol et."""
    page = driver.execute_script("return document.body ? document.body.innerText || '' : '';")
    if page and ("429" in page or "too many" in page.lower() or "cok fazla istek" in page.lower()
                 or "daha sonra tekrar" in page.lower()):
        return True
    return False

def process_domain(driver, domain):
    for attempt in range(MAX_RETRIES):
        driver.get(f"https://search.google.com/search-console?resource_id=sc-domain:{domain}")
        time.sleep(3)

        if check_rate_limit(driver):
            wait_time = DELAY_RATE_LIMIT * (attempt + 1)
            warn(f"429 rate limit! {wait_time}s bekleniyor... (deneme {attempt+1}/{MAX_RETRIES})")
            time.sleep(wait_time)
            continue
        break
    else:
        err(f"Rate limit asildi, {domain} atlaniyor.")
        return [], [], [], None, driver

    # Sayfa yuklenene kadar bekle
    if not wait_for_gsc(driver, timeout=15):
        if check_rate_limit(driver):
            warn(f"429 rate limit! {DELAY_RATE_LIMIT}s bekleniyor...")
            time.sleep(DELAY_RATE_LIMIT)
            return [], [], [], None, driver
        warn(f"Sayfa yuklenemedi: {domain}")
        return [], [], [], None, driver

    cur = driver.current_url
    if any(x in cur for x in ["not-verified","accounts.google","/about","welcome"]):
        warn(f"Erisim yok: {domain}")
        return [], [], [], None, driver

    sec_list = []

    # Mesaj butonunu bul ve tikla
    clicked = driver.execute_script(r"""
        const norm = s => s.normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
        const keywords = /ileti|mesaj|okunmam|message|unread|notification/;
        const btn = Array.from(document.querySelectorAll('button,[role=button],[role=tab],a[role]'))
          .find(b => {
            const label = norm(b.getAttribute('aria-label') || '');
            const text = norm(b.innerText || '');
            return keywords.test(label) || keywords.test(text);
          });
        if (btn) { btn.click(); return norm(btn.getAttribute('aria-label')||btn.innerText||'clicked'); }
        return null;
    """)
    if not clicked:
        sub("Mesaj butonu bulunamadi, sayfada aranacak...")

    time.sleep(3.5)

    raw  = driver.execute_script(READ_MSGS_JS)
    msgs = json.loads(raw) if raw and raw != "null" else []

    # Mesaj panelinde scroll yaparak daha fazla mesaj yukle
    if msgs:
        driver.execute_script(r"""
            const panels = document.querySelectorAll('[role=complementary],[role=dialog],aside');
            panels.forEach(p => p.scrollTop = p.scrollHeight);
        """)
        time.sleep(1.5)
        raw2 = driver.execute_script(READ_MSGS_JS)
        msgs2 = json.loads(raw2) if raw2 and raw2 != "null" else []
        seen_texts = {m["text"] for m in msgs}
        for m in msgs2:
            if m["text"] not in seen_texts:
                msgs.append(m)
                seen_texts.add(m["text"])

    if not msgs:
        google_dmca = check_google_dmca(driver, domain)
        return [], [], sec_list, google_dmca, driver

    # DMCA varsa mesajlara CDP ile tiklayarak detaydan URL al
    all_urls = []
    dmca_count = len([m for m in msgs if m["cat"] == "DMCA"])

    if dmca_count > 0:
        sub(f"{dmca_count} DMCA bildirimi icin URL'ler araniyor...")

        for idx in range(50):
            # idx > 0 ise mesaj panelini yeniden ac
            if idx > 0:
                driver.get(f"https://search.google.com/search-console?resource_id=sc-domain:{domain}")
                time.sleep(3)
                wait_for_gsc(driver, timeout=10)
                # Mesaj panelini ac
                driver.execute_script(r"""
                    const norm = s => s.normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
                    const keywords = /ileti|mesaj|okunmam|message|unread|notification/;
                    const btn = Array.from(document.querySelectorAll('button,[role=button],[role=tab],a[role]'))
                      .find(b => {
                        const label = norm(b.getAttribute('aria-label') || '');
                        const text = norm(b.innerText || '');
                        return keywords.test(label) || keywords.test(text);
                      });
                    if (btn) btn.click();
                """)
                time.sleep(3)

            # N. DMCA mesajinin koordinatlarini bul
            coords = driver.execute_script(r"""
                const norm = s => s.normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
                const n = arguments[0];
                const items = [];
                document.querySelectorAll('*').forEach(el => {
                    try {
                        const r = el.getBoundingClientRect();
                        if (r.width < 100 || r.height < 30 || r.height > 150) return;
                        if (r.width > window.innerWidth * 0.5) return;
                        const t = norm((el.innerText || '').trim());
                        if ((t.includes('copyright') || t.includes('telif')) && /20[12]\d/.test(t)) {
                            items.push({el, top: r.top, area: r.width * r.height, r});
                        }
                    } catch(e) {}
                });
                const leaves = items.filter(c => !items.some(o => o.el !== c.el && c.el.contains(o.el)));
                leaves.sort((a, b) => a.top - b.top);
                if (n < leaves.length) {
                    const r = leaves[n].r;
                    return JSON.stringify({
                        x: Math.round(r.x + r.width/2),
                        y: Math.round(r.y + r.height/2),
                        total: leaves.length
                    });
                }
                return null;
            """, idx)

            if not coords:
                break
            coords = json.loads(coords)

            # CDP ile gercek mouse tiklama
            try:
                driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
                    "type": "mousePressed", "x": coords["x"], "y": coords["y"],
                    "button": "left", "clickCount": 1
                })
                time.sleep(0.1)
                driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
                    "type": "mouseReleased", "x": coords["x"], "y": coords["y"],
                    "button": "left"
                })
            except Exception as e:
                sub(f"CDP click hatasi: {e}")
                break

            sub(f"DMCA #{idx+1}/{coords['total']} tiklandi ({coords['x']},{coords['y']})")
            time.sleep(4)

            # Panel basligindan DMCA tarihini cek
            import re
            dmca_date = driver.execute_script(r"""
                const dateRe = /(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+(?:Oca|Sub|Mar|Nis|May|Haz|Tem|Agu|Eyl|Eki|Kas|Ara)\s+\d{4}/i;
                const els = document.querySelectorAll('*');
                for (const el of els) {
                    const r = el.getBoundingClientRect();
                    if (r.left < 700 || r.width < 100 || r.height < 10 || r.height > 40) continue;
                    const t = (el.innerText || '').trim();
                    const m = t.match(dateRe);
                    if (m && t.length < 80) return m[0];
                }
                return null;
            """) or "?"
            sub(f"  tarih: {dmca_date}")

            # DMCA icerigi iframe icinde -- URL + itiraz linki cek
            from selenium.webdriver.common.by import By
            urls = []
            form_url = ""
            noise_re = r"chillingeffects|lumen|w3\.org|angular|gstatic|googleapis|google\.com|google\.co\.|g\.co|goo\.gl|youtube|creativecommons|schema\.org|fonts\.|cdn\."

            iframes = driver.find_elements(By.TAG_NAME, "iframe")
            for fi, iframe in enumerate(iframes):
                try:
                    driver.switch_to.frame(iframe)
                    iframe_text = driver.execute_script("return document.body ? document.body.innerText || '' : '';")
                    iframe_html = driver.execute_script("return document.body ? document.body.innerHTML || '' : '';")

                    if iframe_text and ("http" in iframe_text.lower() or "url" in iframe_text.lower()):
                        import re
                        found = re.findall(r'https?://[^\s<>"\'}{)(,\]\[]+', iframe_text)
                        for u in found:
                            u = u.rstrip(".,;)}>]")
                            if not re.search(noise_re, u) and len(u) > 15:
                                urls.append(u)

                    # Itiraz form URL'sini bul
                    if iframe_html and not form_url:
                        import re
                        fm = re.search(r'https://reportcontent\.google\.com/forms/counter_notice\?[^"\'<>\s]+', iframe_html)
                        if fm:
                            form_url = fm.group(0).rstrip(".,")

                    driver.switch_to.default_content()
                except Exception:
                    try:
                        driver.switch_to.default_content()
                    except Exception:
                        pass

            # Ana sayfadan da itiraz linkini ara
            if not form_url:
                form_url = driver.execute_script(r"""
                    const links = document.querySelectorAll('a[href]');
                    for (const a of links) {
                        const h = a.href || '';
                        if (h.includes('reportcontent.google.com/forms/counter_notice')) return h;
                    }
                    return '';
                """) or ""

            urls = list(set(urls))
            if urls:
                for u in urls:
                    all_urls.append({"url": u, "date": dmca_date})
                    sub(f"  → {u}")
            else:
                sub("  URL bulunamadi")

            # ── GSC'den itiraz formu doldur ──────────────────────────────
            if form_url and urls:
                sub(f"  Itiraz formu bulundu: {form_url[:80]}")
                _gsc_driver_closed = False
                try:
                    from dmca_bot import fill_counter_notice_form, record_submission, extract_reference_id
                    ref_id = extract_reference_id(form_url)

                    # GSC driver'ı düzgünce kapat (_kill_chrome tüm Chrome'ları öldürmesin)
                    sub("GSC driver kapatılıyor (form öncesi)...")
                    try:
                        driver.quit()
                    except Exception:
                        pass
                    _gsc_driver_closed = True

                    appeal_ok = fill_counter_notice_form(form_url, urls)

                    if appeal_ok and ref_id:
                        record_submission(ref_id, urls, form_url)

                    # Telegram bildirim
                    try:
                        from config import BotConfig as _cfg
                        from telegram_notify import send_telegram as _tg
                        _url_list = "\n".join(f"  • {u}" for u in urls[:10])
                        if appeal_ok:
                            _tg(_cfg.TELEGRAM_TOKEN, _cfg.TELEGRAM_CHAT_ID,
                                "🔔 <b>GSC DMCA İTİRAZ YAPILDI</b> ✅\n\n"
                                f"📌 <b>Kaynak:</b> GSC Bildirimi\n"
                                f"📋 <b>Domain:</b> {domain}\n"
                                f"📅 <b>Tarih:</b> {dmca_date}\n"
                                f"🔗 <b>Etkilenen URL'ler:</b>\n{_url_list}\n"
                                f"📝 <b>Ref ID:</b> {ref_id or '-'}\n\n"
                                f"✅ Counter-notice formu otomatik dolduruldu")
                        else:
                            _tg(_cfg.TELEGRAM_TOKEN, _cfg.TELEGRAM_CHAT_ID,
                                "⚠️ <b>GSC DMCA İTİRAZ BAŞARISIZ</b> ❌\n\n"
                                f"📌 <b>Kaynak:</b> GSC Bildirimi\n"
                                f"📋 <b>Domain:</b> {domain}\n"
                                f"🔗 <b>URL'ler:</b>\n{_url_list}\n\n"
                                f"❌ Form doldurulamadı, manuel itiraz gerekli\n"
                                f"🔗 {form_url[:100]}")
                    except Exception:
                        pass

                    sub(f"  Itiraz sonucu: {'OK' if appeal_ok else 'BASARISIZ'}")
                except Exception as e:
                    sub(f"  Itiraz hatasi: {e}")

                # GSC driver kapatıldıysa yeniden başlat
                if _gsc_driver_closed:
                    sub("GSC driver yeniden başlatılıyor...")
                    try:
                        driver = init_driver()
                    except Exception as reinit_err:
                        err(f"Driver yeniden başlatılamadı: {reinit_err}")
                        break

            elif urls and not form_url:
                sub("  Itiraz linki bulunamadi")

    # URL'leri tekil yap (ayni url'den sadece ilkini tut)
    seen = set()
    unique_urls = []
    for item in all_urls:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique_urls.append(item)

    return msgs, unique_urls, sec_list, None, driver


def check_google_dmca(driver, domain):
    """Google'da site:domain araması yaparak DMCA kaldırma uyarısı kontrol et."""
    import re
    try:
        driver.get(f"https://www.google.com/search?q=site:{domain}&num=20")
        time.sleep(3)

        if check_rate_limit(driver):
            return None

        page_text = driver.execute_script("return document.body ? document.body.innerText || '' : '';")
        if not page_text:
            return None

        pt = page_text.lower()
        has_dmca = any(k in pt for k in [
            "dmca", "telif", "copyright", "milenyum",
            "digital millennium", "dijital binyıl",
            "sonuç kaldırıldı", "result removed",
            "complaint", "şikayet", "lumendatabase",
            "chillingeffects"
        ])

        if has_dmca:
            # Kac sonuc kaldirilmis bul
            m = re.search(r'(\d+)\s*(?:sonuç|result|complaint)', pt)
            count = m.group(1) if m else "?"
            # Lumen linkini bul
            lumen_url = driver.execute_script(r"""
                const links = document.querySelectorAll('a[href]');
                for (const a of links) {
                    const h = a.href || '';
                    if (h.includes('lumendatabase') || h.includes('chillingeffects')) return h;
                }
                return null;
            """)
            return {"domain": domain, "count": count, "lumen": lumen_url}

        return None
    except Exception:
        return None

def main():
    header("GSC Mesaj + DMCA URL Okuyucu")

    info("Chrome baslatiliyor...")
    driver = init_driver()

    # Giris kontrolu
    driver.get("https://search.google.com/search-console")
    time.sleep(3)
    cur = driver.current_url

    if any(x in cur for x in ["accounts.google","signin","login","/about","welcome"]):
        sep = "─"*50
        print(f"\n{Y}{sep}")
        print("  Chrome acildi. Ilk kez calistiriyorsunuz.")
        print("  1) Google hesabiniza giris yapin")
        print("  2) GSC anasayfasini acin")
        print("  Giris algilaninca otomatik devam edecek...")
        print(f"{sep}{X}")
        login_timeout = 300
        for t in range(login_timeout):
            time.sleep(2)
            try:
                cur = driver.current_url
            except Exception:
                break
            if not any(x in cur for x in ["accounts.google","signin","login","/about","welcome"]):
                break
            if t % 15 == 0 and t > 0:
                info(f"Giris bekleniyor... ({t*2}s)")
        else:
            err("Giris zaman asimina ugradi (5 dk). Cikiliy.")
            driver.quit()
            sys.exit(1)
        ok("Giris algilandi, devam ediliyor...")
        time.sleep(2)
    else:
        ok("Oturum acik, giris gerekmez.")
        time.sleep(1)

    # GSC hesabindaki tum siteleri oku
    domains = read_domains_from_gsc(driver)
    ok(f"{len(domains)} site bulundu: {', '.join(domains[:5])}{'...' if len(domains) > 5 else ''}")

    # Daha once taranan domain'leri oku (devam icin)
    already_scanned = set()
    if os.path.exists(MESSAGES_FILE):
        with open(MESSAGES_FILE, encoding="utf-8") as f:
            for line in f:
                if line.startswith("## "):
                    d = line.strip().removeprefix("## ").split(" - ")[0].strip()
                    if d:
                        already_scanned.add(d)

    if already_scanned:
        ok(f"{len(already_scanned)} site daha once tarandi, kaldigi yerden devam edecek.")
    else:
        ts_str = dts()
        with open(MESSAGES_FILE,"w",encoding="utf-8") as f:
            f.write(f"# GSC Mesaj Tarama - {ts_str}\n# Domain: {len(domains)}\n")
        with open(DMCA_URLS_FILE,"w",encoding="utf-8") as f:
            f.write(f"# DMCA Etkilenen URL'ler - {ts_str}\n# domain | bildirim_tarihi | url\n\n")
        with open(SECURITY_FILE,"w",encoding="utf-8") as f:
            f.write(f"# Guvenlik Sorunlari - {ts_str}\n# domain | sorun\n\n")
        with open(DMCA_GOOGLE_FILE,"w",encoding="utf-8") as f:
            f.write(f"# Google Arama DMCA Kontrol - {ts_str}\n# GSC'de bildirim olmayip Google'da DMCA kaldirilmis domainler\n# domain | durum | lumen_link\n\n")

    stats = {}

    for i, domain in enumerate(domains, 1):
        if domain in already_scanned:
            continue
        if i > 1:
            time.sleep(DELAY_PER_SITE)
        print(f"{C}{B}[{i}/{len(domains)}]{X} {domain}", end="  ", flush=True)
        try:
            msgs, dmca_urls, sec_issues, google_dmca, driver = process_domain(driver, domain)

            if not msgs:
                print(f"{G}temiz{X}")
                continue

            important = [m for m in msgs if m["cat"] in ("DMCA","IZIN")]
            if important:
                print(f"{R}⚠ {len(msgs)} mesaj | {len(important)} kritik{X}")
                for m in important:
                    col = R if m["cat"]=="DMCA" else Y
                    parts = m["text"].split(" | ")
                    print(f"  {col}[{m['cat']:<8}]{X} {parts[0][:65]}  {E}{' | '.join(parts[1:3])}{X}")
            else:
                print(f"{Y}{len(msgs)} mesaj{X}")

            for m in msgs:
                stats[m["cat"]] = stats.get(m["cat"],0) + 1

            with open(MESSAGES_FILE,"a",encoding="utf-8") as f:
                f.write(f"\n## {domain} - {dts()}\n")
                for m in msgs:
                    f.write(f"[{m['cat']}] {m['text']}\n")

            if dmca_urls:
                with open(DMCA_URLS_FILE,"a",encoding="utf-8") as f:
                    for item in dmca_urls:
                        f.write(f"{domain} | {item['date']} | {item['url']}\n")
                        print(f"  {R}  └─ DMCA [{item['date']}] {item['url']}{X}")

        except Exception as e:
            print(f"{E}hata: {str(e)[:60]}{X}")
            # Driver kopmuş olabilir (form doldurucu _kill_chrome çağırdı), kontrol et
            try:
                driver.current_url
            except Exception:
                warn("Driver koptu, yeniden başlatılıyor...")
                try:
                    driver = init_driver()
                except Exception:
                    err("Driver yeniden başlatılamadı, çıkılıyor.")
                    break

    try: driver.quit()
    except: pass

    header("TARAMA OZETI")
    print(f"  Taranan       : {len(domains)} domain")
    print(f"  {R}DMCA          : {stats.get('DMCA',0)}{X}")
    print(f"  {Y}Izin/Sahip    : {stats.get('IZIN',0)}{X}")
    print(f"  {C}Dizin         : {stats.get('DIZIN',0)}{X}")
    print(f"  {E}Genel         : {stats.get('GENEL',0)}{X}")
    print(f"  {'─'*30}")
    print(f"  Mesajlar    → {MESSAGES_FILE}")
    print(f"  DMCA URL    → {DMCA_URLS_FILE}\n")

if __name__ == "__main__":
    main()
