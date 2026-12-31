"""TeklifOfisi v0.25.1 — Final UI/UX cila + P0 kazanımları kabul testleri.

Şartname v0.24.1 hedefliyordu; canlı sürüm zaten v0.25.0 (AI altyapısı) olduğu
için bu paket aynı maddeleri v0.25.1 üzerinde, AI'ı kaldırmadan doğrular.

Çalıştırma:
    .\\python312\\python.exe test_v024_1_final.py
"""
import json
import inspect as pyinspect
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0241_final_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0241_final_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0241_Secret_NotDefault_123"
os.environ.pop("AI_ENABLED", None)
os.environ.pop("AI_API_KEY", None)
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64"):
    os.environ.pop(key, None)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func, inspect  # noqa: E402
from analytics_events import record_product_event, filter_meta  # noqa: E402
from ai_extractor import GeminiExtractorProvider, make_provider  # noqa: E402
from rfq_paste_parser import parse_rfq_paste  # noqa: E402

c = TestClient(main.app)
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print("FAIL", name, str(extra)[:1200])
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


def counts_by_event(db):
    rows = db.query(main.ProductEvent.event_name, func.count(main.ProductEvent.id)).group_by(
        main.ProductEvent.event_name).all()
    out = {name: 0 for name in main.ALLOWED_EVENTS}
    for name, n in rows:
        if name in out:
            out[name] = int(n or 0)
    return out


# ---------------------------------------------------------------------------
# 1. Sürüm ve sağlık
# ---------------------------------------------------------------------------
h = c.get("/health").json()
check("health version 0.26.6", h["version"] == main.APP_VERSION == "0.26.6" and h["ok"], h)
check("AI bayrağı varsayılan kapalı", h.get("ai_enabled") is False, h)
check("AI model varsayılanı main", main.AI_MODEL == "gemini-3.1-flash-lite", main.AI_MODEL)
check("AI model varsayılanı Gemini provider",
      pyinspect.signature(GeminiExtractorProvider.__init__).parameters["model"].default == "gemini-3.1-flash-lite")
check("AI model varsayılanı make_provider",
      pyinspect.signature(make_provider).parameters["model"].default == "gemini-3.1-flash-lite")
check("product_event tablosu", "product_event" in inspect(main.engine).get_table_names())
cols_magic = {x["name"] for x in inspect(main.engine).get_columns("magic_link")}
cols_quote = {x["name"] for x in inspect(main.engine).get_columns("quote")}
check("magic_link genişlemesi", {"last_reminded_at", "reminder_count"} <= cols_magic, cols_magic)
check("quote genişlemesi", {"entered_by_sme", "entry_channel", "entry_note"} <= cols_quote, cols_quote)

# ---------------------------------------------------------------------------
# 2. Public 7 cila
# ---------------------------------------------------------------------------
landing = c.get("/").text
hesapla = c.get("/hesapla").text
kobi = c.get("/kobi").text
magic_html = c.get("/teklif/testtoken").text
for label, html in [("/", landing), ("/hesapla", hesapla), ("/kobi", kobi), ("/teklif", magic_html)]:
    check("ortak SVG logo " + label, "tm-brand-icon" in html and "tm-brand" in html and "TeklifOfisi" in html)
for label, html in [("/", landing), ("/hesapla", hesapla), ("/kobi", kobi)]:
    check("ortak header " + label, 'class="tm-public-nav"' in html and "Vade Hesaplayıcı" in html and "KOBİ Girişi" in html)
    check("ortak footer " + label, 'class="tm-shared-footer"' in html and "2026 TeklifOfisi" in html)
check("kobi giris h1", "<h1>KOBİ Girişi</h1>" in kobi and "<h2>KOBİ Girişi</h2>" not in kobi)
check("sifremi unuttum link stili", 'id="show-forgot" class="btn-link"' in kobi and "btn-link" in hesapla + kobi)
check("hesapla preset 100000", 'id="a-price"' in hesapla and 'value="100000"' in hesapla)
check("hesapla preset 106000", 'id="b-price"' in hesapla and 'value="106000"' in hesapla)
check("hesapla info + Temizle", "Örnek senaryo yüklü" in hesapla and 'id="reset-btn">Temizle' in hesapla)
check("hesapla otomatik hesap", "requestSubmit" in hesapla and "preset-note" in hesapla)
check("hesapla RFQ koprusu", "?from=hesapla" in hesapla and "Bu Hesaplamayla Gerçek Talep Oluştur" in hesapla)
check("landing urun onizlemesi", "tm-hero-preview" in landing and "98.002,96 TL" in landing
      and "Kapalı Zarf" in landing and "WhatsApp Linki" in landing)
check("landing KOBİ/hesapla CTA", 'href="/hesapla"' in landing and 'href="/kobi"' in landing
      and "Ücretsiz Vade Hesaplayıcı" in landing)

# ---------------------------------------------------------------------------
# 3. /kobi 11 UX kirigi
# ---------------------------------------------------------------------------
for emoji in ["📄", "⬇", "▶", "🔐", "📲", "🚀", "🔔", "🧾", "📥", "📊", "✅", "💬", "🏆", "⭐", "🖨"]:
    check("kobi ham emoji yok " + emoji, emoji not in kobi)
check("tek marka mavisi token", kobi.count("--tm-primary:") == 1 and "#2563eb" not in kobi)
check("K1 yeni form ayri ve gizli", 'id="rfq-new-card" hidden' in kobi and "#/rfqs/new" in kobi)
check("K2 hash yonlendirici", "hashchange" in kobi and "popstate" in kobi and 'behavior:"instant"' in kobi
      and "history.pushState" in kobi)
check("K3 tekil durum rolu", "if(isExpired(r)) return {text:\"Süresi Doldu\", cls:\"expired\"}" in kobi
      and 'text:"Onaylandı"' in kobi and "toplam: " in kobi)
check("K3 KPI alt metni toplam", "toplam: " in kobi)
check("K4 tek baglamsal arama", kobi.count('id="rfq-search"') == 1
      and not re.search(r'<input[^>]*id="tm-global-search"', kobi))
check("K4 kategori/tarih filtre gizli", 'cf.closest("label").hidden=true' in kobi
      and 'df.closest("label").hidden=true' in kobi)
check("K5 PWA masaustu kapali", "(max-width: 1023px)" in c.get("/app.js").text
      and "tm-app-ready" in c.get("/app.js").text and "14 * 86400000" in c.get("/app.js").text)
check("K6 tedarikciler sekmesi davet listesi", "tm-invitations-card" in kobi
      and "Davet Edilen Tedarikçiler" in kobi and "invitations" in kobi)
check("K7 silme danger + ikincil butonlar", ".tm-del:hover" in kobi and "var(--tm-danger)" in kobi
      and "data-tm-filled" in kobi)
check("K8 RFQ kimlik + tarih", "#RFQ-" in kobi and "GG.AA.YYYY" in kobi and "tm-sup-table" in kobi)
check("K9 tarih formatter", "fmtDateTR" in kobi and 'return window.TMTime?TMTime.fmtDate(v):""' in kobi
      and "timeZone:TZ" in kobi)
check("K10 inline SVG ikon seti", 'stroke-width="1.75"' in kobi and 'aria-hidden="true"' in kobi
      and "tm-nav-ico" in kobi)
check("K11 ayarlar 3 kart", "Firma Özeti" in kobi and "Uygulama Tercihleri" in kobi
      and "tm-settings-logout" in kobi and "tm-default-rate" in kobi)
check("K12 yapistirma metni + Kapat", "Listeniz yalnızca satırları doldurmak için ayrıştırılır." in kobi
      and "Kapat (×)" in kobi and "h3.parentNode.insertBefore(box, h3.nextSibling)" in kobi)
check("K12 yeni talep butonu gizleme", "#tm-new-rfq-btn[hidden]" in kobi
      and 'newBtn.hidden = (route.view==="rfqs" && route.mode==="new")' in kobi)
check("K13 aktif sayac expired", "isRfqExpired" in kobi and "r.status===\"open\" && !isRfqExpired(r)" in kobi)
check("K14 bildirim zili her zaman gorunur", 'id="tm-notif-bell" aria-label="Bildirimler" onclick="toggleNotifications()"' in kobi
      and 'bell.style.display=data.unread?"":"none"' not in kobi and 'bell.style.display=""' in kobi
      and 'count.textContent=data.unread?String(data.unread):""' in kobi, "v0.26.4: zil okunmamis sayisini gosterir")
check("K15 davet aksiyonlari tek satir", "minmax(360px,2.3fr)" in kobi
      and "Liste Dışı Tedarikçi Adına Gir" in kobi and "flex-wrap:wrap;align-items:center" in kobi)
check("K16 tedarikci grid/primary", "word-break:normal;overflow-wrap:break-word" in kobi
      and "#supplier-form button[type=submit]" in kobi and "tm-card-head" in kobi and "alignDirectoryButton" in kobi)
check("K17 liste deadline + goz ikonu", "eye:" in kobi and "if(deadlineText) right.appendChild" in kobi)
check("K18 gear ikonu + oran gap", "a3.5 3.5" in kobi and ".tm-settings-rate label" in kobi and "gap:12px" in kobi)
check("K19 hesapla CTA ortalama", "#tm-hesapla-cta{margin-left:auto" in hesapla)
check("K19 landing B metni", "Teklif B — 60 gün vadeli" in landing and "Teklif B — 106.000 TL / 60 gün" not in landing)
check("K20 mesaj bos metni", "Tedarikçilerinizden gelen sorular burada görünür." in kobi)

# ---------------------------------------------------------------------------
# 4. Temel KOBİ verisi
# ---------------------------------------------------------------------------
r = post("/api/auth/register", {"email": "finala@example.com", "password": "FinalA!Pass2026", "company_name": "Final A Gıda"})
check("register smeA", r.status_code == 200, r.text[-300:])
tok_a = r.json()["token"]
r = post("/api/auth/register", {"email": "finalb@example.com", "password": "FinalB!Pass2026", "company_name": "Final B Gıda"})
check("register smeB", r.status_code == 200, r.text[-300:])
tok_b = r.json()["token"]

r = post("/api/suppliers", {"name": "Tedarikçi A", "email": "supa@example.com", "phone": "05321234567", "categories": "sebze_meyve"}, tok_a)
check("supplier A", r.status_code == 200, r.text[-300:])
sup_a = r.json()["id"]
r = post("/api/suppliers", {"name": "Tedarikçi B", "email": "supb@example.com", "phone": "123", "categories": "sebze_meyve"}, tok_a)
check("supplier B (gecersiz telefon)", r.status_code == 200, r.text[-300:])
sup_b = r.json()["id"]
r = post("/api/suppliers", {"name": "Tedarikçi C", "email": "supc@example.com", "phone": "05551112233", "categories": "sebze_meyve"}, tok_a)
sup_c = r.json()["id"]
r = post("/api/suppliers", {"name": "Arşiv Testi", "email": "arsiv@example.com", "phone": "05550001122", "categories": "sebze_meyve"}, tok_a)
sup_arch = r.json()["id"]
check("tedarikci arsivleme 200", c.delete(f"/api/suppliers/{sup_arch}", headers=H(tok_a)).status_code == 200)
check("tedarikci arsivleme baska KOBİ 404", c.delete(f"/api/suppliers/{sup_arch}", headers=H(tok_b)).status_code == 404)
check("arsivlenen tedarikci listede yok", "Arşiv Testi" not in {s["name"] for s in get("/api/suppliers", tok_a).json()})

r = post("/api/rfqs", {
    "title": "Final Talebi A", "description": "v0.25.1", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=5)),
    "items": [{"product_name": "Domates", "quantity": 10, "unit": "kg"},
              {"product_name": "Un", "quantity": 5, "unit": "adet"}],
    "used_paste": True,
}, tok_a)
check("create rfq A", r.status_code == 200, r.text[-300:])
rfq_a = r.json()
rid = rfq_a["id"]
item1, item2 = rfq_a["items"][0]["id"], rfq_a["items"][1]["id"]

active_before = get("/api/kobi/overview-stats", tok_a).json()["active_rfqs"]
r = post("/api/rfqs", {
    "title": "Süresi Dolmuş Talep", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) - timedelta(days=1)),
    "items": [{"product_name": "Biber", "quantity": 5, "unit": "kg"}],
}, tok_a)
check("expired rfq create", r.status_code == 200, r.text[-300:])
active_after = get("/api/kobi/overview-stats", tok_a).json()["active_rfqs"]
check("aktif talep sayaci expired saymaz", active_before == active_after == 1, (active_before, active_after))

r = post(f"/api/rfqs/{rid}/magic-links", {"supplier_ids": [sup_a, sup_b]}, tok_a)
check("magic links A", r.status_code == 200 and len(r.json()["links"]) == 2, r.text[-300:])
links = r.json()["links"]

# ---------------------------------------------------------------------------
# 5. WhatsApp hatırlatma + davet listesi
# ---------------------------------------------------------------------------
r = get(f"/api/rfqs/{rid}/invitations", tok_a)
check("invitations 200", r.status_code == 200, r.text[-300:])
inv = r.json()["invitations"]
check("invitations tum linkler", len(inv) == 2 and {i["supplier_name"] for i in inv} == {"Tedarikçi A", "Tedarikçi B"}, inv)
inv_a = next(i for i in inv if i["supplier_name"] == "Tedarikçi A")
inv_b = next(i for i in inv if i["supplier_name"] == "Tedarikçi B")
check("invitations pending", inv_a["status"] == "pending" and inv_a["can_remind"] is True, inv_a)

r = post(f"/api/rfqs/{rid}/magic-links/{inv_a['link_id']}/remind", {}, tok_a)
check("remind A 200", r.status_code == 200, r.text[-300:])
rd = r.json()
check("remind A sayac + zaman", rd["reminder_count"] == 1 and rd["last_reminded_at"].endswith("Z"), rd)
check("remind A whatsapp normalize", rd["whatsapp_share_url"].startswith("https://wa.me/905321234567?text="), rd)
check("remind A metin", "Tedarikçi A" in rd["message_text"] and "Final A Gıda" in rd["message_text"]
      and "Final Talebi A" in rd["message_text"] and "/teklif/" in rd["message_text"], rd)
r = post(f"/api/rfqs/{rid}/magic-links/{inv_a['link_id']}/remind", {}, tok_a)
check("remind A ikinci artis", r.status_code == 200 and r.json()["reminder_count"] == 2, r.text[-200:])
r = post(f"/api/rfqs/{rid}/magic-links/{inv_b['link_id']}/remind", {}, tok_a)
check("remind B gecersiz telefon null", r.status_code == 200 and r.json()["whatsapp_share_url"] is None
      and r.json()["message_text"], r.text[-300:])
r = post(f"/api/rfqs/{rid}/magic-links/{inv_a['link_id']}/remind", {}, tok_b)
check("remind baska KOBİ 404", r.status_code == 404, r.status_code)
r = post(f"/api/rfqs/{rid}/magic-links/999999/remind", {}, tok_a)
check("remind gecersiz link 404", r.status_code == 404, r.status_code)

# ---------------------------------------------------------------------------
# 6. Manuel teklif
# ---------------------------------------------------------------------------
manual_body = {
    "supplier_id": sup_a, "entry_channel": "sme_manual_whatsapp",
    "entry_note": "WhatsApp PDF teklifinden girildi",
    "payment_term_days": 30, "shipping_included": True, "shipping_cost": "0.00",
    "delivery_days": 2,
    "items": [{"rfq_item_id": item1, "unit_price": "40.00"},
              {"rfq_item_id": item2, "unit_price": "20.00"}],
}
r = post(f"/api/rfqs/{rid}/quotes/manual", manual_body, tok_a)
check("manuel teklif 200", r.status_code == 200, r.text[-400:])
manual = r.json()
check("manuel bayrak + kanal", manual["entered_by_sme"] is True
      and manual["entry_channel"] == "sme_manual_whatsapp" and manual["entry_label"] == "Manuel Girildi · WhatsApp", manual)
check("manuel toplam Decimal", manual["total"] == "500.00", manual)
check("manuel sonra remind 409", post(f"/api/rfqs/{rid}/magic-links/{inv_a['link_id']}/remind", {}, tok_a).status_code == 409)

shipping_body = {
    "supplier_name": "Kargo Hariç Firma", "supplier_phone": "05321112233",
    "entry_channel": "sme_manual_phone", "entry_note": "Sadece mal bedeli",
    "payment_term_days": 30, "shipping_included": False, "shipping_cost": "25.00",
    "delivery_days": 2,
    "items": [{"rfq_item_id": item1, "unit_price": "41.00"},
              {"rfq_item_id": item2, "unit_price": "21.00"}],
}
r = post(f"/api/rfqs/{rid}/quotes/manual", shipping_body, tok_a)
check("nakliye haric manuel teklif 200", r.status_code == 200, r.text[-300:])
r = get(f"/api/rfqs/{rid}/quotes", tok_a)
q_ship = next((q for q in r.json()["quotes"] if q["supplier"]["name"] == "Kargo Hariç Firma"), None)
check("nakliye notu entry_note sonuna eklenir",
      q_ship is not None and q_ship["entry_note"] == "Sadece mal bedeli (Nakliye hariç: 25,00 TL)"
      and q_ship["shipping_included"] is False, q_ship)

for bad_price in ["0", "-5", "NaN", "Infinity"]:
    bad = dict(manual_body)
    bad["items"] = [{"rfq_item_id": item1, "unit_price": bad_price}]
    bad["supplier_id"] = sup_c
    r = post(f"/api/rfqs/{rid}/quotes/manual", bad, tok_a)
    check("manuel gecersiz fiyat " + bad_price, r.status_code == 422, (r.status_code, r.text[-200:]))
bad = dict(manual_body); bad["supplier_id"] = sup_c; bad["entry_channel"] = "sme_manual_fax"
check("manuel gecersiz kanal 422", post(f"/api/rfqs/{rid}/quotes/manual", bad, tok_a).status_code == 422)
bad = dict(manual_body); bad["supplier_id"] = sup_c; bad["payment_term_days"] = 366
check("manuel vade >365 422", post(f"/api/rfqs/{rid}/quotes/manual", bad, tok_a).status_code == 422)
bad = dict(manual_body); bad["supplier_id"] = sup_c; bad["shipping_cost"] = "NaN"
check("manuel nakliye NaN 422", post(f"/api/rfqs/{rid}/quotes/manual", bad, tok_a).status_code == 422)
check("manuel baska KOBİ 404", post(f"/api/rfqs/{rid}/quotes/manual", manual_body, tok_b).status_code == 404)
r = post("/api/rfqs/" + str(rid) + "/quotes/manual", {
    "supplier_name": "Yeni Telefon Firması", "supplier_phone": "05320001122",
    "entry_channel": "sme_manual_phone", "payment_term_days": 0, "shipping_included": True,
    "delivery_days": 1, "items": [{"rfq_item_id": item1, "unit_price": "39.00"}],
}, tok_a)
check("manuel yeni firma rehbere eklenir", r.status_code == 200 and r.json()["supplier_name"] == "Yeni Telefon Firması", r.text[-300:])

r = get(f"/api/rfqs/{rid}/quotes", tok_a)
quotes_a = r.json()["quotes"]
q_manual = next(q for q in quotes_a if q["id"] == manual["quote_id"])
check("quotes manual etiket", q_manual["entered_by_sme"] is True and q_manual["entry_label"] == "Manuel Girildi · WhatsApp", q_manual)

r = get(f"/api/rfqs/{rid}/cash-comparison?monthly_cost_pct=4.00", tok_a)
check("cash 200", r.status_code == 200, r.text[-300:])
cash = r.json()
ranked = cash["ranked_quotes"]
check("cash manuel teklif dahil", any(x["quote_id"] == manual["quote_id"] and x["entered_by_sme"] is True for x in ranked), ranked)
qrow = next(x for x in ranked if x["quote_id"] == manual["quote_id"])
check("cash Decimal 500→480.77", qrow["nominal_try"] == "500.00" and qrow["effective_cost_try"] == "480.77"
      and qrow["cash_advantage_try"] == "19.23", qrow)
check("cash manuel etiket", qrow["entry_label"] == "Manuel Girildi · WhatsApp" and qrow["entry_channel"] == "sme_manual_whatsapp", qrow)
r = get(f"/api/rfqs/{rid}/patron-summary?monthly_cost_pct=4.00", tok_a)
check("patron summary manuel", r.status_code == 200 and r.json()["best_cash_quote"]["entered_by_sme"] is True
      and r.json()["best_cash_quote"]["quote_id"] == manual["quote_id"], r.text[-400:])
check("patron ozeti manuel etiket", "Manuel Girildi · WhatsApp" in (r.json().get("summary_text") or ""), r.json().get("summary_text"))

# ---------------------------------------------------------------------------
# 7. Magic link durum ekranlari
# ---------------------------------------------------------------------------
token_a = next(l["token"] for l in links if l["supplier_name"] == "Tedarikçi A")
token_b = next(l["token"] for l in links if l["supplier_name"] == "Tedarikçi B")
r = get(f"/api/public/magic/{token_a}")
check("magic A manual sonrasi submitted_pending", r.status_code == 200 and r.json()["public_status"] == "submitted_pending", r.text[-300:])
r = post(f"/api/public/magic/{token_b}/quote", {
    "delivery_days": 3, "payment_terms_days": 60, "shipping_included": True,
    "items": [{"rfq_item_id": item1, "unit_price": 55}, {"rfq_item_id": item2, "unit_price": 30}],
})
check("magic B teklif", r.status_code == 200, r.text[-300:])
r = get(f"/api/public/magic/{token_b}")
check("magic B submitted_pending", r.status_code == 200 and r.json()["public_status"] == "submitted_pending", r.text[-300:])
for txt in ["Teklifiniz İletildi", "Tebrikler, Teklifiniz Seçildi", "Bu Talep Sonuçlandı"]:
    check("magic durum metni HTML " + txt, txt in magic_html)

r = post(f"/api/rfqs/{rid}/award", {"quote_id": manual["quote_id"]}, tok_a)
check("award manual quote", r.status_code == 200, r.text[-300:])
r = get(f"/api/public/magic/{token_a}")
check("magic A awarded_winner", r.status_code == 200 and r.json()["public_status"] == "awarded_winner", r.text[-300:])
r = get(f"/api/public/magic/{token_b}")
check("magic B closed_other", r.status_code == 200 and r.json()["public_status"] == "closed_other", r.text[-300:])
closed_text = r.text
check("magic B rakip adi/yok", "Tedarikçi A" not in closed_text and "Manuel Girildi" not in closed_text, closed_text[:500])
check("magic B kendi teklif gizlilik", "Yeni Telefon Firması" not in closed_text)

# ---------------------------------------------------------------------------
# 8. Sifir-AI yapistirma ayristirici
# ---------------------------------------------------------------------------
p = parse_rfq_paste("Ürün\tMiktar\tBirim\nKoli 40x30x20\t500\tadet\nStreç Film 300m - 12,5 koli")
check("paste TSV", len(p["items"]) == 2 and p["items"][0]["quantity"] == 500 and p["items"][0]["unit"] == "adet"
      and p["items"][1]["quantity"] == 12.5 and p["items"][1]["unit"] == "koli", p)
check("paste baslik atlandi", p["skipped_header"] is True, p)
p = parse_rfq_paste("Domates;50;kg\nSalatalık;20;adet")
check("paste ; CSV", [i["product_name"] for i in p["items"]] == ["Domates", "Salatalık"]
      and p["items"][1]["unit"] == "adet", p)
p = parse_rfq_paste("Domates 50 kg\nA4 Kağıt - 20 koli\nM8 Civata: 1000 adet")
check("paste serbest metin", [i["quantity"] for i in p["items"]] == [50, 20, 1000]
      and [i["unit"] for i in p["items"]] == ["kg", "koli", "adet"], p)
p = parse_rfq_paste("1.000 kg Un")
check("paste binlik ayirici", p["items"][0]["quantity"] == 1000 and p["items"][0]["unit"] == "kg", p)
p = parse_rfq_paste("Liste")
check("paste eksik miktar needs_review", p["items"][0]["needs_review"] is True and p["items"][0]["quantity"] == 1
      and p["items"][0]["unit"] == "adet", p)
p = parse_rfq_paste("Domates,50,kg\nSalatalık,20 adet")
check("paste virgul CSV/ondalik korunur", len(p["items"]) == 2 and p["items"][0]["quantity"] == 50, p)
big = "Ürün\tMiktar\tBirim\n" + "\n".join(f"Ürün {i}\t{i}\tadet" for i in range(1, 61))
p = parse_rfq_paste(big, max_rows=50)
check("paste 50 satir tavani", len(p["items"]) == 50 and p["truncated_count"] == 10, (len(p["items"]), p["truncated_count"]))

# API: DB'ye yazmaz, no-store, auth
r = post("/api/rfqs/parse-paste", {"raw_text": "Domates 50 kg"}, tok_a)
check("paste API 200", r.status_code == 200 and r.json()["items"][0]["product_name"] == "Domates", r.text[-300:])
check("paste API no-store", r.headers.get("cache-control") == "no-store", r.headers.get("cache-control"))
with main.SessionLocal() as db:
    before_rfq = db.query(main.Rfq).count(); before_items = db.query(main.RfqItem).count()
r = post("/api/rfqs/parse-paste", {"raw_text": "Domates 50 kg\nSalatalık 20 kg"}, tok_a)
with main.SessionLocal() as db:
    after_rfq = db.query(main.Rfq).count(); after_items = db.query(main.RfqItem).count()
check("paste API DB yazmaz", before_rfq == after_rfq and before_items == after_items)
check("paste API auth", post("/api/rfqs/parse-paste", {"raw_text": "Domates 50 kg"}).status_code == 401)

# ---------------------------------------------------------------------------
# 9. 6 anonim urun olayi
# ---------------------------------------------------------------------------
with main.SessionLocal() as db:
    check("analitik whitelist disi red", record_product_event(db, "satis_yapildi", {"x": 1}) is False)
    check("analitik PII filtre", filter_meta("rfq_created", {"item_count": 2, "used_paste": True,
          "from_hesapla": False, "email": "a@b.com", "phone": "0555", "price": "100", "name": "x"})
          == {"item_count": 2, "used_paste": True, "from_hesapla": False})

with main.SessionLocal() as db:
    base_counts = counts_by_event(db)

r = post("/api/rfqs", {
    "title": "Analitik Talebi", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=3)),
    "items": [{"product_name": "Şeker", "quantity": 2, "unit": "kg"}],
    "used_paste": True, "from_hesapla": True,
}, tok_a)
check("analitik rfq olustur", r.status_code == 200, r.text[-300:])
rfq2 = r.json(); rid2 = rfq2["id"]; item_r2 = rfq2["items"][0]["id"]
r = post(f"/api/rfqs/{rid2}/magic-links", {"supplier_ids": [sup_a, sup_c]}, tok_a)
links2 = r.json()["links"]
check("analitik invite link", r.status_code == 200 and len(links2) == 2, r.text[-300:])
token_a2 = next(l["token"] for l in links2 if l["supplier_name"] == "Tedarikçi A")
token_c2 = next(l["token"] for l in links2 if l["supplier_name"] == "Tedarikçi C")
inv2 = get(f"/api/rfqs/{rid2}/invitations", tok_a).json()["invitations"]
link_a2 = next(i for i in inv2 if i["supplier_name"] == "Tedarikçi A")
r = post(f"/api/rfqs/{rid2}/magic-links/{link_a2['link_id']}/remind", {}, tok_a)
check("analitik remind", r.status_code == 200, r.text[-200:])

with main.SessionLocal() as db:
    c1 = counts_by_event(db)
check("rfq_created artti", c1["rfq_created"] == base_counts["rfq_created"] + 1, (base_counts, c1))
check("invite_sent artti", c1["invite_sent"] == base_counts["invite_sent"] + 2, (base_counts, c1))

r = post(f"/api/public/magic/{token_a2}/quote", {"delivery_days": 2, "payment_terms_days": 30, "shipping_included": True,
          "items": [{"rfq_item_id": item_r2, "unit_price": 10}]})
check("analitik ilk teklif", r.status_code == 200, r.text[-300:])
with main.SessionLocal() as db:
    c2 = counts_by_event(db)
check("quote_first bir kez", c2["quote_first"] == c1["quote_first"] + 1, (c1, c2))
r = post(f"/api/public/magic/{token_c2}/quote", {"delivery_days": 2, "payment_terms_days": 30, "shipping_included": True,
          "items": [{"rfq_item_id": item_r2, "unit_price": 12}]})
check("analitik ikinci teklif", r.status_code == 200, r.text[-300:])
with main.SessionLocal() as db:
    c3 = counts_by_event(db)
check("quote_first ikinci teklifte artmaz", c3["quote_first"] == c2["quote_first"], (c2, c3))

r = get(f"/api/rfqs/{rid2}/cash-comparison?monthly_cost_pct=4.00", tok_a)
with main.SessionLocal() as db:
    c4 = counts_by_event(db)
check("cash_view_opened artti", r.status_code == 200 and c4["cash_view_opened"] == c3["cash_view_opened"] + 1, (c3, c4))
quotes2 = get(f"/api/rfqs/{rid2}/quotes", tok_a).json()["quotes"]
q2_first = next(q for q in quotes2 if q["supplier"]["name"] == "Tedarikçi A")
r = post(f"/api/rfqs/{rid2}/award", {"quote_id": q2_first["id"]}, tok_a)
check("analitik award", r.status_code == 200, r.text[-300:])
with main.SessionLocal() as db:
    c5 = counts_by_event(db)
check("awarded artti", c5["awarded"] == c4["awarded"] + 1, (c4, c5))

r = post("/api/kobi/events", {"event_name": "ai_draft_applied", "meta": {"source": "paste_parser", "item_count": 2, "email": "x@y.com"}}, tok_a)
check("istemci ai_draft_applied", r.status_code == 200 and r.json().get("ok") is True, r.text[-200:])
r = post("/api/kobi/events", {"event_name": "invite_sent", "meta": {"channel": "whatsapp", "supplier_count": 1}}, tok_a)
check("istemci invite_sent whatsapp", r.status_code == 200, r.text[-200:])
check("istemci rfq_created reddedilir", post("/api/kobi/events", {"event_name": "rfq_created", "meta": {"item_count": 1}}, tok_a).status_code == 400)
check("istemci invite_sent gecersiz kanal", post("/api/kobi/events", {"event_name": "invite_sent", "meta": {"channel": "email", "supplier_count": 1}}, tok_a).status_code == 400)
with main.SessionLocal() as db:
    c6 = counts_by_event(db)
    last = db.query(main.ProductEvent).filter(main.ProductEvent.event_name == "rfq_created").order_by(main.ProductEvent.id.desc()).first()
    meta = json.loads(last.meta_json or "{}")
check("rfq_created meta bayraklari", meta.get("item_count") == 1 and meta.get("used_paste") is True
      and meta.get("from_hesapla") is True, meta)
check("ai_draft_applied artti", c6["ai_draft_applied"] >= 1, c6)
check("istemci PII kaydetmez", not any(k in meta for k in ("email", "phone", "price", "name", "title")), meta)
check("tum 6 olay goruldu", all(c6[k] >= 1 for k in main.ALLOWED_EVENTS), c6)

# Yonetici ozet
check("admin ozet yetkisiz 401", get("/api/admin/product-events-summary").status_code == 401)
with main.SessionLocal() as db:
    admin = main.AdminUser(email="finaladmin@example.com", password_hash=main.hash_password("FinalAdmin!Pass2026"),
                           token_version=1, totp_enabled=False)
    db.add(admin); db.commit(); db.refresh(admin)
    admin_tok = main.create_admin_token(admin.id, int(admin.token_version or 1))
    db_counts = counts_by_event(db)
r = get("/api/admin/product-events-summary?days=30", admin_tok)
check("admin ozet 200", r.status_code == 200, r.text[-300:])
summary = r.json()
check("admin ozet sayaclari", summary["events"] == db_counts and summary["total"] == sum(db_counts.values()), summary)
check("admin ozet 1-90 clamp", get("/api/admin/product-events-summary?days=999", admin_tok).json()["days"] == 90)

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
