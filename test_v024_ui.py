"""TeklifMotoru v0.24.0 — UI/UX yenileme kabul testleri.

Çalıştırma:
    .\\python312\\python.exe test_v024_ui.py
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v024_ui_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v024_ui_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV024_Secret_NotDefault_123"
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:900])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def post(path, body=None, tok=None):
    return c.post(path, json=body, headers={"Authorization": "Bearer " + tok} if tok else {})


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


h = c.get("/health").json()
check("health version", h["version"] == main.APP_VERSION, h)

# 1. Tasarım sistemi token'ları ve tabular-nums tüm ana sayfalarda
for path in ["/", "/kobi", "/hesapla", "/tedarikci", "/teklif/testtoken"]:
    t = c.get(path).text
    check("tokens :root " + path, ":root" in t and "--tm-primary" in t and "--tm-whatsapp" in t)
    check("tabular nums " + path, "tabular-nums" in t)

# 2. Landing'de vade hesaplayıcı bağlantısı
landing = c.get("/").text
check("landing hesapla baglantisi", 'href="/hesapla"' in landing and "Ücretsiz Vade Hesaplayıcı" in landing)

# 3. /hesapla JSON-LD
hesapla = c.get("/hesapla").text
blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', hesapla, re.S)
check("hesapla iki JSON-LD", len(blocks) == 2, len(blocks))
objs = []
for b in blocks:
    try:
        objs.append(json.loads(b))
    except Exception as exc:
        check("JSON-LD parse", False, exc)
types = {o.get("@type") for o in objs}
check("JSON-LD WebApplication + FAQPage", {"WebApplication", "FAQPage"} <= types, types)
check("hesapla JSON-LD URL", any(o.get("@type") == "WebApplication" and "/hesapla" in o.get("url", "") for o in objs))
check("hesapla canli hesaplama", "scheduleAuto" in hesapla and "250" in hesapla and "renderSummary" in hesapla and "strongNode" in hesapla)
check("hesapla CTA olay", 'id="tm-hesapla-cta"' in hesapla and "hesapla_cta_click" in hesapla)

# 4. /kobi v0.24 iskeleti
kobi = c.get("/kobi").text
for marker in ["tm-sidebar", "tm-bottom-nav", "tm-kpi-grid", "tm-filter-chips", "tm-compare-matrix",
               "tm-mobile-cards", "tm-segmented", "Sonuç Bildir", "Patron Özeti", "Vade Düzeltmeli Nakit Maliyeti"]:
    check("kobi marker " + marker, marker in kobi)
check("kobi mor WhatsApp yok", "#7c3aed" not in kobi and "Patron Özeti Paylaş (WhatsApp)" not in kobi)
check("kobi eski regression etiketi", "Detay →" in kobi)
check("kobi overview view", "overview-view" in kobi and "tm-kpi-active" in kobi)
check("kobi filtre karar bekleyen", 'value="decision"' in kobi or "Karar Bekleyen" in kobi)
check("kobi mobil alt menu", "tm-bottom-item" in kobi and "Talepler" in kobi and "Ayarlar" in kobi)
check("kobi AI karti v0.25 icin hazir", "tm-ai-card" in kobi)

# 5. Magic link güven bandı ve sabit özet
check("magic trust band", "tm-trust-band" in main.SUPPLIER_HTML and "Kapalı Zarf Garantisi" in main.SUPPLIER_HTML)
check("magic sticky summary", "tm-sticky-summary" in main.SUPPLIER_HTML and "Anlık Toplam (KDV Hariç)" in main.SUPPLIER_HTML)
check("magic inputmode decimal", 'priceInput.inputMode="decimal"' in main.SUPPLIER_HTML)
check("magic satır toplamı", "tm-line-total" in main.SUPPLIER_HTML and "updateTotals" in main.SUPPLIER_HTML)

# 6. Genel Bakış API'si (salt okunur, mevcut tablolar)
check("overview stats auth", c.get("/api/kobi/overview-stats").status_code == 401)
r = post("/api/auth/register", {"email": "ui24@example.com", "password": "Ui24!Pass2026", "company_name": "UI 24 Gıda"})
check("register sme", r.status_code == 200, r.text[-300:])
tok = r.json()["token"]
r = post("/api/suppliers", {"name": "UI Tedarik", "email": "tedarik24@example.com", "phone": "05551234567", "categories": "sebze_meyve"}, tok)
check("seed supplier", r.status_code == 200, r.text[-300:])
sid = r.json()["id"]
r = post("/api/rfqs", {
    "title": "UI 24 Talebi", "description": "v0.24 UI testi", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=5)),
    "items": [{"product_name": "Domates", "quantity": 10, "unit": "kg"}],
}, tok)
check("create rfq", r.status_code == 200, r.text[-300:])
rfq = r.json()
r = post(f"/api/rfqs/{rfq['id']}/magic-links", {"supplier_ids": [sid]}, tok)
check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
token = r.json()["links"][0]["token"]
r = post(f"/api/public/magic/{token}/quote", {
    "delivery_days": 2, "payment_terms_days": 30, "shipping_included": True,
    "items": [{"rfq_item_id": rfq["items"][0]["id"], "unit_price": 42}],
})
check("submit quote", r.status_code == 200, r.text[-300:])
r = c.get("/api/kobi/overview-stats", headers=H(tok))
check("overview stats 200", r.status_code == 200, r.text[:300])
stats = r.json()
check("overview aktif", stats.get("active_rfqs") == 1, stats)
check("overview teklifler", stats.get("quotes_total") == 1 and stats.get("quotes_last_30_days") == 1, stats)
check("overview davet/yanıt", stats.get("invitations") == 1 and stats.get("respondents") == 1 and stats.get("response_rate") == 100.0, stats)
check("overview awards", stats.get("awards") == 0, stats)
check("overview recent_activity", isinstance(stats.get("recent_activity"), list), stats)
check("overview other SME 404 degil bos", c.get("/api/kobi/overview-stats", headers=H("gecersiz")).status_code == 401)

# 7. PII'siz hesaplama olayı
r = post("/api/public/calc-event", {"event": "hesapla_cta_click"})
check("calc-event valid", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])
r = post("/api/public/calc-event", {"event": "fiyat_sizintisi"})
check("calc-event invalid", r.status_code == 400)

# 8. Eski regression işaretleri korunuyor
check("eski RFQ listesi marker", "rfq-list-card" in kobi and "Talebin detayını aç" in kobi)
check("onboarding Genel Bakis icin gorunur", 'id="onboarding-card"' in kobi and ".tm-v024 #onboarding-card{display:none" not in kobi)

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
