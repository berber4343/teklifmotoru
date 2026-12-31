"""TeklifMotoru v0.25.0 — Çift Taraflı AI kabul testleri (Mock provider, çevrimdışı).

Çalıştırma:
    .\\python312\\python.exe test_v025_ai.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v025_ai_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v025_ai_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV025_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "true"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from ai_extractor import MockExtractorProvider  # noqa: E402

# Testlerde kota davranışını kendimiz belirleyelim (üretim varsayılanları değişmez).
main.AI_DAILY_LIMIT_PER_SME = 100
main.AI_DAILY_LIMIT_PER_MAGIC_LINK = 100
main.AI_MONTHLY_CALL_LIMIT = 1000

c = TestClient(main.app)
passed = 0
PNG_TINY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:1200])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers={"Authorization": "Bearer " + tok} if tok else {})


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def register_sme(email, company="AI 25 Gıda"):
    r = post("/api/auth/register", {"email": email, "password": "Ai25!Pass2026", "company_name": company})
    check("register " + email, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


h = c.get("/health").json()
check("health version + ai_enabled", h["version"] == main.APP_VERSION and h.get("ai_enabled") is True, h)
check("ai status true", c.get("/api/ai/status").json() == {"ai_enabled": True})

# UI işaretleri
kobi = c.get("/kobi").text
sup = c.get("/teklif/testtoken").text
check("kobi AI karti", 'id="ai-rfq-card"' in kobi and "AI ile 5 Saniyede Doldur" in kobi)
check("kobi AI karti gizli baslar", 'id="ai-rfq-card" hidden' in kobi)
check("kobi AI notu", "saklanmaz; onaylamadan önce rakamları kontrol edin" in kobi)
check("supplier AI karti", 'id="ai-quote-card"' in sup and "Teklifinizi Yazın, Fotoğrafını Atın veya Sesle Gönderin" in sup)
check("supplier AI karti gizli baslar", 'id="ai-quote-card" hidden' in sup)

# Test verisi
sme_tok = register_sme("sme25a@example.com")
r = post("/api/suppliers", {"name": "AI Tedarik", "email": "sup25@example.com", "phone": "05551234567", "categories": "sebze_meyve"}, sme_tok)
check("seed supplier", r.status_code == 200, r.text[-300:])
sid = r.json()["id"]
r = post("/api/rfqs", {
    "title": "AI 25 Talebi", "description": "AI testi", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=5)),
    "items": [{"product_name": "Domates", "quantity": 100, "unit": "kg"}, {"product_name": "Un (25 kg çuval)", "quantity": 10, "unit": "çuval"}],
}, sme_tok)
check("create rfq", r.status_code == 200, r.text[-300:])
rfq = r.json()
r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [sid]}, sme_tok)
check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
magic = r.json()["links"][0]["token"]
item_ids = [i["id"] for i in rfq["items"]]


def rfq_ai(tok, text=None, image=None, mime="image/png"):
    kwargs = {}
    if text is not None:
        kwargs["data"] = {"raw_text": text}
    if image is not None:
        kwargs["files"] = {"image": ("test.png", image, mime)}
    return c.post("/api/ai/draft-rfq", headers=H(tok), **kwargs)


def quote_ai(token, text=None, image=None, mime="image/png"):
    kwargs = {}
    if text is not None:
        kwargs["data"] = {"raw_text": text}
    if image is not None:
        kwargs["files"] = {"image": ("test.png", image, mime)}
    return c.post(f"/api/public/magic/{token}/ai-draft-quote", **kwargs)


# 1. Alıcı hızlı RFQ
r = rfq_ai(sme_tok, text="100 kg domates\n10 çuval un")
check("rfq ai text 200", r.status_code == 200, r.text[:500])
d = r.json()
check("rfq ai text items", len(d.get("items", [])) >= 1 and d["remaining_daily_quota"] == 99, d)
check("rfq ai warnings", isinstance(d.get("warnings"), list), d)
r = rfq_ai(sme_tok, image=PNG_TINY)
check("rfq ai image 200", r.status_code == 200 and r.json().get("items"), r.text[:400])
r = rfq_ai(sme_tok, text="100 kg domates", image=PNG_TINY)
check("rfq ai text+image 200", r.status_code == 200, r.text[:300])
r = rfq_ai(sme_tok, text="__mock_invalid_qty__")
check("rfq ai invalid qty null", r.status_code == 200 and r.json()["items"][0]["quantity"] is None and r.json()["warnings"], r.text[:400])
r = rfq_ai(sme_tok, text="__mock_invalid_shape__")
check("rfq ai invalid output 502", r.status_code == 502, r.text[:200])
r = rfq_ai(sme_tok, image=b"not-an-image")
check("rfq ai invalid image 400", r.status_code == 400, r.text[:200])
r = rfq_ai(sme_tok)
check("rfq ai empty 422", r.status_code == 422, r.text[:200])
r = rfq_ai(sme_tok, text="x" * 4001)
check("rfq ai too long 422", r.status_code == 422, r.text[:200])
old_limit = main.AI_MAX_IMAGE_BYTES
main.AI_MAX_IMAGE_BYTES = 64
r = rfq_ai(sme_tok, image=b"\x89PNG\r\n\x1a\n" + b"x" * 200)
check("rfq ai oversize 413", r.status_code == 413, r.text[:200])
main.AI_MAX_IMAGE_BYTES = old_limit
# DB'ye RFQ yazılmadı
db = main.SessionLocal()
try:
    check("rfq ai DB yazmaz", db.query(main.Rfq).filter(main.Rfq.title.like("%Haftalık Mutfak%")).count() == 0)
finally:
    db.close()

# 2. Tedarikçi hızlı teklif — eşleştirme, filtre, aralık
r = quote_ai(magic, text="domates 42\nun çuval 780")
check("quote ai text 200", r.status_code == 200, r.text[:500])
q = r.json()
check("quote ai text matched", len(q.get("items", [])) == 2 and q["items"][0]["unit_price"] == "42.00", q)
r = quote_ai(magic, text="__mock_fake_id__")
check("quote ai fake id filtered", r.status_code == 200 and all(i["rfq_item_id"] in item_ids for i in r.json()["items"]), r.text[:400])
check("quote ai fake id warning", any("ait olmayan" in w for w in r.json()["warnings"]), r.json().get("warnings"))
r = quote_ai(magic, text="__mock_duplicate__")
ids = [i["rfq_item_id"] for i in r.json()["items"]]
check("quote ai duplicate filtered", r.status_code == 200 and len(ids) == len(set(ids)), r.text[:400])
check("quote ai duplicate warning", any("Mükerrer" in w for w in r.json()["warnings"]), r.json().get("warnings"))
r = quote_ai(magic, text="__mock_bad_values__")
check("quote ai bad values 200", r.status_code == 200, r.text[:400])
bad = r.json()
check("quote ai bad range null", bad["payment_terms_days"] is None and bad["delivery_days"] is None, bad)
check("quote ai negative price null", bad["items"][0]["unit_price"] is None, bad)
check("quote ai bad value warnings", any("0-365" in w for w in bad["warnings"]), bad.get("warnings"))
r = quote_ai(magic, text="domates 42\nun çuval 780", image=PNG_TINY)
check("quote ai text+image 200", r.status_code == 200, r.text[:300])
r = quote_ai(magic, image=PNG_TINY)
check("quote ai image 200", r.status_code == 200 and r.json().get("items"), r.text[:300])

# 3. Sağlayıcı hata dayanıklılığı + ai_usage_log
r = rfq_ai(sme_tok, text="__mock_timeout__")
check("rfq ai timeout 502", r.status_code == 502, r.text[:200])
db = main.SessionLocal()
try:
    row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "rfq_draft", main.AiUsageLog.sme_id == 1).order_by(main.AiUsageLog.id.desc()).first()
    check("timeout log error", row is not None and row.status == "error", row)
finally:
    db.close()
r = rfq_ai(sme_tok, text="__mock_bad_json__")
check("rfq ai bad json 502", r.status_code == 502, r.text[:200])
db = main.SessionLocal()
try:
    row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "rfq_draft", main.AiUsageLog.sme_id == 1).order_by(main.AiUsageLog.id.desc()).first()
    check("bad json log error", row is not None and row.status == "error", row)
finally:
    db.close()

# Gizli metin saklanmıyor
sentinel = "GIZLI_METIN_SENTINEL_98765"
r = rfq_ai(sme_tok, text=sentinel)
check("sentinel request 200", r.status_code == 200, r.text[:200])
db = main.SessionLocal()
try:
    cols = [c.name for c in main.AiUsageLog.__table__.columns]
    check("usage log columns", "raw_text" not in cols and "image" not in cols and "price" not in cols and "notes" not in cols, cols)
    rows = db.query(main.AiUsageLog).all()
    blob = " ".join(str(getattr(x, c.name, "")) for x in rows for c in main.AiUsageLog.__table__.columns)
    check("usage log no raw text", sentinel not in blob and "42.00" not in blob, blob[:400])
finally:
    db.close()

# 4. Günlük kota — KOBİ
quota_tok = register_sme("sme25quota@example.com", "Kota AI Gıda")
old_sme = main.AI_DAILY_LIMIT_PER_SME
main.AI_DAILY_LIMIT_PER_SME = 1
r1 = rfq_ai(quota_tok, text="100 kg domates")
r2 = rfq_ai(quota_tok, text="100 kg domates")
check("sme quota first 200", r1.status_code == 200, r1.text[:200])
check("sme quota second 429", r2.status_code == 429, r2.text[:200])
main.AI_DAILY_LIMIT_PER_SME = old_sme

# 5. Günlük kota — magic link
r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [sid]}, sme_tok)
check("second magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
magic2 = r.json()["links"][0]["token"]
old_link = main.AI_DAILY_LIMIT_PER_MAGIC_LINK
main.AI_DAILY_LIMIT_PER_MAGIC_LINK = 1
r1 = quote_ai(magic2, text="domates 42")
r2 = quote_ai(magic2, text="domates 42")
check("magic quota first 200", r1.status_code == 200, r1.text[:200])
check("magic quota second 429", r2.status_code == 429, r2.text[:200])
main.AI_DAILY_LIMIT_PER_MAGIC_LINK = old_link

# 6. AI_ENABLED=false güvenli davranış
main.AI_ENABLED = False
check("disabled status false", c.get("/api/ai/status").json() == {"ai_enabled": False})
check("disabled health ai flag false", c.get("/health").json()["ai_enabled"] is False)
r = rfq_ai(sme_tok, text="100 kg domates")
check("disabled rfq 503", r.status_code == 503 and "Yapay zekâ şu anda kullanılamıyor" in r.text, r.text[:200])
r = quote_ai(magic, text="domates 42")
check("disabled quote 503", r.status_code == 503 and "Yapay zekâ şu anda kullanılamıyor" in r.text, r.text[:200])
r = post("/api/rfqs", {
    "title": "Manuel Akış Devam", "category": "sebze_meyve",
    "items": [{"product_name": "Soğan", "quantity": 5, "unit": "kg"}],
}, sme_tok)
check("disabled manual flow still works", r.status_code == 200, r.text[-300:])
main.AI_ENABLED = True

# 7. Mock servis doğrudan
p = MockExtractorProvider()
check("mock provider deterministic", p.extract_rfq_draft("100 kg domates", None, None, ["Kuru Gıda"])["items"][0]["product_name"].lower() == "domates")

print(f"\nALL {passed} CHECKS PASSED")
try:
    main.engine.dispose()
except Exception:
    pass
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        try:
            p.unlink()
        except PermissionError:
            pass
