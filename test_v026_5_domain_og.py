"""TeklifOfisi v0.26.6 — Özel alan adı, WhatsApp OG önizleme ve destek yolu (P0-11).

Çalıştırma:
    .\\python312\\python.exe test_v026_5_domain_og.py
"""
import html
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0265_domain_og_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0265_domain_og_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0265_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "false"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
os.environ["APP_BASE_URL"] = "https://teklifofisi.com"
SUPPORT = "WhatsApp destek: 0555 111 22 33"
os.environ["SUPPORT_CONTACT"] = SUPPORT
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL", "CORS_ORIGINS"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:2000])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def register_sme(email, company):
    r = c.post("/api/auth/register", json={
        "email": email, "password": "V0265!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-400:])
    return r.json()["token"]


def add_supplier(tok, name, email, phone):
    r = c.post("/api/suppliers", json={
        "name": name, "email": email, "phone": phone, "categories": "ambalaj"},
        headers=H(tok))
    check("supplier " + name, r.status_code == 200, r.text[-400:])
    return r.json()["id"]


def create_rfq(tok, title, product):
    r = c.post("/api/rfqs", json={
        "title": title, "category": "ambalaj",
        "deadline": (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(),
        "items": [{"product_name": product, "quantity": 10, "unit": "adet"}],
    }, headers=H(tok))
    check("rfq " + title, r.status_code == 200, r.text[-600:])
    return r.json()


def og_content(head, prop):
    m = re.search(r'<meta property="' + re.escape(prop) + r'" content="([^"]*)"/>', head)
    return html.unescape(m.group(1)) if m else None


# ---------- Sürüm ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)

# ---------- Veri ----------
tok = register_sme("og265@example.com", "OG 265 Gıda")
phone = "0555 123 45 67"
sid = add_supplier(tok, "OG 265 Tedarik", "og265sup@example.com", phone)
rfq = create_rfq(tok, "OG Gizlilik Talebi", "Çok Gizli Zeytinyağı")
rid = rfq["id"]

r = c.post(f"/api/rfqs/{rid}/magic-links", json={"supplier_ids": [sid]}, headers=H(tok))
check("magic link olusturuldu", r.status_code == 200, r.text[-600:])
link = r.json()["links"][0]
token = link["token"]

# ---------- APP_BASE_URL tek kaynak ----------
check("magic_url APP_BASE_URL kullanir",
      link["magic_url"] == "https://teklifofisi.com/teklif/" + token, link["magic_url"])
check("geriye uyumlu url alani goreli kalir", link["url"] == "/teklif/" + token, link.get("url"))

r = c.post(f"/api/rfqs/{rid}/quick-invite", json={
    "supplier_name": "Hızlı OG Tedarik", "phone": "0555 777 66 55",
    "email": "og265quick@example.com"}, headers=H(tok))
check("quick invite 200", r.status_code == 200, r.text[-500:])
quick = r.json()
check("quick invite magic_url APP_BASE_URL kullanir",
      quick["magic_url"].startswith("https://teklifofisi.com/teklif/"), quick.get("magic_url"))
check("quick invite mesaji ayni mutlak adresi tasir",
      quick["magic_url"] in quick["message_text"], quick.get("message_text"))

inv = c.get(f"/api/rfqs/{rid}/invitations",
            headers={**H(tok), "X-Forwarded-Proto": "https"})
inv_items = inv.json().get("invitations", []) if inv.status_code == 200 else []
check("davet listesi APP_BASE_URL ile https mutlak link dondurur",
      inv.status_code == 200 and len(inv_items) >= 1 and
      all(str(i.get("magic_url", "")).startswith("https://teklifofisi.com/teklif/")
          for i in inv_items), inv.text[:500])

# ---------- OG etiketleri ----------
logo = c.get(f"/teklif/{token}")
check("magic link HTML 200", logo.status_code == 200, logo.status_code)
page = logo.text
check("head ayristirilabildi", "<head>" in page and "</head>" in page)
head = page.split("<head>", 1)[1].split("</head>", 1)[0]

expected_title = "OG 265 Gıda sizden fiyat istiyor — TeklifOfisi"
check("og:title dogru firma adiyla olusur", og_content(head, "og:title") == expected_title,
      og_content(head, "og:title"))
check("og:description dogru olusur",
      og_content(head, "og:description") == "TeklifOfisi ile üye olmadan 1 dakikada fiyat verin. Kapalı zarf garantisi.",
      og_content(head, "og:description"))
check("og:site_name TeklifOfisi", og_content(head, "og:site_name") == "TeklifOfisi",
      og_content(head, "og:site_name"))
check("og:image tam URL statik marka gorseli",
      og_content(head, "og:image") == "https://teklifofisi.com/og-teklifofisi.png",
      og_content(head, "og:image"))

og_tags = re.findall(r'<meta property="og:[^>]+>', head)
og_block = " ".join(og_tags)
check("yalnizca gerekli OG etiketleri vardir",
      len(og_tags) == 4 and all(p in head for p in
      ('property="og:title"', 'property="og:description"', 'property="og:image"',
       'property="og:site_name"')), og_tags)
forbidden = ["Çok Gizli Zeytinyağı", "OG Gizlilik Talebi", phone, phone.replace(" ", ""),
             "og265sup@example.com", "og265@example.com", token, "999999"]
for value in forbidden:
    check("OG gizlilik: '" + value[:24] + "' yok", value not in og_block, og_block)
    check("head gizlilik: '" + value[:24] + "' yok", value not in head, head[:500])

img = c.get("/og-teklifofisi.png")
check("OG gorseli yayinlanir", img.status_code == 200 and
      img.headers.get("content-type", "").startswith("image/png") and
      img.content[:8] == b"\x89PNG\r\n\x1a\n", (img.status_code, img.headers.get("content-type")))
check("OG gorseli bos degil", len(img.content) > 1000, len(img.content))
legacy_img = c.get("/og-teklifmotoru.png")
check("eski OG gorseli geriye uyumlu yayinlanir", legacy_img.status_code == 200 and
      legacy_img.content == Path("og-teklifmotoru.png").read_bytes(), legacy_img.status_code)

# ---------- email_enabled=false destek bilgisi ----------
kobi = c.get("/kobi")
check("KOBİ sifremi unuttum destek bilgisi gosterir",
      kobi.status_code == 200 and SUPPORT in kobi.text and 'id="forgot-support"' in kobi.text,
      kobi.text[kobi.text.find("forgot-form"):kobi.text.find("forgot-form") + 600])
check("KOBİ e-posta kapaliyken form alanlari gizli",
      'id="forgot-fields" hidden' in kobi.text, "forgot-fields hidden yok")
ted = c.get("/tedarikci")
check("Tedarikci sifremi unuttum destek bilgisi gosterir",
      ted.status_code == 200 and SUPPORT in ted.text and 'id="sup-forgot-support"' in ted.text,
      ted.text[ted.text.find("sup-forgot-form"):ted.text.find("sup-forgot-form") + 600])
check("Tedarikci e-posta kapaliyken form alanlari gizli",
      'id="sup-forgot-fields" hidden' in ted.text, "sup-forgot-fields hidden yok")

fa = c.post("/api/auth/forgot-password", json={"email": "og265@example.com"})
check("KOBİ forgot API email kapali + destek",
      fa.status_code == 200 and fa.json().get("email_enabled") is False and
      fa.json().get("support_contact") == SUPPORT and SUPPORT in fa.json().get("support_message", ""),
      fa.text[:500])
fs = c.post("/api/supplier/forgot-password", json={"email": "og265sup@example.com"})
check("Tedarikci forgot API email kapali + destek",
      fs.status_code == 200 and fs.json().get("email_enabled") is False and
      fs.json().get("support_contact") == SUPPORT and SUPPORT in fs.json().get("support_message", ""),
      fs.text[:500])

os.environ["SUPPORT_CONTACT"] = ""
try:
    kobi_default = c.get("/kobi")
    check("SUPPORT_CONTACT bosken guvenli varsayilan aciklama",
          kobi_default.status_code == 200 and main.SUPPORT_DEFAULT_MESSAGE in kobi_default.text and
          SUPPORT not in kobi_default.text, main.SUPPORT_DEFAULT_MESSAGE)
    default_api = c.post("/api/auth/forgot-password", json={"email": "og265@example.com"})
    check("bos SUPPORT_CONTACT API guvenli varsayilan doner",
          default_api.status_code == 200 and default_api.json().get("support_contact") == "" and
          default_api.json().get("support_message") == main.SUPPORT_DEFAULT_MESSAGE,
          default_api.text[:400])
finally:
    os.environ["SUPPORT_CONTACT"] = SUPPORT

# ---------- APP_BASE_URL tanimsizken istek host'una guvenli fallback ----------
os.environ.pop("APP_BASE_URL", None)
try:
    r = c.post(f"/api/rfqs/{rid}/magic-links", json={"supplier_ids": [sid]}, headers=H(tok))
    check("fallback magic link 200", r.status_code == 200, r.text[-500:])
    fb_link = r.json()["links"][0]
    check("APP_BASE_URL yokken istek host'u kullanilir",
          fb_link["magic_url"] == "http://testserver/teklif/" + fb_link["token"],
          fb_link["magic_url"])
    old = c.get(f"/api/public/magic/{token}")
    check("eski token yeni taban adreste de calisir",
          old.status_code == 200 and old.json().get("rfq", {}).get("title") == "OG Gizlilik Talebi",
          old.text[:300])
    old_page = c.get(f"/teklif/{token}")
    old_head = old_page.text.split("<head>", 1)[1].split("</head>", 1)[0]
    check("eski token OG basligi yeni taban adreste korunur",
          og_content(old_head, "og:title") == expected_title, og_content(old_head, "og:title"))
    check("fallback OG gorseli istek host'undan tam URL olur",
          og_content(old_head, "og:image") == "http://testserver/og-teklifofisi.png",
          og_content(old_head, "og:image"))
    inv_https = c.get(f"/api/rfqs/{rid}/invitations",
                      headers={**H(tok), "X-Forwarded-Proto": "https"})
    inv_https_items = inv_https.json().get("invitations", []) if inv_https.status_code == 200 else []
    check("APP_BASE_URL yokken X-Forwarded-Proto https linki https yapar",
          inv_https.status_code == 200 and len(inv_https_items) >= 1 and
          all(str(i.get("magic_url", "")).startswith("https://testserver/teklif/")
              for i in inv_https_items), inv_https.text[:500])
finally:
    os.environ["APP_BASE_URL"] = "https://teklifofisi.com"

r = c.post(f"/api/rfqs/{rid}/magic-links", json={"supplier_ids": [sid]}, headers=H(tok))
check("APP_BASE_URL geri gelince yeni link onu kullanir",
      r.status_code == 200 and r.json()["links"][0]["magic_url"].startswith("https://teklifofisi.com/teklif/"),
      r.text[-400:])

print("ALL_V026_5_DOMAIN_OG_TESTS_PASSED", passed)
