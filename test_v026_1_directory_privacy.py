"""TeklifMotoru v0.26.1 — Dizin Gizliliği ve Test Kaydı Temizliği kabul testleri.

Çalıştırma:
    .\\python312\\python.exe test_v026_1_directory_privacy.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0261_privacy_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    path = Path(str(DB_FILE) + suffix)
    if path.exists():
        path.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0261_privacy_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0261_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "false"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:1600])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers=H(tok) if tok else {})


def get(path, tok=None):
    return c.get(path, headers=H(tok) if tok else {})


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def register_sme(email, company):
    r = post("/api/auth/register", {
        "email": email, "password": "V0261!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def supplier_id_by_email(email):
    db = main.SessionLocal()
    try:
        row = db.query(main.Supplier).filter(
            main.Supplier.email == email,
            main.Supplier.sme_id.is_(None)).first()
        return row.id if row else None
    finally:
        db.close()


# ---------- Sürüm, mimari ve arayüz işaretleri ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
check("supplier is_test column", "is_test" in {col.name for col in main.Supplier.__table__.columns})
kobi = c.get("/kobi").text
for marker in ["Talebe Davet Et", "Davet edildi", "Tedarikçilerim", "Dizin",
               "İletişim onaylı alıma kadar gizli", "tm-sup-section-title",
               "Davet linki hazır", "openDirectoryInvite"]:
    check("kobi marker " + marker, marker in kobi)
ted = c.get("/tedarikci").text
for marker in ["Firma Bilgileri", "Bilgileri Kaydet", "sup-profile-form",
               "sup_profile_name", "sup_profile_phone", "sup_profile_city",
               "sup_profile_about", "/supplier/profile"]:
    check("tedarikci marker " + marker, marker in ted)
check("magic link alıcı iletişimi", "Alıcı iletişimi" in main.SUPPLIER_HTML and "buyer_email" in main.SUPPLIER_HTML)
check("panel alıcı iletişimi", "Alıcı:" in main.SUPPLIER_PORTAL_HTML and "buyer_email" in main.SUPPLIER_PORTAL_HTML)

# ---------- Kurulum ----------
tok_a = register_sme("privacya@example.com", "Gizlilik A")
tok_b = register_sme("privacyb@example.com", "Gizlilik B")
r = post("/api/suppliers", {
    "name": "Kendi Rehberim", "email": "own-supplier@example.com",
    "phone": "05321110001", "categories": "ambalaj"}, tok_a)
check("own supplier", r.status_code == 200, r.text[-300:])
own_id = r.json()["id"]

r = post("/api/supplier/register", {
    "email": "dirprivacy1@example.com", "password": "DirPrivacy!Pass2026",
    "company_name": "Dizin Gizli Ambalaj", "phone": "05551112233",
    "city": "Kütahya", "about": "Dizin testi için ambalaj tedarikçisi",
    "categories": ["ambalaj"]})
check("directory register 1", r.status_code == 200 and r.json().get("directory") is True, r.text[-400:])
dir1_token = r.json()["token"]
d1_id = supplier_id_by_email("dirprivacy1@example.com")
check("directory id 1", bool(d1_id))

r = post("/api/supplier/register", {
    "email": "dirprivacy2@example.com", "password": "DirPrivacy!Pass2026",
    "company_name": "UI Test Gizlenecek", "phone": "05552223344",
    "city": "Ankara", "about": "is_test filtresi testi",
    "categories": ["ambalaj"]})
check("directory register 2", r.status_code == 200 and r.json().get("directory") is True, r.text[-400:])
d2_id = supplier_id_by_email("dirprivacy2@example.com")
check("directory id 2", bool(d2_id))

# is_test=True: kayıt silinmez, dizin API'sinde görünmez.
db = main.SessionLocal()
try:
    d2 = db.query(main.Supplier).filter(main.Supplier.id == d2_id).first()
    d2.is_test = True
    db.commit()
    check("is_test DB işaretlendi", d2.is_test is True)
finally:
    db.close()

# ---------- Yetkisiz erişim ----------
check("directory yetkisiz 401", get("/api/directory").status_code == 401)
check("directory detail yetkisiz 401", get(f"/api/directory/{d1_id}").status_code == 401)
check("supplier profile yetkisiz 401", post("/api/supplier/profile", {"name": "Deneme"}).status_code == 401)

# ---------- Onaylı alım öncesi: kişi bilgisi sunucuda gizli ----------
r = get("/api/directory", tok_a)
check("directory 200", r.status_code == 200, r.text[-300:])
directory = r.json()
by_id = {s["id"]: s for s in directory}
check("dizin D1 var", d1_id in by_id, [s.get("name") for s in directory])
check("is_test dizin API'sinde yok", d2_id not in by_id)
d1 = by_id[d1_id]
check("dizin e-posta null", "email" in d1 and d1["email"] is None, d1)
check("dizin telefon null", "phone" in d1 and d1["phone"] is None, d1)
check("dizin görünür alanlar", d1["name"] == "Dizin Gizli Ambalaj" and d1["city"] == "Kütahya"
      and d1["about"] and d1["categories"] == "ambalaj"
      and "rating_avg" in d1 and "rating_count" in d1, d1)
check("dizinde başka iletişim sızmıyor", all(
    not s.get("email") and not s.get("phone") for s in directory), directory)

r = get(f"/api/directory/{d1_id}", tok_a)
check("directory detail 200", r.status_code == 200, r.text[-300:])
dd = r.json()
check("directory detail maskeli", dd["email"] is None and dd["phone"] is None
      and dd["name"] == "Dizin Gizli Ambalaj", dd)
check("directory detail is_test 404", get(f"/api/directory/{d2_id}", tok_a).status_code == 404)

r = get("/api/suppliers", tok_a)
check("suppliers 200", r.status_code == 200, r.text[-300:])
sups = r.json()
s_by_id = {s["id"]: s for s in sups}
check("kendi tedarikçim iletişimi açık", s_by_id[own_id]["email"] == "own-supplier@example.com"
      and s_by_id[own_id]["phone"] == "05321110001", s_by_id.get(own_id))
check("dizin satırı masked", d1_id in s_by_id and s_by_id[d1_id]["phone"] is None
      and s_by_id[d1_id]["email"] is None, s_by_id.get(d1_id))
check("is_test suppliers listesinde yok", d2_id not in s_by_id)
check("suppliers dizin satırlarında iletişim yok", all(
    not s.get("phone") and not s.get("email") for s in sups if s.get("directory")), sups)

r = get("/api/directory", tok_b)
check("diğer KOBİ de maskeli", r.status_code == 200 and all(
    not s.get("phone") and not s.get("email") for s in r.json()), r.text[-300:])
check("diğer KOBİ detail maskeli", get(f"/api/directory/{d1_id}", tok_b).json()["phone"] is None)

# ---------- Tedarikçi paneli profil düzenleme ----------
r = post("/api/supplier/login", {"email": "dirprivacy1@example.com", "password": "DirPrivacy!Pass2026"})
check("supplier login", r.status_code == 200, r.text[-300:])
sup_tok = r.json()["token"]
panel = get("/api/supplier/panel", sup_tok)
check("panel profile mevcut", panel.status_code == 200 and panel.json()["profile"]["name"] == "Dizin Gizli Ambalaj"
      and panel.json()["profile"]["phone"] == "05551112233", panel.text[-400:])

new_profile = {"name": "Dizin Gizli Ambalaj A.Ş.", "phone": "05559998877",
               "city": "Bursa", "about": "Güncellenmiş kısa tanıtım"}
r = post("/api/supplier/profile", new_profile, sup_tok)
check("profile update 200", r.status_code == 200 and r.json()["profile"]["name"] == new_profile["name"], r.text[-300:])
panel2 = get("/api/supplier/panel", sup_tok).json()
check("profile panel yansıdı", panel2["profile"] == new_profile, panel2.get("profile"))
check("profile dizin yansıdı", get(f"/api/directory/{d1_id}", tok_a).json()["city"] == "Bursa")
check("profile ad 422", post("/api/supplier/profile", {"name": "A"}, sup_tok).status_code == 422)
check("profile about 422", post("/api/supplier/profile", {"name": "Geçerli Ad", "about": "x" * 2001}, sup_tok).status_code == 422)

# ---------- Award öncesi davet cevapları da kişi bilgisini sızdırmaz ----------
r = post("/api/rfqs", {
    "title": "Gizlilik Award Testi", "category": "ambalaj",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=5)),
    "items": [{"product_name": "Koli", "quantity": 1, "unit": "adet"}]}, tok_a)
check("privacy rfq", r.status_code == 200, r.text[-300:])
rfq = r.json()
item_id = rfq["items"][0]["id"]

r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [d1_id]}, tok_a)
check("magic link 200", r.status_code == 200 and r.json().get("links"), r.text[-400:])
link = r.json()["links"][0]
check("magic link cevabı davet öncesi maskeli", link.get("supplier_email") is None
      and link.get("supplier_phone") is None, link)
inv = get(f"/api/rfqs/{rfq['id']}/invitations", tok_a).json()["invitations"][0]
check("invitations davet öncesi maskeli", inv["supplier_email"] == "" and inv["supplier_phone"] == "", inv)

r = post(f"/api/public/magic/{link['token']}/quote", {
    "delivery_days": 2, "payment_terms_days": 0, "shipping_included": True,
    "notes": "gizlilik testi", "items": [{"rfq_item_id": item_id, "unit_price": 100}]})
check("privacy quote", r.status_code == 200, r.text[-400:])
quote_id = r.json()["quote_id"]
r = post(f"/api/rfqs/{rfq['id']}/award", {"quote_id": quote_id}, tok_a)
check("privacy award", r.status_code == 200, r.text[-300:])

# ---------- Award sonrası iletişim her iki tarafa açılır ----------
d1_after = get(f"/api/directory/{d1_id}", tok_a).json()
check("award sonrası directory iletişim açık", d1_after["phone"] == "05559998877"
      and d1_after["email"] == "dirprivacy1@example.com", d1_after)
row_after = next(s for s in get("/api/directory", tok_a).json() if s["id"] == d1_id)
check("award sonrası dizin listesi açık", row_after["phone"] == "05559998877"
      and row_after["email"] == "dirprivacy1@example.com", row_after)
sup_row_after = next(s for s in get("/api/suppliers", tok_a).json() if s["id"] == d1_id)
check("award sonrası suppliers açık", sup_row_after["phone"] == "05559998877"
      and sup_row_after["email"] == "dirprivacy1@example.com", sup_row_after)
check("diğer KOBİ hâlâ maskeli", get(f"/api/directory/{d1_id}", tok_b).json()["phone"] is None)
inv_after = next(i for i in get(f"/api/rfqs/{rfq['id']}/invitations", tok_a).json()["invitations"]
                 if i["supplier_id"] == d1_id)
check("award sonrası invitations açık", inv_after["supplier_phone"] == "05559998877"
      and inv_after["supplier_email"] == "dirprivacy1@example.com", inv_after)

public_after = get(f"/api/public/magic/{link['token']}")
check("public magic 200", public_after.status_code == 200, public_after.text[-300:])
check("kazanan tedarikçi alıcı e-postasını görür", public_after.json().get("buyer_email") == "privacya@example.com",
      public_after.json())
panel3 = get("/api/supplier/panel", sup_tok).json()
won = [q for q in panel3["my_quotes"] if q["status"] == "won"]
check("tedarikçi paneli kazanan alıcı e-postası", bool(won) and won[0].get("buyer_email") == "privacya@example.com", won)

# ---------- is_test kaydı DB'de duruyor ----------
db = main.SessionLocal()
try:
    d2_db = db.query(main.Supplier).filter(main.Supplier.id == d2_id).first()
    check("is_test kaydı DB'den silinmedi", d2_db is not None and d2_db.name == "UI Test Gizlenecek"
          and d2_db.is_test is True)
    check("dizin dışı kayıt sayısı korunuyor", db.query(main.Supplier).filter(
        main.Supplier.email == "dirprivacy2@example.com").count() == 1)
finally:
    db.close()

print(f"\nALL {passed} CHECKS PASSED")
try:
    main.engine.dispose()
except Exception:
    pass
for suffix in ("", "-wal", "-shm"):
    pth = Path(str(DB_FILE) + suffix)
    if pth.exists():
        try:
            pth.unlink()
        except PermissionError:
            pass
