"""TeklifMotoru v0.25.5 — Rehber Dışı Tedarikçiye Hızlı Link kabul testleri (v0.26.0 regresyonu).

Çalıştırma:
    .\\python312\\python.exe test_v025_5_quick_invite.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0255_quick_invite_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0255_quick_invite_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0255_Secret_NotDefault_123"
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
        print("FAIL", name, str(extra)[:1400])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers=H(tok) if tok else {})


h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)

# UI işaretleri
kobi = c.get("/kobi").text
for marker in ["tm-quick-invite-card", "Rehber Dışı Tedarikçiye Hızlı Link Üret",
               "Tedarikçi / Firma Adı *", "WhatsApp Telefonu (opsiyonel)", "Link Üret",
               "Linki Kopyala", "WhatsApp'tan Gönder", "ensureQuickInviteCard",
               "/quick-invite", "iPhone (Safari): Alt çubuktaki Paylaş simgesi → Ana Ekrana Ekle."]:
    check("kobi marker " + marker, marker in kobi)
check("quick invite textContent kullanımı", "textContent" in kobi and 'res.supplier_name' in kobi)

# Kurulum
r = post("/api/auth/register", {"email": "quicka@example.com", "password": "QuickA!Pass2026", "company_name": "Hızlı A Gıda"})
check("register A", r.status_code == 200, r.text[-300:])
tok_a = r.json()["token"]
r = post("/api/auth/register", {"email": "quickb@example.com", "password": "QuickB!Pass2026", "company_name": "Hızlı B Gıda"})
check("register B", r.status_code == 200, r.text[-300:])
tok_b = r.json()["token"]


def add_supplier(name, phone=None, email=None):
    body = {"name": name, "categories": "sebze_meyve"}
    if phone is not None:
        body["phone"] = phone
    if email is not None:
        body["email"] = email
    r = post("/api/suppliers", body, tok_a)
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


s_ege = add_supplier("Ege Sebze", "05321234567", "ege@example.com")
s_num = add_supplier("Numara Mevcut", "05551112233")
s_empty_phone = add_supplier("Telefonsuz Mevcut")
check("supplier seed ids", len({s_ege, s_num, s_empty_phone}) == 3)


def create_rfq(title, deadline, sme_tok=tok_a):
    body = {"title": title, "category": "sebze_meyve",
            "items": [{"product_name": "Domates", "quantity": 10, "unit": "kg"}]}
    if deadline is not None:
        body["deadline"] = iso(deadline)
    r = post("/api/rfqs", body, sme_tok)
    check("create rfq " + title, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


rid = create_rfq("Hızlı Davet Talebi", datetime.now(timezone.utc) + timedelta(days=5))
expired_id = create_rfq("Süresi Dolmuş Hızlı Davet", datetime.now(timezone.utc) - timedelta(days=1))
closed_id = create_rfq("Kapalı Hızlı Davet", datetime.now(timezone.utc) + timedelta(days=5))
awarded_id = create_rfq("Onaylanmış Hızlı Davet", datetime.now(timezone.utc) + timedelta(days=5))


def set_status(rfq_id, status):
    db = main.SessionLocal()
    try:
        rfq = db.query(main.Rfq).filter(main.Rfq.id == rfq_id).first()
        rfq.status = status
        db.commit()
    finally:
        db.close()


set_status(closed_id, "closed")
set_status(awarded_id, "awarded")


def quick(rfq_id, supplier_name, phone=None, email=None, tok=tok_a):
    body = {"supplier_name": supplier_name, "phone": phone, "email": email}
    return post(f"/api/rfqs/{rfq_id}/quick-invite", body, tok)


def event_count():
    db = main.SessionLocal()
    try:
        return db.query(main.ProductEvent).filter(main.ProductEvent.event_name == "invite_sent").count()
    finally:
        db.close()


def magic_count(rfq_id, supplier_id):
    db = main.SessionLocal()
    try:
        return db.query(main.MagicLink).filter(main.MagicLink.rfq_id == rfq_id,
                                                main.MagicLink.supplier_id == supplier_id).count()
    finally:
        db.close()


def latest_invite_meta():
    db = main.SessionLocal()
    try:
        row = db.query(main.ProductEvent).filter(main.ProductEvent.event_name == "invite_sent").order_by(
            main.ProductEvent.id.desc()).first()
        return json.loads(row.meta_json or "{}") if row else {}
    finally:
        db.close()


# --- Yetki / sahiplik / durum ---
r = c.post(f"/api/rfqs/{rid}/quick-invite", json={"supplier_name": "Yetkisiz", "phone": None, "email": None})
check("quick invite yetkisiz 401", r.status_code == 401, r.text[:200])
r = quick(rid, "Başka KOBİ", tok=tok_b)
check("quick invite başka KOBİ 404", r.status_code == 404, r.text[:200])
r = post("/api/rfqs/999999/quick-invite", {"supplier_name": "Yok", "phone": None, "email": None}, tok_a)
check("quick invite olmayan RFQ 404", r.status_code == 404, r.text[:200])
r = quick(expired_id, "Süresi Dolmuş", phone="05559990000")
check("quick invite süresi dolmuş 400", r.status_code == 400, r.text[:200])
r = quick(closed_id, "Kapalı", phone="05559990001")
check("quick invite kapalı 400", r.status_code == 400, r.text[:200])
r = quick(awarded_id, "Onaylanmış", phone="05559990002")
check("quick invite onaylanmış 400", r.status_code == 400, r.text[:200])

# --- İsim doğrulama ---
for bad_name in ["", " ", " A ", "A", "x" * 121]:
    r = quick(rid, bad_name, phone="05559990003")
    check("quick invite kısa/uzun ad 422 " + repr(bad_name[:8]), r.status_code == 422, (r.status_code, r.text[:200]))
r = post(f"/api/rfqs/{rid}/quick-invite", {"phone": None}, tok_a)
check("quick invite ad alanı zorunlu 422", r.status_code == 422, r.text[:200])
r = quick(rid, "Geçersiz E-posta", phone=None, email="not-an-email")
check("quick invite geçersiz e-posta 422", r.status_code == 422, r.text[:200])

# --- Yeni tedarikçi + link + tekrar ---
baseline_events = event_count()
r = quick(rid, "Dışarıdan Tedarikçi", phone="0555 999 88 77", email="dis@example.com")
check("yeni tedarikçi quick invite 200", r.status_code == 200, r.text[-500:])
res = r.json()
required = {"supplier_id", "supplier_name", "link_id", "magic_url", "whatsapp_share_url",
            "message_text", "already_invited", "created_new_supplier"}
check("yanıt alanları", required <= set(res), res)
check("yeni tedarikçi işaretleri", res["created_new_supplier"] is True and res["already_invited"] is False, res)
check("yeni tedarikçi adı", res["supplier_name"] == "Dışarıdan Tedarikçi", res)
check("magic_url mutlak", res["magic_url"].startswith(main.APP_BASE_URL + "/teklif/"), res["magic_url"])
check("whatsapp 905...", res["whatsapp_share_url"].startswith("https://wa.me/905559998877?text="), res["whatsapp_share_url"])
check("mesaj metni", "Dışarıdan Tedarikçi" in res["message_text"] and "Hızlı A Gıda" in res["message_text"]
      and "Hızlı Davet Talebi" in res["message_text"] and res["magic_url"] in res["message_text"], res["message_text"])
db = main.SessionLocal()
try:
    sup = db.query(main.Supplier).filter(main.Supplier.id == res["supplier_id"]).first()
    link = db.query(main.MagicLink).filter(main.MagicLink.id == res["link_id"]).first()
    check("yeni supplier DB", sup is not None and sup.sme_id == 1 and sup.name == "Dışarıdan Tedarikçi"
          and sup.phone == "0555 999 88 77" and sup.email == "dis@example.com", sup)
    check("magic link DB", link is not None and link.rfq_id == rid and link.supplier_id == sup.id
          and link.token in res["magic_url"] and link.expires_at > main.utcnow(), link)
finally:
    db.close()
token1 = res["magic_url"].rsplit("/", 1)[-1]
r = c.get(f"/api/public/magic/{token1}")
check("quick invite linki çalışır", r.status_code == 200 and r.json()["rfq"]["title"] == "Hızlı Davet Talebi", r.text[:300])
check("yeni linkte invite_sent +1", event_count() == baseline_events + 1, (baseline_events, event_count()))
check("invite_sent meta", latest_invite_meta() == {"channel": "link", "supplier_count": 1}, latest_invite_meta())
check("tek magic link", magic_count(rid, res["supplier_id"]) == 1, magic_count(rid, res["supplier_id"]))

r2 = quick(rid, "Dışarıdan Tedarikçi", phone="0555 999 88 77", email="dis@example.com")
check("ikinci çağrı 200", r2.status_code == 200, r2.text[-400:])
res2 = r2.json()
check("ikinci çağrı already_invited", res2["already_invited"] is True and res2["created_new_supplier"] is False, res2)
check("ikinci çağrı aynı supplier/link", res2["supplier_id"] == res["supplier_id"] and res2["link_id"] == res["link_id"]
      and res2["magic_url"] == res["magic_url"], res2)
check("ikinci çağrı çift link yok", magic_count(rid, res["supplier_id"]) == 1, magic_count(rid, res["supplier_id"]))
check("ikinci çağrı analytics yok", event_count() == baseline_events + 1, (baseline_events, event_count()))

# --- Mevcut tedarikçi: isimle (case-insensitive) eşleşme ---
r = quick(rid, "  EGE   SEBZE ", phone=None)
check("mevcut tedarikçi isimle eşleşir", r.status_code == 200, r.text[-400:])
res_ege = r.json()
check("mevcut tedarikçi id", res_ege["supplier_id"] == s_ege and res_ege["created_new_supplier"] is False
      and res_ege["supplier_name"] == "Ege Sebze", res_ege)
check("mevcut tedarikçi telefonu whatsapp", res_ege["whatsapp_share_url"].startswith("https://wa.me/905321234567?text="), res_ege)
check("mevcut tedarikçiye link", magic_count(rid, s_ege) == 1, magic_count(rid, s_ege))
r = quick(rid, "ege sebze", phone=None)
check("mevcut link tekrar already_invited", r.status_code == 200 and r.json()["already_invited"] is True
      and r.json()["link_id"] == res_ege["link_id"], r.text[-300:])

# --- Mevcut tedarikçi: normalize telefonla eşleşme ---
r = quick(rid, "Tamamen Farklı İsim", phone="0555 111 22 33")
check("mevcut tedarikçi telefonla eşleşir", r.status_code == 200, r.text[-400:])
res_num = r.json()
check("telefon eşleşme id", res_num["supplier_id"] == s_num and res_num["supplier_name"] == "Numara Mevcut"
      and res_num["created_new_supplier"] is False, res_num)
check("telefon eşleşme whatsapp", res_num["whatsapp_share_url"].startswith("https://wa.me/905551112233?text="), res_num)
db = main.SessionLocal()
try:
    check("farklı isimle yeni supplier oluşmadı",
          db.query(main.Supplier).filter(main.Supplier.sme_id == 1, main.Supplier.name == "Tamamen Farklı İsim").count() == 0)
finally:
    db.close()

# --- Mevcut tedarikçinin boş telefonu doldurulur ---
r = quick(rid, "Telefonsuz Mevcut", phone="0532 000 11 22")
check("boş telefon doldurma 200", r.status_code == 200, r.text[-400:])
res_fill = r.json()
check("boş telefon doldurma aynı supplier", res_fill["supplier_id"] == s_empty_phone
      and res_fill["created_new_supplier"] is False, res_fill)
check("boş telefon doldurma whatsapp", res_fill["whatsapp_share_url"].startswith("https://wa.me/905320001122?text="), res_fill)
db = main.SessionLocal()
try:
    sup = db.query(main.Supplier).filter(main.Supplier.id == s_empty_phone).first()
    check("telefon DB'ye eklendi", sup.phone == "0532 000 11 22", sup.phone)
finally:
    db.close()

# --- Telefonsuz / geçersiz telefon ---
r = quick(rid, "Telefonsuz Yeni", phone=None)
check("telefonsuz yeni 200", r.status_code == 200, r.text[-400:])
res_none = r.json()
check("telefonsuz whatsapp null", res_none["whatsapp_share_url"] is None and res_none["magic_url"], res_none)
check("telefonsuz yeni supplier", res_none["created_new_supplier"] is True and res_none["supplier_name"] == "Telefonsuz Yeni", res_none)
r = quick(rid, "Geçersiz Telefonlu", phone="123")
check("geçersiz telefon 200", r.status_code == 200, r.text[-400:])
check("geçersiz telefon whatsapp null", r.json()["whatsapp_share_url"] is None, r.json())

# --- Toplam analitik sayısı: yalnızca gerçekten yeni linkler ---
# Yeni link oluşturan çağrılar: Dışarıdan(1) + Ege(2) + Numara(3) + Telefonsuz Mevcut(4)
# + Telefonsuz Yeni(5) + Geçersiz Telefonlu(6)
check("toplam invite_sent sayısı", event_count() == baseline_events + 6, (baseline_events, event_count()))
check("son invite_sent meta", latest_invite_meta() == {"channel": "link", "supplier_count": 1}, latest_invite_meta())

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
