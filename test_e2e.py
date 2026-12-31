import json
import os
import re
import sys
import time

os.environ.setdefault("SECRET_KEY", "local-test-secret-key")

from fastapi.testclient import TestClient
import main

client = TestClient(main.app)

STAMP = str(int(time.time()))
SME_EMAIL = f"sme{STAMP}@gmail.com"
SUP_EMAIL = f"supplier{STAMP}@gmail.com"
CLEAN_EMAIL = f"clean{STAMP}@gmail.com"


def call(method, path, body=None, token=None, expect=200):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    resp = client.request(method, path, json=body, headers=headers)
    status = resp.status_code
    try:
        parsed = resp.json()
    except Exception:
        parsed = resp.text
    if expect is not None and status != expect:
        raise AssertionError(f"{method} {path} -> {status} (expected {expect}): {parsed}")
    return parsed


print("1) KOBİ kayıt")
reg = call("POST", "/api/auth/register",
           {"email": SME_EMAIL, "password": "Test1234!", "company_name": "Test KOBİ"})
sme_token = reg["token"]
print("   OK:", SME_EMAIL)

print("2) KOBİ giriş")
login = call("POST", "/api/auth/login", {"email": SME_EMAIL, "password": "Test1234!"})
assert login["sme"]["email"] == SME_EMAIL
sme_token = login["token"]
print("   OK")

print("3) Tedarikçi ekleme")
sup = call("POST", "/api/suppliers",
           {"name": "Test Tedarikçi", "email": SUP_EMAIL, "phone": "5550000000",
            "categories": "sebze_meyve"},
           token=sme_token)
suppliers = call("GET", "/api/suppliers", token=sme_token)
assert any(s["id"] == sup["id"] for s in suppliers)
print("   OK, tedarikçi id:", sup["id"])

print("4) RFQ oluşturma")
rfq = call("POST", "/api/rfqs", {
    "title": "Test Domates Siparişi",
    "description": "E2E test",
    "category": "sebze_meyve",
    "weight_price": 50, "weight_payment": 20, "weight_delivery": 20, "weight_shipping": 10,
    "items": [
        {"product_name": "Domates", "quantity": 100, "unit": "kg"},
        {"product_name": "Biber", "quantity": 50, "unit": "kg"},
    ],
}, token=sme_token)
rfq_id = rfq["id"]
assert len(rfq["items"]) == 2
print("   OK, RFQ id:", rfq_id)

print("5) Sihirli link üretme")
link_res = call("POST", f"/api/rfqs/{rfq_id}/magic-links",
                {"supplier_ids": [sup["id"]]}, token=sme_token)
link = link_res["links"][0]
magic_token = link["token"]
print("   OK:", link["url"])

print("6) Tedarikçi public link bilgisi")
info = call("GET", f"/api/public/magic/{magic_token}")
assert info["used"] is False
items = info["rfq"]["items"]
print("   OK, kalem sayısı:", len(items))

print("7) Tedarikçi teklif gönderimi")
quote_res = call("POST", f"/api/public/magic/{magic_token}/quote", {
    "delivery_days": 3, "payment_terms_days": 30, "shipping_included": True,
    "notes": "Test teklif",
    "items": [
        {"rfq_item_id": items[0]["id"], "unit_price": 15},
        {"rfq_item_id": items[1]["id"], "unit_price": 25},
    ],
})
print("   OK, quote id:", quote_res["quote_id"])

print("8) Teklif revizyonu (aynı link ile)")
info_rev = call("GET", f"/api/public/magic/{magic_token}")
assert info_rev["can_edit"] is True and info_rev["existing_quote"] is not None
rev = call("POST", f"/api/public/magic/{magic_token}/quote", {
    "delivery_days": 2, "payment_terms_days": 30, "shipping_included": True,
    "notes": "Revize test teklifi",
    "items": [
        {"rfq_item_id": items[0]["id"], "unit_price": 14},
        {"rfq_item_id": items[1]["id"], "unit_price": 24},
    ],
})
assert rev.get("updated") is True, rev
print("   OK, revizyon kabul edildi")

print("9) Teklifleri listeleme ve puanlama")
quotes = call("GET", f"/api/rfqs/{rfq_id}/quotes", token=sme_token)
assert quotes["quotes"][0]["total"] == 2600.0, quotes
score = call("GET", f"/api/rfqs/{rfq_id}/score", token=sme_token)
assert score["scores"][0]["recommended"] is True
print("   OK, toplam:", quotes["quotes"][0]["total"], "skor:", score["scores"][0]["final_score"])

print("10) Kazananı seçme")
award = call("POST", f"/api/rfqs/{rfq_id}/award",
             {"quote_id": quotes["quotes"][0]["id"]}, token=sme_token)
assert award["ok"] is True
print("   OK")

print("10b) Kapalı talepte revizyon engeli")
call("POST", f"/api/public/magic/{magic_token}/quote", {
    "delivery_days": 1, "payment_terms_days": 0, "shipping_included": False,
    "items": [{"rfq_item_id": items[0]["id"], "unit_price": 1}],
}, expect=409)
print("   OK (kapalı talepte revizyon reddedildi)")

print("11) Tedarikçi paneli şifre belirleme + giriş + panel")
r = call("POST", "/api/supplier/register", {"email": SUP_EMAIL, "password": "Sup1234!"})
sup_token = r["token"]
r2 = call("POST", "/api/supplier/login", {"email": SUP_EMAIL, "password": "Sup1234!"})
sup_token = r2["token"]
panel = call("GET", "/api/supplier/panel", token=sup_token)
assert len(panel["incoming"]) == 1
assert panel["incoming"][0]["status"] == "quoted"
assert panel["my_quotes"][0]["status"] == "won", panel["my_quotes"]
print("   OK, gelen talep:", len(panel["incoming"]), "teklif:", len(panel["my_quotes"]))
print("   Kazanılan teklif:", panel["my_quotes"][0]["status"])

print("12) Tedarikçi kategori güncelleme")
call("POST", "/api/supplier/categories",
     {"categories": ["sebze_meyve", "temizlik"]}, token=sup_token)
panel2 = call("GET", "/api/supplier/panel", token=sup_token)
assert "temizlik" in panel2["categories"], panel2
print("   OK, kategoriler:", panel2["categories"])

print("13) Yanlış kategori engeli")
clean = call("POST", "/api/suppliers",
             {"name": "Temizlikçi", "email": CLEAN_EMAIL, "phone": "5551112233",
              "categories": "temizlik"},
             token=sme_token)
call("POST", f"/api/rfqs/{rfq_id}/magic-links",
     {"supplier_ids": [clean["id"]]}, token=sme_token, expect=400)
print("   OK (sebze RFQ'suna temizlikçi eklenemedi)")

print("14) Bağımsız tedarikçi kaydı ve dizin")
DIR_EMAIL = f"independent{STAMP}@gmail.com"
dir_reg = call("POST", "/api/supplier/register", {
    "email": DIR_EMAIL, "password": "Dir1234!", "company_name": "Bağımsız Sebze Ltd",
    "phone": "5552223344", "city": "İzmir", "about": "Taze sebze ve meyve tedarikçisi",
    "categories": ["sebze_meyve"],
})
assert dir_reg["directory"] is True, dir_reg
dir_token = dir_reg["token"]
directory = call("GET", "/api/directory?category=sebze_meyve&q=Bağımsız", token=sme_token)
assert any(d["id"] and d["name"] == "Bağımsız Sebze Ltd" for d in directory), directory
assert "email" in directory[0]
print("   OK, dizin kaydı:", dir_reg["name"])

print("15) Dizin tedarikçisine RFQ daveti + sistem içi bildirim")
rfq2 = call("POST", "/api/rfqs", {
    "title": "Dizin Üzerinden Sebze Talebi", "category": "sebze_meyve",
    "items": [{"product_name": "Soğan", "quantity": 40, "unit": "kg"}],
}, token=sme_token)
# Aynı adlı eski test kayıtları birikince yanlış tedarikçi seçilmesin: en yeni kaydı al.
dir_id = max(d["id"] for d in directory if d["name"] == "Bağımsız Sebze Ltd")
dir_link_res = call("POST", f"/api/rfqs/{rfq2['id']}/magic-links",
                    {"supplier_ids": [dir_id]}, token=sme_token)
dir_link = dir_link_res["links"][0]
assert dir_link_res["email_enabled"] == bool(os.getenv("RESEND_API_KEY")), dir_link_res
sup_notifs = call("GET", "/api/supplier/notifications", token=dir_token)
assert any(n["title"].startswith("Yeni teklif talebi") and not n["read"]
           for n in sup_notifs["notifications"]), sup_notifs
print("   OK, bildirim:", sup_notifs["unread"], "okunmamış")

print("16) Dizin tedarikçisi teklif veriyor -> KOBİ bildirimi")
dir_info = call("GET", f"/api/public/magic/{dir_link['token']}")
dir_items = dir_info["rfq"]["items"]
call("POST", f"/api/public/magic/{dir_link['token']}/quote", {
    "delivery_days": 2, "payment_terms_days": 15, "shipping_included": True,
    "notes": "Dizin test teklifi",
    "items": [{"rfq_item_id": dir_items[0]["id"], "unit_price": 18}],
})
sme_notifs = call("GET", "/api/notifications", token=sme_token)
assert any(n["title"] == "Yeni teklif alındı" for n in sme_notifs["notifications"]), sme_notifs
assert sme_notifs["email_enabled"] == bool(os.getenv("RESEND_API_KEY")), sme_notifs
first_unread = next(n for n in sme_notifs["notifications"] if not n["read"])
call("POST", f"/api/notifications/{first_unread['id']}/read", token=sme_token)
sme_notifs2 = call("GET", "/api/notifications", token=sme_token)
assert sme_notifs2["unread"] == sme_notifs["unread"] - 1
call("POST", "/api/notifications/read-all", token=sme_token)
assert call("GET", "/api/notifications", token=sme_token)["unread"] == 0
print("   OK, KOBİ bildirimi oluştu ve okundu işaretlendi")

print("17) Dizin tedarikçisini kazanan seçme -> sonuç bildirimi")
dir_quotes = call("GET", f"/api/rfqs/{rfq2['id']}/quotes", token=sme_token)
call("POST", f"/api/rfqs/{rfq2['id']}/award",
     {"quote_id": dir_quotes["quotes"][0]["id"]}, token=sme_token)
sup_notifs2 = call("GET", "/api/supplier/notifications", token=dir_token)
assert any(n["title"].startswith("Tebrikler") for n in sup_notifs2["notifications"]), sup_notifs2
print("   OK, kazanan bildirimi oluştu")

print("18) Tekrarlanan tedarikçi kaydı engeli")
call("POST", "/api/supplier/register", {
    "email": DIR_EMAIL, "password": "Dir1234!", "company_name": "Bağımsız Sebze Ltd",
    "categories": ["sebze_meyve"],
}, expect=409)
print("   OK (zaten kayıtlı e-posta 409 döndü)")

print("19) Platform içi mesajlaşma: KOBİ -> tedarikçi")
msg1 = call("POST", f"/api/rfqs/{rfq2['id']}/messages?supplier_id={dir_id}",
            {"body": "Merhaba, teslimat adresini paylaşabilir misiniz?"}, token=sme_token)
assert msg1["message"]["sender"] == "sme", msg1
panel_dir = call("GET", "/api/supplier/panel", token=dir_token)
assert panel_dir["unread_messages"] >= 1, panel_dir
incoming2 = next(i for i in panel_dir["incoming"] if i["rfq_id"] == rfq2["id"])
assert incoming2["unread_messages"] == 1, incoming2
assert incoming2["last_message"].startswith("Merhaba"), incoming2
sup_notifs3 = call("GET", "/api/supplier/notifications", token=dir_token)
assert any(n["title"].startswith("Yeni mesaj") for n in sup_notifs3["notifications"]), sup_notifs3
public_msgs = call("GET", f"/api/public/magic/{dir_link['token']}/messages")
assert any(m["sender"] == "sme" for m in public_msgs["messages"]), public_msgs
panel_dir2 = call("GET", "/api/supplier/panel", token=dir_token)
assert panel_dir2["unread_messages"] == 0, panel_dir2
print("   OK, tedarikçi mesajı gördü; okunmamış sayısı okuma sonrası sıfırlandı")

print("20) Tedarikçi -> KOBİ yanıtı ve okunmamış takibi")
reply = call("POST", f"/api/public/magic/{dir_link['token']}/messages",
             {"body": "Tabii, teslimat adresi kayıtlı adresimiz olsun."})
assert reply["message"]["sender"] == "supplier", reply
convs = call("GET", f"/api/rfqs/{rfq2['id']}/conversations", token=sme_token)
conv_dir = next(c for c in convs if c["supplier_id"] == dir_id)
assert conv_dir["unread"] == 1 and conv_dir["last_sender"] == "supplier", conv_dir
sme_notifs3 = call("GET", "/api/notifications", token=sme_token)
assert any("mesaj gönderdi" in n["title"] for n in sme_notifs3["notifications"]), sme_notifs3
msg_notif = next(n for n in sme_notifs3["notifications"] if "mesaj gönderdi" in n["title"])
assert msg_notif["link"].startswith(f"/kobi#rfq-{rfq2['id']}-messages-"), msg_notif
unread_rfq = call("GET", f"/api/rfqs/{rfq2['id']}", token=sme_token)
assert unread_rfq["unread_messages"] >= 1, unread_rfq
thread = call("GET", f"/api/rfqs/{rfq2['id']}/messages?supplier_id={dir_id}", token=sme_token)
assert len(thread["messages"]) >= 2 and thread["messages"][-1]["sender"] == "supplier", thread
convs2 = call("GET", f"/api/rfqs/{rfq2['id']}/conversations", token=sme_token)
conv_dir2 = next(c for c in convs2 if c["supplier_id"] == dir_id)
assert conv_dir2["unread"] == 0, conv_dir2
print("   OK, KOBİ yanıtı gördü; sohbet okundu olarak işaretlendi")

print("21) Mesaj güvenlik ve doğrulama kontrolleri")
call("POST", f"/api/rfqs/{rfq2['id']}/messages?supplier_id={dir_id}",
     {"body": "   "}, token=sme_token, expect=400)
call("POST", f"/api/public/magic/{dir_link['token']}/messages",
     {"body": "   "}, expect=400)
call("GET", f"/api/rfqs/{rfq2['id']}/messages?supplier_id={sup['id']}",
     token=sme_token, expect=404)
print("   OK (boş mesaj reddedildi; davet edilmemiş tedarikçi sohbeti kapalı)")

print("22) Tedarikçiyi değerlendirme ve ortalama puan")
rated = call("POST", f"/api/rfqs/{rfq2['id']}/rating",
             {"score": 5, "comment": "Hızlı teslim, düzgün iletişim"}, token=sme_token)
assert rated["rating"]["score"] == 5, rated
rated_rfq = call("GET", f"/api/rfqs/{rfq2['id']}", token=sme_token)
assert rated_rfq["award"] and rated_rfq["award"]["supplier_id"] == dir_id, rated_rfq
assert rated_rfq["rating"]["score"] == 5, rated_rfq
dir_rated = call("GET", "/api/directory?category=sebze_meyve&q=Bağımsız", token=sme_token)
dir_entry = next(d for d in dir_rated if d["id"] == dir_id)
assert dir_entry["rating_count"] == 1 and dir_entry["rating_avg"] == 5.0, dir_entry
rated_panel = call("GET", "/api/supplier/panel", token=dir_token)
assert rated_panel["rating_count"] == 1 and rated_panel["rating_avg"] == 5.0, rated_panel
call("POST", f"/api/rfqs/{rfq2['id']}/rating",
     {"score": 4, "comment": "Güncellenmiş değerlendirme"}, token=sme_token)
dir_rated2 = call("GET", "/api/directory?category=sebze_meyve&q=Bağımsız", token=sme_token)
dir_entry2 = next(d for d in dir_rated2 if d["id"] == dir_id)
assert dir_entry2["rating_count"] == 1 and dir_entry2["rating_avg"] == 4.0, dir_entry2
print("   OK, puan güncellendi; dizin ortalaması:", dir_entry2["rating_avg"], "adet:", dir_entry2["rating_count"])

print("23) Tekrar kazanan seçme engeli")
call("POST", f"/api/rfqs/{rfq2['id']}/award",
     {"quote_id": dir_quotes["quotes"][0]["id"]}, token=sme_token, expect=409)
print("   OK (ikinci kazanan seçimi 409 döndü)")

print("24) RFQ kopyalama (tekrar eden alımlar)")
copy = call("POST", f"/api/rfqs/{rfq2['id']}/duplicate", token=sme_token)
assert copy["id"] != rfq2["id"] and copy["status"] == "open", copy
assert copy["items"] and copy["quote_count"] == 0 and copy["award"] is None, copy
assert copy["title"].endswith("(Kopya)"), copy
assert copy["category"] == rfq2["category"], copy
copy2 = call("POST", f"/api/rfqs/{copy['id']}/duplicate", token=sme_token)
assert copy2["title"].count("(Kopya)") == 1, copy2
print("   OK, ürünler ve ağırlıklar kopyalandı; kopya başlığı:", copy2["title"])

print("25) Teklif detayı, reddetme ve tedarikçi revizyonu")
rfq3 = call("POST", "/api/rfqs", {
    "title": "v0.10 Red ve Revizyon Testi", "category": "sebze_meyve",
    "items": [{"product_name": "Elma", "quantity": 30, "unit": "kg"}],
}, token=sme_token)
link3_res = call("POST", f"/api/rfqs/{rfq3['id']}/magic-links",
                 {"supplier_ids": [dir_id]}, token=sme_token)
link3 = link3_res["links"][0]
info3 = call("GET", f"/api/public/magic/{link3['token']}")
quote3 = call("POST", f"/api/public/magic/{link3['token']}/quote", {
    "delivery_days": 3, "payment_terms_days": 20, "shipping_included": True,
    "notes": "Revizyon öncesi teklif",
    "items": [{"rfq_item_id": info3["rfq"]["items"][0]["id"], "unit_price": 30}],
})
q3_id = quote3["quote_id"]
quotes3 = call("GET", f"/api/rfqs/{rfq3['id']}/quotes", token=sme_token)
q3 = next(q for q in quotes3["quotes"] if q["id"] == q3_id)
assert q3["items"] and q3["notes"] == "Revizyon öncesi teklif" and q3["supplier"]["email"] == DIR_EMAIL, q3
sme_deep = call("GET", "/api/notifications", token=sme_token)
assert any(n["link"] == f"/kobi#rfq-{rfq3['id']}-offers" for n in sme_deep["notifications"]), sme_deep

rejected = call("POST", f"/api/rfqs/{rfq3['id']}/quotes/{q3_id}/reject",
                {"reason": "Fiyat yüksek, revizyon rica ediyoruz."}, token=sme_token)
assert rejected["rejected"] is True, rejected
score3 = call("GET", f"/api/rfqs/{rfq3['id']}/score", token=sme_token)
assert score3["scores"] == [], score3
quotes3b = call("GET", f"/api/rfqs/{rfq3['id']}/quotes", token=sme_token)
q3b = next(q for q in quotes3b["quotes"] if q["id"] == q3_id)
assert q3b["rejected"] is True and "Fiyat yüksek" in q3b["rejection_reason"], q3b
pub3 = call("GET", f"/api/public/magic/{link3['token']}")
assert pub3["rejected"] is True and "revizyon" in pub3["rejection_reason"].lower(), pub3
panel3 = call("GET", "/api/supplier/panel", token=dir_token)
q_panel3 = next(q for q in panel3["my_quotes"] if q["rfq_title"] == rfq3["title"])
assert q_panel3["status"] == "rejected", q_panel3
incoming3 = next(i for i in panel3["incoming"] if i["rfq_id"] == rfq3["id"])
assert incoming3["status"] == "rejected", incoming3
sup_rej_notif = call("GET", "/api/supplier/notifications", token=dir_token)
assert any(n["title"] == "Teklifiniz reddedildi" for n in sup_rej_notif["notifications"]), sup_rej_notif
call("POST", f"/api/rfqs/{rfq3['id']}/award", {"quote_id": q3_id}, token=sme_token, expect=409)
print("   OK, teklif reddedildi; puanlamadan çıktı, tedarikçiye bildirim gitti")

rev3 = call("POST", f"/api/public/magic/{link3['token']}/quote", {
    "delivery_days": 2, "payment_terms_days": 25, "shipping_included": True,
    "notes": "Revize edilmiş teklif",
    "items": [{"rfq_item_id": info3["rfq"]["items"][0]["id"], "unit_price": 26}],
})
assert rev3["updated"] is True, rev3
quotes3c = call("GET", f"/api/rfqs/{rfq3['id']}/quotes", token=sme_token)
q3c = next(q for q in quotes3c["quotes"] if q["id"] == q3_id)
assert q3c["rejected"] is False and q3c["notes"] == "Revize edilmiş teklif", q3c
score3c = call("GET", f"/api/rfqs/{rfq3['id']}/score", token=sme_token)
assert len(score3c["scores"]) == 1 and score3c["scores"][0]["supplier_id"] == dir_id, score3c
panel3b = call("GET", "/api/supplier/panel", token=dir_token)
q_panel3b = next(q for q in panel3b["my_quotes"] if q["rfq_title"] == rfq3["title"])
assert q_panel3b["status"] == "pending", q_panel3b
call("POST", f"/api/rfqs/{rfq3['id']}/award", {"quote_id": q3_id}, token=sme_token)
call("POST", f"/api/rfqs/{rfq3['id']}/quotes/{q3_id}/reject", {"reason": "Geç"}, token=sme_token, expect=409)
print("   OK, tedarikçi revize etti; teklif yeniden aktifleşti ve onaylanabildi")

print("26) Şifre kuralları, sıfırlama ve tek kullanımlık token")
call("POST", "/api/auth/register",
     {"email": f"weak{STAMP}@gmail.com", "password": "Test1234", "company_name": "Zayıf Şifre"},
     expect=400)
call("POST", "/api/supplier/register",
     {"email": f"weaksup{STAMP}@gmail.com", "password": "123", "company_name": "Zayıf Teklif",
      "categories": ["sebze_meyve"]}, expect=400)
orig_key = main.RESEND_API_KEY
orig_send = main.send_email
sent = []


def fake_send(to, subject, text):
    sent.append({"to": to, "subject": subject, "text": text})
    return True


main.RESEND_API_KEY = "test-reset-key"
main.send_email = fake_send
try:
    forgot = call("POST", "/api/supplier/forgot-password", {"email": DIR_EMAIL})
    assert forgot["email_enabled"] is True, forgot
    mail = next(m for m in sent if m["to"] == DIR_EMAIL)
    match = re.search(r"/sifre-sifirla\?token=([A-Za-z0-9_\-]+)", mail["text"])
    assert match, mail
    sup_reset = match.group(1)
    info = call("GET", f"/api/password-reset/{sup_reset}")
    assert info["role"] == "supplier" and "***@" in info["email"], info
    call("POST", "/api/password-reset/confirm",
         {"token": sup_reset, "new_password": "weak"}, expect=400)
    reset = call("POST", "/api/password-reset/confirm",
                 {"token": sup_reset, "new_password": "YeniSifre123!"})
    assert reset["role"] == "supplier", reset
    call("POST", "/api/supplier/login",
         {"email": DIR_EMAIL, "password": "Dir1234!"}, expect=401)
    call("POST", "/api/supplier/login",
         {"email": DIR_EMAIL, "password": "YeniSifre123!"})
    call("POST", "/api/password-reset/confirm",
         {"token": sup_reset, "new_password": "YeniSifre456!"}, expect=410)

    sent.clear()
    forgot_sme = call("POST", "/api/auth/forgot-password", {"email": SME_EMAIL})
    assert forgot_sme["email_enabled"] is True
    mail = next(m for m in sent if m["to"] == SME_EMAIL)
    sme_reset = re.search(r"/sifre-sifirla\?token=([A-Za-z0-9_\-]+)", mail["text"]).group(1)
    call("POST", "/api/password-reset/confirm",
         {"token": sme_reset, "new_password": "YeniKobi123!"})
    call("POST", "/api/auth/login",
         {"email": SME_EMAIL, "password": "Test1234!"}, expect=401)
    call("POST", "/api/auth/login",
         {"email": SME_EMAIL, "password": "YeniKobi123!"})

    sent.clear()
    unknown = call("POST", "/api/supplier/forgot-password", {"email": f"none{STAMP}@gmail.com"})
    assert unknown["ok"] is True and not sent
    print("   OK, bağlantı üretildi, tek kullanımda tükendi; eski şifreler geçersizleşti")
finally:
    main.RESEND_API_KEY = orig_key
    main.send_email = orig_send

print("\nALL_E2E_TESTS_PASSED")
