"""TeklifMotoru v0.26.3 — Tedarikçi Formu Kurtarma kabul testleri.

Çalıştırma:
    .\\python312\\python.exe test_v026_3_supplier_form.py
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0263_supplier_form_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0263_supplier_form_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0263_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "true"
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
        print("FAIL", name, str(extra)[:1800])
        raise SystemExit(1)
    passed += 1
    print("OK  ", name)


def H(tok):
    return {"Authorization": "Bearer " + tok}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def register_sme(email, company):
    r = c.post("/api/auth/register", json={
        "email": email, "password": "V0263!Pass2026", "company_name": company})
    check("register " + company, r.status_code == 200, r.text[-300:])
    return r.json()["token"]


def add_supplier(tok, name, email):
    r = c.post("/api/suppliers", json={
        "name": name, "email": email, "phone": "05550001234",
        "categories": "ambalaj"}, headers=H(tok))
    check("supplier " + name, r.status_code == 200, r.text[-300:])
    return r.json()["id"]


def create_rfq(tok, title, product_names):
    items = [{"product_name": name, "quantity": 1, "unit": "adet"}
             for name in product_names]
    r = c.post("/api/rfqs", json={
        "title": title, "category": "ambalaj",
        "deadline": iso(datetime.now(timezone.utc) + timedelta(days=10)),
        "items": items}, headers=H(tok))
    check("rfq " + title, r.status_code == 200, r.text[-400:])
    return r.json()


def magic_link(tok, rfq_id, supplier_id):
    r = c.post(f"/api/rfqs/{rfq_id}/magic-links",
               json={"supplier_ids": [supplier_id]}, headers=H(tok))
    check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
    return r.json()["links"][0]["token"]


def submit(token, entries, *, days=60, ptype="single_term", stype="included",
           cost=None, delivery=2, legacy=None, expect=200):
    items = []
    for item_id, price, unavailable in entries:
        if unavailable:
            items.append({"rfq_item_id": item_id, "is_unavailable": True})
        else:
            items.append({"rfq_item_id": item_id, "unit_price": price})
    if legacy is not None:
        body = legacy
        body["items"] = items
    else:
        body = {"delivery_days": delivery, "payment_type": ptype,
                "payment_terms_days": days, "shipping_included": stype == "included",
                "shipping_type": stype, "notes": "v0.26.3 testi", "items": items}
        if cost is not None:
            body["shipping_cost_try"] = str(cost)
    r = c.post(f"/api/public/magic/{token}/quote", json=body)
    check("submit " + stype + " status " + str(expect), r.status_code == expect, r.text[-800:])
    return r


def cash(tok, rfq_id, rate="4.00"):
    return c.get(f"/api/rfqs/{rfq_id}/cash-comparison?monthly_cost_pct={rate}",
                 headers=H(tok))


# ---------- Sürüm, şema, arayüz ----------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
check("quote shipping_type column", "shipping_type" in {x.name for x in main.Quote.__table__.columns})
check("quote shipping_cost_try column", "shipping_cost_try" in {x.name for x in main.Quote.__table__.columns})
check("quote_item is_unavailable column", "is_unavailable" in {x.name for x in main.QuoteItem.__table__.columns})

magic = c.get("/teklif/testtoken").text
for marker in ["Yazarak, fotoğrafla ya da sesle doldurun", "Bu ürün bende yok",
               "Nakliye peşin sayıldı", "Alıcı teslim alır", "sizden fiyat istiyor",
               "shipping_type", "shipping_cost_try", "excluded_priced", "buyer_pickup",
               "tm-pay-chip", "1-2 gün", "3-5 gün", "1 hafta", "Diğer", "Parçalı",
               "tm-sticky-submit", "tm-trust-band"]:
    check("magic marker " + marker, marker in magic)
check("magic varsayılan teslim boş", 'id="delivery_days" value=""' in magic)
check("magic eski teslim 3 yok", 'id="delivery_days" value="3"' not in magic)
check("magic ödeme placeholder", '<option value="" selected disabled>Ödeme şekli seçin</option>' in magic)
check("magic ödeme tek vade preselected değil", '<option value="single_term" selected>' not in magic)
check("magic nakliye placeholder", '<option value="" selected disabled>Nakliye seçeneği seçin</option>' in magic)
check("magic eski nakliye checkbox yok", 'id="shipping_included"' not in magic)
check("magic tek metin Teklifi Gönder", magic.count(">Teklifi Gönder<") == 1)
check("magic inline submit yok", '<button type="submit">Teklifi Gönder</button>' not in magic)
check("magic ret üstte", magic.find('id="rejected-banner"') < magic.find('id="title"'))
check("magic başlık AI öncesi", magic.find('id="title"') < magic.find('id="ai-quote-card"'))
check("magic AI ürünler öncesi", magic.find('id="ai-quote-card"') < magic.find('<form id="quote-form">'))
check("magic güven metni sonda", magic.find('id="tm-sticky-summary"') < magic.find('id="tm-trust-band"'))
check("magic AI özeti kapalı", 'id="ai-quote-card" hidden' in magic and "<details" in magic)
check("magic örnek kategoriye uygun", "koli 42 TL" in magic and "aiExamples" in magic)
check("magic AI eski test başlığı korunur", "Teklifinizi Yazın, Fotoğrafını Atın veya Sesle Gönderin" in magic)

kobi = c.get("/kobi").text
for marker in ["tm-manual-shipping-type", "tm-manual-shipping-cost-wrap",
               "tm-manual-unavailable-input", "Nakliye peşin sayıldı",
               "excluded_priced", "buyer_pickup", "Alıcı teslim alır",
               "Bu ürün bende yok"]:
    check("kobi marker " + marker, marker in kobi)

# ---------- Kurulum ----------
tok = register_sme("form263@example.com", "Form 263 Gıda")
s1 = add_supplier(tok, "Form Tedarik 1", "form263s1@example.com")
s2 = add_supplier(tok, "Form Tedarik 2", "form263s2@example.com")
s3 = add_supplier(tok, "Form Tedarik 3", "form263s3@example.com")
s4 = add_supplier(tok, "Form Tedarik 4", "form263s4@example.com")

# ---------- P0-2: nakliye hariç + 3.500 TL -> 101.502,96 ----------
rfq1 = create_rfq(tok, "Nakliye Hariç Teklif", ["Koli"])
it1 = rfq1["items"][0]["id"]
ml1 = magic_link(tok, rfq1["id"], s1)
r = submit(ml1, [(it1, "106000", False)], days=60, stype="excluded_priced", cost="3500")
q1_id = r.json()["quote_id"]
db = main.SessionLocal()
try:
    q1 = db.query(main.Quote).filter(main.Quote.id == q1_id).first()
    check("DB shipping_type excluded_priced", q1.shipping_type == "excluded_priced")
    check("DB shipping_cost_try 3500", q1.shipping_cost_try == 3500.0, q1.shipping_cost_try)
    check("DB shipping_included false", q1.shipping_included is False)
finally:
    db.close()
cq1 = cash(tok, rfq1["id"]).json()
check("nakliye hariç sıralamada", cq1["eligible_count"] == 1 and len(cq1["ranked_quotes"]) == 1, cq1)
row1 = cq1["ranked_quotes"][0]
check("nakliye hariç referans", row1["effective_cost_try"] == "101502.96"
      and row1["nominal_try"] == "109500.00" and row1["cash_advantage_try"] == "7997.04", row1)
check("nakliye peşin işareti", row1["shipping_type"] == "excluded_priced"
      and row1["shipping_cost_try"] == "3500.00" and row1["shipping_prepaid"] is True
      and row1["shipping_note"] == "Nakliye peşin sayıldı"
      and "Nakliye peşin sayıldı" in row1["shipping_label"], row1)

submit(ml1, [(it1, "106000", False)], days=60, stype="excluded_priced", cost=None, expect=422)
submit(ml1, [(it1, "106000", False)], days=60, stype="excluded_priced", cost="0", expect=422)
submit(ml1, [(it1, "106000", False)], days=60, stype="bogus", expect=422)

# ---------- included: eski ve yeni istemci ----------
rfq2 = create_rfq(tok, "Nakliye Dahil Teklif", ["Koli"])
it2 = rfq2["items"][0]["id"]
ml2 = magic_link(tok, rfq2["id"], s2)
r = submit(ml2, [(it2, "106000", False)], days=60, stype="included")
q2_id = r.json()["quote_id"]
row2 = cash(tok, rfq2["id"]).json()["ranked_quotes"][0]
check("nakliye dahil referans", row2["effective_cost_try"] == "98002.96"
      and row2["shipping_type"] == "included" and row2["shipping_cost_try"] == "0.00", row2)

rfq_legacy = create_rfq(tok, "Eski İstemci Nakliye", ["Koli"])
it_l = rfq_legacy["items"][0]["id"]
ml_legacy = magic_link(tok, rfq_legacy["id"], s3)
legacy_body = {"delivery_days": 2, "payment_terms_days": 60, "shipping_included": True,
               "notes": "eski istemci"}
submit(ml_legacy, [(it_l, "106000", False)], legacy=legacy_body)
legacy_q = cash(tok, rfq_legacy["id"]).json()["ranked_quotes"][0]
check("eski istemci included uyumu", legacy_q["effective_cost_try"] == "98002.96"
      and legacy_q["shipping_type"] == "included", legacy_q)

# ---------- buyer_pickup: ayrı grupta, toplamda yarışmaz ----------
rfq_pickup = create_rfq(tok, "Alıcı Teslim Alır", ["Koli"])
it_p = rfq_pickup["items"][0]["id"]
ml_pickup = magic_link(tok, rfq_pickup["id"], s2)
r = submit(ml_pickup, [(it_p, "90000", False)], days=0, ptype="cash", stype="buyer_pickup")
pickup = cash(tok, rfq_pickup["id"]).json()
check("buyer_pickup sıralama dışı", pickup["eligible_count"] == 0 and len(pickup["excluded_quotes"]) == 1, pickup)
exc_p = pickup["excluded_quotes"][0]
check("buyer_pickup gerekçesi", exc_p["shipping_type"] == "buyer_pickup"
      and "shipping_excluded" in exc_p["exclusion_reasons"]
      and "buyer_pickup" in exc_p["exclusion_reasons"]
      and "Alıcı teslim alır" in exc_p["exclusion_label"], exc_p)

# ---------- P0-3: kısmi teklif tam teklifle yarışmaz ----------
rfq3 = create_rfq(tok, "Ürün Yok testi", ["Streç Film", "Koli"])
it3_strec = rfq3["items"][0]["id"]
it3_koli = rfq3["items"][1]["id"]
ml_partial = magic_link(tok, rfq3["id"], s1)
r = submit(ml_partial, [(it3_strec, None, True), (it3_koli, "1", False)],
           days=0, ptype="cash", stype="included")
partial_id = r.json()["quote_id"]
ml_full = magic_link(tok, rfq3["id"], s3)
r = submit(ml_full, [(it3_strec, "100", False), (it3_koli, "100", False)],
           days=0, ptype="cash", stype="included")
full_id = r.json()["quote_id"]
all3 = cash(tok, rfq3["id"]).json()
check("yalnız tam teklif sıralamada", all3["eligible_count"] == 1
      and all3["ranked_quotes"][0]["quote_id"] == full_id, all3)
check("kısmi teklif ayrı grupta", len(all3["excluded_quotes"]) == 1
      and all3["excluded_quotes"][0]["quote_id"] == partial_id, all3)
partial_exc = all3["excluded_quotes"][0]
check("eksik ürün etiketi", "1 ürün eksik: Streç Film" in partial_exc["exclusion_label"]
      and partial_exc["has_unavailable"] is True
      and partial_exc["unavailable_items"] == ["Streç Film"], partial_exc)
check("kısmi teklifte unavailable kaydı", all3["excluded_quotes"][0]["is_complete"] is False, partial_exc)

r = c.get(f"/api/rfqs/{rfq3['id']}/quotes", headers=H(tok))
qv = next(q for q in r.json()["quotes"] if q["id"] == partial_id)
qi_by_item = {x["rfq_item_id"]: x for x in qv["items"]}
check("quotes API unavailable", qi_by_item[it3_strec]["is_unavailable"] is True
      and qi_by_item[it3_koli]["is_unavailable"] is False, qv["items"])
check("kısmi teklif kaydı silinmedi", qv["total"] == 1, qv)

# Bütün kalemler yok -> 422; eksik fiyat -> 422
ml_all_un = magic_link(tok, rfq3["id"], s2)
submit(ml_all_un, [(it3_strec, None, True), (it3_koli, None, True)],
       days=0, ptype="cash", expect=422)
submit(ml_all_un, [(it3_strec, None, False), (it3_koli, "100", False)],
       days=0, ptype="cash", expect=422)

# AI: "Streç Film yok elimizde" -> is_unavailable true
r = c.post(f"/api/public/magic/{ml_partial}/ai-draft-quote",
           data={"raw_text": "Streç Film yok elimizde\nKoli 42 TL"})
check("AI unavailable endpoint 200", r.status_code == 200, r.text[-600:])
ai_items = {x["rfq_item_id"]: x for x in r.json()["items"]}
check("AI unavailable çıkarımı", ai_items.get(it3_strec, {}).get("is_unavailable") is True
      and ai_items.get(it3_strec, {}).get("unit_price") is None, ai_items)
check("AI diğer kalem fiyatı", ai_items.get(it3_koli, {}).get("unit_price") == "42.00"
      and ai_items.get(it3_koli, {}).get("is_unavailable") is False, ai_items)

# ---------- Manuel girişte unavailable ----------
rfq_manual = create_rfq(tok, "Manuel Unavailable", ["Streç Film", "Koli"])
itm_strec = rfq_manual["items"][0]["id"]
itm_koli = rfq_manual["items"][1]["id"]
manual_body = {"supplier_id": s4, "entry_channel": "sme_manual_phone",
               "shipping_type": "included", "shipping_included": True, "shipping_cost": "0",
               "payment_type": "single_term", "payment_term_days": 60,
               "delivery_days": 2, "items": [
                   {"rfq_item_id": itm_strec, "is_unavailable": True, "unit_price": None},
                   {"rfq_item_id": itm_koli, "unit_price": "106000"}]}
r = c.post(f"/api/rfqs/{rfq_manual['id']}/quotes/manual", json=manual_body, headers=H(tok))
check("manuel unavailable 200", r.status_code == 200, r.text[-600:])
manual_id = r.json()["quote_id"]
db = main.SessionLocal()
try:
    qm = db.query(main.Quote).filter(main.Quote.id == manual_id).first()
    qmis = db.query(main.QuoteItem).filter(main.QuoteItem.quote_id == manual_id).all()
    check("manuel unavailable DB", any(x.is_unavailable for x in qmis)
          and qm.shipping_type == "included", [(x.rfq_item_id, x.is_unavailable) for x in qmis])
finally:
    db.close()
manual_cash = cash(tok, rfq_manual["id"]).json()
check("manuel kısmi ayrı grupta", manual_cash["eligible_count"] == 0
      and "1 ürün eksik: Streç Film" in manual_cash["excluded_quotes"][0]["exclusion_label"], manual_cash)

# ---------- Manuel form nakliye 3 seçenek + doğrulama ----------
manual_excl = {"supplier_name": "Manuel Nakliye Hariç", "entry_channel": "sme_manual_phone",
               "shipping_type": "excluded_priced", "shipping_cost_try": "3500",
               "payment_type": "single_term", "payment_term_days": 60,
               "delivery_days": 2, "items": [{"rfq_item_id": it2, "unit_price": "106000"}]}
rfq_m2 = create_rfq(tok, "Manuel Nakliye Hariç", ["Koli"])
manual_excl["items"] = [{"rfq_item_id": rfq_m2["items"][0]["id"], "unit_price": "106000"}]
r = c.post(f"/api/rfqs/{rfq_m2['id']}/quotes/manual", json=manual_excl, headers=H(tok))
check("manuel excluded_priced 200", r.status_code == 200, r.text[-500:])
manual_excl_cash = cash(tok, rfq_m2["id"]).json()["ranked_quotes"][0]
check("manuel excluded_priced referans", manual_excl_cash["effective_cost_try"] == "101502.96"
      and manual_excl_cash["shipping_type"] == "excluded_priced"
      and "Nakliye peşin sayıldı" in manual_excl_cash["shipping_label"], manual_excl_cash)
bad_manual = dict(manual_excl)
bad_manual["shipping_cost_try"] = "0"
r = c.post(f"/api/rfqs/{rfq_m2['id']}/quotes/manual", json=bad_manual, headers=H(tok))
check("manuel excluded_priced sıfır tutar 422", r.status_code in (409, 422), r.status_code)

# ---------- Eski DB satırı: shipping_type NULL -> bilgi eksik ----------
rfq_old = create_rfq(tok, "Eski Kayıt", ["Koli"])
it_old = rfq_old["items"][0]["id"]
ml_old = magic_link(tok, rfq_old["id"], s4)
r = submit(ml_old, [(it_old, "100000", False)], days=0, ptype="cash", stype="included")
old_qid = r.json()["quote_id"]
db = main.SessionLocal()
try:
    qo = db.query(main.Quote).filter(main.Quote.id == old_qid).first()
    qo.shipping_type = None
    qo.shipping_cost_try = None
    qo.shipping_included = True
    db.commit()
finally:
    db.close()
old_cash = cash(tok, rfq_old["id"]).json()
check("bilinmeyen nakliye ayrı grupta", old_cash["eligible_count"] == 0
      and "Nakliye bilgisi eksik" in old_cash["excluded_quotes"][0]["exclusion_label"], old_cash)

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
