"""TeklifMotoru v0.25.4 — Çift taraflı AI sesli not / ses dosyası kabul testleri.

Çevrimdışı, MockExtractorProvider ile çalışır.
Çalıştırma:
    .\\python312\\python.exe test_v025_3_audio.py
"""
import base64
import inspect
import json
import os
import struct
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DB_FILE = Path("v0253_audio_test_tmp.db")
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB_FILE) + suffix)
    if p.exists():
        p.unlink()
os.environ["DATABASE_URL"] = "sqlite:///./v0253_audio_test_tmp.db"
os.environ["SECRET_KEY"] = "LocalV0253_Secret_NotDefault_123"
os.environ["AI_ENABLED"] = "true"
os.environ["AI_PROVIDER"] = "mock"
os.environ["AI_API_KEY"] = ""
for key in ("ADMIN_BOOTSTRAP_EMAIL", "ADMIN_BOOTSTRAP_PASSWORD", "RESEND_API_KEY",
            "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY_B64", "AI_MODEL"):
    os.environ.pop(key, None)

import main  # noqa: E402
import ai_extractor  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from ai_extractor import (MockExtractorProvider, GeminiExtractorProvider,  # noqa: E402
                          AIExtractorProvider)

main.AI_DAILY_LIMIT_PER_SME = 1000
main.AI_DAILY_LIMIT_PER_MAGIC_LINK = 1000
main.AI_MONTHLY_CALL_LIMIT = 10000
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


# --- Ses örnekleri (magic-byte) ---
OGG = b"OggS" + b"\x00" * 96
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 96
MP4 = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 96
MP3_ID3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 96
MP3_FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 96
WAV = b"RIFF" + struct.pack("<I", 64) + b"WAVE" + b"\x00" * 96
MAGIC_CASES = [
    ("ogg", OGG, "ses.ogg", "audio/ogg"),
    ("webm", WEBM, "ses.webm", "audio/webm"),
    ("mp4", MP4, "ses.m4a", "audio/mp4"),
    ("mp3-id3", MP3_ID3, "ses.mp3", "audio/mpeg"),
    ("mp3-frame", MP3_FRAME, "ses.mp3", "audio/mpeg"),
    ("wav", WAV, "ses.wav", "audio/wav"),
]

h = c.get("/health").json()
check("health version + ai_enabled", h["version"] == main.APP_VERSION == "0.26.6" and h.get("ai_enabled") is True, h)
check("ai status true", c.get("/api/ai/status").json() == {"ai_enabled": True})
check("AI model varsayılanı", main.AI_MODEL == "gemini-3.1-flash-lite", main.AI_MODEL)
check("AI ses limiti 5MB", main.AI_MAX_AUDIO_BYTES == 5 * 1024 * 1024, main.AI_MAX_AUDIO_BYTES)

# --- Magic-byte tespiti ---
for name, data, _fn, mime in MAGIC_CASES:
    check("detect " + name, main._ai_detect_audio(data) == mime, main._ai_detect_audio(data))
check("detect opus/ogg", main._ai_detect_audio(OGG) == "audio/ogg")
for bad in [b"", b"not audio", b"Ogg", b"RIFFxxxxNOPE", b"\xff\x00xxxx"]:
    check("detect invalid " + repr(bad[:6]), main._ai_detect_audio(bad) is None, main._ai_detect_audio(bad))

# --- UI işaretleri ---
kobi = c.get("/kobi").text
sup = c.get("/teklif/testtoken").text
for label, html, prefix in [("kobi", kobi, "ai-rfq"), ("supplier", sup, "ai-quote")]:
    check("audio script " + label, 'id="tm-v0253-audio"' in html and "TMAiAudio" in html)
    check("mic button " + label, f'id="{prefix}-mic"' in html and "Mikrofonla Söyle" in html)
    check("audio upload " + label, f'id="{prefix}-audio"' in html and "Ses Dosyası Yükle" in html)
    check("audio accept " + label, 'accept=".ogg,.opus,.m4a,.mp3,.wav,.webm,audio/*"' in html)
    check("recorder UI " + label, f'id="{prefix}-recorder"' in html and f'id="{prefix}-rec-time"' in html
          and f'id="{prefix}-rec-stop"' in html and "Durdur" in html)
    check("audio preview UI " + label, f'id="{prefix}-audio-preview"' in html and "Kaldır ×" in html)
    check("audio FormData " + label, 'fd.append("audio"' in html)
    check("KVKK yeni not " + label, "Gönderdiğiniz metin, fotoğraf veya ses yalnızca formu doldurmak için işlenir, saklanmaz; onaylamadan önce rakamları kontrol edin." in html)
check("MediaRecorder mime sırası", "audio/webm;codecs=opus" in kobi and "audio/webm" in kobi
      and "audio/mp4" in kobi and "MediaRecorder.isTypeSupported" in kobi)
check("60 saniye otomatik durdurma", "MAX_MS=60000" in kobi and "state.elapsed>=MAX_MS" in kobi)
check("mikrofon izni uyarısı", "Mikrofon başlatılamadı" in kobi and "getUserMedia" in kobi)
check("Kaldır butonu JS", 'rm.textContent="Kaldır ×"' in kobi)
perm_kobi = {k.lower(): v for k, v in c.get("/kobi").headers.items()}.get("permissions-policy", "")
check("kobi Permissions-Policy microphone self", "microphone=(self)" in perm_kobi and "microphone=()" not in perm_kobi, perm_kobi)
check("mikrofon doğrudan tıklama içinde", "function requestMic()" in kobi
      and 'mic.addEventListener("click",requestMic)' in kobi
      and "async function startRecording" not in kobi
      and "pending=navigator.mediaDevices.getUserMedia({audio:true})" in kobi)
check("mikrofon hata ayrıştırma", all(x in kobi for x in ["NotAllowedError", "SecurityError", "NotFoundError", "NotReadableError"])
      and "Mikrofon izni verilmedi veya engellendi" in kobi
      and "Cihazda mikrofon bulunamadı" in kobi
      and "Mikrofon başka bir uygulama tarafından kullanılıyor" in kobi)
check("mime yoksa parametresiz MediaRecorder", "?new MediaRecorder(stream,{mimeType:mime}):new MediaRecorder(stream)" in kobi)

# --- API kurulum ---
r = c.post("/api/auth/register", json={"email": "audio253@example.com", "password": "Audio253!Pass", "company_name": "Ses 253 Gıda"})
check("register", r.status_code == 200, r.text[-300:])
tok = r.json()["token"]
r = c.post("/api/suppliers", json={"name": "Ses Tedarik", "email": "sup253@example.com", "phone": "05551234567", "categories": "sebze_meyve"}, headers=H(tok))
check("supplier", r.status_code == 200, r.text[-300:])
sid = r.json()["id"]
r = c.post("/api/rfqs", json={
    "title": "Ses 253 Talebi", "category": "sebze_meyve",
    "deadline": iso(datetime.now(timezone.utc) + timedelta(days=5)),
    "items": [{"product_name": "Domates", "quantity": 100, "unit": "kg"},
              {"product_name": "Un (25 kg çuval)", "quantity": 10, "unit": "çuval"}],
}, headers=H(tok))
check("rfq", r.status_code == 200, r.text[-300:])
rfq = r.json()
r = c.post(f"/api/rfqs/{rfq['id']}/magic-links", json={"supplier_ids": [sid]}, headers=H(tok))
check("magic link", r.status_code == 200 and r.json().get("links"), r.text[-300:])
magic = r.json()["links"][0]["token"]
item_ids = [i["id"] for i in rfq["items"]]


def rfq_audio(audio, filename, mime, text=None, image=None):
    data = {}
    if text is not None:
        data["raw_text"] = text
    files = {"audio": (filename, audio, mime)}
    if image is not None:
        files["image"] = ("test.png", image, "image/png")
    return c.post("/api/ai/draft-rfq", headers=H(tok), data=data or None, files=files)


def quote_audio(audio, filename, mime, text=None, image=None):
    data = {}
    if text is not None:
        data["raw_text"] = text
    files = {"audio": (filename, audio, mime)}
    if image is not None:
        files["image"] = ("test.png", image, "image/png")
    return c.post(f"/api/public/magic/{magic}/ai-draft-quote", data=data or None, files=files)


PNG_TINY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

# --- Her format iki uç noktada kabul ---
for name, data, fn, mime in MAGIC_CASES:
    r = rfq_audio(data, fn, mime)
    check("rfq audio kabul " + name, r.status_code == 200 and r.json().get("items"), r.text[:400])
    r = quote_audio(data, fn, mime)
    check("quote audio kabul " + name, r.status_code == 200 and r.json().get("items"), r.text[:400])

# Ek MIME varyantları
r = rfq_audio(OGG, "ses.opus", "audio/opus")
check("rfq audio/opus MIME", r.status_code == 200, r.text[:200])
r = quote_audio(MP4, "ses.m4a", "audio/x-m4a")
check("quote audio/x-m4a MIME", r.status_code == 200, r.text[:200])

# --- input_type audio / mixed ---
db = main.SessionLocal()
try:
    rfq_row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "rfq_draft").order_by(main.AiUsageLog.id.desc()).first()
    quote_row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "quote_draft").order_by(main.AiUsageLog.id.desc()).first()
    check("rfq audio-only input_type audio", rfq_row is not None and rfq_row.input_type == "audio", rfq_row.input_type if rfq_row else None)
    check("quote audio-only input_type audio", quote_row is not None and quote_row.input_type == "audio", quote_row.input_type if quote_row else None)
finally:
    db.close()

r = rfq_audio(OGG, "ses.ogg", "audio/ogg", text="100 kg domates")
check("rfq text+audio 200", r.status_code == 200, r.text[:300])
r = quote_audio(OGG, "ses.ogg", "audio/ogg", image=PNG_TINY)
check("quote image+audio 200", r.status_code == 200, r.text[:300])
db = main.SessionLocal()
try:
    rfq_row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "rfq_draft").order_by(main.AiUsageLog.id.desc()).first()
    quote_row = db.query(main.AiUsageLog).filter(main.AiUsageLog.scope == "quote_draft").order_by(main.AiUsageLog.id.desc()).first()
    check("rfq mixed input_type", rfq_row is not None and rfq_row.input_type == "mixed", rfq_row.input_type if rfq_row else None)
    check("quote mixed input_type", quote_row is not None and quote_row.input_type == "mixed", quote_row.input_type if quote_row else None)
finally:
    db.close()

# --- Geçersiz / bozuk ---
r = rfq_audio(b"not audio", "sahte.ogg", "audio/ogg")
check("rfq sahte uzantı 400", r.status_code == 400, r.text[:200])
r = quote_audio(b"not audio", "sahte.ogg", "audio/ogg")
check("quote sahte uzantı 400", r.status_code == 400, r.text[:200])
r = rfq_audio(OGG, "ses.ogg", "text/plain")
check("rfq geçersiz MIME 400", r.status_code == 400, r.text[:200])
r = quote_audio(OGG, "ses.ogg", "text/plain")
check("quote geçersiz MIME 400", r.status_code == 400, r.text[:200])
r = rfq_audio(b"", "bos.ogg", "audio/ogg")
check("rfq boş ses 400", r.status_code == 400, r.text[:200])
r = quote_audio(b"", "bos.ogg", "audio/ogg")
check("quote boş ses 400", r.status_code == 400, r.text[:200])

# Hiçbiri yoksa 422
r = c.post("/api/ai/draft-rfq", headers=H(tok))
check("rfq bos istek 422", r.status_code == 422, r.text[:200])
r = c.post(f"/api/public/magic/{magic}/ai-draft-quote")
check("quote bos istek 422", r.status_code == 422, r.text[:200])

# 5 MB üstü 413
oversize = WEBM + b"\x00" * (main.AI_MAX_AUDIO_BYTES + 1 - len(WEBM))
check("oversize fixture", len(oversize) == main.AI_MAX_AUDIO_BYTES + 1, len(oversize))
r = rfq_audio(oversize, "buyuk.webm", "audio/webm")
check("rfq oversize 413", r.status_code == 413, r.text[:200])
r = quote_audio(oversize, "buyuk.webm", "audio/webm")
check("quote oversize 413", r.status_code == 413, r.text[:200])

# --- DB'ye otomatik RFQ/Quote yazılmaz ---
db = main.SessionLocal()
try:
    counts_after = {
        "rfq": db.query(main.Rfq).count(),
        "rfq_item": db.query(main.RfqItem).count(),
        "quote": db.query(main.Quote).count(),
        "quote_item": db.query(main.QuoteItem).count(),
        "magic_link": db.query(main.MagicLink).count(),
    }
finally:
    db.close()
check("AI DB'ye RFQ/Quote yazmaz", counts_after["rfq"] == 1 and counts_after["quote"] == 0
      and counts_after["magic_link"] == 1, counts_after)

# Ham ses/veri kullanım logunda yok, sütunlar genişletilmedi
sentinel_marker = "AUDIO_SENTINEL_253"
sentinel_audio = WEBM + sentinel_marker.encode()
r = rfq_audio(sentinel_audio, "sessiz.webm", "audio/webm")
check("sentinel audio 200", r.status_code == 200, r.text[:200])
db = main.SessionLocal()
try:
    cols = [x.name for x in main.AiUsageLog.__table__.columns]
    check("usage log ses sütunu yok", not any("audio" in c.lower() or "raw" in c.lower() for c in cols), cols)
    rows = db.query(main.AiUsageLog).all()
    blob = " ".join(str(getattr(x, c.name, "")) for x in rows for c in main.AiUsageLog.__table__.columns)
    check("usage log ham ses içermez", sentinel_marker not in blob, blob[:400])
finally:
    db.close()

# --- Provider imzaları geriye uyumlu ---
for cls in (AIExtractorProvider, MockExtractorProvider, GeminiExtractorProvider):
    for meth in ("extract_rfq_draft", "extract_quote_draft"):
        params = inspect.signature(getattr(cls, meth)).parameters
        check(f"signature {cls.__name__}.{meth} audio", "audio_bytes" in params and "audio_mime" in params
              and params["audio_bytes"].default is None and params["audio_mime"].default is None)

p = MockExtractorProvider()
check("mock rfq audio-only", p.extract_rfq_draft("", None, None, ["Kuru Gıda"], audio_bytes=OGG, audio_mime="audio/ogg").get("items"))
check("mock quote audio-only", p.extract_quote_draft("", None, None, [{"id": 1, "product_name": "Domates", "quantity": 1, "unit": "kg"}],
                                                    audio_bytes=OGG, audio_mime="audio/ogg").get("items"))

# --- Gemini in-memory inline_data (ağ çağrısı yapılmadan) ---
captured = {}

class _FakeResp:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return json.dumps({"candidates": [{"content": {"parts": [{"text": "{\"ok\":true}"}]}}],
                           "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2}}).encode("utf-8")

def _fake_urlopen(req, timeout=None):
    captured["req"] = req
    captured["body"] = json.loads(req.data.decode("utf-8"))
    return _FakeResp()

gp = GeminiExtractorProvider(api_key="test-key-not-real", model="gemini-3.1-flash-lite")
with mock.patch.object(ai_extractor.urllib.request, "urlopen", _fake_urlopen):
    txt = gp._call("system", "user", None, None, audio_bytes=OGG, audio_mime="audio/ogg")
check("gemini call returns json", txt == "{\"ok\":true}")
parts = captured["body"]["contents"][0]["parts"]
inline = [p for p in parts if "inline_data" in p]
check("gemini audio inline_data", len(inline) == 1 and inline[0]["inline_data"]["mime_type"] == "audio/ogg", inline)
check("gemini audio base64", base64.b64decode(inline[0]["inline_data"]["data"]) == OGG)
check("gemini key header", captured["req"].get_header("X-goog-api-key") == "test-key-not-real", captured["req"].headers)
captured.clear()
with mock.patch.object(ai_extractor.urllib.request, "urlopen", _fake_urlopen):
    gp._call("system", "user", PNG_TINY, "image/png", audio_bytes=OGG, audio_mime="audio/ogg")
inline = [p for p in captured["body"]["contents"][0]["parts"] if "inline_data" in p]
check("gemini image+audio inline_data", len(inline) == 2
      and {p["inline_data"]["mime_type"] for p in inline} == {"image/png", "audio/ogg"}, inline)

# --- Diske dosya yazılmaz (çalışma alanı kökünde yeni dosya yok) ---
before_files = {x.name for x in Path(".").iterdir() if x.is_file()}
r = rfq_audio(WAV, "disk-testi.wav", "audio/wav")
r2 = quote_audio(OGG, "disk-testi.ogg", "audio/ogg")
after_files = {x.name for x in Path(".").iterdir() if x.is_file()}
check("ses istekleri diskte dosya bırakmaz", before_files == after_files, sorted(after_files - before_files))
check("disk testi 200", r.status_code == 200 and r2.status_code == 200)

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
