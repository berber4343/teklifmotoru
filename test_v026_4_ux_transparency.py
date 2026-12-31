"""TeklifMotoru v0.26.4 — Bildirim, saat dilimi, teslim alanları ve AI şeffaflığı.

Çalıştırma:
    .\\python312\\python.exe test_v026_4_ux_transparency.py
"""
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0264_ux_transparency_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0264_ux_transparency_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0264_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "true"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL"):
    os.environ.pop(key, None)

import main  # noqa: E402
from ai_extractor import (resolve_relative_deadline, istanbul_today,  # noqa: E402
                          _RFQ_SCHEMA_HINT)
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect as sa_inspect  # noqa: E402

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
        "email": email, "password": "V0264!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def add_supplier(tok, name, email):
    r = c.post("/api/suppliers", json={
        "name": name, "email": email, "phone": "05550001234",
        "categories": "ambalaj"}, headers=H(tok))
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


def create_rfq(tok, title, extra=None):
    body = {
        "title": title, "category": "ambalaj",
        "deadline": (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(),
        "items": [{"product_name": "Koli", "quantity": 10, "unit": "adet"}],
    }
    if extra:
        body.update(extra)
    r = c.post("/api/rfqs", json=body, headers=H(tok))
    check("rfq " + title, r.status_code == 200, r.text[-500:])
    return r.json()


def magic_link(tok, rfq_id, supplier_id):
    r = c.post(f"/api/rfqs/{rfq_id}/magic-links",
               json={"supplier_ids": [supplier_id]}, headers=H(tok))
    check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
    return r.json()["links"][0]["token"]


def submit_quote(token, item_id, price):
    return c.post(f"/api/public/magic/{token}/quote", json={
        "delivery_days": 2, "payment_type": "single_term",
        "payment_terms_days": 30, "shipping_included": True,
        "shipping_type": "included", "notes": "v0.26.4 testi",
        "items": [{"rfq_item_id": item_id, "unit_price": price}]})


# ---------- Sürüm, expand-only şema, ortak saat yardımcısı ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
for col in ("delivery_city", "delivery_district", "desired_delivery_date"):
    check("Rfq model column " + col, col in {x.name for x in main.Rfq.__table__.columns})
    check("DB rfq column " + col, col in {x["name"] for x in sa_inspect(main.engine).get_columns("rfq")})
main._ensure_expand_only_columns()
check("expand-only idempotent", "desired_delivery_date" in
      {x["name"] for x in sa_inspect(main.engine).get_columns("rfq")})


def utc_to_istanbul_text(dt):
    return main._istanbul_text(dt)


check("sunucu saati 05:21 (02:21 UTC kayması yok)",
      utc_to_istanbul_text(datetime(2026, 12, 31, 2, 21)) == "31.12.2026 05:21")
check("goreli tarih referansi 31 Aralik 2026 Persembe",
      istanbul_today(datetime(2026, 12, 31, 20, 59, tzinfo=timezone.utc)) == date(2026, 12, 31))
check("haftaya sali -> 5 Ocak 2027",
      resolve_relative_deadline("haftaya salı", date(2026, 12, 31)) == date(2027, 1, 5),
      resolve_relative_deadline("haftaya salı", date(2026, 12, 31)))
check("cuma -> 1 Ocak 2027",
      resolve_relative_deadline("cuma", date(2026, 12, 31)) == date(2027, 1, 1))
check("yarin -> 1 Ocak 2027",
      resolve_relative_deadline("yarın", date(2026, 12, 31)) == date(2027, 1, 1))
check("goreli ifade yoksa None", resolve_relative_deadline("10 kg domates", date(2026, 12, 31)) is None)

kobi = c.get("/kobi").text
magic_page = c.get("/teklif/testtoken").text
hesapla = c.get("/hesapla").text
portal = c.get("/tedarikci").text
admin = c.get("/yonetim").text
ui_js = c.get("/ui.js").text
for page_name, page in (("kobi", kobi), ("magic", magic_page), ("hesapla", hesapla),
                        ("tedarikci", portal), ("yonetim", admin)):
    check("ortak saat yardimcisi " + page_name,
          'id="tm-v0264-time"' in page and 'Europe/Istanbul' in page and "window.TMTime" in page)
check("sunucu/istemci tarih gosterimi ortak fonksiyonda",
      'timeZone:TZ' in kobi and "function fmtDateTime(value)" in kobi
      and 'new Date(q.created_at).toLocaleString("tr-TR")' not in kobi)

# ---------- P0-6: Yeni form, hatırlama, API geriye uyumu ----------
for marker in ('id="rfq_delivery_city"', 'id="rfq_delivery_district"',
               'id="rfq_desired_delivery_date"', 'id="rfq_deadline" required',
               'list="tm-city-list"', 'autocomplete="address-level1"',
               'id="tm-city-list"', "tmDeliveryCity", "tmDeliveryDistrict"):
    check("form marker " + marker, marker in kobi)
check("son teklif varsayilani +2 gun", "TMTime.addDays(new Date(),2)" in kobi)
check("istenen teslim opsiyonel (required yok)",
      'id="rfq_desired_delivery_date" required' not in kobi)
check("form gonderimi teslim alanlarini yazar",
      "delivery_city:deliveryCity" in kobi and "delivery_district:deliveryDistrict" in kobi
      and "desired_delivery_date:desired" in kobi)
check("detay uc alani gosterir",
      'id: "rfq-delivery-info"' in kobi and 'TMTime.fmtDate(currentRfq.desired_delivery_date)' in kobi
      and "Teslim yeri:" in kobi)
check("magic uc alani gosterir",
      'id="delivery-info"' in magic_page and 'TMTime.fmtDate(info.rfq.desired_delivery_date)' in magic_page
      and "Teslim yeri:" in magic_page)

tok = register_sme("ux264@example.com", "UX 264 Gıda")
s1 = add_supplier(tok, "UX Tedarik 1", "ux264s1@example.com")
s2 = add_supplier(tok, "UX Tedarik 2", "ux264s2@example.com")
legacy_rfq = create_rfq(tok, "Eski Istemci Alani Yok")
check("eski istemci yeni alan gondermeden calisir",
      legacy_rfq["delivery_city"] is None and legacy_rfq["delivery_district"] is None
      and legacy_rfq["desired_delivery_date"] is None, legacy_rfq)
delivery_rfq = create_rfq(tok, "Teslim Yerli Talep", {
    "delivery_city": "İstanbul", "delivery_district": "Kadıköy",
    "desired_delivery_date": "2027-01-10",
})
check("yeni alanlar kaydedilir", delivery_rfq["delivery_city"] == "İstanbul"
      and delivery_rfq["delivery_district"] == "Kadıköy"
      and delivery_rfq["desired_delivery_date"] == "2027-01-10", delivery_rfq)
detail = c.get(f"/api/rfqs/{delivery_rfq['id']}", headers=H(tok)).json()
check("talep detayi teslim alanlari", detail["delivery_city"] == "İstanbul"
      and detail["delivery_district"] == "Kadıköy"
      and detail["desired_delivery_date"] == "2027-01-10", detail)
dup = c.post(f"/api/rfqs/{delivery_rfq['id']}/duplicate", headers=H(tok)).json()
check("kopya teslim alanlarini tasir", dup["delivery_city"] == "İstanbul"
      and dup["delivery_district"] == "Kadıköy"
      and dup["desired_delivery_date"] == "2027-01-10", dup)

# ---------- Magic link: üç alan, açık adres yok ----------
ml = magic_link(tok, delivery_rfq["id"], s1)
pub = c.get(f"/api/public/magic/{ml}").json()
check("magic teslim alanlari", pub["rfq"]["delivery_city"] == "İstanbul"
      and pub["rfq"]["delivery_district"] == "Kadıköy"
      and pub["rfq"]["desired_delivery_date"] == "2027-01-10", pub)
check("magic acik sokak adresi alani yok",
      "street_address" not in pub["rfq"] and "address" not in pub["rfq"]
      and "address" not in pub, pub["rfq"])

# ---------- P0-7: zil, onboarding, mobil menü, sayaç birliği ----------
bell_html = kobi.split('id="tm-notif-bell"', 1)[1][:160]
check("bildirim zili display:none kilidi kalkti",
      'style="display:none"' not in bell_html and 'aria-label="Bildirimler"' in bell_html, bell_html)
check("zil her zaman gorunur ve sayac gunceller",
      'bell.style.display=""' in kobi and 'count.textContent=data.unread?String(data.unread):""' in kobi
      and 'bell.style.display=data.unread?"":"none"' not in kobi)
check("onboarding css kilidi kalkti", ".tm-v024 #onboarding-card{display:none" not in kobi)
check("mobil alt menude Genel Bakis",
      'data-tm-nav="overview">Genel Bakış</button>' in kobi
      and 'overview:["overview","Genel Bakış"]' in kobi)
check("liste ve Genel Bakis ayni teklif kurali",
      "function activeCount(r){ return r.quote_count||0; }" in kobi
      and "const activeCount = (r) => r.quote_count||0;" in kobi
      and 'meta.appendChild(mk("span","",active+" teklif"))' in kobi)

# ---------- Bildirim sayacı gerçek API verisiyle ----------
db = main.SessionLocal()
try:
    sme = db.query(main.Sme).filter(main.Sme.email == "ux264@example.com").first()
    main.add_notification(db, "sme", str(sme.id), "Test bildirimi", "Okunmamış sayaç", "/kobi")
    db.commit()
finally:
    db.close()
notifs = c.get("/api/notifications", headers=H(tok)).json()
check("api okunmamis bildirim sayisi", notifs["unread"] == 1
      and any(n["title"] == "Test bildirimi" for n in notifs["notifications"]), notifs)

# ---------- Teklif sayacı: reddedilen de gelmiş tekliftir ----------
quote_rfq = create_rfq(tok, "Sayac Birligi", {"delivery_city": "Ankara", "delivery_district": "Çankaya"})
item_id = quote_rfq["items"][0]["id"]
ml1 = magic_link(tok, quote_rfq["id"], s1)
ml2 = magic_link(tok, quote_rfq["id"], s2)
r1 = submit_quote(ml1, item_id, "100")
r2 = submit_quote(ml2, item_id, "90")
check("iki teklif gonderildi", r1.status_code == 200 and r2.status_code == 200, r1.text + r2.text)
q1 = r1.json()["quote_id"]
rej = c.post(f"/api/rfqs/{quote_rfq['id']}/quotes/{q1}/reject",
             json={"reason": "test"}, headers=H(tok))
check("bir teklif reddedildi", rej.status_code == 200, rej.text[-300:])
listed = c.get("/api/rfqs", headers=H(tok)).json()
listed_q = next(r for r in listed if r["id"] == quote_rfq["id"])
overview = c.get("/api/kobi/overview-stats", headers=H(tok)).json()
check("liste quote_count reddedileni de sayar", listed_q["quote_count"] == 2
      and listed_q["active_quote_count"] == 1, listed_q)
check("Genel Bakis toplami ayni kural", overview["quotes_total"] == 2, overview)

# ---------- P0-10: unparsed_note ----------
ai = c.post("/api/ai/draft-rfq", data={"raw_text": "Domates 10'lu"}, headers=H(tok))
check("AI unparsed_note dondurur", ai.status_code == 200, ai.text[-800:])
ai_items = ai.json()["items"]
check("10'lu kaybolmaz, satir notuna yazilir",
      any((it.get("unparsed_note") or "") == "10'lu — paket içi adet mi?" for it in ai_items),
      ai_items)
check("satir notu kullaniciya gosterilir",
      "Şunu anlayamadım: " in kobi and "TMAiSetRowNote" in kobi
      and "it.unparsed_note" in kobi and ".tm-unparsed-note" in kobi)

ai_q = c.post(f"/api/public/magic/{ml1}/ai-draft-quote",
              data={"raw_text": "Koli 10'lu 50 TL"})
check("teklif AI unparsed_note dondurur", ai_q.status_code == 200, ai_q.text[-800:])
check("teklif satir notu kaybolmaz",
      any((it.get("unparsed_note") or "") == "10'lu — paket içi adet mi?"
          for it in ai_q.json()["items"]), ai_q.json())
check("teklif satir notu da gosterilir", "it.unparsed_note" in magic_page
      and "TMAiSetRowNote" in magic_page)

# ---------- Göreli tarih API'de Python tarafından hesaplanır ----------
relative = c.post("/api/ai/draft-rfq", data={"raw_text": "haftaya salı 100 kg domates"},
                  headers=H(tok))
expected_relative = resolve_relative_deadline("haftaya salı")
check("goreli tarih API sonucu", relative.status_code == 200
      and relative.json()["deadline_suggestion_iso"].startswith(expected_relative.isoformat()),
      relative.text[-800:])
check("goreli tarih sonu gun sonu Istanbul", "+03:00" in relative.json()["deadline_suggestion_iso"]
      and "T23:59" in relative.json()["deadline_suggestion_iso"], relative.json())
check("AI semasi goreli tarihi hesaplamayi yasaklar",
      "göreli tarihleri HESAPLAMA" in _RFQ_SCHEMA_HINT)

# ---------- Teknik hatalar sade Türkçe ----------
bad = c.post("/api/ai/draft-rfq", data={"raw_text": "__mock_timeout__"}, headers=H(tok))
low_detail = str(bad.json().get("detail", "")).lower()
check("AI timeout kullanici dilinde", bad.status_code == 502
      and "yapay zekâ" in low_detail and "timeout" not in low_detail
      and "json" not in low_detail and "traceback" not in low_detail, bad.text)
bad_json = c.post("/api/ai/draft-rfq", data={"raw_text": "__mock_bad_json__"}, headers=H(tok))
low_detail2 = str(bad_json.json().get("detail", "")).lower()
check("AI bozuk yanit kullanici dilinde", bad_json.status_code == 502
      and "json" not in low_detail2 and "traceback" not in low_detail2, bad_json.text)
check("istemci hata cevirici ve sade mesajlar",
      "window.TMAiFriendlyError" in kobi and "İnternet bağlantınızda bir sorun" in kobi
      and "Yapay zekâdan anlaşılır bir yanıt alamadık" in kobi)

# ---------- Dolu form üzerine şablon / ikinci AI taslağı ----------
for label in ("Listeye Ekle", "Değiştir", "Vazgeç"):
    check("onay secenegi " + label, ('label:"' + label + '"') in kobi and ('label:"' + label + '"') in magic_page)
check("sablon dolu formda onay ister", "async function" in kobi
      and "hasRfqFormContent()" in kobi and "window.uiChoice" in kobi
      and "applyRfqTemplate(t,mode)" in kobi)
check("ikinci AI taslagi dolu formda onay ister", "async function apply(data)" in kobi
      and "hasFormContent()" in kobi and "mode===\"cancel\"" in kobi)
check("secilen mod listeye ekler veya degistirir",
      'if(!adding) wrap.innerHTML="";' in kobi and "if(adding && alreadyFilled)" in magic_page)
check("uiChoice uc secenekli modal sunar", "window.uiChoice = function" in ui_js
      and "Array.isArray(opts.actions)" in ui_js)

# ---------- JS sözdizimi (varsa Node) ----------
try:
    import re
    import shutil
    import subprocess
    import tempfile
    node = shutil.which("node")
    if not node:
        candidate = Path(r"C:\Users\tunahan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe")
        node = str(candidate) if candidate.exists() else None
    if node:
        for page_name, page in (("kobi", kobi), ("magic", magic_page)):
            blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page, re.S)
            for idx, block in enumerate(blocks):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as f:
                    f.write(block)
                    path = f.name
                try:
                    proc = subprocess.run([node, "--check", path], capture_output=True, text=True)
                    check(f"JS sozdizimi {page_name}/{idx}", proc.returncode == 0, proc.stderr[-600:])
                finally:
                    Path(path).unlink(missing_ok=True)
except Exception as exc:
    check("JS sozdizimi kontrolu calisti", False, exc)

print(f"\nALL {passed} CHECKS PASSED")
try:
    main.engine.dispose()
except Exception:
    pass
