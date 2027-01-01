import os, re, secrets, hashlib, base64, hmac, json, time, struct, threading, tempfile, csv, io, logging, urllib.request, urllib.error, urllib.parse
import html as html_lib
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone, date
from typing import Optional, List, Any
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN

import jwt
from fastapi import FastAPI, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from sqlalchemy import (create_engine, Column, Integer, String, Float,
                        DateTime, Date, ForeignKey, Text, Boolean, func, inspect as sa_inspect)
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship

from effective_cost import (calculate_effective_cost, to_decimal,
                            MIN_RATE, MAX_RATE, MAX_AMOUNT,
                            calculate_effective_cost_for_payment,
                            normalize_payment_schedule, PAYMENT_TYPES,
                            payment_schedule_is_equal_split)
from v024_ui import apply_theme, apply_kobi_ui
from v025_ui import apply_kobi_ai, apply_supplier_ai
from v0251_ui import (apply_public_polish, apply_kobi_v2, apply_supplier_v2)
from ai_extractor import (AIExtractorError, AIProviderTimeout, AIInvalidJSON,
                          AIInvalidOutput, make_provider, resolve_relative_deadline)
from analytics_events import record_product_event, ALLOWED_EVENTS
from rfq_paste_parser import parse_rfq_paste
from v0264_ui import apply_time_ui

logger = logging.getLogger("teklifmotoru")

try:
    from pywebpush import webpush, WebPushException
except Exception:
    webpush = None
    WebPushException = Exception

try:
    import qrcode
    import qrcode.image.svg
except Exception:
    qrcode = None

try:
    import openpyxl
except Exception:
    openpyxl = None

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me-in-prod")
ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = 60 * 24 * 7
MAGIC_LINK_DAYS = 7
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./teklifmotoru.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# Otomatik e-posta: RESEND_API_KEY tanımlıysa Resend üzerinden gönderilir.
# Anahtar yoksa sistem içi bildirimler çalışmaya devam eder, e-posta gönderilmez.
def _normalize_base_url(value: str) -> str:
    """APP_BASE_URL/istek kaynaklı taban adresi güvenli hale getirir."""
    raw = (value or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    if parsed.query or parsed.fragment:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+(?::\d{1,5})?", parsed.netloc):
        return ""
    return parsed.scheme + "://" + parsed.netloc + parsed.path.rstrip("/")


_ENV_APP_BASE_URL = _normalize_base_url(os.getenv("APP_BASE_URL", ""))
# Geriye uyumluluk: istek bağlamı olmayan testler/araçlar APP_BASE_URL'ı okuyabilir.
APP_BASE_URL = _ENV_APP_BASE_URL
_REQUEST_BASE_URL: ContextVar[str] = ContextVar("tm_request_base_url", default="")


def _request_base_url(request: Request) -> str:
    """Mevcut isteğin host'undan güvenli taban adres üretir."""
    try:
        scheme = (request.url.scheme or "").lower()
        host = request.url.netloc
        hostname = (request.url.hostname or "").lower()
    except Exception:
        return ""
    if scheme not in ("http", "https") or not host or len(host) > 255:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+(?::\d{1,5})?", host):
        return ""
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded_proto == "https" and hostname not in ("localhost", "127.0.0.1", "::1"):
        scheme = "https"
    return scheme + "://" + host


def _base_url() -> str:
    """Tüm mutlak magic link ve paylaşım URL'leri için tek kaynak."""
    configured = _normalize_base_url(os.getenv("APP_BASE_URL", ""))
    if configured:
        return configured
    request_base = _REQUEST_BASE_URL.get()
    if request_base:
        return request_base
    # İstek bağlamı dışında (ör. arka plan görevi) son güvenli taban adres kullanılır.
    return _normalize_base_url(APP_BASE_URL)


RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
EMAIL_FROM = os.getenv("EMAIL_FROM", "TeklifOfisi <destek@teklifofisi.com>")
SUPPORT_CONTACT = (os.getenv("SUPPORT_CONTACT") or "").strip()
SUPPORT_DEFAULT_MESSAGE = ("Otomatik e-posta şu an kapalı. Şifre sıfırlama için "
                           "TeklifOfisi yöneticinizle iletişime geçin.")


def _support_contact_value() -> str:
    return (os.getenv("SUPPORT_CONTACT", SUPPORT_CONTACT) or "").strip()


def support_contact_message() -> str:
    contact = _support_contact_value()
    if contact:
        return ("Otomatik e-posta şu an kapalı. Şifre sıfırlama için destek ekibimizle "
                f"iletişime geçin: {contact}")
    return SUPPORT_DEFAULT_MESSAGE


OG_IMAGE_FILENAME = "og-teklifofisi.png"
OG_IMAGE_PATH = "/og-teklifofisi.png"
OG_DESCRIPTION = "TeklifOfisi ile üye olmadan 1 dakikada fiyat verin. Kapalı zarf garantisi."
OG_DEFAULT_TITLE = "TeklifOfisi — Tedarikçi Teklif Formu"


def _supplier_og_tags(buyer_name: str) -> str:
    """Magic link <head> için gizlilik-güvenli Open Graph etiketleri üretir."""
    company = " ".join((buyer_name or "").split())[:200]
    title = (f"{company} sizden fiyat istiyor — TeklifOfisi"
             if company else OG_DEFAULT_TITLE)
    base = _base_url()
    image_url = (base + OG_IMAGE_PATH) if base else OG_IMAGE_PATH
    return "\n".join([
        f'<meta property="og:title" content="{html_lib.escape(title, quote=True)}"/>',
        f'<meta property="og:description" content="{html_lib.escape(OG_DESCRIPTION, quote=True)}"/>',
        f'<meta property="og:site_name" content="TeklifOfisi"/>',
        f'<meta property="og:image" content="{html_lib.escape(image_url, quote=True)}"/>',
    ])


def _render_forgot_support_ui(html_text: str, marker: str, fields_id: str,
                              support_id: str) -> str:
    """E-posta kapalıyken şifremi unuttum formu yerine destek bilgisini gösterir."""
    if RESEND_API_KEY:
        return html_text.replace(marker, "", 1)
    support = (f'<div id="{support_id}" class="tm-forgot-support" role="status" '
               'style="margin:6px 0 4px;padding:10px 12px;border-radius:10px;'
               'background:#f1f5f9;color:#334155;">'
               f'{html_lib.escape(support_contact_message())}</div>')
    html_text = html_text.replace(marker, support, 1)
    return html_text.replace(f'<div id="{fields_id}">',
                             f'<div id="{fields_id}" hidden>', 1)

# Cihaz bildirimleri (Web Push / VAPID)
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY_B64 = os.getenv("VAPID_PRIVATE_KEY_B64", "").strip()
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:dyttunahann@gmail.com").strip()
PUSH_ENABLED = bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY_B64 and webpush is not None)
ADMIN_ALLOWED_IPS = [ip.strip() for ip in os.getenv("ADMIN_ALLOWED_IPS", "").split(",") if ip.strip()]


def _env_bool(name, default=False):
    raw = os.getenv(name, "true" if default else "false").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _env_int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


AI_ENABLED = _env_bool("AI_ENABLED", False)
AI_PROVIDER = (os.getenv("AI_PROVIDER", "gemini").strip().lower() or "gemini")
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "gemini-3.1-flash-lite").strip() or "gemini-3.1-flash-lite"
AI_TIMEOUT_SECONDS = max(1, _env_int("AI_TIMEOUT_SECONDS", 20))
AI_MAX_IMAGE_BYTES = max(1024, _env_int("AI_MAX_IMAGE_BYTES", 5 * 1024 * 1024))
AI_MAX_AUDIO_BYTES = max(1024, _env_int("AI_MAX_AUDIO_BYTES", 5 * 1024 * 1024))
AI_MONTHLY_CALL_LIMIT = max(0, _env_int("AI_MONTHLY_CALL_LIMIT", 1000))
AI_DAILY_LIMIT_PER_SME = max(0, _env_int("AI_DAILY_LIMIT_PER_SME", 20))
AI_DAILY_LIMIT_PER_MAGIC_LINK = max(0, _env_int("AI_DAILY_LIMIT_PER_MAGIC_LINK", 5))


def _ai_runtime_enabled():
    """AI_ENABLED açık ve sağlayıcı kullanılabilir mi? (Anahtar yoksa kapalı.)"""
    if not AI_ENABLED:
        return False
    if AI_PROVIDER == "mock":
        return True
    if AI_PROVIDER == "gemini":
        return bool(AI_API_KEY)
    return False

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


try:
    from zoneinfo import ZoneInfo
    EUROPE_ISTANBUL = ZoneInfo("Europe/Istanbul")
except Exception:  # Windows'ta IANA veritabanı yoksa: Türkiye 2016'dan beri sabit UTC+3
    EUROPE_ISTANBUL = timezone(timedelta(hours=3), "Europe/Istanbul")


def _istanbul_now():
    """Europe/Istanbul saat diliminde timezone-aware güncel zaman."""
    return datetime.now(EUROPE_ISTANBUL)


def _istanbul_datetime(dt):
    """Naive UTC kaydını Europe/Istanbul'a çevirir (gösterim ve e-posta için)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(EUROPE_ISTANBUL)


def _istanbul_text(dt, pattern="%d.%m.%Y %H:%M"):
    """Tüm sunucu taraflı tarih/saat metinleri tek noktadan geçer."""
    local_dt = _istanbul_datetime(dt)
    return local_dt.strftime(pattern) if local_dt else ""


def _istanbul_month_start_utc_naive():
    """İçinde bulunulan ayın başlangıcını UTC'ye çevirip naive UTC döndürür."""
    now_local = _istanbul_now()
    start_local = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(timezone.utc).replace(tzinfo=None)


def _iso_z(dt):
    """Naive UTC datetime'ı tarayıcının doğru yerel saate çevireceği Z'li ISO'ya yazar."""
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat() + "Z"


def as_naive_utc(dt):
    """ISO tarih/saatleri tutarlı biçimde UTC naive olarak saklar."""
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

CATEGORY_LABELS = {
    "sebze_meyve": "Sebze & Meyve",
    "et_tavuk": "Et & Tavuk",
    "sut_urunleri": "Süt Ürünleri",
    "temizlik": "Temizlik & Hijyen",
    "ambalaj": "Ambalaj",
    "kuru_gida": "Kuru Gıda",
    "icecek": "İçecek",
    "diger": "Diğer",
}
CATEGORY_OPTIONS = [{"key": k, "label": v} for k, v in CATEGORY_LABELS.items()]

engine = create_engine(DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

# ---------- MODELS ----------
class Sme(Base):
    __tablename__ = "sme"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    company_name = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow)
    is_active = Column(Boolean, default=True)
    suppliers = relationship("Supplier", back_populates="sme", cascade="all, delete-orphan")
    rfqs = relationship("Rfq", back_populates="sme", cascade="all, delete-orphan")

class Supplier(Base):
    __tablename__ = "supplier"
    id = Column(Integer, primary_key=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=True)  # NULL: bağımsız dizin tedarikçisi
    name = Column(String, nullable=False)
    email = Column(String)
    phone = Column(String)
    password_hash = Column(String, nullable=True)  # Tedarikçi paneli şifresi
    categories = Column(String, default="")  # Virgülle ayrılmış kategori kodları
    city = Column(String, nullable=True)
    about = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    is_active = Column(Boolean, default=True)
    is_test = Column(Boolean, default=False)
    sme = relationship("Sme", back_populates="suppliers")

class Rfq(Base):
    __tablename__ = "rfq"
    id = Column(Integer, primary_key=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text)
    category = Column(String, default="sebze_meyve")
    deadline = Column(DateTime)
    delivery_city = Column(String(100), nullable=True)
    delivery_district = Column(String(100), nullable=True)
    desired_delivery_date = Column(Date, nullable=True)
    status = Column(String, default="open")
    weight_price = Column(Float, default=50.0)
    weight_payment = Column(Float, default=20.0)
    weight_delivery = Column(Float, default=20.0)
    weight_shipping = Column(Float, default=10.0)
    reminder_48h_sent_at = Column(DateTime, nullable=True)
    reminder_6h_sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    sme = relationship("Sme", back_populates="rfqs")
    items = relationship("RfqItem", back_populates="rfq", cascade="all, delete-orphan")
    magic_links = relationship("MagicLink", back_populates="rfq", cascade="all, delete-orphan")
    quotes = relationship("Quote", back_populates="rfq", cascade="all, delete-orphan")

class RfqItem(Base):
    __tablename__ = "rfq_item"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False)
    product_name = Column(String, nullable=False)
    quantity = Column(Float, nullable=False)
    unit = Column(String, nullable=False, default="adet")
    rfq = relationship("Rfq", back_populates="items")

class MagicLink(Base):
    __tablename__ = "magic_link"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False)
    supplier_id = Column(Integer, ForeignKey("supplier.id"), nullable=False)
    token = Column(String, unique=True, index=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)
    last_reminded_at = Column(DateTime, nullable=True)
    reminder_count = Column(Integer, default=0)
    rfq = relationship("Rfq", back_populates="magic_links")
    supplier = relationship("Supplier")

class Quote(Base):
    __tablename__ = "quote"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False)
    supplier_id = Column(Integer, ForeignKey("supplier.id"), nullable=False)
    delivery_days = Column(Integer, nullable=False)
    payment_terms_days = Column(Integer, nullable=False)
    payment_type = Column(String(24), default="single_term")
    payment_schedule_json = Column(Text, nullable=True)
    shipping_included = Column(Boolean, default=False)
    shipping_type = Column(String(24), nullable=True)
    shipping_cost_try = Column(Float, nullable=True)
    notes = Column(Text)
    valid_until = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    entered_by_sme = Column(Boolean, default=False)
    entry_channel = Column(String(32), default="magic_link")
    entry_note = Column(String(300), nullable=True)
    rfq = relationship("Rfq", back_populates="quotes")
    supplier = relationship("Supplier")
    items = relationship("QuoteItem", back_populates="quote", cascade="all, delete-orphan")

class QuoteItem(Base):
    __tablename__ = "quote_item"
    id = Column(Integer, primary_key=True)
    quote_id = Column(Integer, ForeignKey("quote.id"), nullable=False)
    rfq_item_id = Column(Integer, ForeignKey("rfq_item.id"), nullable=False)
    unit_price = Column(Float, nullable=False)
    is_unavailable = Column(Boolean, default=False)
    quote = relationship("Quote", back_populates="items")
    rfq_item = relationship("RfqItem")

class Award(Base):
    __tablename__ = "award"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False)
    quote_id = Column(Integer, ForeignKey("quote.id"), nullable=False)
    awarded_at = Column(DateTime, default=utcnow)

class Notification(Base):
    __tablename__ = "notification"
    id = Column(Integer, primary_key=True)
    audience = Column(String, nullable=False, index=True)   # "sme" veya "supplier"
    user_key = Column(String, nullable=False, index=True)   # SME id veya tedarikçi e-postası
    title = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    link = Column(String, default="")
    read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

class Message(Base):
    __tablename__ = "message"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("supplier.id"), nullable=False, index=True)
    sender = Column(String, nullable=False)  # "sme" veya "supplier"
    body = Column(Text, nullable=False)
    read_by_sme = Column(Boolean, default=False)
    read_by_supplier = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

class SupplierRating(Base):
    __tablename__ = "supplier_rating"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False, unique=True, index=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    supplier_id = Column(Integer, ForeignKey("supplier.id"), nullable=False, index=True)
    score = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

class QuoteRejection(Base):
    __tablename__ = "quote_rejection"
    id = Column(Integer, primary_key=True)
    quote_id = Column(Integer, ForeignKey("quote.id"), nullable=False, unique=True, index=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False, index=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)

class PasswordResetToken(Base):
    __tablename__ = "password_reset_token"
    id = Column(Integer, primary_key=True)
    role = Column(String, nullable=False)          # "sme" veya "supplier"
    email = Column(String, nullable=False, index=True)
    token_hash = Column(String, unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

class AdminUser(Base):
    __tablename__ = "admin_user"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    token_version = Column(Integer, nullable=False, default=1)
    totp_secret = Column(String, nullable=True)
    totp_enabled = Column(Boolean, default=False)
    totp_recovery = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    last_login_at = Column(DateTime, nullable=True)

class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"
    id = Column(Integer, primary_key=True)
    admin_email = Column(String, nullable=False, index=True)
    action = Column(String, nullable=False)
    target = Column(String, nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)

class SessionVersion(Base):
    __tablename__ = "session_version"
    id = Column(Integer, primary_key=True)
    scope_key = Column(String, unique=True, index=True, nullable=False)
    version = Column(Integer, nullable=False, default=0)

class PushSubscription(Base):
    __tablename__ = "push_subscription"
    id = Column(Integer, primary_key=True)
    audience = Column(String, nullable=False, index=True)
    user_key = Column(String, nullable=False, index=True)
    endpoint = Column(String, unique=True, index=True, nullable=False)
    p256dh = Column(String, nullable=False)
    auth = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow)


class AiUsageLog(Base):
    """v0.25 AI kota/maliyet takibi. Ham metin, görsel veya fiyat SAKLANMAZ."""
    __tablename__ = "ai_usage_log"
    id = Column(Integer, primary_key=True)
    scope = Column(String(24), nullable=False, index=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=True, index=True)
    magic_link_id = Column(Integer, ForeignKey("magic_link.id"), nullable=True, index=True)
    provider = Column(String(32), nullable=False)
    model = Column(String(64), nullable=False)
    input_type = Column(String(16), nullable=False)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    status = Column(String(24), nullable=False)
    latency_ms = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=utcnow, index=True)


class ProductEvent(Base):
    """v0.25.1 anonim ürün analitiği; sıfır PII."""
    __tablename__ = "product_event"
    id = Column(Integer, primary_key=True)
    event_name = Column(String(40), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    meta_json = Column(Text, nullable=True)


Base.metadata.create_all(bind=engine)

# Mevcut (eski) veritabanlarına eksik sütunları ekle.
for _sql in (
    "ALTER TABLE supplier ADD COLUMN password_hash VARCHAR",
    "ALTER TABLE supplier ADD COLUMN categories VARCHAR",
    "ALTER TABLE supplier ADD COLUMN city VARCHAR",
    "ALTER TABLE supplier ADD COLUMN about TEXT",
    "ALTER TABLE supplier ALTER COLUMN sme_id DROP NOT NULL",
    "ALTER TABLE rfq ADD COLUMN category VARCHAR DEFAULT 'sebze_meyve'",
    "ALTER TABLE sme ADD COLUMN is_active BOOLEAN DEFAULT TRUE",
    "ALTER TABLE supplier ADD COLUMN is_active BOOLEAN DEFAULT TRUE",
    "ALTER TABLE admin_user ADD COLUMN totp_secret VARCHAR",
    "ALTER TABLE admin_user ADD COLUMN totp_enabled BOOLEAN DEFAULT FALSE",
    "ALTER TABLE admin_user ADD COLUMN totp_recovery TEXT",
    "ALTER TABLE quote ADD COLUMN valid_until TIMESTAMP",
    "ALTER TABLE rfq ADD COLUMN reminder_48h_sent_at TIMESTAMP",
    "ALTER TABLE rfq ADD COLUMN reminder_6h_sent_at TIMESTAMP",
):
    with engine.connect() as _conn:
        try:
            _conn.exec_driver_sql(_sql)
            _conn.commit()
        except Exception:
            pass


def _ensure_expand_only_columns():
    """v0.25.1 genişletmeleri: SQLite ve PostgreSQL'de idempotent.

    Yeni sütunlar yalnızca eklenir (expand-only); mevcut sütunlara
    dokunulmaz. PostgreSQL'de transaction abort olmaması için her ALTER
    ayrı bağlantıda denenir.
    """
    bool_default = "0" if engine.dialect.name == "sqlite" else "FALSE"
    expansions = [
        ("magic_link", "last_reminded_at", "TIMESTAMP"),
        ("magic_link", "reminder_count", "INTEGER DEFAULT 0"),
        ("quote", "entered_by_sme", f"BOOLEAN DEFAULT {bool_default}"),
        ("quote", "entry_channel", "VARCHAR(32) DEFAULT 'magic_link'"),
        ("quote", "entry_note", "VARCHAR(300)"),
        ("supplier", "is_test", f"BOOLEAN DEFAULT {bool_default}"),
        ("quote", "payment_type", "VARCHAR(24) DEFAULT 'single_term'"),
        ("quote", "payment_schedule_json", "TEXT"),
        ("quote", "shipping_type", "VARCHAR(24)"),
        ("quote", "shipping_cost_try", "FLOAT"),
        ("quote_item", "is_unavailable", f"BOOLEAN DEFAULT {bool_default}"),
        ("rfq", "delivery_city", "VARCHAR(100)"),
        ("rfq", "delivery_district", "VARCHAR(100)"),
        ("rfq", "desired_delivery_date", "DATE"),
    ]
    try:
        inspector = sa_inspect(engine)
    except Exception:
        return
    for table, column, ddl in expansions:
        try:
            existing = {c["name"] for c in inspector.get_columns(table)}
        except Exception:
            continue
        if column in existing:
            continue
        try:
            with engine.connect() as conn:
                conn.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                conn.commit()
        except Exception:
            pass
    try:
        inspector.clear_cache()
    except Exception:
        pass


_ensure_expand_only_columns()

# ---------- SCHEMAS ----------
class SmeRegister(BaseModel):
    email: EmailStr
    password: str
    company_name: str

class SmeLogin(BaseModel):
    email: EmailStr
    password: str

class SupplierCreate(BaseModel):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    categories: Optional[str] = None
    city: Optional[str] = None
    about: Optional[str] = None

class RfqItemCreate(BaseModel):
    product_name: str
    quantity: float
    unit: str = "adet"

class RfqCreate(BaseModel):
    title: str
    description: Optional[str] = None
    category: str = "sebze_meyve"
    deadline: Optional[datetime] = None
    delivery_city: Optional[str] = None
    delivery_district: Optional[str] = None
    desired_delivery_date: Optional[date] = None
    weight_price: float = 50.0
    weight_payment: float = 20.0
    weight_delivery: float = 20.0
    weight_shipping: float = 10.0
    items: List[RfqItemCreate]
    # v0.25.1 analitik meta bayrakları (isteğe bağlı, geriye uyumlu)
    used_paste: bool = False
    from_hesapla: bool = False

class QuoteItemInput(BaseModel):
    rfq_item_id: int
    unit_price: Optional[float] = None
    is_unavailable: bool = False

class QuoteInput(BaseModel):
    delivery_days: int
    payment_terms_days: Optional[int] = None
    payment_type: Optional[str] = None
    payment_schedule: Optional[List[dict]] = None
    shipping_included: bool = False
    shipping_type: Optional[str] = None
    shipping_cost_try: Any = None
    notes: Optional[str] = None
    valid_until: Optional[datetime] = None
    items: List[QuoteItemInput]


class ManualQuoteItemIn(BaseModel):
    rfq_item_id: int
    unit_price: Any = None
    is_unavailable: bool = False


class ManualQuoteIn(BaseModel):
    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None
    supplier_phone: Optional[str] = None
    entry_channel: Optional[str] = None
    entry_note: Optional[str] = None
    # Şartname tekil `payment_term_days` kullanır; mevcut istemciler için
    # çoğul `payment_terms_days` de kabul edilir.
    payment_term_days: Optional[int] = None
    payment_terms_days: Optional[int] = None
    payment_type: Optional[str] = None
    payment_schedule: Optional[List[dict]] = None
    shipping_included: bool = True
    shipping_cost: Any = "0.00"
    shipping_type: Optional[str] = None
    shipping_cost_try: Any = None
    delivery_days: int = 3
    valid_until: Optional[datetime] = None
    items: List[ManualQuoteItemIn]


class ParsePasteIn(BaseModel):
    raw_text: str = ""


class ProductEventIn(BaseModel):
    event_name: Optional[str] = None
    event: Optional[str] = None
    meta: dict = {}


class QuickInviteIn(BaseModel):
    supplier_name: str
    phone: Optional[str] = None
    email: Optional[str] = None

class MagicLinkRequest(BaseModel):
    supplier_ids: List[int]

class AwardRequest(BaseModel):
    quote_id: int

class SupplierAuth(BaseModel):
    email: EmailStr
    password: str
    company_name: Optional[str] = None
    phone: Optional[str] = None
    city: Optional[str] = None
    about: Optional[str] = None
    categories: Optional[List[str]] = None

class SupplierCategories(BaseModel):
    categories: List[str]


class SupplierProfileUpdate(BaseModel):
    name: str
    phone: Optional[str] = None
    city: Optional[str] = None
    about: Optional[str] = None


class MessageInput(BaseModel):
    body: str

class RatingInput(BaseModel):
    score: int
    comment: Optional[str] = None

class RejectRequest(BaseModel):
    reason: Optional[str] = None

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str

class AdminLoginInput(BaseModel):
    email: EmailStr
    password: str
    code: Optional[str] = None

class AdminPasswordChange(BaseModel):
    current_password: str
    new_password: str

class AdminCreateInput(BaseModel):
    email: EmailStr
    new_password: Optional[str] = None

class AdminResetPasswordInput(BaseModel):
    new_password: Optional[str] = None

class AdminSupplierResetInput(BaseModel):
    email: EmailStr
    new_password: Optional[str] = None

class PasswordChangeInput(BaseModel):
    current_password: str
    new_password: str

class PushKeys(BaseModel):
    p256dh: str
    auth: str

class PushSubscriptionInput(BaseModel):
    endpoint: str
    expirationTime: Optional[int] = None
    keys: PushKeys

class PushUnsubscribeInput(BaseModel):
    endpoint: str

class AdminSetActiveInput(BaseModel):
    active: bool

class AdminSupplierSetActiveInput(BaseModel):
    email: EmailStr
    active: bool

class AdminTwoFactorCodeInput(BaseModel):
    code: str

class AdminTwoFactorDisableInput(BaseModel):
    password: str
    code: Optional[str] = None

# ---------- HELPERS ----------

PASSWORD_RULES = "En az 8 karakter; bir büyük harf, bir küçük harf, bir rakam ve bir özel karakter."


def password_policy_errors(pw: str) -> List[str]:
    pw = pw or ""
    errors = []
    if len(pw) < 8:
        errors.append("en az 8 karakter")
    if len(pw) > 128:
        errors.append("en fazla 128 karakter")
    if not any(c.isupper() for c in pw):
        errors.append("bir büyük harf")
    if not any(c.islower() for c in pw):
        errors.append("bir küçük harf")
    if not any(c.isdigit() for c in pw):
        errors.append("bir rakam")
    if not any(not c.isalnum() for c in pw):
        errors.append("bir özel karakter")
    return errors


def validate_password(pw: str):
    errors = password_policy_errors(pw)
    if errors:
        raise HTTPException(status_code=400,
                            detail="Şifre kuralları: " + ", ".join(errors) + ". " + PASSWORD_RULES)


def _reset_token_hash(raw: str) -> str:
    return hashlib.sha256((raw + SECRET_KEY).encode("utf-8")).hexdigest()


def _mask_email(email: str) -> str:
    local, sep, domain = (email or "").partition("@")
    if not sep:
        return email or ""
    shown = local[:2] if len(local) > 2 else (local[:1] if local else "")
    return shown + "***@" + domain


def _find_reset_token(db: Session, raw: str) -> PasswordResetToken:
    record = db.query(PasswordResetToken).filter(
        PasswordResetToken.token_hash == _reset_token_hash(raw)).first()
    if not record:
        raise HTTPException(status_code=404, detail="Sıfırlama bağlantısı geçersiz")
    if record.used:
        raise HTTPException(status_code=410, detail="Bu sıfırlama bağlantısı daha önce kullanılmış")
    if record.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Sıfırlama bağlantısının süresi dolmuş")
    return record


def _send_password_reset(db: Session, role: str, email: str) -> bool:
    if not RESEND_API_KEY:
        return False
    now = utcnow()
    recent = db.query(PasswordResetToken).filter(
        PasswordResetToken.role == role,
        PasswordResetToken.email == email,
        PasswordResetToken.created_at >= now - timedelta(minutes=15)).count()
    if recent >= 3:
        return False
    db.query(PasswordResetToken).filter(
        PasswordResetToken.role == role,
        PasswordResetToken.email == email,
        PasswordResetToken.used == False).update({"used": True})
    raw = secrets.token_urlsafe(32)
    db.add(PasswordResetToken(role=role, email=email, token_hash=_reset_token_hash(raw),
                              expires_at=now + timedelta(minutes=30)))
    db.commit()
    link = absolute_url("/sifre-sifirla?token=" + raw)
    account = "tedarikçi" if role == "supplier" else "KOBİ"
    text = (f"TeklifOfisi {account} hesabınız için şifre sıfırlama talebi aldık.\n\n"
            f"Yeni şifre belirlemek için: {link}\n\n"
            "Bu bağlantı 30 dakika geçerlidir ve bir kez kullanılabilir. "
            "Talebi siz yapmadıysanız bu e-postayı yok sayabilirsiniz.")
    return send_email(email, "TeklifOfisi şifre sıfırlama", text)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def hash_password(pw: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 120000)
    return f"pbkdf2_sha256$120000${salt}${dk.hex()}"

def verify_password(pw: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    if stored.startswith("pbkdf2_sha256$"):
        try:
            _, iters, salt, expected = stored.split("$")
            dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), int(iters))
            return hmac.compare_digest(dk.hex(), expected)
        except Exception:
            return False
    legacy = hashlib.sha256((pw + SECRET_KEY).encode()).hexdigest()
    return hmac.compare_digest(stored, legacy)

def parse_categories(raw: Optional[str]) -> List[str]:
    return [c for c in (raw or "").split(",") if c in CATEGORY_LABELS]


# ---------- TOPLU TEDARİKÇİ İÇE AKTARMA (v0.22.0) ----------
MAX_SUPPLIER_IMPORT_BYTES = 2 * 1024 * 1024
MAX_SUPPLIER_IMPORT_ROWS = 500
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def _norm_text_token(value) -> str:
    s = str(value or "").strip().lower()
    s = s.replace("i̇", "i").replace("ı", "i")
    s = s.replace("ç", "c").replace("ğ", "g").replace("ö", "o").replace("ş", "s").replace("ü", "u")
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s


_IMPORT_HEADER_ALIASES = {
    "name": ["ad", "firma", "firma_adi", "firma_adi_", "firma_unvani", "isim", "name", "company", "company_name", "sirket", "sirket_adi", "unvan", "tedarikci", "tedarikci_adi"],
    "email": ["e_posta", "eposta", "e_mail", "email", "mail", "email_adresi", "eposta_adresi"],
    "phone": ["telefon", "telefon_no", "telefon_numarasi", "phone", "gsm", "cep", "cep_telefonu", "mobile"],
    "city": ["sehir", "il", "city"],
    "categories": ["kategori", "kategoriler", "kategori_kodu", "kategori_kodlari", "categories", "category"],
}
_IMPORT_HEADER_MAP = {_norm_text_token(alias): field
                      for field, aliases in _IMPORT_HEADER_ALIASES.items()
                      for alias in aliases}


def _parse_import_categories(raw: str, fallback: str) -> list:
    fallback = fallback if fallback in CATEGORY_LABELS else "diger"
    cats = {fallback}
    lookup = {}
    for key, label in CATEGORY_LABELS.items():
        lookup[_norm_text_token(key)] = key
        lookup[_norm_text_token(label)] = key
    for token in re.split(r"[,;|/]+", raw or ""):
        n = _norm_text_token(token)
        if n in lookup:
            cats.add(lookup[n])
    return sorted(cats)


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_supplier_import(raw: bytes, filename: str) -> list:
    """CSV/XLSX tedarikçi listesini satır sözlüklerine çevirir."""
    if len(raw) > MAX_SUPPLIER_IMPORT_BYTES:
        raise HTTPException(status_code=400, detail="Dosya çok büyük. En fazla 2 MB yükleyin.")
    if not raw:
        raise HTTPException(status_code=400, detail="Boş dosya yüklenemedi.")
    lower_name = (filename or "").lower()
    header_row = None
    data_iter = None
    workbook = None
    if lower_name.endswith(".xlsx") or lower_name.endswith(".xlsm"):
        if openpyxl is None:
            raise HTTPException(status_code=503, detail="Excel okuma şu an kullanılamıyor. Lütfen CSV yükleyin.")
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = workbook.active
            iterator = ws.iter_rows(values_only=True)
            header_row = next(iterator, None)
            data_iter = iterator
        except Exception:
            if workbook is not None:
                try:
                    workbook.close()
                except Exception:
                    pass
            raise HTTPException(status_code=400, detail="Excel dosyası okunamadı. Lütfen .xlsx veya CSV yükleyin.")
    elif lower_name.endswith(".csv") or lower_name.endswith(".txt"):
        try:
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
            except Exception:
                dialect = csv.excel
            rows = list(csv.reader(io.StringIO(text), dialect))
        except Exception:
            raise HTTPException(status_code=400, detail="CSV dosyası okunamadı.")
        header_row = rows[0] if rows else None
        data_iter = iter(rows[1:]) if rows else iter(())
    else:
        raise HTTPException(status_code=400, detail="Yalnızca .csv ve .xlsx dosyaları destekleniyor.")

    if not header_row:
        if workbook is not None:
            workbook.close()
        raise HTTPException(status_code=400, detail="Dosyada başlık satırı bulunamadı.")
    fields = {}
    for idx, header in enumerate(header_row):
        field = _IMPORT_HEADER_MAP.get(_norm_text_token(header))
        if field and field not in fields:
            fields[field] = idx
    if "name" not in fields or "email" not in fields:
        if workbook is not None:
            workbook.close()
        raise HTTPException(status_code=400, detail="Başlıkta 'Firma Adı' ve 'E-posta' sütunları bulunmalı.")

    out = []
    try:
        for row_num, row in enumerate(data_iter, start=2):
            values = list(row or [])
            if not any(_cell_text(v) for v in values):
                continue
            if len(out) >= MAX_SUPPLIER_IMPORT_ROWS:
                raise HTTPException(status_code=400, detail="Tek seferde en fazla 500 tedarikçi yükleyebilirsiniz.")
            def cell(field):
                i = fields.get(field)
                return _cell_text(values[i]) if i is not None and i < len(values) else ""
            out.append({
                "row": row_num,
                "name": cell("name"),
                "email": cell("email").lower(),
                "phone": cell("phone"),
                "city": cell("city"),
                "categories": cell("categories"),
            })
    finally:
        if workbook is not None:
            try:
                workbook.close()
            except Exception:
                pass
    return out


def _session_version(db: Session, role: str, user_key: str) -> int:
    row = db.query(SessionVersion).filter(SessionVersion.scope_key == f"{role}:{user_key}").first()
    return int(row.version) if row else 0

def _bump_session_version(db: Session, role: str, user_key: str) -> int:
    key = f"{role}:{user_key}"
    row = db.query(SessionVersion).filter(SessionVersion.scope_key == key).first()
    if not row:
        row = SessionVersion(scope_key=key, version=0)
        db.add(row)
    row.version = int(row.version or 0) + 1
    return row.version

_LOGIN_FAILS = {}
_LOGIN_MAX_FAILS = 8
_LOGIN_WINDOW_SECONDS = 600

def _login_blocked(scope: str, key: str) -> bool:
    k = f"{scope}:{key.lower()}"
    now = time.time()
    fails = [t for t in _LOGIN_FAILS.get(k, []) if now - t < _LOGIN_WINDOW_SECONDS]
    if fails:
        _LOGIN_FAILS[k] = fails
    else:
        _LOGIN_FAILS.pop(k, None)
    return len(fails) >= _LOGIN_MAX_FAILS

def _login_failed(scope: str, key: str) -> None:
    k = f"{scope}:{key.lower()}"
    now = time.time()
    fails = [t for t in _LOGIN_FAILS.get(k, []) if now - t < _LOGIN_WINDOW_SECONDS]
    fails.append(now)
    _LOGIN_FAILS[k] = fails

def _login_succeeded(scope: str, key: str) -> None:
    _LOGIN_FAILS.pop(f"{scope}:{key.lower()}", None)

def create_token(sme_id: int, db: Session) -> str:
    payload = {"sub": str(sme_id), "role": "sme", "sv": _session_version(db, "sme", str(sme_id)),
               "exp": utcnow() + timedelta(minutes=ACCESS_TOKEN_MINUTES)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def create_supplier_token(email: str, db: Session) -> str:
    payload = {"sub": email, "role": "supplier", "sv": _session_version(db, "supplier", email),
               "exp": utcnow() + timedelta(minutes=ACCESS_TOKEN_MINUTES)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

ADMIN_TOKEN_MINUTES = 12 * 60


def create_admin_token(admin_id: int, token_version: int) -> str:
    payload = {"sub": str(admin_id), "role": "admin", "tv": int(token_version),
               "exp": utcnow() + timedelta(minutes=ADMIN_TOKEN_MINUTES)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def generate_temp_password() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    letters = "".join(secrets.choice(alphabet) for _ in range(8))
    number = str(secrets.randbelow(90000) + 10000)
    return f"Tm!{letters}-{number}"


def _client_password_or_generated(value: Optional[str]):
    if value:
        validate_password(value)
        return value, False
    return generate_temp_password(), True


bearer = HTTPBearer(auto_error=False)

def get_current_sme(creds: HTTPAuthorizationCredentials = Depends(bearer),
                    db: Session = Depends(get_db)) -> Sme:
    if not creds:
        raise HTTPException(status_code=401, detail="Token gerekli")
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("role") != "sme":
            raise HTTPException(status_code=401, detail="KOBİ token'ı gerekli")
        sme = db.query(Sme).filter(Sme.id == int(payload["sub"])).first()
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token süresi doldu")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz token")
    if not sme:
        raise HTTPException(status_code=401, detail="Kullanıcı bulunamadı")
    if sme.is_active is False:
        raise HTTPException(status_code=403, detail="Hesabınız yönetici tarafından geçici olarak pasife alındı.")
    if int(payload.get("sv", 0)) != _session_version(db, "sme", str(sme.id)):
        raise HTTPException(status_code=401, detail="Oturum geçersiz. Lütfen tekrar giriş yapın.")
    return sme

def get_current_supplier_email(creds: HTTPAuthorizationCredentials = Depends(bearer),
                               db: Session = Depends(get_db)) -> str:
    if not creds:
        raise HTTPException(status_code=401, detail="Token gerekli")
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("role") != "supplier":
            raise HTTPException(status_code=401, detail="Tedarikçi token'ı gerekli")
        email = payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token süresi doldu")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz token")
    sups = db.query(Supplier).filter(Supplier.email == str(email)).all()
    if not sups:
        raise HTTPException(status_code=401, detail="Tedarikçi hesabı bulunamadı")
    if not any(s.is_active is not False for s in sups):
        raise HTTPException(status_code=403, detail="Tedarikçi hesabınız yönetici tarafından geçici olarak pasife alındı.")
    if int(payload.get("sv", 0)) != _session_version(db, "supplier", str(email)):
        raise HTTPException(status_code=401, detail="Oturum geçersiz. Lütfen tekrar giriş yapın.")
    return email

def get_current_admin(request: Request,
                      creds: HTTPAuthorizationCredentials = Depends(bearer),
                      db: Session = Depends(get_db)) -> AdminUser:
    if not creds:
        raise HTTPException(status_code=401, detail="Yönetici oturumu gerekli")
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("role") != "admin":
            raise HTTPException(status_code=401, detail="Yönetici yetkisi gerekli")
        admin = db.query(AdminUser).filter(AdminUser.id == int(payload["sub"])).first()
        if not admin or int(payload.get("tv", 0)) != int(admin.token_version or 1):
            raise HTTPException(status_code=401, detail="Yönetici oturumu geçersiz")
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Oturum süresi doldu")
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz yönetici oturumu")
    if not _admin_ip_allowed(request):
        raise HTTPException(status_code=403, detail="Bu IP adresinden yönetim paneline erişilemez.")
    return admin


def rfq_dict(rfq: Rfq, db: Session) -> dict:
    items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    links = db.query(MagicLink).filter(MagicLink.rfq_id == rfq.id).all()
    quote_count = db.query(Quote).filter(Quote.rfq_id == rfq.id).count()
    rejected_quote_count = db.query(QuoteRejection).filter(QuoteRejection.rfq_id == rfq.id).count()
    unread_messages = db.query(Message).filter(Message.rfq_id == rfq.id,
                                                Message.sender == "supplier",
                                                Message.read_by_sme == False).count()
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    award_payload = None
    rating_payload = None
    if award:
        awarded_quote = db.query(Quote).filter(Quote.id == award.quote_id).first()
        if awarded_quote:
            award_payload = {"quote_id": awarded_quote.id,
                             "supplier_id": awarded_quote.supplier_id,
                             "supplier_name": awarded_quote.supplier.name}
        rating = db.query(SupplierRating).filter(SupplierRating.rfq_id == rfq.id).first()
        if rating:
            rating_payload = {"score": rating.score, "comment": rating.comment or ""}
    return {
        "id": rfq.id, "title": rfq.title, "description": rfq.description,
        "category": rfq.category,
        "category_label": CATEGORY_LABELS.get(rfq.category, rfq.category),
        "deadline": rfq.deadline.isoformat() if rfq.deadline else None,
        "delivery_city": rfq.delivery_city,
        "delivery_district": rfq.delivery_district,
        "desired_delivery_date": rfq.desired_delivery_date.isoformat() if rfq.desired_delivery_date else None,
        "reminder_48h_sent_at": rfq.reminder_48h_sent_at.isoformat() if rfq.reminder_48h_sent_at else None,
        "reminder_6h_sent_at": rfq.reminder_6h_sent_at.isoformat() if rfq.reminder_6h_sent_at else None,
        "created_at": rfq.created_at.isoformat() if rfq.created_at else None,
        "status": rfq.status,
        "weights": {"price": rfq.weight_price, "payment": rfq.weight_payment,
                    "delivery": rfq.weight_delivery, "shipping": rfq.weight_shipping},
        "items": [{"id": i.id, "product_name": i.product_name,
                   "quantity": i.quantity, "unit": i.unit} for i in items],
        "magic_links": [{"token": l.token, "supplier_id": l.supplier_id,
                         "supplier_name": l.supplier.name, "used": l.used,
                         "expires_at": l.expires_at.isoformat(),
                         "last_reminded_at": l.last_reminded_at.isoformat() if l.last_reminded_at else None,
                         "reminder_count": int(l.reminder_count or 0)} for l in links],
        "quote_count": quote_count,
        "active_quote_count": max(quote_count - rejected_quote_count, 0),
        "rejected_quote_count": rejected_quote_count,
        "unread_messages": unread_messages,
        "award": award_payload,
        "rating": rating_payload,
    }


def supplier_dict(s: Supplier) -> dict:
    return {"id": s.id, "name": s.name, "email": s.email, "phone": s.phone,
            "city": s.city or "", "about": s.about or "",
            "categories": s.categories or "", "directory": s.sme_id is None}


def _v0261_awarded_supplier_ids(db: Session, sme_id: int) -> set:
    """Bu KOBİ'nin onaylı bir Award oluşturduğu tedarikçi ID'leri."""
    rows = db.query(Quote.supplier_id).join(
        Award, (Award.quote_id == Quote.id) & (Award.rfq_id == Quote.rfq_id)
    ).join(Rfq, Rfq.id == Award.rfq_id).filter(Rfq.sme_id == sme_id).all()
    return {row[0] for row in rows if row[0] is not None}


def _v0261_supplier_for_sme(s: Supplier, sme: Sme, awarded_ids: set) -> dict:
    """Dizin/genel tedarikçi cevabını KOBİ'ye göre hazırlar.

    Başka firmaların telefon ve e-postası yalnızca tedarikçi KOBİ'nin kendi
    rehberindeyse veya arada onaylı Award varsa açılır; aksi halde sunucu
    tarafında null döner.
    """
    item = supplier_dict(s)
    if not _v0261_contact_visible(s, sme, awarded_ids):
        item["email"] = None
        item["phone"] = None
    return item


def _v0261_contact_visible(s: Supplier, sme: Sme, awarded_ids: set) -> bool:
    return bool(s and ((s.sme_id == sme.id) or (
        s.sme_id is None and s.id in awarded_ids)))


def _v0261_mask_created_links(created: list, db: Session, sme: Sme) -> list:
    """Davet cevabındaki kişi bilgisini, yalnızca izinli tedarikçiler için bırakır."""
    ids = {item.get("supplier_id") for item in created if item.get("supplier_id")}
    rows = db.query(Supplier).filter(Supplier.id.in_(ids)).all() if ids else []
    by_id = {s.id: s for s in rows}
    awarded_ids = _v0261_awarded_supplier_ids(db, sme.id)
    for item in created:
        sup = by_id.get(item.get("supplier_id"))
        if sup and not _v0261_contact_visible(sup, sme, awarded_ids):
            item["supplier_email"] = None
            item["supplier_phone"] = None
    return created


def _v0262_parse_schedule_json(raw) -> Optional[list]:
    if raw is None or not str(raw).strip():
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception as exc:
        raise ValueError("Geçersiz ödeme planı") from exc
    if not isinstance(data, list):
        raise ValueError("Geçersiz ödeme planı")
    return data


def _v0262_schedule_to_json(rows) -> Optional[str]:
    if rows is None:
        return None
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


def _v0262_quote_schedule(quote):
    try:
        return _v0262_parse_schedule_json(getattr(quote, "payment_schedule_json", None))
    except ValueError:
        return None


def _v0262_prepare_payment(total, payment_type, payment_terms_days,
                           payment_schedule) -> dict:
    ptype = str(payment_type or "single_term").strip().lower()
    if ptype not in PAYMENT_TYPES:
        raise ValueError("Geçersiz ödeme tipi")
    if ptype == "cash":
        return {"payment_type": "cash", "payment_terms_days": 0,
                "payment_schedule": None, "payment_schedule_equal_split": False}
    if ptype == "single_term":
        if (payment_terms_days is None or isinstance(payment_terms_days, bool)
                or not isinstance(payment_terms_days, int)):
            raise ValueError("Ödeme vadesi tam sayı olmalıdır")
        return {"payment_type": "single_term",
                "payment_terms_days": payment_terms_days,
                "payment_schedule": None, "payment_schedule_equal_split": False}
    normalized = normalize_payment_schedule(total, payment_schedule)
    rows = normalized["schedule"]
    if len(rows) < 2:
        raise ValueError("Parçalı ödemede en az iki taksit olmalıdır")
    return {"payment_type": "installment",
            "payment_terms_days": max(row["days"] for row in rows),
            "payment_schedule": rows,
            "payment_schedule_equal_split": bool(normalized["equal_split"])}


def _v0262_payment_label(payment_type, payment_terms_days, payment_schedule=None) -> str:
    if payment_type == "cash":
        return "Peşin"
    if payment_type == "installment":
        days = [str(x.get("days")) for x in (payment_schedule or []) if isinstance(x, dict)]
        return "Parçalı: " + "/".join(days) + " gün" if days else "Parçalı ödeme"
    if payment_terms_days == 0:
        return "Peşin"
    return f"{payment_terms_days} gün vade"


def _v0263_prepare_shipping(shipping_type, shipping_included, cost_raw) -> dict:
    """Yeni 3 seçenekli nakliye modelini ve eski istemci uyumunu çözer."""
    stype = str(shipping_type or "").strip().lower()
    if stype:
        if stype not in ("included", "excluded_priced", "buyer_pickup"):
            raise ValueError("Geçersiz nakliye seçeneği")
        if stype == "included":
            return {"shipping_type": "included", "shipping_cost_try": 0.0,
                    "shipping_included": True}
        if stype == "buyer_pickup":
            return {"shipping_type": "buyer_pickup", "shipping_cost_try": 0.0,
                    "shipping_included": False}
        try:
            cost = to_decimal(cost_raw if cost_raw is not None else "0")
        except ValueError as exc:
            raise ValueError("Geçersiz nakliye tutarı") from exc
        if cost <= 0 or cost > MAX_AMOUNT:
            raise ValueError("Nakliye hariç seçeneğinde nakliye tutarı sıfırdan büyük olmalıdır")
        return {"shipping_type": "excluded_priced",
                "shipping_cost_try": float(cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "shipping_included": False}
    # Eski istemciler: shipping_type yoksa shipping_included ve tutardan eşle.
    if bool(shipping_included):
        return {"shipping_type": "included", "shipping_cost_try": 0.0,
                "shipping_included": True}
    try:
        cost = to_decimal(cost_raw if cost_raw is not None else "0")
    except ValueError as exc:
        raise ValueError("Geçersiz nakliye tutarı") from exc
    if cost < 0 or cost > MAX_AMOUNT:
        raise ValueError("Nakliye tutarı geçerli aralık dışında")
    if cost > 0:
        return {"shipping_type": "excluded_priced",
                "shipping_cost_try": float(cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "shipping_included": False}
    return {"shipping_type": "buyer_pickup", "shipping_cost_try": 0.0,
            "shipping_included": False}


MANUAL_ENTRY_CHANNELS = {
    "sme_manual_phone": "Telefon",
    "sme_manual_whatsapp": "WhatsApp",
    "sme_manual_email": "E-posta",
    "sme_manual_pdf": "PDF",
}


def _manual_entry_label(quote) -> str:
    """Manuel girilen teklif için arayüzde gösterilecek nötr rozet metni."""
    if not bool(getattr(quote, "entered_by_sme", False)):
        return ""
    channel = getattr(quote, "entry_channel", "") or ""
    label = MANUAL_ENTRY_CHANNELS.get(channel, "Manuel")
    return "Manuel Girildi · " + label


def rating_stats_for_email(db: Session, email: Optional[str]) -> dict:
    if not email:
        return {"rating_avg": None, "rating_count": 0}
    supplier_ids = [row[0] for row in db.query(Supplier.id).filter(Supplier.email == email).all()]
    if not supplier_ids:
        return {"rating_avg": None, "rating_count": 0}
    scores = [row[0] for row in db.query(SupplierRating.score).filter(
        SupplierRating.supplier_id.in_(supplier_ids)).all()]
    count = len(scores)
    return {"rating_avg": round(sum(scores) / count, 1) if count else None,
            "rating_count": count}


def notification_dict(n: Notification) -> dict:
    return {"id": n.id, "title": n.title, "body": n.body,
            "link": n.link or "", "read": bool(n.read),
            "created_at": n.created_at.isoformat() if n.created_at else None}


def add_notification(db: Session, audience: str, user_key, title: str, body: str, link: str = ""):
    db.add(Notification(audience=audience, user_key=str(user_key),
                        title=title, body=body, link=link, read=False))
    if PUSH_ENABLED:
        try:
            threading.Thread(target=send_push_to,
                             args=(audience, str(user_key), title, body, link),
                             daemon=True).start()
        except Exception:
            pass


def notifications_payload(db: Session, audience: str, user_key, limit: int = 30) -> dict:
    cap = max(1, min(int(limit or 30), 100))
    base = db.query(Notification).filter(Notification.audience == audience,
                                         Notification.user_key == str(user_key))
    rows = base.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(cap).all()
    unread = base.filter(Notification.read == False).count()
    return {"notifications": [notification_dict(n) for n in rows],
            "unread": unread, "email_enabled": bool(RESEND_API_KEY)}


def _save_push_subscription(db: Session, audience: str, user_key, data: PushSubscriptionInput):
    endpoint = (data.endpoint or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 2000:
        raise HTTPException(status_code=400, detail="Geçersiz bildirim adresi.")
    existing = db.query(PushSubscription).filter(PushSubscription.endpoint == endpoint).first()
    if existing:
        existing.audience = audience
        existing.user_key = str(user_key)
        existing.p256dh = data.keys.p256dh
        existing.auth = data.keys.auth
    else:
        db.add(PushSubscription(audience=audience, user_key=str(user_key), endpoint=endpoint,
                                p256dh=data.keys.p256dh, auth=data.keys.auth))
    db.commit()


def _delete_push_subscription(db: Session, audience: str, user_key, endpoint: str):
    db.query(PushSubscription).filter(PushSubscription.endpoint == (endpoint or "").strip(),
                                      PushSubscription.audience == audience,
                                      PushSubscription.user_key == str(user_key)).delete()
    db.commit()


def absolute_url(path: str) -> str:
    base = _base_url()
    if not path:
        return (base + "/") if base else "/"
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return (base + path) if base else path


def send_email(to_email: Optional[str], subject: str, text: str) -> bool:
    """Resend API ile e-posta gönderir. Anahtar yoksa veya gönderim başarısızsa False döner."""
    if not to_email or not RESEND_API_KEY:
        return False
    safe_subject = (subject or "TeklifOfisi").replace("\r", " ").replace("\n", " ")[:200]
    payload = {"from": EMAIL_FROM, "to": [to_email], "subject": safe_subject, "text": text}
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + RESEND_API_KEY,
                 "Content-Type": "application/json",
                 "User-Agent": "TeklifOfisi/" + APP_VERSION},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:
        logger.warning("Resend e-posta gönderimi başarısız (HTTP %s)",
                       getattr(exc, "code", None))
        return False


def message_dict(m: Message) -> dict:
    return {"id": m.id, "sender": m.sender, "body": m.body,
            "created_at": m.created_at.isoformat() if m.created_at else None}


def message_preview(text: str, limit: int = 180) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def get_magic_link_or_error(db: Session, token: str) -> MagicLink:
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    if link.supplier is not None and link.supplier.is_active is False:
        raise HTTPException(status_code=403, detail="Bu tedarikçi hesabı geçici olarak pasife alındı.")
    return link


def send_notification_email(to_email: Optional[str], title: str, body: str, link: str = "") -> bool:
    if not to_email or not RESEND_API_KEY:
        return False
    text = body + "\n\n" + absolute_url(link) + "\n\nTeklifOfisi"
    return send_email(to_email, title, text)

# ---------- OTOMATİK TEKLİF HATIRLATMASI (v0.22.0) ----------
REMINDER_WORKER_ENABLED = os.getenv("REMINDER_WORKER_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")
try:
    REMINDER_INTERVAL_SECONDS = max(15, int(os.getenv("REMINDER_INTERVAL_SECONDS", "60")))
except Exception:
    REMINDER_INTERVAL_SECONDS = 60
_REMINDER_THREAD = None
_REMINDER_LOCK = threading.Lock()


def run_reminder_cycle(limit: int = 500) -> dict:
    """Son 48 saat ve son 6 saatte, henüz teklif vermemiş tedarikçilere hatırlatma gönderir."""
    db = SessionLocal()
    result = {"rfqs": 0, "suppliers": 0, "emails": 0, "reminders_48h": 0, "reminders_6h": 0}
    try:
        now = utcnow()
        rfqs = db.query(Rfq).filter(Rfq.status == "open", Rfq.deadline.isnot(None)).all()
        for rfq in rfqs:
            if result["rfqs"] >= limit:
                break
            if not rfq.deadline:
                continue
            remaining = (rfq.deadline - now).total_seconds()
            if remaining <= 0:
                continue
            if remaining <= 6 * 3600:
                stage = "6h"
                if rfq.reminder_6h_sent_at:
                    continue
            elif remaining <= 48 * 3600:
                stage = "48h"
                if rfq.reminder_48h_sent_at:
                    continue
            else:
                continue

            links = db.query(MagicLink).filter(MagicLink.rfq_id == rfq.id).order_by(
                MagicLink.created_at.desc(), MagicLink.id.desc()).all()
            seen_suppliers = set()
            email_tasks = []
            sent_suppliers = 0
            deadline_txt = _istanbul_text(rfq.deadline)
            for link in links:
                if link.supplier_id in seen_suppliers:
                    continue
                if not link.supplier or link.supplier.is_active is False:
                    continue
                if link.expires_at < now:
                    continue
                has_quote = db.query(Quote).filter(Quote.rfq_id == rfq.id,
                                                    Quote.supplier_id == link.supplier_id).first() is not None
                if has_quote:
                    continue
                seen_suppliers.add(link.supplier_id)
                sup = link.supplier
                if not sup.email:
                    continue
                title = f"Teklif hatırlatması: {rfq.title}"
                body = (f"{rfq.sme.company_name}, '{rfq.title}' talebi için sizden hâlâ teklif bekliyor. "
                        f"Son teklif tarihi: {deadline_txt}. Teklif vermek için bağlantıyı kullanabilirsiniz.")
                add_notification(db, "supplier", sup.email, title, body, f"/teklif/{link.token}")
                email_tasks.append((sup.email, title, body, f"/teklif/{link.token}"))
                sent_suppliers += 1
            if stage == "6h":
                rfq.reminder_6h_sent_at = now
                if not rfq.reminder_48h_sent_at:
                    rfq.reminder_48h_sent_at = now
                result["reminders_6h"] += 1
            else:
                rfq.reminder_48h_sent_at = now
                result["reminders_48h"] += 1
            db.commit()
            result["rfqs"] += 1
            result["suppliers"] += sent_suppliers
            for email, title, body, link in email_tasks:
                if send_notification_email(email, title, body, link):
                    result["emails"] += 1
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()
    return result


def _reminder_worker_loop():
    while True:
        try:
            run_reminder_cycle()
        except Exception:
            pass
        time.sleep(REMINDER_INTERVAL_SECONDS)


def _start_reminder_worker():
    global _REMINDER_THREAD
    # Testler SQLite ile çalışır; üretimde PostgreSQL üzerinde zamanlayıcı açılır.
    if not REMINDER_WORKER_ENABLED or engine.name != "postgresql":
        return
    with _REMINDER_LOCK:
        if _REMINDER_THREAD is not None and _REMINDER_THREAD.is_alive():
            return
        _REMINDER_THREAD = threading.Thread(target=_reminder_worker_loop, daemon=True, name="tm-reminders")
        _REMINDER_THREAD.start()



_VAPID_KEY_PATH = None


def _vapid_key_path():
    global _VAPID_KEY_PATH
    if not VAPID_PRIVATE_KEY_B64:
        return None
    if _VAPID_KEY_PATH and os.path.exists(_VAPID_KEY_PATH):
        return _VAPID_KEY_PATH
    try:
        pem = base64.b64decode(VAPID_PRIVATE_KEY_B64).decode("ascii")
        fd, path = tempfile.mkstemp(prefix="tm_vapid_", suffix=".pem")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(pem)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
        _VAPID_KEY_PATH = path
        return path
    except Exception:
        return None


def send_push_to(audience: str, user_key: str, title: str, body: str, link: str = "") -> int:
    if not PUSH_ENABLED or webpush is None:
        return 0
    key_path = _vapid_key_path()
    if not key_path:
        return 0
    db = SessionLocal()
    sent = 0
    try:
        subs = db.query(PushSubscription).filter(PushSubscription.audience == audience,
                                                 PushSubscription.user_key == str(user_key)).all()
        if not subs:
            return 0
        payload = json.dumps({"title": title or "TeklifOfisi", "body": body or "",
                              "url": absolute_url(link), "tag": "tm-" + audience},
                             ensure_ascii=False)
        for sub in subs:
            info = {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}
            try:
                webpush(subscription_info=info, data=payload, vapid_private_key=key_path,
                        vapid_claims={"sub": VAPID_SUBJECT}, timeout=6)
                sent += 1
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status is None:
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in (404, 410):
                    try:
                        db.delete(sub)
                        db.commit()
                    except Exception:
                        db.rollback()
    finally:
        db.close()
    return sent


# ---------- APP ----------
APP_VERSION = "0.26.6"
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", _ENV_APP_BASE_URL).split(",") if o.strip()]
app = FastAPI(title="TeklifOfisi API", version=APP_VERSION,
              docs_url=None, redoc_url=None, openapi_url=None)
app.on_event("startup")(_start_reminder_worker)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type"])

SECURITY_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
                "worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


@app.middleware("http")
async def app_base_url_fallback(request: Request, call_next):
    """APP_BASE_URL yoksa isteğin kendi host'unu istek boyunca güvenli taban yapar."""
    global APP_BASE_URL
    token = None
    if not _normalize_base_url(os.getenv("APP_BASE_URL", "")):
        request_base = _request_base_url(request)
        if request_base:
            token = _REQUEST_BASE_URL.set(request_base)
            APP_BASE_URL = request_base
    try:
        return await call_next(request)
    finally:
        if token is not None:
            _REQUEST_BASE_URL.reset(token)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=(), payment=()")
    response.headers.setdefault("Content-Security-Policy", SECURITY_CSP)
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    path = request.url.path
    if (path.startswith("/api/") or path == "/yonetim" or path.startswith("/sifre-sifirla")
            or path.startswith("/teklif/")):
        response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault("Pragma", "no-cache")
    if path == "/yonetim" or path.startswith("/sifre-sifirla") or path.startswith("/teklif/"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    return response

@app.get("/health")
def health():
    return {"ok": True, "version": APP_VERSION, "database": engine.name,
            "email_enabled": bool(RESEND_API_KEY), "push_enabled": PUSH_ENABLED,
            "reminders_enabled": bool(REMINDER_WORKER_ENABLED and engine.name == "postgresql"),
            "ai_enabled": bool(_ai_runtime_enabled())}


@app.get("/api/ai/status")
def ai_status():
    return {"ai_enabled": bool(_ai_runtime_enabled())}


@app.get("/api/push/config")
def push_config():
    return {"enabled": PUSH_ENABLED, "public_key": VAPID_PUBLIC_KEY if PUSH_ENABLED else ""}

# ---------- KOBİ AUTH ----------
@app.post("/api/auth/register")
def register(data: SmeRegister, db: Session = Depends(get_db)):
    if db.query(Sme).filter(Sme.email == data.email).first():
        raise HTTPException(status_code=400, detail="Bu e-posta zaten kayıtlı")
    validate_password(data.password)
    sme = Sme(email=data.email, hashed_password=hash_password(data.password),
              company_name=data.company_name)
    db.add(sme); db.commit(); db.refresh(sme)
    return {"token": create_token(sme.id, db),
            "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name}}

@app.post("/api/auth/login")
def login(data: SmeLogin, db: Session = Depends(get_db)):
    email = str(data.email)
    if _login_blocked("sme", email):
        raise HTTPException(status_code=429, detail="Çok fazla hatalı deneme. Lütfen birkaç dakika sonra tekrar deneyin.")
    sme = db.query(Sme).filter(Sme.email == email).first()
    stored = sme.hashed_password if sme else _admin_dummy_hash()
    ok = verify_password(data.password, stored)
    if not sme or not ok:
        _login_failed("sme", email)
        raise HTTPException(status_code=401, detail="Geçersiz kimlik bilgileri")
    if sme.is_active is False:
        raise HTTPException(status_code=403, detail="Hesabınız yönetici tarafından geçici olarak pasife alındı.")
    _login_succeeded("sme", email)
    return {"token": create_token(sme.id, db),
            "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name}}

@app.post("/api/auth/logout")
def logout_sme(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    _bump_session_version(db, "sme", str(sme.id))
    db.commit()
    return {"ok": True}


@app.post("/api/auth/change-password")
def change_sme_password(data: PasswordChangeInput, sme: Sme = Depends(get_current_sme),
                        db: Session = Depends(get_db)):
    if not verify_password(data.current_password, sme.hashed_password):
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=400, detail="Yeni şifre mevcut şifreyle aynı olamaz.")
    validate_password(data.new_password)
    sme.hashed_password = hash_password(data.new_password)
    _bump_session_version(db, "sme", str(sme.id))
    db.query(PasswordResetToken).filter(PasswordResetToken.email == sme.email,
                                        PasswordResetToken.used == False).update({"used": True})
    db.commit()
    return {"ok": True, "token": create_token(sme.id, db)}


@app.post("/api/notifications/push/subscribe")
def subscribe_sme_push(data: PushSubscriptionInput, sme: Sme = Depends(get_current_sme),
                       db: Session = Depends(get_db)):
    _save_push_subscription(db, "sme", str(sme.id), data)
    return {"ok": True}


@app.post("/api/notifications/push/unsubscribe")
def unsubscribe_sme_push(data: PushUnsubscribeInput, sme: Sme = Depends(get_current_sme),
                         db: Session = Depends(get_db)):
    _delete_push_subscription(db, "sme", str(sme.id), data.endpoint)
    return {"ok": True}


# ---------- ŞİFRE SIFIRLAMA ----------
@app.post("/api/auth/forgot-password")
def forgot_password_sme(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    email = str(data.email)
    if RESEND_API_KEY:
        sme = db.query(Sme).filter(Sme.email == email).first()
        if sme:
            _send_password_reset(db, "sme", email)
    return {"ok": True, "email_enabled": bool(RESEND_API_KEY),
            "support_contact": _support_contact_value(),
            "support_message": support_contact_message()}


@app.post("/api/supplier/forgot-password")
def forgot_password_supplier(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    email = str(data.email)
    if RESEND_API_KEY:
        exists = db.query(Supplier.id).filter(Supplier.email == email).first()
        if exists:
            _send_password_reset(db, "supplier", email)
    return {"ok": True, "email_enabled": bool(RESEND_API_KEY),
            "support_contact": _support_contact_value(),
            "support_message": support_contact_message()}


@app.get("/api/password-reset/{raw_token}")
def validate_password_reset(raw_token: str, db: Session = Depends(get_db)):
    record = _find_reset_token(db, raw_token)
    return {"valid": True, "role": record.role, "email": _mask_email(record.email),
            "expires_at": record.expires_at.isoformat()}


@app.post("/api/password-reset/confirm")
def confirm_password_reset(data: PasswordResetConfirm, db: Session = Depends(get_db)):
    record = _find_reset_token(db, data.token)
    validate_password(data.new_password)
    hp = hash_password(data.new_password)
    if record.role == "sme":
        sme = db.query(Sme).filter(Sme.email == record.email).first()
        if not sme:
            raise HTTPException(status_code=404, detail="Hesap bulunamadı")
        sme.hashed_password = hp
        _bump_session_version(db, "sme", str(sme.id))
    elif record.role == "supplier":
        sups = db.query(Supplier).filter(Supplier.email == record.email).all()
        if not sups:
            raise HTTPException(status_code=404, detail="Tedarikçi hesabı bulunamadı")
        for sup in sups:
            sup.password_hash = hp
        _bump_session_version(db, "supplier", record.email)
    else:
        raise HTTPException(status_code=400, detail="Geçersiz hesap türü")
    record.used = True
    db.query(PasswordResetToken).filter(
        PasswordResetToken.role == record.role,
        PasswordResetToken.email == record.email,
        PasswordResetToken.used == False).update({"used": True})
    db.commit()
    login_url = "/tedarikci" if record.role == "supplier" else "/kobi"
    return {"ok": True, "role": record.role, "login_url": login_url}


# ---------- YÖNETİM PANELİ (v0.14.0) ----------
_ADMIN_LOGIN_FAILS = {}
_ADMIN_LOGIN_MAX_FAILS = 8
_ADMIN_LOGIN_WINDOW_SECONDS = 600
_ADMIN_DUMMY_HASH = None


def _admin_dummy_hash() -> str:
    global _ADMIN_DUMMY_HASH
    if _ADMIN_DUMMY_HASH is None:
        _ADMIN_DUMMY_HASH = hash_password("Dummy!Password123")
    return _ADMIN_DUMMY_HASH


def _admin_ip_allowed(request: Request) -> bool:
    if not ADMIN_ALLOWED_IPS:
        return True
    xff = request.headers.get("x-forwarded-for", "")
    ip = xff.split(",")[0].strip() if xff else (request.client.host if request.client else "")
    return ip in ADMIN_ALLOWED_IPS


def _generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _hotp(secret: str, counter: int, digits: int = 6) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_now(secret: str) -> str:
    return _hotp(secret, int(time.time()) // 30)


def _verify_totp(secret: Optional[str], code: Optional[str], window: int = 1) -> bool:
    if not secret or not code:
        return False
    candidate = str(code).strip().replace(" ", "")
    if len(candidate) != 6 or not candidate.isdigit():
        return False
    now_counter = int(time.time()) // 30
    for delta in (-window, 0, window):
        if hmac.compare_digest(_hotp(secret, now_counter + delta), candidate):
            return True
    return False


def _generate_recovery_codes() -> list:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" + "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(8)]


def _hash_recovery(code: str) -> str:
    raw = str(code or "").strip().upper().replace(" ", "").replace("-", "")
    return hashlib.sha256((raw + SECRET_KEY).encode("utf-8")).hexdigest()


def _use_recovery_code(admin: "AdminUser", code: str) -> bool:
    if not code or not admin.totp_recovery:
        return False
    try:
        hashes = json.loads(admin.totp_recovery)
    except Exception:
        return False
    h = _hash_recovery(code)
    if h in hashes:
        hashes.remove(h)
        admin.totp_recovery = json.dumps(hashes)
        return True
    return False


def _recovery_left(admin: "AdminUser") -> int:
    try:
        return len(json.loads(admin.totp_recovery or "[]"))
    except Exception:
        return 0


def _totp_qr_data_uri(uri: str) -> str:
    if qrcode is None:
        return ""
    try:
        img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def _admin_audit(db: Session, admin: "AdminUser", action: str, target: str = "", detail: str = ""):
    db.add(AdminAuditLog(admin_email=admin.email, action=action, target=target or "", detail=detail or ""))


def _admin_dict(admin: "AdminUser") -> dict:
    return {"id": admin.id, "email": admin.email,
            "twofa_enabled": bool(admin.totp_enabled),
            "created_at": admin.created_at.isoformat() if admin.created_at else None,
            "last_login_at": admin.last_login_at.isoformat() if admin.last_login_at else None}


def _bootstrap_admin() -> None:
    email = os.getenv("ADMIN_BOOTSTRAP_EMAIL", "").strip().lower()
    password = os.getenv("ADMIN_BOOTSTRAP_PASSWORD", "")
    if not email or not password:
        return
    db = SessionLocal()
    try:
        if db.query(AdminUser).filter(AdminUser.email == email).first():
            return
        if password_policy_errors(password):
            print("ADMIN_BOOTSTRAP_SKIPPED: password does not meet policy")
            return
        db.add(AdminUser(email=email, password_hash=hash_password(password)))
        db.commit()
        print("ADMIN_BOOTSTRAP_CREATED:", email)
    finally:
        db.close()


_bootstrap_admin()


@app.post("/api/admin/auth/login")
def admin_login(data: AdminLoginInput, request: Request, db: Session = Depends(get_db)):
    if not _admin_ip_allowed(request):
        raise HTTPException(status_code=403, detail="Bu IP adresinden yönetim paneline erişilemez.")
    email = str(data.email).strip().lower()
    now = time.time()
    fails = [t for t in _ADMIN_LOGIN_FAILS.get(email, []) if now - t < _ADMIN_LOGIN_WINDOW_SECONDS]
    if len(fails) >= _ADMIN_LOGIN_MAX_FAILS:
        _ADMIN_LOGIN_FAILS[email] = fails
        raise HTTPException(status_code=429, detail="Çok fazla hatalı deneme. Lütfen birkaç dakika sonra tekrar deneyin.")
    admin = db.query(AdminUser).filter(AdminUser.email == email).first()
    stored = admin.password_hash if admin else _admin_dummy_hash()
    ok = verify_password(data.password, stored)
    if not admin or not ok:
        fails.append(now)
        _ADMIN_LOGIN_FAILS[email] = fails
        raise HTTPException(status_code=401, detail="E-posta veya şifre hatalı.")
    if admin.totp_enabled:
        code = (data.code or "").strip()
        if not code:
            return {"two_factor_required": True}
        used_recovery = False
        if _verify_totp(admin.totp_secret, code):
            valid = True
        else:
            used_recovery = _use_recovery_code(admin, code)
            valid = used_recovery
        if not valid:
            fails.append(now)
            _ADMIN_LOGIN_FAILS[email] = fails
            raise HTTPException(status_code=401, detail="Doğrulama kodu hatalı.")
        _ADMIN_LOGIN_FAILS.pop(email, None)
        admin.last_login_at = utcnow()
        _admin_audit(db, admin, "admin_login", target=email,
                     detail="2FA ile giriş" + (" (kurtarma kodu)" if used_recovery else ""))
        db.commit()
        return {"token": create_admin_token(admin.id, int(admin.token_version or 1)),
                "admin": _admin_dict(admin), "used_recovery_code": used_recovery,
                "recovery_codes_left": _recovery_left(admin)}
    _ADMIN_LOGIN_FAILS.pop(email, None)
    admin.last_login_at = utcnow()
    _admin_audit(db, admin, "admin_login", target=email)
    db.commit()
    return {"token": create_admin_token(admin.id, int(admin.token_version or 1)), "admin": _admin_dict(admin)}


@app.get("/api/admin/me")
def admin_me(admin: AdminUser = Depends(get_current_admin)):
    return {"admin": _admin_dict(admin)}


@app.get("/api/admin/me/2fa")
def admin_2fa_status(admin: AdminUser = Depends(get_current_admin)):
    return {"enabled": bool(admin.totp_enabled)}


@app.post("/api/admin/me/2fa/setup")
def admin_2fa_setup(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    if admin.totp_enabled:
        raise HTTPException(status_code=400, detail="İki adımlı doğrulama zaten açık.")
    secret = _generate_totp_secret()
    admin.totp_secret = secret
    admin.totp_enabled = False
    admin.totp_recovery = None
    db.commit()
    issuer = "TeklifMotoru"
    label = issuer + ":" + admin.email
    uri = ("otpauth://totp/" + urllib.parse.quote(label) + "?secret=" + secret +
           "&issuer=" + urllib.parse.quote(issuer) + "&digits=6&period=30")
    return {"secret": secret, "otpauth_uri": uri, "qr_data_uri": _totp_qr_data_uri(uri)}


@app.post("/api/admin/me/2fa/enable")
def admin_2fa_enable(data: AdminTwoFactorCodeInput, admin: AdminUser = Depends(get_current_admin),
                     db: Session = Depends(get_db)):
    if admin.totp_enabled:
        raise HTTPException(status_code=400, detail="İki adımlı doğrulama zaten açık.")
    if not admin.totp_secret:
        raise HTTPException(status_code=400, detail="Önce 2FA kurulumunu başlatın.")
    if not _verify_totp(admin.totp_secret, data.code):
        raise HTTPException(status_code=400, detail="Doğrulama kodu hatalı. Uygulamadaki güncel kodu girin.")
    codes = _generate_recovery_codes()
    admin.totp_enabled = True
    admin.totp_recovery = json.dumps([_hash_recovery(c) for c in codes])
    _admin_audit(db, admin, "admin_2fa_enabled", target=admin.email, detail="İki adımlı doğrulama açıldı")
    db.commit()
    return {"ok": True, "enabled": True, "recovery_codes": codes}


@app.post("/api/admin/me/2fa/disable")
def admin_2fa_disable(data: AdminTwoFactorDisableInput, admin: AdminUser = Depends(get_current_admin),
                      db: Session = Depends(get_db)):
    if not admin.totp_enabled:
        raise HTTPException(status_code=400, detail="İki adımlı doğrulama kapalı.")
    if not verify_password(data.password, admin.password_hash):
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
    code = (data.code or "").strip()
    if not _verify_totp(admin.totp_secret, code) and not _use_recovery_code(admin, code):
        raise HTTPException(status_code=400, detail="Doğrulama kodu hatalı.")
    admin.totp_enabled = False
    admin.totp_secret = None
    admin.totp_recovery = None
    admin.token_version = int(admin.token_version or 1) + 1
    _admin_audit(db, admin, "admin_2fa_disabled", target=admin.email, detail="İki adımlı doğrulama kapatıldı")
    db.commit()
    return {"ok": True, "enabled": False, "token": create_admin_token(admin.id, admin.token_version),
            "admin": _admin_dict(admin)}


@app.post("/api/admin/logout")
def admin_logout(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    admin.token_version = int(admin.token_version or 1) + 1
    _admin_audit(db, admin, "admin_logout", target=admin.email)
    db.commit()
    return {"ok": True}


@app.post("/api/admin/me/password")
def admin_change_password(data: AdminPasswordChange, admin: AdminUser = Depends(get_current_admin),
                          db: Session = Depends(get_db)):
    if not verify_password(data.current_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=400, detail="Yeni şifre mevcut şifreyle aynı olamaz.")
    validate_password(data.new_password)
    admin.password_hash = hash_password(data.new_password)
    admin.token_version = int(admin.token_version or 1) + 1
    _admin_audit(db, admin, "admin_password_changed", target=admin.email,
                 detail="Yönetici kendi şifresini değiştirdi")
    db.commit()
    return {"ok": True, "token": create_admin_token(admin.id, admin.token_version), "admin": _admin_dict(admin)}


@app.get("/api/admin/stats")
def admin_stats(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    since = utcnow() - timedelta(days=7)
    account_count = db.query(Supplier.email).filter(
        Supplier.password_hash.isnot(None), Supplier.email.isnot(None)).distinct().count()
    all_sme_rows = db.query(Sme).all()
    all_supplier_rows = db.query(Supplier).all()
    active_sme_count = sum(1 for s in all_sme_rows if s.is_active is not False)
    active_supplier_emails = {(s.email or "").strip() for s in all_supplier_rows
                              if s.password_hash and s.email and s.is_active is not False}
    recent_smes = db.query(Sme).order_by(Sme.created_at.desc(), Sme.id.desc()).limit(5).all()
    recent_rfqs = db.query(Rfq).order_by(Rfq.created_at.desc(), Rfq.id.desc()).limit(5).all()
    recent_ids = [r.sme_id for r in recent_rfqs]
    sme_map = {s.id: s for s in db.query(Sme).filter(Sme.id.in_(recent_ids)).all()} if recent_ids else {}
    return {
        "smes": len(all_sme_rows),
        "active_smes": active_sme_count,
        "supplier_accounts": account_count,
        "active_supplier_accounts": len(active_supplier_emails),
        "supplier_rows": db.query(Supplier).count(),
        "rfqs": db.query(Rfq).count(),
        "open_rfqs": db.query(Rfq).filter(Rfq.status == "open").count(),
        "awarded_rfqs": db.query(Award).count(),
        "quotes": db.query(Quote).count(),
        "new_smes_7d": db.query(Sme).filter(Sme.created_at >= since).count(),
        "new_rfqs_7d": db.query(Rfq).filter(Rfq.created_at >= since).count(),
        "email_enabled": bool(RESEND_API_KEY),
        "version": APP_VERSION,
        "database": engine.name,
        "recent_smes": [{"id": s.id, "company_name": s.company_name, "email": s.email,
                         "created_at": s.created_at.isoformat() if s.created_at else None}
                        for s in recent_smes],
        "recent_rfqs": [{"id": r.id, "title": r.title,
                         "sme_company": sme_map[r.sme_id].company_name if r.sme_id in sme_map else "-",
                         "status": r.status,
                         "created_at": r.created_at.isoformat() if r.created_at else None}
                        for r in recent_rfqs],
    }


@app.get("/api/admin/product-events-summary")
def admin_product_events_summary(days: int = 30,
                                 admin: AdminUser = Depends(get_current_admin),
                                 db: Session = Depends(get_db)):
    """Son N gün için 6 anonim ürün olayının toplam sayıları."""
    try:
        days_i = int(days)
    except (TypeError, ValueError):
        days_i = 30
    days_i = max(1, min(days_i, 90))
    since = utcnow() - timedelta(days=days_i)
    rows = db.query(ProductEvent.event_name, func.count(ProductEvent.id)).filter(
        ProductEvent.created_at >= since).group_by(ProductEvent.event_name).all()
    counts = {name: 0 for name in ALLOWED_EVENTS}
    for name, count in rows:
        if name in counts:
            counts[name] = int(count or 0)
    return {
        "days": days_i,
        "since": since.isoformat() + "Z",
        "events": counts,
        "counts": counts,
        "total": sum(counts.values()),
    }


@app.get("/api/admin/smes")
def admin_list_smes(q: Optional[str] = None, limit: int = 200,
                    admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    limit = max(1, min(int(limit), 500))
    query = db.query(Sme)
    term = (q or "").strip()
    if term:
        like = f"%{term}%"
        query = query.filter((Sme.email.ilike(like)) | (Sme.company_name.ilike(like)))
    total = query.count()
    rows = query.order_by(Sme.created_at.desc(), Sme.id.desc()).limit(limit).all()
    ids = [s.id for s in rows]
    rfq_counts = dict(db.query(Rfq.sme_id, func.count(Rfq.id)).filter(Rfq.sme_id.in_(ids)).group_by(Rfq.sme_id).all()) if ids else {}
    sup_counts = dict(db.query(Supplier.sme_id, func.count(Supplier.id)).filter(Supplier.sme_id.in_(ids)).group_by(Supplier.sme_id).all()) if ids else {}
    items = [{"id": s.id, "email": s.email, "company_name": s.company_name,
              "created_at": s.created_at.isoformat() if s.created_at else None,
              "rfq_count": int(rfq_counts.get(s.id, 0)),
              "supplier_count": int(sup_counts.get(s.id, 0)),
              "is_active": s.is_active is not False} for s in rows]
    return {"items": items, "total": total}


@app.post("/api/admin/smes/{sme_id}/reset-password")
def admin_reset_sme_password(sme_id: int, data: AdminResetPasswordInput,
                             admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    sme = db.query(Sme).filter(Sme.id == sme_id).first()
    if not sme:
        raise HTTPException(status_code=404, detail="KOBİ hesabı bulunamadı.")
    pw, generated = _client_password_or_generated(data.new_password)
    sme.hashed_password = hash_password(pw)
    _bump_session_version(db, "sme", str(sme.id))
    db.query(PasswordResetToken).filter(
        PasswordResetToken.email == sme.email,
        PasswordResetToken.used == False).update({"used": True})
    _admin_audit(db, admin, "sme_password_reset", target=sme.email,
                 detail="Geçici şifre oluşturuldu" if generated else "Yönetici tarafından belirlenen şifre")
    db.commit()
    return {"ok": True, "email": sme.email, "role": "sme",
            "temporary_password": pw if generated else None}


@app.get("/api/admin/supplier-accounts")
def admin_list_supplier_accounts(q: Optional[str] = None,
                                 admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.query(Supplier).filter(Supplier.password_hash.isnot(None), Supplier.email.isnot(None)).all()
    groups = {}
    for s in rows:
        email = (s.email or "").strip()
        if not email:
            continue
        g = groups.setdefault(email, {"email": email, "names": [], "cities": [], "categories": set(),
                                      "sme_ids": set(), "directory": False, "created_at": None, "active": False})
        if s.is_active is not False:
            g["active"] = True
        if s.name:
            g["names"].append(s.name)
        if s.city:
            g["cities"].append(s.city)
        g["categories"].update(parse_categories(s.categories))
        if s.sme_id is None:
            g["directory"] = True
        else:
            g["sme_ids"].add(s.sme_id)
        if s.created_at and (g["created_at"] is None or s.created_at < g["created_at"]):
            g["created_at"] = s.created_at
    term = (q or "").strip().lower()
    items = []
    for g in groups.values():
        name = g["names"][0] if g["names"] else g["email"]
        labels = [CATEGORY_LABELS.get(c, c) for c in sorted(g["categories"])]
        haystack = " ".join([g["email"], " ".join(g["names"]), " ".join(g["cities"]), " ".join(labels)]).lower()
        if term and term not in haystack:
            continue
        items.append({"email": g["email"], "name": name,
                      "city": g["cities"][0] if g["cities"] else "",
                      "categories": labels, "sme_count": len(g["sme_ids"]),
                      "directory": g["directory"], "is_active": g["active"],
                      "created_at": g["created_at"].isoformat() if g["created_at"] else None})
    items.sort(key=lambda x: (x["name"] or "").lower())
    return {"items": items, "total": len(items)}


@app.post("/api/admin/supplier-accounts/reset-password")
def admin_reset_supplier_password(data: AdminSupplierResetInput,
                                  admin: AdminUser = Depends(get_current_admin),
                                  db: Session = Depends(get_db)):
    email = str(data.email)
    all_rows = db.query(Supplier).filter(Supplier.email == email).all()
    if not all_rows or not any(s.password_hash for s in all_rows):
        raise HTTPException(status_code=404, detail="Bu e-posta ile tedarikçi hesabı bulunamadı.")
    pw, generated = _client_password_or_generated(data.new_password)
    hp = hash_password(pw)
    for s in all_rows:
        s.password_hash = hp
    _bump_session_version(db, "supplier", email)
    db.query(PasswordResetToken).filter(
        PasswordResetToken.email == email,
        PasswordResetToken.role == "supplier",
        PasswordResetToken.used == False).update({"used": True})
    _admin_audit(db, admin, "supplier_password_reset", target=email,
                 detail="Geçici şifre oluşturuldu" if generated else "Yönetici tarafından belirlenen şifre")
    db.commit()
    return {"ok": True, "email": email, "role": "supplier",
            "temporary_password": pw if generated else None}


@app.get("/api/admin/rfqs")
def admin_list_rfqs(q: Optional[str] = None, status: Optional[str] = None, limit: int = 200,
                    admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    limit = max(1, min(int(limit), 500))
    query = db.query(Rfq).join(Sme, Rfq.sme_id == Sme.id)
    term = (q or "").strip()
    if term:
        like = f"%{term}%"
        query = query.filter((Rfq.title.ilike(like)) | (Sme.company_name.ilike(like)) | (Sme.email.ilike(like)))
    if status in ("open", "awarded"):
        query = query.filter(Rfq.status == status)
    total = query.count()
    rows = query.order_by(Rfq.created_at.desc(), Rfq.id.desc()).limit(limit).all()
    sme_ids = {r.sme_id for r in rows}
    smes = {s.id: s for s in db.query(Sme).filter(Sme.id.in_(sme_ids)).all()} if sme_ids else {}
    ids = [r.id for r in rows]
    counts = dict(db.query(Quote.rfq_id, func.count(Quote.id)).filter(Quote.rfq_id.in_(ids)).group_by(Quote.rfq_id).all()) if ids else {}
    items = []
    for r in rows:
        sme = smes.get(r.sme_id)
        items.append({"id": r.id, "title": r.title,
                      "sme_company": sme.company_name if sme else "-",
                      "sme_email": sme.email if sme else "-",
                      "category": r.category, "category_label": CATEGORY_LABELS.get(r.category, r.category),
                      "status": r.status, "quote_count": int(counts.get(r.id, 0)),
                      "created_at": r.created_at.isoformat() if r.created_at else None,
                      "deadline": r.deadline.isoformat() if r.deadline else None})
    return {"items": items, "total": total}


@app.get("/api/admin/admins")
def admin_list_admins(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.query(AdminUser).order_by(AdminUser.created_at.asc(), AdminUser.id.asc()).all()
    return {"items": [_admin_dict(a) for a in rows]}


@app.post("/api/admin/admins")
def admin_create_admin(data: AdminCreateInput, admin: AdminUser = Depends(get_current_admin),
                       db: Session = Depends(get_db)):
    email = str(data.email).strip().lower()
    if db.query(AdminUser).filter(AdminUser.email == email).first():
        raise HTTPException(status_code=400, detail="Bu e-posta ile bir yönetici zaten var.")
    pw, generated = _client_password_or_generated(data.new_password)
    new_admin = AdminUser(email=email, password_hash=hash_password(pw))
    db.add(new_admin)
    _admin_audit(db, admin, "admin_added", target=email,
                 detail="Geçici şifre oluşturuldu" if generated else "Yönetici tarafından belirlenen şifre")
    db.commit()
    db.refresh(new_admin)
    return {"ok": True, "admin": _admin_dict(new_admin),
            "temporary_password": pw if generated else None}


@app.get("/api/admin/audit")
def admin_audit_list(limit: int = 100, admin: AdminUser = Depends(get_current_admin),
                     db: Session = Depends(get_db)):
    limit = max(1, min(int(limit), 300))
    rows = db.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc()).limit(limit).all()
    return {"items": [{"id": r.id, "admin_email": r.admin_email, "action": r.action,
                       "target": r.target or "", "detail": r.detail or "",
                       "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows],
            "total": db.query(AdminAuditLog).count()}


# ---------- YÖNETİM: PASİFLEŞTİRME, DETAY, DIŞA AKTARMA ----------
def _csv_safe(value) -> str:
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        s = "'" + s
    return s


def _csv_response(filename: str, header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_safe(x) for x in row])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/admin/smes/{sme_id}/set-active")
def admin_set_sme_active(sme_id: int, data: AdminSetActiveInput,
                         admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    sme = db.query(Sme).filter(Sme.id == sme_id).first()
    if not sme:
        raise HTTPException(status_code=404, detail="KOBİ hesabı bulunamadı.")
    active = bool(data.active)
    sme.is_active = active
    if not active:
        _bump_session_version(db, "sme", str(sme.id))
    _admin_audit(db, admin, "sme_activated" if active else "sme_deactivated", target=sme.email,
                 detail="Yönetici tarafından " + ("aktifleştirildi" if active else "pasife alındı"))
    db.commit()
    return {"ok": True, "id": sme.id, "is_active": active}


@app.post("/api/admin/supplier-accounts/set-active")
def admin_set_supplier_active(data: AdminSupplierSetActiveInput,
                              admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    email = str(data.email)
    rows = db.query(Supplier).filter(Supplier.email == email).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Bu e-posta ile tedarikçi hesabı bulunamadı.")
    active = bool(data.active)
    for s in rows:
        s.is_active = active
    if not active:
        _bump_session_version(db, "supplier", email)
    _admin_audit(db, admin, "supplier_activated" if active else "supplier_deactivated", target=email,
                 detail="Yönetici tarafından " + ("aktifleştirildi" if active else "pasife alındı"))
    db.commit()
    return {"ok": True, "email": email, "is_active": active, "updated": len(rows)}


@app.get("/api/admin/smes/{sme_id}")
def admin_sme_detail(sme_id: int, admin: AdminUser = Depends(get_current_admin),
                     db: Session = Depends(get_db)):
    sme = db.query(Sme).filter(Sme.id == sme_id).first()
    if not sme:
        raise HTTPException(status_code=404, detail="KOBİ hesabı bulunamadı.")
    rfqs = db.query(Rfq).filter(Rfq.sme_id == sme.id).order_by(
        Rfq.created_at.desc(), Rfq.id.desc()).limit(100).all()
    sups = db.query(Supplier).filter(Supplier.sme_id == sme.id).order_by(Supplier.name.asc()).all()
    return {
        "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name,
                "created_at": sme.created_at.isoformat() if sme.created_at else None,
                "is_active": sme.is_active is not False,
                "rfq_count": db.query(Rfq).filter(Rfq.sme_id == sme.id).count(),
                "supplier_count": len(sups)},
        "rfqs": [{"id": r.id, "title": r.title, "status": r.status,
                  "category_label": CATEGORY_LABELS.get(r.category, r.category),
                  "quote_count": db.query(Quote).filter(Quote.rfq_id == r.id).count(),
                  "created_at": r.created_at.isoformat() if r.created_at else None} for r in rfqs],
        "suppliers": [{"id": s.id, "name": s.name, "email": s.email or "", "phone": s.phone or "",
                       "is_active": s.is_active is not False} for s in sups],
    }


@app.get("/api/admin/supplier-accounts/{email}")
def admin_supplier_detail(email: str, admin: AdminUser = Depends(get_current_admin),
                          db: Session = Depends(get_db)):
    rows = db.query(Supplier).filter(Supplier.email == email).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Tedarikçi hesabı bulunamadı.")
    sme_ids = {r.sme_id for r in rows if r.sme_id}
    smes = {s.id: s for s in db.query(Sme).filter(Sme.id.in_(sme_ids)).all()} if sme_ids else {}
    cats = sorted({c for r in rows for c in parse_categories(r.categories)})
    name = next((r.name for r in rows if r.sme_id is None), rows[0].name)
    return {
        "email": email, "name": name,
        "is_active": any(r.is_active is not False for r in rows),
        "categories": [CATEGORY_LABELS.get(c, c) for c in cats],
        "rows": [{"id": r.id, "name": r.name, "sme_company": smes[r.sme_id].company_name if r.sme_id in smes else "Dizin",
                  "city": r.city or "", "phone": r.phone or "",
                  "is_active": r.is_active is not False} for r in rows],
    }


@app.get("/api/admin/export/smes.csv")
def admin_export_smes(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = []
    for s in db.query(Sme).order_by(Sme.created_at.desc(), Sme.id.desc()).all():
        rows.append([s.id, s.email, s.company_name, s.created_at.isoformat() if s.created_at else "",
                     db.query(Rfq).filter(Rfq.sme_id == s.id).count(),
                     db.query(Supplier).filter(Supplier.sme_id == s.id).count(),
                     "aktif" if s.is_active is not False else "pasif"])
    return _csv_response("kobiler.csv",
                         ["ID", "E-posta", "Firma", "Kayit", "Talep Sayisi", "Tedarikci Sayisi", "Durum"], rows)


@app.get("/api/admin/export/suppliers.csv")
def admin_export_suppliers(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = []
    smes = {s.id: s for s in db.query(Sme).all()}
    for s in db.query(Supplier).order_by(Supplier.name.asc(), Supplier.id.asc()).all():
        owner = smes[s.sme_id].company_name if s.sme_id in smes else "Dizin"
        rows.append([s.id, s.name, s.email or "", s.phone or "", s.city or "",
                     ", ".join(CATEGORY_LABELS.get(c, c) for c in parse_categories(s.categories)),
                     owner, "dizin" if s.sme_id is None else "kobi-listesi",
                     "aktif" if s.is_active is not False else "pasif"])
    return _csv_response("tedarikciler.csv",
                         ["ID", "Firma", "E-posta", "Telefon", "Sehir", "Kategoriler", "Bagli Kobi", "Kayit Turu", "Durum"], rows)


@app.get("/api/admin/export/rfqs.csv")
def admin_export_rfqs(admin: AdminUser = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = []
    smes = {s.id: s for s in db.query(Sme).all()}
    for r in db.query(Rfq).order_by(Rfq.created_at.desc(), Rfq.id.desc()).all():
        sme = smes.get(r.sme_id)
        rows.append([r.id, r.title, sme.company_name if sme else "", sme.email if sme else "",
                     CATEGORY_LABELS.get(r.category, r.category), r.status,
                     db.query(Quote).filter(Quote.rfq_id == r.id).count(),
                     r.created_at.isoformat() if r.created_at else "",
                     r.deadline.isoformat() if r.deadline else ""])
    return _csv_response("talepler.csv",
                         ["ID", "Baslik", "Kobi", "Kobi E-posta", "Kategori", "Durum", "Teklif Sayisi", "Olusturma", "Son Tarih"], rows)


# ---------- SUPPLIERS (KOBİ tarafı) ----------
@app.get("/api/suppliers")
def list_suppliers(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    own = [s for s in db.query(Supplier).filter(Supplier.sme_id == sme.id).order_by(Supplier.name.asc()).all() if s.is_active is not False]
    own_emails = {(s.email or "").strip().lower() for s in own if s.email}
    directory = [s for s in db.query(Supplier).filter(
        Supplier.sme_id.is_(None),
        Supplier.is_test.isnot(True),
    ).order_by(Supplier.name.asc()).limit(300).all() if s.is_active is not False]
    awarded_ids = _v0261_awarded_supplier_ids(db, sme.id)
    out = [supplier_dict(s) for s in own]
    out += [_v0261_supplier_for_sme(s, sme, awarded_ids) for s in directory
            if not ((s.email or "").strip().lower() in own_emails and s.email)]
    return out

@app.post("/api/suppliers")
def add_supplier(data: SupplierCreate, sme: Sme = Depends(get_current_sme),
                 db: Session = Depends(get_db)):
    cats = sorted(set(parse_categories(data.categories)))
    s = Supplier(sme_id=sme.id, name=data.name, email=data.email, phone=data.phone,
                 categories=",".join(cats), city=data.city, about=data.about)
    db.add(s); db.commit(); db.refresh(s)
    return supplier_dict(s)


@app.delete("/api/suppliers/{supplier_id}")
def archive_supplier(supplier_id: int, sme: Sme = Depends(get_current_sme),
                     db: Session = Depends(get_db)):
    """KOBİ'nin kendi tedarikçisini pasife alır (soft-delete/arşiv).

    Bağımsız dizin tedarikçileri bu uç noktadan değiştirilemez.
    """
    sup = db.query(Supplier).filter(Supplier.id == supplier_id,
                                     Supplier.sme_id == sme.id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    sup.is_active = False
    db.commit()
    return {"ok": True, "id": supplier_id, "archived": True}

# ---------- RFQ (KOBİ tarafı) ----------
@app.post("/api/rfqs")
def create_rfq(data: RfqCreate, sme: Sme = Depends(get_current_sme),
               db: Session = Depends(get_db)):
    category = data.category if data.category in CATEGORY_LABELS else "diger"
    if not data.items:
        raise HTTPException(status_code=400, detail="En az bir ürün ekleyin")
    delivery_city = " ".join((data.delivery_city or "").split())[:100] or None
    delivery_district = " ".join((data.delivery_district or "").split())[:100] or None
    rfq = Rfq(sme_id=sme.id, title=data.title, description=data.description,
              deadline=as_naive_utc(data.deadline), category=category,
              delivery_city=delivery_city, delivery_district=delivery_district,
              desired_delivery_date=data.desired_delivery_date,
              weight_price=data.weight_price, weight_payment=data.weight_payment,
              weight_delivery=data.weight_delivery, weight_shipping=data.weight_shipping)
    db.add(rfq); db.flush()
    for it in data.items:
        db.add(RfqItem(rfq_id=rfq.id, product_name=it.product_name,
                       quantity=it.quantity, unit=it.unit))
    db.commit(); db.refresh(rfq)
    record_product_event(db, "rfq_created", {
        "item_count": len(data.items),
        "used_paste": bool(data.used_paste),
        "from_hesapla": bool(data.from_hesapla),
    })
    return rfq_dict(rfq, db)


@app.post("/api/rfqs/parse-paste")
def parse_paste(data: ParsePasteIn, response: Response,
                sme: Sme = Depends(get_current_sme)):
    """Excel/Sheets/WhatsApp listesini sıfır-AI deterministik ayrıştırır."""
    response.headers["Cache-Control"] = "no-store"
    raw = data.raw_text or ""
    if len(raw) > 20000:
        raise HTTPException(status_code=422, detail="Yapıştırılan metin en fazla 20000 karakter olabilir")
    if not raw.strip():
        raise HTTPException(status_code=422, detail="Yapıştırılacak liste boş olamaz")
    result = parse_rfq_paste(raw, max_rows=50)
    if not result.get("items"):
        raise HTTPException(status_code=422, detail="Listede ayrıştırılabilir ürün satırı bulunamadı")
    return result

@app.get("/api/rfqs")
def list_rfqs(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfqs = db.query(Rfq).filter(Rfq.sme_id == sme.id).order_by(Rfq.created_at.desc()).all()
    return [rfq_dict(r, db) for r in rfqs]

@app.get("/api/rfqs/{rfq_id}")
def get_rfq(rfq_id: int, sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    return rfq_dict(rfq, db)

def _create_magic_links_for_suppliers(db: Session, rfq: Rfq, sme: Sme, suppliers: list) -> list:
    created = []
    for sup in suppliers:
        if not sup:
            continue
        if sup.sme_id not in (sme.id, None) or sup.is_active is False:
            continue
        if rfq.category not in parse_categories(sup.categories):
            raise HTTPException(
                status_code=400,
                detail=f"{sup.name} bu talep kategorisi ({CATEGORY_LABELS.get(rfq.category, rfq.category)}) için uygun değil.",
            )
        token = secrets.token_urlsafe(24)
        db.add(MagicLink(rfq_id=rfq.id, supplier_id=sup.id, token=token,
                         expires_at=utcnow() + timedelta(days=MAGIC_LINK_DAYS)))
        if sup.email:
            deadline_txt = _istanbul_text(rfq.deadline) if rfq.deadline else "Belirtilmedi"
            body = (f"{sme.company_name} sizi '{rfq.title}' talebine davet etti. "
                    f"Kategori: {CATEGORY_LABELS.get(rfq.category, rfq.category)}. "
                    f"Son teklif tarihi: {deadline_txt}.")
            add_notification(db, "supplier", sup.email, f"Yeni teklif talebi: {rfq.title}", body,
                             f"/teklif/{token}")
        created.append({"supplier_id": sup.id, "supplier_name": sup.name,
                        "supplier_email": sup.email, "supplier_phone": sup.phone,
                        "token": token, "url": f"/teklif/{token}",
                        "magic_url": absolute_url(f"/teklif/{token}"),
                        "email_sent": False})
    return created


def _send_invite_emails(rfq: Rfq, sme: Sme, created: list) -> None:
    for item in created:
        if item.get("supplier_email"):
            body = (f"{sme.company_name} sizi '{rfq.title}' talebine davet etti. "
                    f"Kategori: {CATEGORY_LABELS.get(rfq.category, rfq.category)}. "
                    f"Teklif vermek için bağlantıya tıklayın.")
            item["email_sent"] = send_notification_email(
                item["supplier_email"], f"Yeni teklif talebi: {rfq.title}", body, item["url"])


def _upsert_imported_supplier(db: Session, sme: Sme, row: dict, category: str):
    name = " ".join((row.get("name") or "").split())[:200]
    email = (row.get("email") or "").strip().lower()
    if not name:
        return None, "Firma adı boş."
    if not email or len(email) > 254 or not _EMAIL_RE.match(email):
        return None, "Geçerli bir e-posta adresi yok."
    phone = " ".join((row.get("phone") or "").replace("\n", " ").split())[:50]
    city = " ".join((row.get("city") or "").split())[:100]
    cats = _parse_import_categories(row.get("categories") or "", category)
    if name and not any(ord(ch) >= 32 for ch in name):
        return None, "Firma adı geçersiz."
    existing = db.query(Supplier).filter(Supplier.sme_id == sme.id,
                                          func.lower(Supplier.email) == email).first()
    if existing:
        if existing.is_active is False:
            return None, "Bu tedarikçi pasif durumda."
        existing.name = name or existing.name
        if phone:
            existing.phone = phone
        if city:
            existing.city = city
        existing.categories = ",".join(sorted(set(parse_categories(existing.categories)) | set(cats)))
        return existing, "updated"
    new_sup = Supplier(sme_id=sme.id, name=name, email=email, phone=phone or None,
                       city=city or None, categories=",".join(cats))
    db.add(new_sup)
    return new_sup, "new"


@app.post("/api/rfqs/{rfq_id}/suppliers/import")
async def import_suppliers(rfq_id: int, file: UploadFile = File(...),
                           sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    if rfq.status != "open":
        raise HTTPException(status_code=409, detail="Kapanmış talebe tedarikçi eklenemez.")
    raw = await file.read(MAX_SUPPLIER_IMPORT_BYTES + 1)
    rows = _parse_supplier_import(raw, file.filename or "")
    if not rows:
        raise HTTPException(status_code=400, detail="Dosyada tedarikçi satırı bulunamadı. Başlık satırından sonra en az bir firma olmalı.")
    errors = []
    seen = set()
    suppliers = []
    imported = updated = skipped = 0
    for row in rows:
        email = (row.get("email") or "").strip().lower()
        if email and email in seen:
            skipped += 1
            if len(errors) < 50:
                errors.append({"row": row.get("row"), "message": "Aynı e-posta bu dosyada birden fazla geçiyor."})
            continue
        if email:
            seen.add(email)
        sup, status = _upsert_imported_supplier(db, sme, row, rfq.category)
        if sup is None:
            skipped += 1
            if len(errors) < 50:
                errors.append({"row": row.get("row"), "message": status})
            continue
        suppliers.append(sup)
        if status == "new":
            imported += 1
        else:
            updated += 1
    db.flush()
    created = _create_magic_links_for_suppliers(db, rfq, sme, suppliers)
    db.commit()
    _send_invite_emails(rfq, sme, created)
    _v0261_mask_created_links(created, db, sme)
    record_product_event(db, "invite_sent", {"channel": "link", "supplier_count": len(created)})
    return {"ok": True, "total_rows": len(rows), "imported": imported, "updated": updated,
            "skipped": skipped, "errors": errors, "links": created,
            "email_enabled": bool(RESEND_API_KEY)}


@app.post("/api/rfqs/{rfq_id}/magic-links")
def create_magic_links(rfq_id: int, data: MagicLinkRequest,
                       sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    suppliers = []
    for sid in data.supplier_ids:
        sup = db.query(Supplier).filter(Supplier.id == sid).first()
        if not sup:
            continue
        suppliers.append(sup)
    created = _create_magic_links_for_suppliers(db, rfq, sme, suppliers)
    db.commit()
    _send_invite_emails(rfq, sme, created)
    _v0261_mask_created_links(created, db, sme)
    record_product_event(db, "invite_sent", {"channel": "link", "supplier_count": len(created)})
    return {"links": created, "email_enabled": bool(RESEND_API_KEY)}


@app.get("/api/rfqs/{rfq_id}/invitations")
def list_rfq_invitations(rfq_id: int, sme: Sme = Depends(get_current_sme),
                         db: Session = Depends(get_db)):
    """RFQ'ya bağlı tüm magic_link kayıtlarını davet/yanıt durumuyla listeler."""
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    links = db.query(MagicLink).filter(MagicLink.rfq_id == rfq.id).order_by(
        MagicLink.created_at.desc(), MagicLink.id.desc()).all()
    quotes = {q.supplier_id: q for q in db.query(Quote).filter(Quote.rfq_id == rfq.id).all()}
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    awarded_ids = _v0261_awarded_supplier_ids(db, sme.id)
    item_qty = {i.id: i.quantity for i in db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()}
    items = []
    for link in links:
        q = quotes.get(link.supplier_id)
        rejected = False
        quote_total = None
        if q:
            rejected = db.query(QuoteRejection).filter(QuoteRejection.quote_id == q.id).first() is not None
            qis = db.query(QuoteItem).filter(QuoteItem.quote_id == q.id).all()
            total = 0.0
            for qi in qis:
                if qi.rfq_item_id in item_qty:
                    total += float(qi.unit_price) * float(item_qty[qi.rfq_item_id])
            quote_total = round(total, 2)
        expires = bool(link.expires_at and link.expires_at < utcnow())
        if q and award and award.quote_id == q.id:
            status = "won"
        elif q and award and award.quote_id != q.id:
            status = "lost"
        elif q and rejected:
            status = "rejected"
        elif q:
            status = "quoted"
        elif expires:
            status = "expired"
        else:
            status = "pending"
        items.append({
            "link_id": link.id,
            "token": link.token,
            "url": f"/teklif/{link.token}",
            "magic_url": absolute_url(f"/teklif/{link.token}"),
            "supplier_id": link.supplier_id,
            "supplier_name": link.supplier.name if link.supplier else "Tedarikçi",
            "supplier_phone": ((link.supplier.phone or "") if (
                link.supplier and _v0261_contact_visible(link.supplier, sme, awarded_ids)) else ""),
            "supplier_email": ((link.supplier.email or "") if (
                link.supplier and _v0261_contact_visible(link.supplier, sme, awarded_ids)) else ""),
            "used": bool(link.used),
            "status": status,
            "expired": expires,
            "created_at": _iso_z(link.created_at),
            "expires_at": _iso_z(link.expires_at),
            "last_reminded_at": _iso_z(link.last_reminded_at),
            "reminder_count": int(link.reminder_count or 0),
            "quote_id": q.id if q else None,
            "quote_total": quote_total,
            "payment_terms_days": q.payment_terms_days if q else None,
            "can_remind": bool(not q and not expires and rfq.status == "open"),
            "can_manual": bool(q is None),
        })
    return {"rfq_id": rfq.id, "rfq_status": rfq.status, "invitations": items}


@app.post("/api/rfqs/{rfq_id}/magic-links/{link_id}/remind")
def remind_magic_link(rfq_id: int, link_id: int,
                      sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    """Teklif vermemiş tedarikçi için WhatsApp hatırlatma metnini hazırlar."""
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    link = db.query(MagicLink).filter(MagicLink.id == link_id,
                                       MagicLink.rfq_id == rfq.id).first()
    if not link:
        raise HTTPException(status_code=404, detail="Davet bulunamadı")
    if rfq.status != "open":
        raise HTTPException(status_code=409, detail="Kapanmış talep için hatırlatma gönderilemez")
    existing = db.query(Quote).filter(Quote.rfq_id == rfq.id,
                                       Quote.supplier_id == link.supplier_id).first()
    if existing:
        raise HTTPException(status_code=409, detail="Tedarikçi bu talebe zaten teklif verdi")
    link.last_reminded_at = utcnow()
    link.reminder_count = int(link.reminder_count or 0) + 1
    db.commit()
    record_product_event(db, "invite_sent", {"channel": "remind", "supplier_count": 1})
    supplier_name = link.supplier.name if link.supplier else "Tedarikçi"
    link_url = absolute_url(f"/teklif/{link.token}")
    message_text = (f"Merhaba {supplier_name}, {sme.company_name} olarak "
                    f"'{rfq.title}' talebimiz için teklifinizi bekliyoruz. "
                    f"Üyelik gerekmeden 1 dakikada fiyat girebilirsiniz: {link_url}")
    phone = _v023_whatsapp_phone(link.supplier.phone if link.supplier else "")
    wa_url = None
    if phone:
        wa_url = "https://wa.me/" + phone + "?text=" + urllib.parse.quote(message_text)
    last_iso = _iso_z(link.last_reminded_at)
    return {
        "link_id": link.id,
        "reminder_count": link.reminder_count,
        "last_reminded_at": last_iso,
        "whatsapp_share_url": wa_url,
        "message_text": message_text,
    }


@app.get("/api/rfqs/{rfq_id}/quotes")
def list_quotes(rfq_id: int, sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    items_by_id = {i.id: i for i in db.query(RfqItem).filter(RfqItem.rfq_id == rfq_id).all()}
    out = []
    for q in db.query(Quote).filter(Quote.rfq_id == rfq_id).all():
        qis = db.query(QuoteItem).filter(QuoteItem.quote_id == q.id).all()
        total = sum(qi.unit_price * items_by_id[qi.rfq_item_id].quantity
                    for qi in qis if qi.rfq_item_id in items_by_id)
        rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == q.id).first()
        out.append({"id": q.id,
                    "supplier": {"id": q.supplier.id, "name": q.supplier.name,
                                 "email": q.supplier.email or "", "phone": q.supplier.phone or ""},
                    "delivery_days": q.delivery_days, "payment_terms_days": q.payment_terms_days,
                    "payment_type": getattr(q, "payment_type", None) or "single_term",
                    "payment_schedule": _v0262_quote_schedule(q),
                    "shipping_included": q.shipping_included, "notes": q.notes,
                    "shipping_type": getattr(q, "shipping_type", None),
                    "shipping_cost_try": getattr(q, "shipping_cost_try", None),
                    "entered_by_sme": bool(q.entered_by_sme),
                    "entry_channel": q.entry_channel or "magic_link",
                    "entry_note": q.entry_note or "",
                    "entry_label": _manual_entry_label(q),
                    "valid_until": q.valid_until.isoformat() if q.valid_until else None,
                    "expired": bool(q.valid_until and q.valid_until < utcnow()),
                    "total": round(total, 2),
                    "items": [{"rfq_item_id": qi.rfq_item_id,
                               "unit_price": qi.unit_price,
                               "is_unavailable": bool(getattr(qi, "is_unavailable", False))}
                              for qi in qis],
                    "rejected": bool(rejection),
                    "rejection_reason": (rejection.reason or "") if rejection else "",
                    "created_at": q.created_at.isoformat()})
    return {"quotes": out}

@app.get("/api/rfqs/{rfq_id}/score")
def score_rfq(rfq_id: int, sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    rejected_ids = {row[0] for row in db.query(QuoteRejection.quote_id).filter(
        QuoteRejection.rfq_id == rfq_id).all()}
    quotes = [q for q in db.query(Quote).filter(Quote.rfq_id == rfq_id).all()
              if q.id not in rejected_ids]
    if not quotes:
        return {"scores": [], "message": "Değerlendirilecek aktif teklif yok"}
    items_by_id = {i.id: i for i in db.query(RfqItem).filter(RfqItem.rfq_id == rfq_id).all()}
    qdata = []
    for q in quotes:
        qis = db.query(QuoteItem).filter(QuoteItem.quote_id == q.id).all()
        total = sum(qi.unit_price * items_by_id[qi.rfq_item_id].quantity
                    for qi in qis if qi.rfq_item_id in items_by_id)
        qdata.append({"quote_id": q.id, "supplier_id": q.supplier.id,
                      "supplier_name": q.supplier.name, "total": round(total, 2),
                      "delivery_days": q.delivery_days, "payment_terms_days": q.payment_terms_days,
                      "payment_type": getattr(q, "payment_type", None) or "single_term",
                      "payment_schedule": _v0262_quote_schedule(q),
                      "shipping_included": q.shipping_included,
                      "shipping_type": getattr(q, "shipping_type", None),
                      "shipping_cost_try": getattr(q, "shipping_cost_try", None),
                      "valid_until": q.valid_until.isoformat() if q.valid_until else None,
                      "expired": bool(q.valid_until and q.valid_until < utcnow())})
    prices = [q["total"] for q in qdata]
    deliv = [q["delivery_days"] for q in qdata]
    pay = [q["payment_terms_days"] for q in qdata]
    ship = [1 if q["shipping_included"] else 0 for q in qdata]
    def n_low(v, arr):
        mn, mx = min(arr), max(arr)
        return 100.0 if mx == mn else (mx - v) / (mx - mn) * 100
    def n_high(v, arr):
        mn, mx = min(arr), max(arr)
        return 100.0 if mx == mn else (v - mn) / (mx - mn) * 100
    w_sum = (rfq.weight_price + rfq.weight_payment + rfq.weight_delivery + rfq.weight_shipping) or 1.0
    for i, q in enumerate(qdata):
        sp = n_low(q["total"], prices)
        sd = n_low(q["delivery_days"], deliv)
        sa = n_high(q["payment_terms_days"], pay)
        sn = n_high(ship[i], ship)
        final = (sp * rfq.weight_price + sa * rfq.weight_payment +
                 sd * rfq.weight_delivery + sn * rfq.weight_shipping) / w_sum
        q["score_price"] = round(sp, 1); q["score_payment"] = round(sa, 1)
        q["score_delivery"] = round(sd, 1); q["score_shipping"] = round(sn, 1)
        q["final_score"] = round(final, 1)
    qdata.sort(key=lambda x: x["final_score"], reverse=True)
    if qdata:
        qdata[0]["recommended"] = True
    return {"scores": qdata}

@app.post("/api/rfqs/{rfq_id}/award")
def award_rfq(rfq_id: int, data: AwardRequest, sme: Sme = Depends(get_current_sme),
              db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    q = db.query(Quote).filter(Quote.id == data.quote_id, Quote.rfq_id == rfq_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Teklif bulunamadı")
    if db.query(Award).filter(Award.rfq_id == rfq_id).first():
        raise HTTPException(status_code=409, detail="Bu talep için kazanan zaten seçildi")
    if db.query(QuoteRejection).filter(QuoteRejection.quote_id == q.id).first():
        raise HTTPException(status_code=409,
                            detail="Bu teklif reddedilmiş. Tedarikçi revize ettikten sonra onaylayabilirsiniz.")
    db.add(Award(rfq_id=rfq_id, quote_id=q.id))
    rfq.status = "awarded"
    notices = []
    seen = set()
    for quote in db.query(Quote).filter(Quote.rfq_id == rfq_id).all():
        email = (quote.supplier.email or "").strip()
        if not email or email.lower() in seen:
            continue
        seen.add(email.lower())
        if quote.id == q.id:
            title = "Tebrikler, teklifiniz seçildi"
            body = (f"{rfq.sme.company_name}, '{rfq.title}' talebinde sizin teklifinizi seçti. "
                    "Firma sizinle iletişime geçecektir.")
        else:
            title = "Teklif sonucu"
            body = (f"{rfq.sme.company_name}, '{rfq.title}' talebi için başka bir teklifi seçti. "
                    "İlginiz için teşekkür ederiz.")
        add_notification(db, "supplier", email, title, body, "/tedarikci")
        notices.append((email, title, body))
    db.commit()
    try:
        evals = _v023_evaluate_rfq_quotes(db, rfq, Decimal("4.00"))
        comparable_count = sum(1 for e in evals if e["eligible"])
    except Exception:
        comparable_count = 0
    used_cash_view = False
    if rfq.created_at:
        used_cash_view = db.query(ProductEvent).filter(
            ProductEvent.event_name == "cash_view_opened",
            ProductEvent.created_at >= rfq.created_at).first() is not None
    record_product_event(db, "awarded", {
        "comparable_count": comparable_count,
        "used_cash_view": bool(used_cash_view),
    })
    for email, title, body in notices:
        send_notification_email(email, title, body, "/tedarikci")
    return {"ok": True, "awarded_supplier": q.supplier.name, "quote_id": q.id}


@app.post("/api/rfqs/{rfq_id}/quotes/{quote_id}/reject")
def reject_quote(rfq_id: int, quote_id: int, data: RejectRequest,
                 sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.rfq_id == rfq_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Teklif bulunamadı")
    if db.query(Award).filter(Award.rfq_id == rfq_id).first():
        raise HTTPException(status_code=409, detail="Talep sonuçlandığı için teklif reddedilemez")
    reason = (data.reason or "").strip()
    if len(reason) > 1000:
        raise HTTPException(status_code=400, detail="Reddetme nedeni en fazla 1000 karakter olabilir")
    rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == quote_id).first()
    if not rejection:
        rejection = QuoteRejection(quote_id=quote_id, rfq_id=rfq_id, sme_id=sme.id,
                                   reason=reason or None)
        db.add(rejection)
    else:
        rejection.reason = reason or None
    link = db.query(MagicLink).filter(MagicLink.rfq_id == rfq_id,
                                      MagicLink.supplier_id == q.supplier_id).order_by(
                                          MagicLink.created_at.desc(), MagicLink.id.desc()).first()
    mail_target = None
    if link and link.supplier.email:
        title = "Teklifiniz reddedildi"
        body = f"{sme.company_name}, '{rfq.title}' talebi için teklifinizi reddetti."
        if reason:
            body += f" Neden: {reason}."
        body += " Teklifinizi gözden geçirip aynı linkten revize edebilirsiniz."
        add_notification(db, "supplier", link.supplier.email, title, body, f"/teklif/{link.token}")
        mail_target = (link.supplier.email, title, body, f"/teklif/{link.token}")
    db.commit()
    if mail_target:
        send_notification_email(*mail_target)
    return {"ok": True, "rejected": True}

# ---------- PUBLIC / MAGIC LINK ----------
@app.get("/api/public/magic/{token}")
def public_magic(token: str, db: Session = Depends(get_db)):
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.supplier is not None and link.supplier.is_active is False:
        raise HTTPException(status_code=403, detail="Bu tedarikçi hesabı geçici olarak pasife alındı.")
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    existing = db.query(Quote).filter(Quote.rfq_id == rfq.id,
                                       Quote.supplier_id == link.supplier_id).first()
    link_expired = bool(link.expires_at and link.expires_at < utcnow())
    # Teklif göndermiş tedarikçi, link süresi dolmuş olsa bile durum kartını
    # görebilir. Hiç teklif yoksa süresi dolmuş link eskisi gibi 410 döner.
    if link_expired and not existing:
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    existing_payload = None
    rejection = None
    existing_total = None
    if existing:
        qitems = db.query(QuoteItem).filter(QuoteItem.quote_id == existing.id).all()
        rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == existing.id).first()
        items_by_id = {i.id: i for i in items}
        total = 0.0
        for qi in qitems:
            if qi.rfq_item_id in items_by_id:
                total += float(qi.unit_price) * float(items_by_id[qi.rfq_item_id].quantity)
        existing_total = round(total, 2)
        try:
            _existing_schedule = _v0262_parse_schedule_json(
                getattr(existing, "payment_schedule_json", None))
        except ValueError:
            _existing_schedule = None
        existing_payload = {
            "delivery_days": existing.delivery_days,
            "payment_terms_days": existing.payment_terms_days,
            "payment_type": getattr(existing, "payment_type", None) or "single_term",
            "payment_schedule": _existing_schedule,
            "shipping_included": existing.shipping_included,
            "shipping_type": getattr(existing, "shipping_type", None),
            "shipping_cost_try": getattr(existing, "shipping_cost_try", None),
            "notes": existing.notes or "",
            "created_at": _iso_z(existing.created_at),
            "total": existing_total,
            "valid_until": _iso_z(existing.valid_until),
            "items": [{"rfq_item_id": qi.rfq_item_id, "unit_price": qi.unit_price,
                       "is_unavailable": bool(getattr(qi, "is_unavailable", False))}
                      for qi in qitems],
        }
    can_edit = (rfq.status == "open" and not link_expired
                and (rfq.deadline is None or rfq.deadline > utcnow()))
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    if award:
        public_status = ("awarded_winner" if existing and award.quote_id == existing.id
                         else "closed_other")
    elif existing:
        if rejection and not can_edit:
            public_status = "closed_other"
        elif rejection:
            public_status = "rejected_open"
        else:
            public_status = "submitted_pending"
    elif not can_edit:
        public_status = "closed_other"
    else:
        public_status = "open"
    buyer_email = (rfq.sme.email if (award and existing
                                     and award.quote_id == existing.id and rfq.sme) else None)
    return {"buyer_name": (rfq.sme.company_name if rfq.sme else ""),
            "buyer_email": buyer_email,
            "rfq": {"id": rfq.id, "title": rfq.title, "description": rfq.description,
                    "category": rfq.category,
                    "category_label": CATEGORY_LABELS.get(rfq.category, rfq.category),
                    "deadline": _iso_z(rfq.deadline),
                    "delivery_city": rfq.delivery_city,
                    "delivery_district": rfq.delivery_district,
                    "desired_delivery_date": (rfq.desired_delivery_date.isoformat()
                                              if rfq.desired_delivery_date else None),
                    "items": [{"id": i.id, "product_name": i.product_name,
                               "quantity": i.quantity, "unit": i.unit} for i in items]},
            "supplier": {"id": link.supplier.id, "name": link.supplier.name},
            "used": link.used, "can_edit": can_edit, "existing_quote": existing_payload,
            "rejected": bool(rejection),
            "rejection_reason": (rejection.reason or "") if rejection else "",
            "public_status": public_status}

@app.post("/api/public/magic/{token}/quote")
def submit_quote(token: str, data: QuoteInput, db: Session = Depends(get_db)):
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    if link.supplier is not None and link.supplier.is_active is False:
        raise HTTPException(status_code=403, detail="Bu tedarikçi hesabı geçici olarak pasife alındı.")
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    if rfq.status != "open":
        raise HTTPException(status_code=409, detail="Bu talep kapandığı için teklif güncellenemez.")
    if rfq.deadline and rfq.deadline < utcnow():
        raise HTTPException(status_code=409, detail="Teklif süresi dolduğu için teklif verilemez veya güncellenemez.")
    valid_until = as_naive_utc(data.valid_until)
    if valid_until and valid_until <= utcnow():
        raise HTTPException(status_code=400, detail="Teklifin geçerlilik tarihi gelecekte olmalıdır.")
    validated = []
    priced_count = 0
    total = Decimal("0")
    for it in data.items:
        rfq_item = db.query(RfqItem).filter(RfqItem.id == it.rfq_item_id,
                                             RfqItem.rfq_id == link.rfq_id).first()
        if not rfq_item:
            raise HTTPException(status_code=400, detail="Geçersiz ürün satırı")
        if bool(getattr(it, "is_unavailable", False)):
            validated.append({"rfq_item_id": it.rfq_item_id,
                              "price": Decimal("0.00"), "is_unavailable": True})
            continue
        if it.unit_price is None:
            raise HTTPException(status_code=422,
                                detail="Fiyat girilmeyen kalem için 'Bu ürün bende yok' seçin.")
        try:
            price = to_decimal(it.unit_price)
            if price < 0 or price > MAX_AMOUNT:
                raise ValueError("Birim fiyat negatif olamaz")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        price = price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total += price * to_decimal(rfq_item.quantity)
        priced_count += 1
        validated.append({"rfq_item_id": it.rfq_item_id,
                          "price": price, "is_unavailable": False})
    if priced_count == 0:
        raise HTTPException(status_code=422,
                            detail="En az bir ürün için fiyat girin.")
    total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if total > MAX_AMOUNT:
        raise HTTPException(status_code=422,
                            detail="Teklif toplamı geçerli aralık dışında")
    try:
        prep = _v0262_prepare_payment(total, data.payment_type,
                                      data.payment_terms_days, data.payment_schedule)
        shipping = _v0263_prepare_shipping(
            data.shipping_type, data.shipping_included, data.shipping_cost_try)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    existing = db.query(Quote).filter(Quote.rfq_id == link.rfq_id,
                                       Quote.supplier_id == link.supplier_id).first()
    if existing:
        had_rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == existing.id).first() is not None
        existing.delivery_days = data.delivery_days
        existing.payment_type = prep["payment_type"]
        existing.payment_terms_days = prep["payment_terms_days"]
        existing.payment_schedule_json = _v0262_schedule_to_json(prep["payment_schedule"])
        existing.shipping_included = shipping["shipping_included"]
        existing.shipping_type = shipping["shipping_type"]
        existing.shipping_cost_try = shipping["shipping_cost_try"]
        existing.notes = data.notes
        existing.valid_until = valid_until
        existing.entered_by_sme = False
        existing.entry_channel = "magic_link"
        existing.entry_note = None
        db.query(QuoteItem).filter(QuoteItem.quote_id == existing.id).delete()
        for it in validated:
            db.add(QuoteItem(quote_id=existing.id, rfq_item_id=it["rfq_item_id"],
                             unit_price=float(it["price"]),
                             is_unavailable=it["is_unavailable"]))
        db.query(QuoteRejection).filter(QuoteRejection.quote_id == existing.id).delete()
        link.used = True
        if had_rejection:
            title = "Reddedilen teklif revize edildi"
            body = (f"{link.supplier.name}, '{rfq.title}' talebine teklifini revize etti. "
                    f"Yeni toplam: {total:.2f} TL.")
        else:
            title = "Teklif güncellendi"
            body = (f"{link.supplier.name}, '{rfq.title}' talebine teklifini güncelledi. "
                    f"Yeni toplam: {total:.2f} TL.")
        if valid_until:
            body += f" Teklif geçerliliği: {_istanbul_text(valid_until, '%d.%m.%Y')}."
        target_link = f"/kobi#rfq-{rfq.id}-offers"
        add_notification(db, "sme", rfq.sme_id, title, body, target_link)
        db.commit()
        send_notification_email(rfq.sme.email, title, body, target_link)
        return {"ok": True, "quote_id": existing.id, "updated": True}
    first_quote = db.query(Quote).filter(Quote.rfq_id == link.rfq_id).count() == 0
    q = Quote(rfq_id=link.rfq_id, supplier_id=link.supplier_id,
              delivery_days=data.delivery_days, payment_terms_days=prep["payment_terms_days"],
              payment_type=prep["payment_type"],
              payment_schedule_json=_v0262_schedule_to_json(prep["payment_schedule"]),
              shipping_included=shipping["shipping_included"],
              shipping_type=shipping["shipping_type"],
              shipping_cost_try=shipping["shipping_cost_try"], notes=data.notes,
              valid_until=valid_until, entered_by_sme=False, entry_channel="magic_link")
    db.add(q); db.flush()
    for it in validated:
        db.add(QuoteItem(quote_id=q.id, rfq_item_id=it["rfq_item_id"],
                         unit_price=float(it["price"]),
                         is_unavailable=it["is_unavailable"]))
    link.used = True
    title = "Yeni teklif alındı"
    body = (f"{link.supplier.name}, '{rfq.title}' talebine teklif verdi. "
            f"Toplam: {total:.2f} TL, teslim: {data.delivery_days} gün, "
            f"ödeme: {_v0262_payment_label(prep['payment_type'], prep['payment_terms_days'], prep['payment_schedule'])}.")
    if valid_until:
        body += f" Teklif geçerliliği: {_istanbul_text(valid_until, '%d.%m.%Y')}."
    target_link = f"/kobi#rfq-{rfq.id}-offers"
    add_notification(db, "sme", rfq.sme_id, title, body, target_link)
    db.commit()
    send_notification_email(rfq.sme.email, title, body, target_link)
    if first_quote:
        age_minutes = 0
        if rfq.created_at:
            age_minutes = max(0, int((utcnow() - rfq.created_at).total_seconds() / 60))
        record_product_event(db, "quote_first", {
            "rfq_age_minutes": age_minutes,
            "entry_channel": "magic_link",
        })
    return {"ok": True, "quote_id": q.id, "updated": False}


@app.post("/api/rfqs/{rfq_id}/quotes/manual")
def create_manual_quote(rfq_id: int, data: ManualQuoteIn,
                        sme: Sme = Depends(get_current_sme),
                        db: Session = Depends(get_db)):
    """KOBİ'nin telefon/WhatsApp/e-posta/PDF'ten aldığı teklifi sisteme girmesi."""
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    channel = (data.entry_channel or "").strip()
    if channel not in MANUAL_ENTRY_CHANNELS:
        raise HTTPException(status_code=422, detail="Geçersiz teklif giriş kanalı")
    entry_note = (data.entry_note or "").strip()
    if len(entry_note) > 300:
        raise HTTPException(status_code=422, detail="Açıklama en fazla 300 karakter olabilir")
    terms = data.payment_term_days if data.payment_term_days is not None else data.payment_terms_days
    payment_type = str(data.payment_type or "single_term").strip().lower()
    if payment_type not in PAYMENT_TYPES:
        raise HTTPException(status_code=422, detail="Geçersiz ödeme tipi")
    if payment_type == "single_term":
        if terms is None:
            raise HTTPException(status_code=422, detail="Ödeme vadesi (gün) zorunludur")
        if isinstance(terms, bool) or not isinstance(terms, int) or terms < 0 or terms > 365:
            raise HTTPException(status_code=422, detail="Ödeme vadesi 0-365 gün arasında olmalıdır")
    if isinstance(data.delivery_days, bool) or data.delivery_days < 0 or data.delivery_days > 365:
        raise HTTPException(status_code=422, detail="Teslim süresi 0-365 gün arasında olmalıdır")
    try:
        legacy_shipping_cost = to_decimal(data.shipping_cost if data.shipping_cost is not None else "0.00")
        if legacy_shipping_cost < 0 or legacy_shipping_cost > MAX_AMOUNT:
            raise ValueError("Nakliye tutarı geçerli aralık dışında")
        shipping_cost_raw = (data.shipping_cost_try if data.shipping_cost_try is not None
                             else data.shipping_cost)
        shipping = _v0263_prepare_shipping(
            data.shipping_type, data.shipping_included, shipping_cost_raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc) or "Geçersiz nakliye tutarı")
    if shipping["shipping_type"] == "excluded_priced" and shipping["shipping_cost_try"] > 0:
        shipping_suffix = " (Nakliye hariç: " + _v023_fmt_money(shipping["shipping_cost_try"]) + " TL)"
        if entry_note:
            base_limit = max(0, 300 - len(shipping_suffix))
            entry_note = entry_note[:base_limit].rstrip() + shipping_suffix
        else:
            entry_note = shipping_suffix.strip()
    valid_until = as_naive_utc(data.valid_until)
    if valid_until and valid_until <= utcnow():
        raise HTTPException(status_code=422, detail="Teklifin geçerlilik tarihi gelecekte olmalıdır")

    supplier = None
    if data.supplier_id is not None:
        supplier = db.query(Supplier).filter(Supplier.id == data.supplier_id).first()
        if (not supplier or supplier.is_active is False
                or supplier.sme_id not in (sme.id, None)):
            raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    else:
        name = " ".join((data.supplier_name or "").split())
        if len(name) < 2 or len(name) > 120:
            raise HTTPException(status_code=422, detail="Tedarikçi adı 2-120 karakter olmalıdır")
        supplier = db.query(Supplier).filter(
            Supplier.sme_id == sme.id,
            func.lower(Supplier.name) == name.lower()).first()
        if not supplier:
            phone = " ".join((data.supplier_phone or "").split())[:50] or None
            supplier = Supplier(sme_id=sme.id, name=name, phone=phone,
                                categories=rfq.category)
            db.add(supplier)
            db.flush()
    if not data.items:
        raise HTTPException(status_code=422, detail="En az bir fiyat satırı girin")
    existing = db.query(Quote).filter(Quote.rfq_id == rfq.id,
                                       Quote.supplier_id == supplier.id).first()
    if existing:
        raise HTTPException(status_code=409,
                            detail="Bu tedarikçi için teklif zaten var. Mevcut teklifi güncelleyin.")
    rfq_items = {i.id: i for i in db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()}
    seen_ids = set()
    validated = []
    total = Decimal("0")
    for it in data.items:
        if it.rfq_item_id in seen_ids:
            raise HTTPException(status_code=422, detail="Aynı ürün satırı birden fazla girildi")
        seen_ids.add(it.rfq_item_id)
        item = rfq_items.get(it.rfq_item_id)
        if not item:
            raise HTTPException(status_code=422, detail="Geçersiz ürün satırı")
        if bool(getattr(it, "is_unavailable", False)):
            validated.append((it.rfq_item_id, Decimal("0.00"), True))
            continue
        if it.unit_price is None:
            raise HTTPException(status_code=422,
                                detail="Fiyat girilmeyen kalem için 'Bu ürün bende yok' seçin.")
        try:
            price = to_decimal(it.unit_price)
        except ValueError:
            raise HTTPException(status_code=422, detail="Geçersiz birim fiyat")
        if price <= 0 or price > MAX_AMOUNT:
            raise HTTPException(status_code=422, detail="Birim fiyat sıfırdan büyük olmalıdır")
        price = price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total += price * to_decimal(item.quantity)
        validated.append((it.rfq_item_id, price, False))
    if not any(not unavailable for _, _, unavailable in validated):
        raise HTTPException(status_code=422, detail="En az bir ürün için fiyat girin.")
    if total > MAX_AMOUNT:
        raise HTTPException(status_code=422, detail="Teklif toplamı geçerli aralık dışında")
    try:
        prep = _v0262_prepare_payment(total, payment_type, terms, data.payment_schedule)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    had_quotes = db.query(Quote).filter(Quote.rfq_id == rfq.id).count()
    q = Quote(rfq_id=rfq.id, supplier_id=supplier.id,
              delivery_days=int(data.delivery_days),
              payment_terms_days=prep["payment_terms_days"],
              payment_type=prep["payment_type"],
              payment_schedule_json=_v0262_schedule_to_json(prep["payment_schedule"]),
              shipping_included=shipping["shipping_included"],
              shipping_type=shipping["shipping_type"],
              shipping_cost_try=shipping["shipping_cost_try"],
              notes=(entry_note or None), valid_until=valid_until,
              entered_by_sme=True, entry_channel=channel,
              entry_note=entry_note or None)
    db.add(q)
    db.flush()
    for rfq_item_id, price, unavailable in validated:
        db.add(QuoteItem(quote_id=q.id, rfq_item_id=rfq_item_id,
                         unit_price=float(price), is_unavailable=unavailable))
    db.commit()
    db.refresh(q)
    if had_quotes == 0:
        age_minutes = 0
        if rfq.created_at:
            age_minutes = max(0, int((utcnow() - rfq.created_at).total_seconds() / 60))
        record_product_event(db, "quote_first", {
            "rfq_age_minutes": age_minutes,
            "entry_channel": channel,
        })
    return {
        "ok": True,
        "quote_id": q.id,
        "supplier_id": supplier.id,
        "supplier_name": supplier.name,
        "entered_by_sme": True,
        "entry_channel": channel,
        "entry_label": _manual_entry_label(q),
        "total": f"{(total.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)):.2f}",
    }


@app.post("/api/rfqs/{rfq_id}/quick-invite")
def quick_invite(rfq_id: int, data: QuickInviteIn,
                 sme: Sme = Depends(get_current_sme),
                 db: Session = Depends(get_db)):
    """Rehber dışı tedarikçi için ad + opsiyonel telefondan hızlı magic link üretir."""
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    if rfq.status != "open" or (rfq.deadline and rfq.deadline < utcnow()):
        raise HTTPException(
            status_code=400,
            detail="Kapalı, onaylanmış veya süresi dolmuş talebe hızlı davet oluşturulamaz.",
        )
    name = " ".join((data.supplier_name or "").split())
    if len(name) < 2 or len(name) > 120:
        raise HTTPException(status_code=422, detail="Tedarikçi adı 2-120 karakter olmalıdır.")
    phone_raw = " ".join((data.phone or "").split())[:50] or None
    email = (data.email or "").strip().lower() or None
    if email and (len(email) > 254 or not _EMAIL_RE.match(email)):
        raise HTTPException(status_code=422, detail="Geçerli bir e-posta adresi girin.")

    own_suppliers = db.query(Supplier).filter(
        Supplier.sme_id == sme.id, Supplier.is_active.isnot(False)).all()
    norm_name = lambda value: " ".join((value or "").split()).casefold()
    supplier = next((s for s in own_suppliers if norm_name(s.name) == norm_name(name)), None)
    incoming_phone_norm = _v023_whatsapp_phone(phone_raw) if phone_raw else None
    if supplier is None and incoming_phone_norm:
        supplier = next(
            (s for s in own_suppliers
             if _v023_whatsapp_phone(s.phone) == incoming_phone_norm),
            None,
        )
    created_new_supplier = False
    if supplier is None:
        supplier = Supplier(sme_id=sme.id, name=name, phone=phone_raw, email=email,
                            categories=rfq.category)
        db.add(supplier)
        db.flush()
        created_new_supplier = True
    else:
        if not (supplier.phone or "").strip() and phone_raw:
            supplier.phone = phone_raw
        if not (supplier.email or "").strip() and email:
            supplier.email = email

    now = utcnow()
    link = db.query(MagicLink).filter(
        MagicLink.rfq_id == rfq.id,
        MagicLink.supplier_id == supplier.id,
        MagicLink.expires_at > now,
    ).order_by(MagicLink.created_at.desc(), MagicLink.id.desc()).first()
    already_invited = link is not None
    if link is None:
        link = MagicLink(rfq_id=rfq.id, supplier_id=supplier.id,
                         token=secrets.token_urlsafe(24),
                         expires_at=now + timedelta(days=MAGIC_LINK_DAYS))
        db.add(link)
    db.commit()
    db.refresh(link)
    db.refresh(supplier)
    if not already_invited:
        record_product_event(db, "invite_sent", {"channel": "link", "supplier_count": 1})

    magic_url = absolute_url("/teklif/" + link.token)
    message_text = (
        f"Merhaba {supplier.name}, {sme.company_name} olarak '{rfq.title}' talebimiz için "
        f"teklifinizi bekliyoruz. Üyelik gerekmeden 1 dakikada fiyat girebilirsiniz: {magic_url}"
    )
    wa_phone = _v023_whatsapp_phone(supplier.phone or phone_raw or "")
    wa_url = None
    if wa_phone:
        wa_url = "https://wa.me/" + wa_phone + "?text=" + urllib.parse.quote(message_text)
    return {
        "supplier_id": supplier.id,
        "supplier_name": supplier.name,
        "link_id": link.id,
        "magic_url": magic_url,
        "whatsapp_share_url": wa_url,
        "message_text": message_text,
        "already_invited": already_invited,
        "created_new_supplier": created_new_supplier,
    }

# ---------- SUPPLIER PORTAL AUTH & PANEL ----------
@app.post("/api/supplier/register")
def supplier_register(data: SupplierAuth, db: Session = Depends(get_db)):
    email = str(data.email)
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    if sups and any(s.password_hash for s in sups):
        raise HTTPException(status_code=409,
                            detail="Bu e-posta ile tedarikçi hesabı zaten oluşturulmuş. Giriş yapın.")
    validate_password(data.password)
    hp = hash_password(data.password)
    provided_cats = sorted({c for c in (data.categories or []) if c in CATEGORY_LABELS})
    if sups:
        # KOBİ tarafından listeye eklenmiş tedarikçi ilk kez şifre belirliyor.
        for s in sups:
            s.password_hash = hp
        directory_row = db.query(Supplier).filter(Supplier.email == email,
                                                  Supplier.sme_id.is_(None)).first()
        requested_name = (data.company_name or "").strip()
        if not directory_row and requested_name:
            cats = provided_cats or sorted({c for s in sups for c in parse_categories(s.categories)})
            if not cats:
                raise HTTPException(status_code=400, detail="Dizinde yer almak için en az bir kategori seçin.")
            phone = data.phone or next((s.phone for s in sups if s.phone), None)
            directory_row = Supplier(sme_id=None, name=requested_name, email=email,
                                     phone=phone, categories=",".join(cats), password_hash=hp,
                                     city=data.city, about=data.about)
            db.add(directory_row)
        elif directory_row and provided_cats:
            directory_row.categories = ",".join(provided_cats)
        db.commit()
        return {"token": create_supplier_token(email, db), "email": email,
                "name": directory_row.name if directory_row else sups[0].name,
                "directory": bool(directory_row)}
    # Bağımsız tedarikçi: KOBİ listesine eklenmeden kendi hesabını açar ve dizine girer.
    if not data.company_name or not data.company_name.strip():
        raise HTTPException(status_code=400, detail="Bağımsız kayıt için firma adı gerekli.")
    if not provided_cats:
        raise HTTPException(status_code=400, detail="En az bir kategori seçin.")
    s = Supplier(sme_id=None, name=data.company_name.strip(), email=email,
                 phone=data.phone, categories=",".join(provided_cats), password_hash=hp,
                 city=data.city, about=data.about)
    db.add(s); db.commit(); db.refresh(s)
    return {"token": create_supplier_token(email, db), "email": email, "name": s.name,
            "directory": True}

@app.post("/api/supplier/login")
def supplier_login(data: SupplierAuth, db: Session = Depends(get_db)):
    email = str(data.email)
    if _login_blocked("supplier", email):
        raise HTTPException(status_code=429, detail="Çok fazla hatalı deneme. Lütfen birkaç dakika sonra tekrar deneyin.")
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    if sups:
        ok = any(verify_password(data.password, s.password_hash) for s in sups)
    else:
        verify_password(data.password, _admin_dummy_hash())
        ok = False
    if not sups or not ok:
        _login_failed("supplier", email)
        raise HTTPException(status_code=401, detail="E-posta veya şifre hatalı.")
    if not any(s.is_active is not False for s in sups):
        raise HTTPException(status_code=403, detail="Tedarikçi hesabınız yönetici tarafından geçici olarak pasife alındı.")
    _login_succeeded("supplier", email)
    return {"token": create_supplier_token(email, db), "email": email, "name": sups[0].name}

@app.post("/api/supplier/logout")
def logout_supplier(email: str = Depends(get_current_supplier_email), db: Session = Depends(get_db)):
    _bump_session_version(db, "supplier", email)
    db.commit()
    return {"ok": True}


@app.post("/api/supplier/change-password")
def change_supplier_password(data: PasswordChangeInput,
                             email: str = Depends(get_current_supplier_email),
                             db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    if not sups or not any(verify_password(data.current_password, s.password_hash) for s in sups):
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
    if data.current_password == data.new_password:
        raise HTTPException(status_code=400, detail="Yeni şifre mevcut şifreyle aynı olamaz.")
    validate_password(data.new_password)
    hp = hash_password(data.new_password)
    for s in sups:
        s.password_hash = hp
    _bump_session_version(db, "supplier", email)
    db.query(PasswordResetToken).filter(PasswordResetToken.email == email,
                                        PasswordResetToken.role == "supplier",
                                        PasswordResetToken.used == False).update({"used": True})
    db.commit()
    return {"ok": True, "token": create_supplier_token(email, db)}


@app.post("/api/supplier/notifications/push/subscribe")
def subscribe_supplier_push(data: PushSubscriptionInput,
                            email: str = Depends(get_current_supplier_email),
                            db: Session = Depends(get_db)):
    _save_push_subscription(db, "supplier", email, data)
    return {"ok": True}


@app.post("/api/supplier/notifications/push/unsubscribe")
def unsubscribe_supplier_push(data: PushUnsubscribeInput,
                              email: str = Depends(get_current_supplier_email),
                              db: Session = Depends(get_db)):
    _delete_push_subscription(db, "supplier", email, data.endpoint)
    return {"ok": True}

@app.get("/api/supplier/panel")
def supplier_panel(email: str = Depends(get_current_supplier_email),
                   db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    sup_ids = [s.id for s in sups]
    if not sup_ids:
        return {"name": email, "incoming": [], "my_quotes": [],
                "categories": [], "all_categories": CATEGORY_OPTIONS}
    cats = sorted({c for s in sups for c in parse_categories(s.categories)})

    # Gelen talepler (MagicLink) — yalnızca tedarikçinin kategorileriyle eşleşenler
    links = db.query(MagicLink).filter(MagicLink.supplier_id.in_(sup_ids)).order_by(MagicLink.created_at.desc()).all()
    incoming = []
    for l in links:
        rfq = db.query(Rfq).filter(Rfq.id == l.rfq_id).first()
        if rfq.category not in cats:
            continue
        sme = db.query(Sme).filter(Sme.id == rfq.sme_id).first()
        q = db.query(Quote).filter(Quote.rfq_id == rfq.id, Quote.supplier_id == l.supplier_id).first()
        rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == q.id).first() if q else None
        unread_msgs = db.query(Message).filter(Message.rfq_id == rfq.id,
                                               Message.supplier_id == l.supplier_id,
                                               Message.sender == "sme",
                                               Message.read_by_supplier == False).count()
        last_msg = db.query(Message).filter(Message.rfq_id == rfq.id,
                                            Message.supplier_id == l.supplier_id).order_by(
                                                Message.created_at.desc(), Message.id.desc()).first()
        incoming.append({
            "token": l.token,
            "rfq_id": rfq.id,
            "rfq_title": rfq.title,
            "sme_name": sme.company_name,
            "category": rfq.category,
            "category_label": CATEGORY_LABELS.get(rfq.category, rfq.category),
            "status": "rejected" if rejection else ("quoted" if q else ("expired" if l.expires_at < utcnow() else "pending")),
            "rejection_reason": (rejection.reason or "") if rejection else "",
            "can_edit": rfq.status == "open" and (rfq.deadline is None or rfq.deadline > utcnow()),
            "created_at": l.created_at.isoformat(),
            "url": f"/teklif/{l.token}",
            "magic_url": absolute_url(f"/teklif/{l.token}"),
            "unread_messages": unread_msgs,
            "last_message": message_preview(last_msg.body, 100) if last_msg else "",
        })

    # Verdiğim teklifler
    quotes = db.query(Quote).filter(Quote.supplier_id.in_(sup_ids)).order_by(Quote.created_at.desc()).all()
    my_quotes = []
    for q in quotes:
        rfq = db.query(Rfq).filter(Rfq.id == q.rfq_id).first()
        sme = db.query(Sme).filter(Sme.id == rfq.sme_id).first()
        items_by_id = {i.id: i for i in db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()}
        qis = db.query(QuoteItem).filter(QuoteItem.quote_id == q.id).all()
        total = sum(qi.unit_price * items_by_id[qi.rfq_item_id].quantity
                    for qi in qis if qi.rfq_item_id in items_by_id)
        award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
        is_winner = bool(award and award.quote_id == q.id)
        rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == q.id).first()
        my_quotes.append({
            "rfq_title": rfq.title,
            "sme_name": sme.company_name,
            "buyer_email": sme.email if is_winner else None,
            "total": round(total, 2),
            "delivery_days": q.delivery_days,
            "payment_terms_days": q.payment_terms_days,
            "valid_until": q.valid_until.isoformat() if q.valid_until else None,
            "status": "won" if is_winner else ("lost" if rfq.status == "awarded" else ("rejected" if rejection else "pending")),
            "rejection_reason": (rejection.reason or "") if rejection else "",
        })

    profile_row = next((s for s in sups if s.sme_id is None), sups[0])
    display_name = profile_row.name
    stats = rating_stats_for_email(db, email)
    return {"name": display_name, "incoming": incoming, "my_quotes": my_quotes,
            "categories": cats, "all_categories": CATEGORY_OPTIONS,
            "unread_messages": sum(i["unread_messages"] for i in incoming),
            "rating_avg": stats["rating_avg"], "rating_count": stats["rating_count"],
            "profile": {"name": profile_row.name, "phone": profile_row.phone or "",
                        "city": profile_row.city or "", "about": profile_row.about or ""}}


@app.post("/api/supplier/profile")
def update_supplier_profile(data: SupplierProfileUpdate,
                            email: str = Depends(get_current_supplier_email),
                            db: Session = Depends(get_db)):
    """Tedarikçinin kendi firma adı, telefon, şehir ve tanıtımını güncellemesi."""
    name = " ".join((data.name or "").split())
    if len(name) < 2 or len(name) > 200:
        raise HTTPException(status_code=422, detail="Firma adı 2-200 karakter olmalıdır.")
    phone = " ".join((data.phone or "").split())[:50] or None
    city = " ".join((data.city or "").split())[:100] or None
    about = (data.about or "").strip()
    if len(about) > 2000:
        raise HTTPException(status_code=422, detail="Kısa tanıtım en fazla 2000 karakter olabilir.")
    rows = db.query(Supplier).filter(Supplier.email == email).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Tedarikçi hesabı bulunamadı.")
    for row in rows:
        row.name = name
        row.phone = phone
        row.city = city
        row.about = about or None
    db.commit()
    return {"ok": True, "profile": {"name": name, "phone": phone or "",
                                    "city": city or "", "about": about}}


@app.post("/api/supplier/categories")
def set_supplier_categories(data: SupplierCategories,
                            email: str = Depends(get_current_supplier_email),
                            db: Session = Depends(get_db)):
    valid = [c for c in data.categories if c in CATEGORY_LABELS]
    if not valid:
        raise HTTPException(status_code=400, detail="En az bir kategori seçin")
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    if not sups:
        raise HTTPException(status_code=404, detail="Tedarikçi kaydı bulunamadı")
    joined = ",".join(sorted(set(valid)))
    for s in sups:
        s.categories = joined
    db.commit()
    return {"categories": sorted(set(valid))}



# ---------- PLATFORM İÇİ MESAJLAŞMA ----------
@app.post("/api/rfqs/{rfq_id}/messages")
def send_sme_message(rfq_id: int, supplier_id: int, data: MessageInput,
                     sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    link = db.query(MagicLink).filter(MagicLink.rfq_id == rfq_id,
                                      MagicLink.supplier_id == supplier_id).order_by(
                                          MagicLink.created_at.desc(), MagicLink.id.desc()).first()
    if not link:
        raise HTTPException(status_code=404, detail="Bu tedarikçi bu talebe henüz davet edilmemiş")
    body = (data.body or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Mesaj boş olamaz")
    if len(body) > 4000:
        raise HTTPException(status_code=400, detail="Mesaj en fazla 4000 karakter olabilir")
    m = Message(rfq_id=rfq_id, supplier_id=supplier_id, sender="sme", body=body,
                read_by_sme=True, read_by_supplier=False)
    db.add(m)
    if link.supplier.email:
        add_notification(db, "supplier", link.supplier.email,
                         f"Yeni mesaj: {rfq.title}",
                         f"{sme.company_name}: {message_preview(body)}",
                         f"/teklif/{link.token}#messages")
    db.commit(); db.refresh(m)
    if link.supplier.email:
        mail_title = f"Yeni mesaj: {rfq.title}"
        mail_body = (f"{sme.company_name}, '{rfq.title}' talebi hakkında size mesaj gönderdi. "
                     "Mesajı görüntülemek ve yanıtlamak için TeklifOfisi panelini açın.")
        send_notification_email(link.supplier.email, mail_title, mail_body,
                                f"/teklif/{link.token}#messages")
    return {"ok": True, "message": message_dict(m)}


@app.get("/api/rfqs/{rfq_id}/messages")
def list_sme_messages(rfq_id: int, supplier_id: int,
                      sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    link = db.query(MagicLink).filter(MagicLink.rfq_id == rfq_id,
                                      MagicLink.supplier_id == supplier_id).first()
    if not link:
        raise HTTPException(status_code=404, detail="Bu tedarikçi bu talebe henüz davet edilmemiş")
    rows = db.query(Message).filter(Message.rfq_id == rfq_id,
                                    Message.supplier_id == supplier_id).order_by(
                                        Message.created_at.asc(), Message.id.asc()).all()
    changed = False
    for m in rows:
        if m.sender == "supplier" and not m.read_by_sme:
            m.read_by_sme = True
            changed = True
    if changed:
        db.commit()
    return {"supplier": {"id": link.supplier.id, "name": link.supplier.name},
            "messages": [message_dict(m) for m in rows]}


@app.get("/api/rfqs/{rfq_id}/conversations")
def list_sme_conversations(rfq_id: int, sme: Sme = Depends(get_current_sme),
                           db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    links = db.query(MagicLink).filter(MagicLink.rfq_id == rfq_id).order_by(
        MagicLink.created_at.desc(), MagicLink.id.desc()).all()
    latest = {}
    for link in links:
        if link.supplier_id not in latest:
            latest[link.supplier_id] = link
    out = []
    for sid, link in latest.items():
        last = db.query(Message).filter(Message.rfq_id == rfq_id,
                                        Message.supplier_id == sid).order_by(
                                            Message.created_at.desc(), Message.id.desc()).first()
        unread = db.query(Message).filter(Message.rfq_id == rfq_id,
                                          Message.supplier_id == sid,
                                          Message.sender == "supplier",
                                          Message.read_by_sme == False).count()
        out.append({"supplier_id": sid, "supplier_name": link.supplier.name,
                    "supplier_email": link.supplier.email,
                    "last_message": message_preview(last.body) if last else "",
                    "last_message_at": last.created_at.isoformat() if last else None,
                    "last_sender": last.sender if last else None,
                    "unread": unread})
    out.sort(key=lambda x: x["last_message_at"] or "", reverse=True)
    return out


@app.get("/api/public/magic/{token}/messages")
def public_messages(token: str, db: Session = Depends(get_db)):
    link = get_magic_link_or_error(db, token)
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    rows = db.query(Message).filter(Message.rfq_id == link.rfq_id,
                                    Message.supplier_id == link.supplier_id).order_by(
                                        Message.created_at.asc(), Message.id.asc()).all()
    changed = False
    for m in rows:
        if m.sender == "sme" and not m.read_by_supplier:
            m.read_by_supplier = True
            changed = True
    if changed:
        db.commit()
    return {"rfq_title": rfq.title, "supplier_name": link.supplier.name,
            "messages": [message_dict(m) for m in rows]}


@app.post("/api/public/magic/{token}/messages")
def public_send_message(token: str, data: MessageInput, db: Session = Depends(get_db)):
    link = get_magic_link_or_error(db, token)
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    body = (data.body or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Mesaj boş olamaz")
    if len(body) > 4000:
        raise HTTPException(status_code=400, detail="Mesaj en fazla 4000 karakter olabilir")
    m = Message(rfq_id=rfq.id, supplier_id=link.supplier_id, sender="supplier", body=body,
                read_by_sme=False, read_by_supplier=True)
    db.add(m)
    target_link = f"/kobi#rfq-{rfq.id}-messages-{link.supplier_id}"
    add_notification(db, "sme", rfq.sme_id, f"{link.supplier.name} mesaj gönderdi",
                     f"{rfq.title}: {message_preview(body)}", target_link)
    db.commit(); db.refresh(m)
    mail_title = "Teklif talebinizde yeni mesaj var"
    mail_body = (f"{link.supplier.name}, '{rfq.title}' talebi hakkında size mesaj gönderdi. "
                 "Mesajı görüntülemek ve yanıtlamak için KOBİ panelinizi açın.")
    send_notification_email(rfq.sme.email, mail_title, mail_body, target_link)
    return {"ok": True, "message": message_dict(m)}

# ---------- BİLDİRİMLER ----------
@app.get("/api/notifications")
def list_sme_notifications(limit: int = 30, sme: Sme = Depends(get_current_sme),
                           db: Session = Depends(get_db)):
    return notifications_payload(db, "sme", sme.id, limit)


@app.post("/api/notifications/read-all")
def read_all_sme_notifications(sme: Sme = Depends(get_current_sme),
                               db: Session = Depends(get_db)):
    rows = db.query(Notification).filter(Notification.audience == "sme",
                                         Notification.user_key == str(sme.id),
                                         Notification.read == False).all()
    for n in rows:
        n.read = True
    db.commit()
    return {"ok": True, "updated": len(rows)}


@app.post("/api/notifications/{notif_id}/read")
def read_sme_notification(notif_id: int, sme: Sme = Depends(get_current_sme),
                          db: Session = Depends(get_db)):
    n = db.query(Notification).filter(Notification.id == notif_id,
                                      Notification.audience == "sme",
                                      Notification.user_key == str(sme.id)).first()
    if not n:
        raise HTTPException(status_code=404, detail="Bildirim bulunamadı")
    n.read = True
    db.commit()
    return {"ok": True}


@app.get("/api/supplier/notifications")
def list_supplier_notifications(limit: int = 30,
                                email: str = Depends(get_current_supplier_email),
                                db: Session = Depends(get_db)):
    return notifications_payload(db, "supplier", email, limit)


@app.post("/api/supplier/notifications/read-all")
def read_all_supplier_notifications(email: str = Depends(get_current_supplier_email),
                                    db: Session = Depends(get_db)):
    rows = db.query(Notification).filter(Notification.audience == "supplier",
                                         Notification.user_key == email,
                                         Notification.read == False).all()
    for n in rows:
        n.read = True
    db.commit()
    return {"ok": True, "updated": len(rows)}


@app.post("/api/supplier/notifications/{notif_id}/read")
def read_supplier_notification(notif_id: int,
                               email: str = Depends(get_current_supplier_email),
                               db: Session = Depends(get_db)):
    n = db.query(Notification).filter(Notification.id == notif_id,
                                      Notification.audience == "supplier",
                                      Notification.user_key == email).first()
    if not n:
        raise HTTPException(status_code=404, detail="Bildirim bulunamadı")
    n.read = True
    db.commit()
    return {"ok": True}


# ---------- TEDARİKÇİ DİZİNİ ----------
@app.get("/api/directory")
def supplier_directory(q: Optional[str] = None, category: Optional[str] = None,
                       sme: Sme = Depends(get_current_sme),
                       db: Session = Depends(get_db)):
    query = db.query(Supplier).filter(
        Supplier.sme_id.is_(None), Supplier.is_test.isnot(True))
    if category and category in CATEGORY_LABELS:
        query = query.filter(Supplier.categories.like("%" + category + "%"))
    rows = [s for s in query.order_by(Supplier.name.asc()).limit(200).all() if s.is_active is not False]
    needle = (q or "").strip().lower()
    if needle:
        filtered = []
        for s in rows:
            haystack = " ".join([s.name or "", s.city or "", s.about or "", s.categories or ""]).lower()
            if needle in haystack:
                filtered.append(s)
        rows = filtered
    awarded_ids = _v0261_awarded_supplier_ids(db, sme.id)
    out = []
    for s in rows:
        item = _v0261_supplier_for_sme(s, sme, awarded_ids)
        item.update(rating_stats_for_email(db, s.email))
        out.append(item)
    return out


@app.get("/api/directory/{supplier_id}")
def supplier_directory_detail(supplier_id: int,
                              sme: Sme = Depends(get_current_sme),
                              db: Session = Depends(get_db)):
    """Dizin detayı: iletişim yalnızca kendi rehberi veya Award ile açılır."""
    sup = db.query(Supplier).filter(
        Supplier.id == supplier_id,
        Supplier.sme_id.is_(None),
        Supplier.is_test.isnot(True),
    ).first()
    if not sup or sup.is_active is False:
        raise HTTPException(status_code=404, detail="Tedarikçi bulunamadı")
    awarded_ids = _v0261_awarded_supplier_ids(db, sme.id)
    item = _v0261_supplier_for_sme(sup, sme, awarded_ids)
    item.update(rating_stats_for_email(db, sup.email))
    return item


# ---------- RFQ KOPYALAMA + DEĞERLENDİRME ----------
@app.post("/api/rfqs/{rfq_id}/duplicate")
def duplicate_rfq(rfq_id: int, sme: Sme = Depends(get_current_sme),
                  db: Session = Depends(get_db)):
    source = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not source:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    new_title = source.title.replace(" (Kopya)", "") + " (Kopya)"
    new_rfq = Rfq(sme_id=sme.id, title=new_title, description=source.description,
                  category=source.category, deadline=None, status="open",
                  delivery_city=source.delivery_city,
                  delivery_district=source.delivery_district,
                  desired_delivery_date=source.desired_delivery_date,
                  weight_price=source.weight_price, weight_payment=source.weight_payment,
                  weight_delivery=source.weight_delivery, weight_shipping=source.weight_shipping)
    db.add(new_rfq); db.flush()
    for item in db.query(RfqItem).filter(RfqItem.rfq_id == source.id).all():
        db.add(RfqItem(rfq_id=new_rfq.id, product_name=item.product_name,
                       quantity=item.quantity, unit=item.unit))
    db.commit(); db.refresh(new_rfq)
    return rfq_dict(new_rfq, db)


@app.post("/api/rfqs/{rfq_id}/rating")
def rate_awarded_supplier(rfq_id: int, data: RatingInput,
                          sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    if data.score < 1 or data.score > 5:
        raise HTTPException(status_code=400, detail="Puan 1 ile 5 arasında olmalı")
    comment = (data.comment or "").strip()
    if len(comment) > 2000:
        raise HTTPException(status_code=400, detail="Yorum en fazla 2000 karakter olabilir")
    award = db.query(Award).filter(Award.rfq_id == rfq_id).first()
    if not award:
        raise HTTPException(status_code=400, detail="Önce kazanan teklifi seçin")
    quote = db.query(Quote).filter(Quote.id == award.quote_id, Quote.rfq_id == rfq_id).first()
    if not quote:
        raise HTTPException(status_code=400, detail="Kazanan teklif bulunamadı")
    rating = db.query(SupplierRating).filter(SupplierRating.rfq_id == rfq_id).first()
    if rating:
        rating.score = data.score
        rating.comment = comment or None
    else:
        rating = SupplierRating(rfq_id=rfq_id, sme_id=sme.id, supplier_id=quote.supplier_id,
                                score=data.score, comment=comment or None)
        db.add(rating)
    db.commit(); db.refresh(rating)
    return {"ok": True, "rating": {"score": rating.score, "comment": rating.comment or ""}}


# ---------- HTML PAGES ----------

LANDING_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<meta name="description" content="TeklifOfisi: KOBİ'ler için tedarikçi teklif yönetimi ve karşılaştırma paneli."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>TeklifOfisi — KOBİ'ler için akıllı teklif yönetimi</title>
<style>
:root {
  --bg: #f4f7fb;
  --ink: #0f172a;
  --muted: #64748b;
  --brand: #2563eb;
  --brand-dark: #1e3a8a;
  --accent: #0d9488;
  --card: #ffffff;
  --line: #e2e8f0;
  --soft: #f8fafc;
  --danger: #dc2626;
  --radius: 16px;
  --shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: radial-gradient(circle at top left, #e0ecff 0, transparent 40%), var(--bg);
  color: var(--ink);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--brand); text-decoration: none; }
a:hover { text-decoration: underline; }

.topbar {
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
  color: #fff;
  padding: 14px 24px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.15);
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #fff;
  font-weight: 800;
  font-size: 20px;
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; opacity: 0.95; }
.brand-mark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #38bdf8, #2dd4bf);
  color: #082f49;
  display: grid;
  place-items: center;
  font-weight: 900;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.35);
}
.userbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 14px; }
.userbar .company { font-weight: 600; color: #e2e8f0; }
.userbar span:not(.chip):not(.company) { color: #e2e8f0; }
.chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
  color: #e0f2fe;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
}
.topbar a:not(.brand) { color: #bfdbfe; font-weight: 600; }
.topbar button { background: #ef4444; color: #fff; border: none; padding: 8px 14px; border-radius: 10px; cursor: pointer; font-weight: 600; }

main { max-width: 1060px; margin: 0 auto; padding: 28px 18px 60px; }
.card {
  background: var(--card);
  padding: 24px;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
h1, h2, h3 { letter-spacing: -0.02em; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 20px 0 10px; }

label { display: block; font-size: 14px; font-weight: 600; color: #334155; margin-bottom: 12px; }
input, textarea, select {
  width: 100%;
  padding: 11px 13px;
  border: 1.5px solid #cbd5e1;
  border-radius: 10px;
  font-size: 14px;
  margin-top: 6px;
  background: #fff;
  color: var(--ink);
  font-family: inherit;
  transition: border-color 0.15s, box-shadow 0.15s;
}
input:focus, textarea:focus, select:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.12);
}
textarea { min-height: 84px; resize: vertical; }
button {
  font-family: inherit;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  margin-right: 8px;
  margin-top: 4px;
  transition: transform 0.08s, box-shadow 0.15s, opacity 0.15s;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
}
button:hover { box-shadow: 0 6px 18px rgba(37, 99, 235, 0.35); transform: translateY(-1px); }
button:active { transform: translateY(0); }
button:disabled { opacity: 0.5; cursor: not-allowed; box-shadow: none; }
button:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }

.tabs { display: flex; gap: 4px; margin-bottom: 16px; flex-wrap: wrap; }
.tab {
  background: #e2e8f0;
  color: #475569;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-weight: 600;
  margin-right: 0;
  box-shadow: none;
}
.tab.active { background: var(--brand); color: #fff; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.item-row { display: grid; grid-template-columns: 1fr 110px 90px auto; gap: 8px; margin-bottom: 8px; align-items: center; }
.item-row input, .item-row select { margin-top: 0; }
.row { display: flex; justify-content: space-between; align-items: center; padding: 12px 0; border-bottom: 1px solid var(--line); gap: 12px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 13px; }
.err { color: var(--danger); }

table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px; border-radius: 10px; overflow: hidden; }
th, td { padding: 10px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { background: var(--soft); font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; color: #475569; }
tr:last-child td { border-bottom: none; }

.badge { display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #e0f2fe; color: #075985; }
.badge.pending { background: #fef3c7; color: #92400e; }
.badge.quoted { background: #dbeafe; color: #1e40af; }
.badge.expired { background: #fee2e2; color: #991b1b; }
.badge.won { background: #dcfce7; color: #166534; }
.badge.lost { background: #f1f5f9; color: #475569; }

a.btn { display: inline-block; background: var(--brand); color: #fff; text-decoration: none; padding: 7px 13px; border-radius: 9px; font-size: 13px; font-weight: 600; }
a.btn:hover { background: #1d4ed8; text-decoration: none; }

.checkbox { display: flex; align-items: center; gap: 8px; font-weight: 500; }
.checkbox input { width: auto; margin: 0; }
hr { border: none; border-top: 1px solid var(--line); margin: 18px 0; }

#auth-view { max-width: 460px; margin: 32px auto; }
#auth-view h2 { text-align: center; }
#auth-view .tabs { justify-content: center; }
#auth-view button[type="submit"] { width: 100%; margin-top: 8px; }

.notif-bell { background: rgba(255,255,255,0.14) !important; color: #fff; box-shadow: none !important; padding: 8px 12px; }
.notif-bell:hover { background: rgba(255,255,255,0.24) !important; }
.notif-bell #notif-count { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; margin-left: 4px; padding: 0 5px; border-radius: 999px; background: #dc2626; color: #fff; font-size: 11px; font-weight: 800; line-height: 1; vertical-align: middle; }
.notif-bell #notif-count:empty { display: none; }

@media (max-width: 640px) {
  main { padding: 20px 12px 48px; }
  .card { padding: 18px; }
  .grid-2 { grid-template-columns: 1fr; }
  .item-row { grid-template-columns: 1fr 1fr auto; }
  .item-row .i-name { grid-column: 1 / -1; }
  .item-row .i-qty { grid-column: 1; }
  .item-row .i-unit { grid-column: 2; }
  .item-row button { grid-column: 3; margin: 0; }
  h2 { font-size: 20px; }
  .topbar { padding: 12px 16px; }
  .userbar { font-size: 13px; }
  table { font-size: 12px; }
}

.landing-main { max-width: 1120px; }
.hero {
  background: linear-gradient(135deg, #0f172a 0%, #1e40af 100%);
  color: #fff;
  border-radius: 24px;
  padding: 56px 40px;
  box-shadow: 0 20px 50px rgba(30, 58, 138, 0.25);
  margin-bottom: 24px;
}
.hero-badge {
  display: inline-block;
  background: rgba(255, 255, 255, 0.14);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 14px;
}
.hero h1 { font-size: 42px; line-height: 1.15; margin: 0 0 16px; max-width: 760px; }
.hero h1 span { color: #7dd3fc; }
.hero p { font-size: 18px; color: #dbeafe; max-width: 720px; margin: 0 0 26px; }
.hero-actions { display: flex; gap: 12px; flex-wrap: wrap; }

.cta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 13px 20px;
  border-radius: 12px;
  font-weight: 700;
  font-size: 15px;
  text-decoration: none;
}
.cta:hover { text-decoration: none; opacity: 0.92; }
.cta.primary { background: #fff; color: #1e3a8a; }
.cta.secondary { background: rgba(255, 255, 255, 0.12); color: #fff; border: 1px solid rgba(255, 255, 255, 0.3); }

.role-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 24px; }
.role-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 20px;
  padding: 28px;
  box-shadow: var(--shadow);
}
.role-icon {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: #dbeafe;
  display: grid;
  place-items: center;
  font-size: 26px;
  margin-bottom: 14px;
}
.role-icon.teal { background: #ccfbf1; }
.role-card p { color: #475569; margin: 0 0 18px; }
.role-card .cta.primary { background: linear-gradient(135deg, #2563eb, #1d4ed8); color: #fff; }
.role-card .cta.secondary { background: #0f172a; color: #fff; border: none; }

.steps, .features, .install-note {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 20px;
  padding: 28px;
  margin-bottom: 20px;
  box-shadow: var(--shadow);
}
.steps-grid { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; }
.steps-grid li span {
  display: inline-grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: #1e3a8a;
  color: #fff;
  font-weight: 700;
  margin-bottom: 8px;
}
.steps-grid li h3 { margin: 0 0 6px; }
.steps-grid li p, .feature-grid p, .install-note p { color: #64748b; margin: 0; font-size: 14px; }
.feature-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 18px; }
.feature-grid h3 { margin: 0 0 6px; }
.install-note h3 { margin: 0 0 8px; }
.landing-footer {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  color: #64748b;
  font-size: 13px;
  padding: 12px 4px;
}
@media (max-width: 760px) {
  .hero { padding: 34px 22px; }
  .hero h1 { font-size: 30px; }
  .role-grid, .feature-grid { grid-template-columns: 1fr; }
  .steps-grid { grid-template-columns: 1fr; }
}
a:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }

</style>
</head>
<body class="landing">
<header class="topbar">
  <a class="brand" href="/"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/><span>TeklifOfisi</span></a>
  <nav class="tm-public-nav" aria-label="Üst menü">
    <a href="/hesapla">Vade Hesaplayıcı</a>
    <a href="/kobi">KOBİ Girişi</a>
  </nav>
</header>

<main class="landing-main">
  <section class="hero">
    <div class="hero-badge">KOBİ'ler için akıllı satın alma</div>
    <h1>Tedarikçi teklifleri artık <span>WhatsApp'ta kaybolmasın.</span></h1>
    <p>Tek bir talebe tüm tedarikçilerden fiyat, vade ve teslim süresi toplayın; gerçek toplam maliyeti karşılaştırın, dakikalar içinde doğru kararı verin.</p>
    <div class="hero-actions">
      <a class="cta primary" href="/kobi">KOBİ Paneline Gir →</a>
      <a class="cta secondary" href="/hesapla">Ücretsiz Vade Hesaplayıcı</a>
      <a class="cta secondary" href="/tedarikci">Tedarikçi Girişi / Kayıt</a>
    </div>
  </section>

  <section class="tm-hero-preview" aria-label="Gerçek ürün önizlemesi">
    <div class="tm-preview-copy">
      <span class="tm-preview-kicker">Gerçek ürün deneyimi</span>
      <h2>Vade farkı da hesaba katılmış gerçek karşılaştırma</h2>
      <p>100.000 TL peşin teklif ile 106.000 TL / 60 gün vadeli teklifi yalnızca fiyatına göre değil, aylık %4 finansman maliyetiyle bugünkü nakit karşılığına göre karşılaştırın.</p>
      <div class="tm-preview-actions">
        <a class="cta primary" href="/hesapla">Ücretsiz Vade Hesaplayıcı</a>
        <a class="cta secondary" href="/kobi">KOBİ Girişi / Başla</a>
      </div>
    </div>
    <div class="tm-preview-card">
      <div class="tm-preview-badges"><span>Kapalı Zarf</span><span>WhatsApp Linki</span></div>
      <div class="tm-preview-rows">
        <div><span>Teklif A — Peşin</span><strong>100.000,00 TL</strong></div>
        <div><span>Teklif B — 60 gün vadeli</span><strong>106.000,00 TL</strong></div>
      </div>
      <div class="tm-preview-result">
        <small>Bugünkü nakit maliyeti</small>
        <strong>98.002,96 TL</strong>
        <span>En avantajlı · 1.997,04 TL avantaj</span>
      </div>
    </div>
  </section>

  <section class="role-grid">
    <article class="role-card">
      <div class="role-icon">🏢</div>
      <h2>KOBİ / Alıcı</h2>
      <p>Talebini oluştur, seçtiğin tedarikçilere tek tıkla link gönder. Gelen teklifleri fiyat, vade, teslim süresi ve nakliyeye göre otomatik puanla; en uygun teklifi seç.</p>
      <a class="cta primary" href="/kobi">Alıcı olarak başla</a>
    </article>
    <article class="role-card">
      <div class="role-icon teal">🚚</div>
      <h2>Tedarikçi / Satıcı</h2>
      <p>Bağımsız tedarikçi hesabı aç, dizinde görün veya linkten üye olmadan teklif ver. İlgilendiğin kategorilerdeki talepleri gör, tekliflerinin durumunu takip et.</p>
      <a class="cta secondary" href="/tedarikci">Tedarikçi olarak başla</a>
    </article>
  </section>

  <section class="steps">
    <h2>Nasıl çalışır?</h2>
    <ol class="steps-grid">
      <li>
        <span>1</span>
        <h3>Talebini oluştur</h3>
        <p>Almak istediğin ürünleri, miktarları ve önem verdiğin kriterlerin ağırlıklarını belirle.</p>
      </li>
      <li>
        <span>2</span>
        <h3>Tedarikçilere gönder</h3>
        <p>Her tedarikçi için sihirli link üret; linki WhatsApp veya e-posta ile paylaş.</p>
      </li>
      <li>
        <span>3</span>
        <h3>Karşılaştır ve seç</h3>
        <p>Tedarikçiler üye olmadan teklif versin; sistem en uygun teklifi önerir, sen onayla.</p>
      </li>
    </ol>
  </section>

  <section class="features">
    <h2>Neden TeklifOfisi?</h2>
    <div class="feature-grid">
      <div>
        <h3>⚡ Dakikalar içinde</h3>
        <p>Telefon, WhatsApp ve Excel arasında kaybolan teklif toplama sürecini tek ekrana taşı.</p>
      </div>
      <div>
        <h3>📊 Şeffaf karşılaştırma</h3>
        <p>Fiyat, ödeme vadesi, teslim süresi ve nakliye ağırlıklı puanlamayla en doğru teklifi gör.</p>
      </div>
      <div>
        <h3>🔗 Üye olmadan teklif</h3>
        <p>Tedarikçinin kayıt olmasını bekleme. Linke tıkla, fiyatı gir, gönder.</p>
      </div>
      <div>
        <h3>📱 Telefon-dostu</h3>
        <p>Uygulamayı telefonunun ana ekranına ekle; taleplerini her yerden yönet.</p>
      </div>
    </div>
  </section>

  <section class="install-note">
    <h3>📲 Telefonuna uygulama gibi ekle</h3>
    <p>Chrome veya Safari'de sayfayı aç, menüden <strong>“Uygulamayı yükle”</strong> ya da <strong>“Ana ekrana ekle”</strong> seçeneğini kullan. TeklifOfisi tam ekran açılır, her an elinin altında olur.</p>
  </section>

  <footer class="tm-shared-footer"><span>&copy; 2026 TeklifOfisi</span><span><a href="/hesapla">Vade Hesaplayıcı</a> &middot; <a href="/kobi">KOBİ Girişi</a> &middot; <a href="/tedarikci">Tedarikçi Girişi</a></span><span><a href="/kvkk">KVKK</a> &middot; <a href="/gizlilik">Gizlilik</a> &middot; <a href="/kullanim-sartlari">Kullanım Şartları</a></span></footer>
</main>

<script>
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js").catch(function () {});
  });
}
</script>
<script src="/app.js" defer></script>
</body>
</html>
"""

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<meta name="description" content="KOBİ'ler için tedarikçi teklif yönetimi ve karşılaştırma paneli."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>TeklifOfisi — KOBİ Paneli</title>
<style>
:root {
  --bg: #f4f7fb;
  --ink: #0f172a;
  --muted: #64748b;
  --brand: #2563eb;
  --brand-dark: #1e3a8a;
  --accent: #0d9488;
  --card: #ffffff;
  --line: #e2e8f0;
  --soft: #f8fafc;
  --danger: #dc2626;
  --radius: 16px;
  --shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: radial-gradient(circle at top left, #e0ecff 0, transparent 40%), var(--bg);
  color: var(--ink);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--brand); text-decoration: none; }
a:hover { text-decoration: underline; }

.topbar {
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
  color: #fff;
  padding: 14px 24px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.15);
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #fff;
  font-weight: 800;
  font-size: 20px;
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; opacity: 0.95; }
.brand-mark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #38bdf8, #2dd4bf);
  color: #082f49;
  display: grid;
  place-items: center;
  font-weight: 900;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.35);
}
.userbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 14px; }
.userbar .company { font-weight: 600; color: #e2e8f0; }
.userbar span:not(.chip):not(.company) { color: #e2e8f0; }
.chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
  color: #e0f2fe;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
}
.topbar a:not(.brand) { color: #bfdbfe; font-weight: 600; }
.topbar button { background: #ef4444; color: #fff; border: none; padding: 8px 14px; border-radius: 10px; cursor: pointer; font-weight: 600; }

main { max-width: 1060px; margin: 0 auto; padding: 28px 18px 60px; }
.card {
  background: var(--card);
  padding: 24px;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
h1, h2, h3 { letter-spacing: -0.02em; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 20px 0 10px; }

label { display: block; font-size: 14px; font-weight: 600; color: #334155; margin-bottom: 12px; }
input, textarea, select {
  width: 100%;
  padding: 11px 13px;
  border: 1.5px solid #cbd5e1;
  border-radius: 10px;
  font-size: 14px;
  margin-top: 6px;
  background: #fff;
  color: var(--ink);
  font-family: inherit;
  transition: border-color 0.15s, box-shadow 0.15s;
}
input:focus, textarea:focus, select:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.12);
}
textarea { min-height: 84px; resize: vertical; }
button {
  font-family: inherit;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  margin-right: 8px;
  margin-top: 4px;
  transition: transform 0.08s, box-shadow 0.15s, opacity 0.15s;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
}
button:hover { box-shadow: 0 6px 18px rgba(37, 99, 235, 0.35); transform: translateY(-1px); }
button:active { transform: translateY(0); }
button:disabled { opacity: 0.5; cursor: not-allowed; box-shadow: none; }
button:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }

.tabs { display: flex; gap: 4px; margin-bottom: 16px; flex-wrap: wrap; }
.tab {
  background: #e2e8f0;
  color: #475569;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-weight: 600;
  margin-right: 0;
  box-shadow: none;
}
.tab.active { background: var(--brand); color: #fff; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.item-row { display: grid; grid-template-columns: 1fr 110px 90px auto; gap: 8px; margin-bottom: 8px; align-items: center; }
.item-row input, .item-row select { margin-top: 0; }
.row { display: flex; justify-content: space-between; align-items: center; padding: 12px 0; border-bottom: 1px solid var(--line); gap: 12px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 13px; }
.err { color: var(--danger); }

table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px; border-radius: 10px; overflow: hidden; }
th, td { padding: 10px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { background: var(--soft); font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; color: #475569; }
tr:last-child td { border-bottom: none; }

.badge { display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #e0f2fe; color: #075985; }
.badge.pending { background: #fef3c7; color: #92400e; }
.badge.quoted { background: #dbeafe; color: #1e40af; }
.badge.expired { background: #fee2e2; color: #991b1b; }
.badge.won { background: #dcfce7; color: #166534; }
.badge.lost { background: #f1f5f9; color: #475569; }

a.btn { display: inline-block; background: var(--brand); color: #fff; text-decoration: none; padding: 7px 13px; border-radius: 9px; font-size: 13px; font-weight: 600; }
a.btn:hover { background: #1d4ed8; text-decoration: none; }

.checkbox { display: flex; align-items: center; gap: 8px; font-weight: 500; }
.checkbox input { width: auto; margin: 0; }
hr { border: none; border-top: 1px solid var(--line); margin: 18px 0; }

#auth-view { max-width: 460px; margin: 32px auto; }
#auth-view h2 { text-align: center; }
#auth-view .tabs { justify-content: center; }
#auth-view button[type="submit"] { width: 100%; margin-top: 8px; }

@media (max-width: 640px) {
  main { padding: 20px 12px 48px; }
  .card { padding: 18px; }
  .grid-2 { grid-template-columns: 1fr; }
  .item-row { grid-template-columns: 1fr 1fr auto; }
  .item-row .i-name { grid-column: 1 / -1; }
  .item-row .i-qty { grid-column: 1; }
  .item-row .i-unit { grid-column: 2; }
  .item-row button { grid-column: 3; margin: 0; }
  h2 { font-size: 20px; }
  .topbar { padding: 12px 16px; }
  .userbar { font-size: 13px; }
  table { font-size: 12px; }
}

/* Detay görünümü ve liste etkileşimi */
#rfq-detail, #rfq-list-card { scroll-margin-top: 14px; }
#rfq-detail h2 { margin-bottom: 6px; }
#rfq-list .row { transition: background-color .15s ease; }
@media (hover: hover) { #rfq-list .row:hover { background: #f8fafc; } }
button.detail-back { background: #fff; color: #334155; border: 1px solid #cbd5e1; box-shadow: none; padding: 7px 12px; font-size: 13px; margin: 0 0 12px; }
button.detail-back:hover { background: #f1f5f9; box-shadow: none; transform: none; }

/* PWA: mobilde alt sekme çubuğu */
@media (max-width: 640px) {
  #app-view { padding-bottom: calc(84px + env(safe-area-inset-bottom)); }
  #app-view > .tabs {
    position: fixed; left: 0; right: 0; bottom: 0; z-index: 900;
    margin: 0; display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px;
    padding: 8px 10px calc(8px + env(safe-area-inset-bottom));
    background: rgba(255,255,255,.97); border-top: 1px solid var(--line);
    box-shadow: 0 -8px 24px rgba(15,23,42,.10);
  }
  #app-view > .tabs .tab { margin: 0; padding: 12px 4px; font-size: 13px; text-align: center; background: #eef2f7; }
  #app-view > .tabs .tab.active { background: var(--brand); color: #fff; }
}

</style>
</head>
<body>
<header class="topbar">
  <a class="brand" href="/"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/><span>TeklifOfisi</span></a>
  <div id="userbar" class="userbar"></div>
</header>
<main>
<section id="auth-view" class="card">
<h1>KOBİ Girişi</h1><p class="muted" style="text-align:center;margin-top:-8px;">Teklif taleplerinizi yönetin, tedarikçilerden teklif toplayın.</p>
<div class="tabs">
<button class="tab active" data-tab="login">Giriş</button>
<button class="tab" data-tab="register">Kayıt Ol</button>
</div>
<form id="auth-form">
<label>E-posta <input type="email" id="email" required/></label>
<label>Şifre <input type="password" id="password" autocomplete="current-password" required/></label>
<div id="kobi-pw-hint" class="muted" hidden style="margin-top:-8px;margin-bottom:10px;">
<div>Şifre kuralları:</div>
<div id="kobi-pw-rules" class="tm-pw-rules"></div>
</div>
<label id="company-row">Şirket Adı <input type="text" id="company_name"/></label>
<button type="submit">Devam Et</button>
</form>
<button type="button" id="show-forgot" class="btn-link">Şifremi unuttum</button>
<form id="forgot-form" hidden>
<!--TM_SME_FORGOT_SUPPORT-->
<div id="forgot-fields">
<label>E-posta <input type="email" id="forgot_email" required/></label>
<p class="muted" style="margin-top:-4px;">Kayıtlı e-posta adresinize 30 dakika geçerli bir sıfırlama bağlantısı gönderilir.</p>
<button type="submit">Sıfırlama Bağlantısı Gönder</button>
</div>
<button type="button" id="hide-forgot" style="background:#e2e8f0;color:#334155;box-shadow:none;">Geri</button>
<p id="forgot-msg" class="muted"></p>
</form>
</section>
<section id="app-view" hidden>
<nav class="tabs">
<button class="tab active" data-view="rfqs">RFQ'lar</button>
<button class="tab" data-view="suppliers">Tedarikçiler</button>
<button class="tab" data-view="directory">Tedarikçi Dizini</button>
</nav>
<div id="onboarding-card" class="card" hidden style="padding:18px 20px;">
<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
<strong>🚀 İlk kullanım adımları</strong>
<span id="onboarding-progress" class="badge pending"></span>
</div>
<div id="onboarding-steps" style="margin-top:10px;"></div>
<button type="button" id="onboarding-action" style="margin-top:8px;"></button>
</div>
<details id="account-card" class="card" style="padding:16px 18px;">
<summary style="cursor:pointer;font-weight:700;">🔐 Hesabım ve şifre değiştirme</summary>
<div style="margin-top:12px;">
<p class="muted" style="margin-top:0;">Giriş e-postası: <strong id="account-email"></strong></p>
<form id="change-pw-form">
<label>Mevcut şifre <input type="password" id="pw-current" required autocomplete="current-password"/></label>
<label>Yeni şifre <input type="password" id="pw-new" required autocomplete="new-password"/><div id="pw-rules" class="tm-pw-rules"></div></label>
<label>Yeni şifre (tekrar) <input type="password" id="pw-new2" required autocomplete="new-password"/></label>
<button type="submit">Şifremi Değiştir</button>
</form>
<p class="muted" style="margin-bottom:0;">Şifreniz değişince diğer cihazlardaki oturumlar kapanır.</p>
</div>
</details>
<div id="notif-panel" class="card" hidden style="padding:16px 18px;">
<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
<strong>Bildirimler</strong>
<div style="display:flex;gap:8px;flex-wrap:wrap;">
<button type="button" style="background:#e2e8f0;color:#334155;box-shadow:none;" onclick="markAllRead()">Tümünü Okundu Say</button>
<button type="button" id="sme-push-btn" style="background:#0f172a;box-shadow:none;">Bildirimleri Aç</button>
</div>
</div>
<p id="sme-push-status" class="muted" style="margin:6px 0 0;"></p>
<div id="notif-list"></div>
</div>
<div id="rfqs-view">
<div class="card" id="rfq-new-card" hidden>
<h2>Yeni Talep (RFQ)</h2>
<form id="rfq-form">
<label>Hızlı şablon <select id="rfq_template">
<option value="">— Hazır talep şablonu seç —</option>
<option value="sebze_meyve">Sebze & Meyve Siparişi</option>
<option value="temizlik">Temizlik Malzemeleri</option>
<option value="ambalaj">Ambalaj Malzemeleri</option>
<option value="kuru_gida">Kuru Gıda</option>
</select></label>
<label>Kategori <select id="rfq_category" required></select></label>
<label>Başlık <input type="text" id="rfq_title" required/></label>
<label>Açıklama <textarea id="rfq_desc"></textarea></label>
<div class="grid-2">
<label>Teslim ili * <input type="text" id="rfq_delivery_city" list="tm-city-list" maxlength="100" autocomplete="address-level1" placeholder="Örn. İstanbul" required/></label>
<label>Teslim ilçesi * <input type="text" id="rfq_delivery_district" maxlength="100" autocomplete="address-level2" placeholder="Örn. Kadıköy" required/></label>
</div>
<datalist id="tm-city-list">
<option value="Adana"></option><option value="Adıyaman"></option><option value="Afyonkarahisar"></option><option value="Ağrı"></option><option value="Aksaray"></option><option value="Amasya"></option><option value="Ankara"></option><option value="Antalya"></option><option value="Ardahan"></option><option value="Artvin"></option><option value="Aydın"></option><option value="Balıkesir"></option><option value="Bartın"></option><option value="Batman"></option><option value="Bayburt"></option><option value="Bilecik"></option><option value="Bingöl"></option><option value="Bitlis"></option><option value="Bolu"></option><option value="Burdur"></option><option value="Bursa"></option><option value="Çanakkale"></option><option value="Çankırı"></option><option value="Çorum"></option><option value="Denizli"></option><option value="Diyarbakır"></option><option value="Düzce"></option><option value="Edirne"></option><option value="Elazığ"></option><option value="Erzincan"></option><option value="Erzurum"></option><option value="Eskişehir"></option><option value="Gaziantep"></option><option value="Giresun"></option><option value="Gümüşhane"></option><option value="Hakkari"></option><option value="Hatay"></option><option value="Iğdır"></option><option value="Isparta"></option><option value="İstanbul"></option><option value="İzmir"></option><option value="Kahramanmaraş"></option><option value="Karabük"></option><option value="Karaman"></option><option value="Kars"></option><option value="Kastamonu"></option><option value="Kayseri"></option><option value="Kırıkkale"></option><option value="Kırklareli"></option><option value="Kırşehir"></option><option value="Kilis"></option><option value="Kocaeli"></option><option value="Konya"></option><option value="Kütahya"></option><option value="Malatya"></option><option value="Manisa"></option><option value="Mardin"></option><option value="Mersin"></option><option value="Muğla"></option><option value="Muş"></option><option value="Nevşehir"></option><option value="Niğde"></option><option value="Ordu"></option><option value="Osmaniye"></option><option value="Rize"></option><option value="Sakarya"></option><option value="Samsun"></option><option value="Şanlıurfa"></option><option value="Siirt"></option><option value="Sinop"></option><option value="Şırnak"></option><option value="Sivas"></option><option value="Tekirdağ"></option><option value="Tokat"></option><option value="Trabzon"></option><option value="Tunceli"></option><option value="Uşak"></option><option value="Van"></option><option value="Yalova"></option><option value="Yozgat"></option><option value="Zonguldak"></option>
</datalist>
<label>İstenen teslim tarihi (opsiyonel) <input type="date" id="rfq_desired_delivery_date"/></label>
<label>Son Teklif Tarihi * <input type="datetime-local" id="rfq_deadline" required/></label>
<div class="grid-2">
<label>Fiyat önceliği <span class="muted" style="font-weight:400;">— en düşük fiyat ne kadar önemli?</span><input type="number" id="w_price" value="50" min="0" step="1"/></label>
<label>Vade önceliği <span class="muted" style="font-weight:400;">— uzun ödeme vadesi ne kadar önemli?</span><input type="number" id="w_payment" value="20" min="0" step="1"/></label>
<label>Teslim hızı önceliği <span class="muted" style="font-weight:400;">— kısa teslim süresi ne kadar önemli?</span><input type="number" id="w_delivery" value="20" min="0" step="1"/></label>
<label>Nakliye dahilliği önceliği <span class="muted" style="font-weight:400;">— nakliyenin fiyata dahil olması ne kadar önemli?</span><input type="number" id="w_shipping" value="10" min="0" step="1"/></label>
</div>
<p class="muted" style="margin-top:-4px;">Bu sayılar oransal önem puanıdır; toplamının 100 olması gerekmez. Sistem oranları otomatik hesaplar.</p>
<div id="weight-summary" class="muted" style="margin-bottom:12px;font-weight:600;"></div>
<h3>Ürünler</h3>
<div id="items"></div>
<button type="button" id="add-item">+ Ürün Ekle</button>
<button type="submit">Talep Oluştur</button>
</form>
</div>
<div class="card" id="rfq-list-card"><h2>RFQ Listesi</h2>
<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:end;margin-bottom:8px;">
<label style="flex:1;min-width:190px;margin:0;">Ara <input type="text" id="rfq-search" placeholder="Başlık veya açıklama ara"/></label>
<label style="min-width:170px;margin:0;">Durum <select id="rfq-status-filter"><option value="">Tümü</option><option value="open">Açık</option><option value="awarded">Kazanan seçildi</option></select></label>
<label style="min-width:180px;margin:0;">Kategori <select id="rfq-category-filter"><option value="">Tüm kategoriler</option></select></label>
<label style="min-width:160px;margin:0;">Tarih <select id="rfq-date-filter"><option value="">Tümü</option><option value="7">Son 7 gün</option><option value="30">Son 30 gün</option></select></label>
</div>
<div id="rfq-list"></div></div>
<div class="card" id="rfq-detail" hidden></div>
</div>
<div id="suppliers-view" hidden>
<div class="card">
<h2>Tedarikçi Ekle</h2>
<form id="supplier-form">
<label>Ad <input type="text" id="sup_name" required/></label>
<label>E-posta (paneli kullanabilmesi için gerekli) <input type="email" id="sup_email" required/></label>
<label>Telefon <input type="text" id="sup_phone"/></label>
<div style="margin:6px 0 14px;padding:10px;border:1px solid #e2e8f0;border-radius:10px;background:#f8fafc;">
<div class="muted" style="font-weight:600;margin-bottom:6px;">Kategoriler (tedarikçi yalnızca bu kategorilerdeki talepleri alır)</div>
<div id="sup_categories" style="display:grid;grid-template-columns:1fr 1fr;gap:6px 12px;"></div>
</div>
<button type="submit">Ekle</button>
</form>
</div>
<div class="card"><h2>Tedarikçilerim ve Dizin</h2>
<label>Ara <input type="text" id="supplier-search" placeholder="Firma, e-posta, telefon, şehir veya kategori ara"/></label>
<div id="supplier-list"></div></div>
</div>
<div id="directory-view" hidden>
<div class="card">
<h2>Tedarikçi Dizini</h2>
<p class="muted">Bağımsız kayıtlı tedarikçileri keşfedin. Bir talebe davet etmek için RFQ detayında tedarikçiyi seçin.</p>
<form id="directory-form" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end;">
<label style="flex:1;min-width:220px;">Firma, şehir veya ürün ara <input type="text" id="dir_q" placeholder="Örn. sebze, İstanbul"/></label>
<label style="min-width:190px;">Kategori <select id="dir_category"><option value="">Tüm kategoriler</option></select></label>
<button type="submit">Ara</button>
</form>
<div id="directory-list"></div>
</div>
</div>
</section>
<footer class="tm-shared-footer"><span>&copy; 2026 TeklifOfisi</span><span><a href="/hesapla">Vade Hesaplayıcı</a> &middot; <a href="/kobi">KOBİ Girişi</a> &middot; <a href="/tedarikci">Tedarikçi Girişi</a></span><span><a href="/kvkk">KVKK</a> &middot; <a href="/gizlilik">Gizlilik</a> &middot; <a href="/kullanim-sartlari">Kullanım Şartları</a></span></footer>
</main>
<script src="/ui.js"></script>
<script src="/app.js" defer></script>
<script>
const CATEGORIES = [{"key": "sebze_meyve", "label": "Sebze & Meyve"}, {"key": "et_tavuk", "label": "Et & Tavuk"}, {"key": "sut_urunleri", "label": "Süt Ürünleri"}, {"key": "temizlik", "label": "Temizlik & Hijyen"}, {"key": "ambalaj", "label": "Ambalaj"}, {"key": "kuru_gida", "label": "Kuru Gıda"}, {"key": "icecek", "label": "İçecek"}, {"key": "diger", "label": "Diğer"}];
const API="/api";let token=localStorage.getItem("token");let currentView="login";let currentRfq=null;let messageUnreadOnly=false;let allRfqs=[];let allSuppliers=[];
function h(tag,attrs={},...children){const el=document.createElement(tag);for(const[k,v]of Object.entries(attrs)){if(k==="class")el.className=v;else if(k.startsWith("on"))el.addEventListener(k.slice(2),v);else el.setAttribute(k,v)}for(const c of children){if(typeof c==="string")el.appendChild(document.createTextNode(c));else if(c)el.appendChild(c)}return el}
function escHtml(v){return String(v==null?"":v).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
async function api(path,opts={}){const headers={"Content-Type":"application/json",...(opts.headers||{})};if(token)headers["Authorization"]="Bearer "+token;const res=await fetch(API+path,{...opts,headers});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok){if(res.status===401&&token){localStorage.removeItem("token");localStorage.removeItem("sme");location.reload();return new Promise(()=>{});}throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));}return data}

function passwordErrors(pw) {
  const e = [];
  if (!pw || pw.length < 8) e.push("en az 8 karakter");
  if (pw && pw.length > 128) e.push("en fazla 128 karakter");
  if (pw && pw === pw.toLowerCase()) e.push("bir büyük harf");
  if (pw && pw === pw.toUpperCase()) e.push("bir küçük harf");
  if (!/[0-9]/.test(pw || "")) e.push("bir rakam");
  if (!Array.from(pw || "").some(c => !"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789ÇĞİÖŞÜçğıöşü".includes(c))) e.push("bir özel karakter");
  return e;
}

document.querySelectorAll(".tab[data-tab]").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab[data-tab]").forEach(b=>b.classList.remove("active"));btn.classList.add("active");currentView=btn.dataset.tab;document.getElementById("company-row").style.display=currentView==="register"?"":"none";document.getElementById("kobi-pw-hint").hidden=currentView!=="register"}});
document.getElementById("company-row").style.display="none";
document.getElementById("auth-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("email").value;const password=document.getElementById("password").value;if(currentView==="register"){const errs=passwordErrors(password);if(errs.length){alert("Şifre kuralları: "+errs.join(", ")+".");return;}}const btn=e.target.querySelector('button[type=submit]');TMUI.busy(btn,true);try{let data;if(currentView==="register"){const company_name=document.getElementById("company_name").value;data=await api("/auth/register",{method:"POST",body:JSON.stringify({email,password,company_name})})}else{data=await api("/auth/login",{method:"POST",body:JSON.stringify({email,password})})}token=data.token;localStorage.setItem("token",token);localStorage.setItem("sme",JSON.stringify(data.sme));TMUI.busy(btn,false);showApp()}catch(err){alert(err.message);TMUI.busy(btn,false)}};
document.getElementById("show-forgot").onclick=()=>{document.getElementById("auth-form").hidden=true;document.getElementById("show-forgot").hidden=true;document.querySelector("#auth-view .tabs").hidden=true;document.getElementById("forgot-form").hidden=false;document.getElementById("forgot-msg").textContent="";};
document.getElementById("hide-forgot").onclick=()=>{document.getElementById("auth-form").hidden=false;document.getElementById("show-forgot").hidden=false;document.querySelector("#auth-view .tabs").hidden=false;document.getElementById("forgot-form").hidden=true;};
document.getElementById("forgot-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("forgot_email").value;const msg=document.getElementById("forgot-msg");try{const data=await api("/auth/forgot-password",{method:"POST",body:JSON.stringify({email})});msg.textContent=data.email_enabled?"Eğer bu e-posta kayıtlıysa 30 dakika geçerli sıfırlama bağlantısı gönderildi. Gelen kutunuzu ve spam klasörünü kontrol edin.":(data.support_message||"Otomatik e-posta şu an kapalı. Şifre sıfırlama için TeklifOfisi yöneticinizle iletişime geçin.");}catch(err){msg.textContent=err.message;}};
document.getElementById("password").addEventListener("input",function(){TMUI.renderPasswordRules(document.getElementById("kobi-pw-rules"),this.value);});
TMUI.renderPasswordRules(document.getElementById("kobi-pw-rules"),"");
async function logout(){try{if(token)await api("/auth/logout",{method:"POST"});}catch(e){}token=null;localStorage.clear();document.getElementById("auth-view").hidden=false;document.getElementById("app-view").hidden=true;document.getElementById("userbar").innerHTML="";const em=document.getElementById("email");if(em)em.value="";const pw=document.getElementById("password");if(pw)pw.value="";const af=document.getElementById("auth-form");if(af)af.hidden=false;const ff=document.getElementById("forgot-form");if(ff)ff.hidden=true;const sf=document.getElementById("show-forgot");if(sf)sf.hidden=false;const tabs=document.querySelector("#auth-view .tabs");if(tabs)tabs.hidden=false;}
function showApp(){document.getElementById("auth-view").hidden=true;document.getElementById("app-view").hidden=false;const sme=JSON.parse(localStorage.getItem("sme")||"{}");document.getElementById("userbar").innerHTML=`<span class="chip">KOBİ Paneli</span><span class="company">${escHtml(sme.company_name||"")}</span><button class="notif-bell" id="tm-notif-bell" aria-label="Bildirimler" onclick="toggleNotifications()"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/></svg><span id="notif-count"></span></button><button onclick="logout()">Çıkış</button>`;loadRfqs();loadSuppliers();loadNotifications();const accEmail=document.getElementById("account-email");if(accEmail)accEmail.textContent=sme.email||"";TMUI.initPush({api:api,buttonId:"sme-push-btn",statusId:"sme-push-status",subscribeUrl:"/notifications/push/subscribe",unsubscribeUrl:"/notifications/push/unsubscribe"});if(location.hash&&location.hash.startsWith("#rfq-"))setTimeout(()=>openKobiDeepLink("/kobi"+location.hash).catch(()=>{}),200)}
document.querySelectorAll(".tab[data-view]").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab[data-view]").forEach(b=>b.classList.remove("active"));btn.classList.add("active");const v=btn.dataset.view;document.getElementById("rfqs-view").hidden=v!=="rfqs";document.getElementById("suppliers-view").hidden=v!=="suppliers";document.getElementById("directory-view").hidden=v!=="directory";if(v==="directory")loadDirectory()}});
function addItemRow(){const wrap=document.getElementById("items");const row=h("div",{class:"item-row"},h("input",{placeholder:"Ürün adı",class:"i-name"}),h("input",{type:"number",placeholder:"Miktar",class:"i-qty",step:"0.01"}),h("input",{placeholder:"Birim",class:"i-unit",value:"adet"}),h("button",{type:"button",class:"tm-del",onclick:()=>row.remove()},"×"));wrap.appendChild(row)}
document.getElementById("add-item").onclick=addItemRow;addItemRow();
document.getElementById("rfq_category").innerHTML = CATEGORIES.map(c => `<option value="${c.key}">${c.label}</option>`).join("");
document.getElementById("sup_categories").innerHTML = CATEGORIES.map(c => `<label class="checkbox" style="margin:0;"><input type="checkbox" class="sup-cat" value="${c.key}"/> ${c.label}</label>`).join("");
function initRfqFormDefaults(){const dl=document.getElementById("rfq_deadline");if(dl&&!dl.value&&window.TMTime){const d=TMTime.addDays(new Date(),2);dl.value=TMTime.toInputDateTime(d)}}
function saveDeliveryPrefs(){try{const c=document.getElementById("rfq_delivery_city"),d=document.getElementById("rfq_delivery_district");if(c&&c.value.trim())localStorage.setItem("tmDeliveryCity",c.value.trim());if(d&&d.value.trim())localStorage.setItem("tmDeliveryDistrict",d.value.trim())}catch(e){}}
function loadDeliveryPrefs(){try{const c=document.getElementById("rfq_delivery_city"),d=document.getElementById("rfq_delivery_district");if(c&&!c.value)c.value=localStorage.getItem("tmDeliveryCity")||"";if(d&&!d.value)d.value=localStorage.getItem("tmDeliveryDistrict")||""}catch(e){}}
function hasRfqFormContent(){if(window.tmRfqFormDirty)return true;const t=document.getElementById("rfq_title"),d=document.getElementById("rfq_desc");if((t&&t.value.trim())||(d&&d.value.trim()))return true;return [...document.querySelectorAll("#items .item-row")].some(r=>{const n=r.querySelector(".i-name"),q=r.querySelector(".i-qty");return (n&&n.value.trim())||(q&&q.value.trim())})}
document.getElementById("rfq_delivery_city").addEventListener("change",saveDeliveryPrefs);
document.getElementById("rfq_delivery_district").addEventListener("change",saveDeliveryPrefs);
document.getElementById("rfq-form").addEventListener("input",function(){window.tmRfqFormDirty=true});
loadDeliveryPrefs();initRfqFormDefaults();

const weightIds = ["w_price", "w_payment", "w_delivery", "w_shipping"];
function updateWeightSummary() {
  const vals = weightIds.map(id => Math.max(0, parseFloat(document.getElementById(id).value) || 0));
  const total = vals.reduce((a, b) => a + b, 0);
  const el = document.getElementById("weight-summary");
  if (!el) return;
  if (total <= 0) { el.textContent = "En az bir önceliğe sıfırdan büyük bir puan verin."; return; }
  const labels = ["Fiyat", "Vade", "Teslim", "Nakliye"];
  const parts = vals.map((v, i) => labels[i] + " %" + Math.round(v / total * 100));
  el.textContent = "Ağırlık dağılımı: " + parts.join(" · ");
}
weightIds.forEach(id => document.getElementById(id).addEventListener("input", updateWeightSummary));
updateWeightSummary();
const RFQ_TEMPLATES = {
  sebze_meyve: { title: "Sebze & Meyve Siparişi", desc: "Haftalık taze sebze ve meyve alımı", category: "sebze_meyve", items: [["Domates", 100, "kg"], ["Salatalık", 50, "kg"], ["Biber", 40, "kg"]] },
  temizlik: { title: "Temizlik Malzemeleri Siparişi", desc: "Aylık temizlik ve hijyen ürünleri alımı", category: "temizlik", items: [["Sıvı Deterjan", 10, "adet"], ["Kağıt Havlu", 20, "adet"], ["Çöp Poşeti", 5, "rulo"]] },
  ambalaj: { title: "Ambalaj Malzemeleri Siparişi", desc: "Paketleme için ambalaj ürünleri", category: "ambalaj", items: [["Koli", 100, "adet"], ["Streç Film", 10, "adet"]] },
  kuru_gida: { title: "Kuru Gıda Siparişi", desc: "Temel kuru gıda alımı", category: "kuru_gida", items: [["Mercimek", 50, "kg"], ["Pirinç", 50, "kg"], ["Makarna", 30, "kg"]] }
};
function applyRfqTemplate(t,mode){window.tmRfqFormDirty=true;if(mode!=="add"){document.getElementById("rfq_title").value=t.title;document.getElementById("rfq_desc").value=t.desc;document.getElementById("rfq_category").value=t.category;document.getElementById("items").innerHTML=""}t.items.forEach(it=>{addItemRow();const rows=document.querySelectorAll("#items .item-row");const r=rows[rows.length-1];r.querySelector(".i-name").value=it[0];r.querySelector(".i-qty").value=it[1];r.querySelector(".i-unit").value=it[2]})}
document.getElementById("rfq_template").addEventListener("change", async function () {
  const t = RFQ_TEMPLATES[this.value];
  this.value = "";
  if (!t) return;
  let mode="replace";
  if(hasRfqFormContent()){
    if(window.uiChoice){mode=await window.uiChoice("Formda zaten bilgi var. Şablonu mevcut listeye eklemek mi, formu şablonla değiştirmek mi istersiniz?",{title:"Dolu form",actions:[{value:"add",label:"Listeye Ekle"},{value:"replace",label:"Değiştir",primary:true},{value:"cancel",label:"Vazgeç"}]});}
    else if(!confirm("Formdaki bilgiler şablonla değiştirilsin mi?")){mode="cancel";}else{mode="replace";}
  }
  if(!mode||mode==="cancel")return;
  applyRfqTemplate(t,mode);
});
document.getElementById("rfq-form").onsubmit=async(e)=>{e.preventDefault();saveDeliveryPrefs();const items=[...document.querySelectorAll(".item-row")].map(r=>({product_name:r.querySelector(".i-name").value,quantity:parseFloat(r.querySelector(".i-qty").value),unit:r.querySelector(".i-unit").value||"adet"})).filter(i=>i.product_name&&i.quantity>0);if(!items.length){alert("En az bir ürün adı ve geçerli miktar girin.");return}const deadlineValue=document.getElementById("rfq_deadline").value;if(!deadlineValue){alert("Son teklif tarihini seçin.");return}const deadlineDate=window.TMTime?TMTime.fromInputDateTime(deadlineValue):new Date(deadlineValue);if(!deadlineDate){alert("Son teklif tarihini kontrol edin.");return}const submitBtn=e.target.querySelector('button[type=submit]');TMUI.busy(submitBtn,true);const deliveryCity=document.getElementById("rfq_delivery_city").value.trim(),deliveryDistrict=document.getElementById("rfq_delivery_district").value.trim(),desired=document.getElementById("rfq_desired_delivery_date").value||null;const body={title:document.getElementById("rfq_title").value,description:document.getElementById("rfq_desc").value||null,category:document.getElementById("rfq_category").value,deadline:deadlineDate.toISOString(),delivery_city:deliveryCity,delivery_district:deliveryDistrict,desired_delivery_date:desired,weight_price:parseFloat(document.getElementById("w_price").value),weight_payment:parseFloat(document.getElementById("w_payment").value),weight_delivery:parseFloat(document.getElementById("w_delivery").value),weight_shipping:parseFloat(document.getElementById("w_shipping").value),items};try{await api("/rfqs",{method:"POST",body:JSON.stringify(body)});e.target.reset();window.tmRfqFormDirty=false;document.getElementById("items").innerHTML="";addItemRow();document.getElementById("rfq_delivery_city").value=deliveryCity;document.getElementById("rfq_delivery_district").value=deliveryDistrict;initRfqFormDefaults();loadRfqs();TMUI.busy(submitBtn,false)}catch(err){alert(err.message);TMUI.busy(submitBtn,false)}};
function renderRfqList(){
  /* v0.24: eski "Detay →" etiketi "İncele" olarak yenilendi. */
  const list=document.getElementById("rfq-list");
  const search=(document.getElementById("rfq-search")?.value||"").toLowerCase().trim();
  const status=document.getElementById("rfq-status-filter")?.value||"";
  const category=document.getElementById("rfq-category-filter")?.value||"";
  const days=document.getElementById("rfq-date-filter")?.value||"";
  /* Reddedilen teklif de gelmiş tekliftir; Genel Bakış toplamıyla aynı kural. */
  const activeCount = (r) => r.quote_count||0;
  const filtered=allRfqs.filter(r=>{
    if(search && !((r.title||"")+" "+(r.description||"")).toLowerCase().includes(search)) return false;
    if(status==="decision"){ if(!(r.status==="open" && activeCount(r)>0)) return false; }
    else if(status && r.status!==status) return false;
    if(category && r.category!==category) return false;
    if(days){ const t=new Date(r.created_at||"").getTime(); if(!Number.isFinite(t) || Date.now()-t > Number(days)*86400000) return false; }
    return true;
  });
  list.innerHTML="";
  if(!allRfqs.length){
    const box=h("div",{class:"tm-empty-onboarding"});
    box.appendChild(h("h3",{},"İlk talebinizi 3 adımda oluşturun"));
    const steps=h("div",{class:"tm-empty-steps"});
    [["1. Listeni gir","Ürünleri, miktarları ve son teklif tarihini yaz."],["2. WhatsApp linki at","Tedarikçilerine özel bağlantıyı gönder."],["3. Vade dahil kıyasla","Gelen teklifleri vade düzeltmeli nakit maliyetiyle karşılaştır."]].forEach(pair=>{
      steps.appendChild(h("div",{class:"tm-empty-step"},h("strong",{},pair[0]),pair[1]));
    });
    box.appendChild(steps);
    const firstBtn=h("button",{type:"button",class:"tm-btn tm-btn-primary"},"İlk Talebini Oluştur");
    firstBtn.addEventListener("click",()=>{
      if(window.TMV024Navigate) window.TMV024Navigate("rfqs");
      setTimeout(()=>{const t=document.getElementById("rfq_title"); if(t){ t.scrollIntoView({behavior:"smooth",block:"center"}); t.focus(); }},80);
    });
    box.appendChild(firstBtn);
    list.appendChild(box);
    return;
  }
  if(!filtered.length){list.appendChild(h("p",{class:"muted"},"Filtrelere uygun talep bulunamadı."));return;}
  filtered.forEach(r=>{
    const active=activeCount(r);
    const invited=new Set((r.magic_links||[]).map(l=>l.supplier_id)).size;
    const pct=invited?Math.min(100,Math.round(active/invited*100)):0;
    const row=h("div",{class:"row tm-rfq-row"});
    row.dataset.rfqId=r.id;
    const left=h("div",{});
    const titleLine=h("div",{style:"display:flex;gap:8px;align-items:center;flex-wrap:wrap;"});
    titleLine.appendChild(h("strong",{class:"tm-rfq-title"},r.title));
    titleLine.appendChild(h("span",{class:"badge quoted"},r.category_label||r.category||"Kategori"));
    left.appendChild(titleLine);
    const meta=h("div",{class:"tm-rfq-meta"});
    meta.appendChild(h("span",{},`${r.items.length} kalem`));
    meta.appendChild(h("span",{},"·"));
    meta.appendChild(h("span",{},`${active} teklif`));
    if(r.unread_messages) meta.appendChild(h("span",{class:"badge pending"},`${r.unread_messages} yeni mesaj`));
    if(r.rejected_quote_count) meta.appendChild(h("span",{class:"badge lost"},`${r.rejected_quote_count} reddedildi`));
    left.appendChild(meta);
    const prog=h("div",{class:"tm-rfq-progress"});
    prog.appendChild(h("div",{class:"tm-rfq-progress-track"},h("div",{class:"tm-rfq-progress-bar",style:"width:"+pct+"%"})));
    prog.appendChild(h("div",{class:"tm-rfq-progress-text"},`${active}/${invited} teklif geldi`));
    left.appendChild(prog);
    row.appendChild(left);
    const deadlineMs=r.deadline?new Date(r.deadline).getTime():NaN;
    let deadlineText="-";
    if(Number.isFinite(deadlineMs)){
      const diff=deadlineMs-Date.now();
      if(diff<0) deadlineText="Süresi doldu";
      else { const dleft=Math.ceil(diff/86400000); deadlineText=dleft<=0?"Bugün son gün":dleft+" gün kaldı"; }
    }
    const right=h("div",{class:"tm-rfq-right"});
    const stCls=r.status==="awarded"?"awarded":(r.status==="open"&&active>0?"decision":"");
    const stText=r.status==="awarded"?"Onaylanan":(r.status==="open"&&active>0?"Karar Bekliyor":"Açık");
    right.appendChild(h("span",{class:"tm-rfq-status "+stCls},stText));
    right.appendChild(h("span",{class:"tm-rfq-deadline"},deadlineText));
    right.appendChild(h("button",{type:"button",class:"tm-btn tm-btn-outline","aria-label":"Talebin detayını aç: "+r.title,onclick:()=>openRfq(r.id).catch(err=>alert(err.message))},"İncele"));
    row.appendChild(right);
    list.appendChild(row);
  });
}
async function loadRfqs(){
  try{ allRfqs=await api("/rfqs"); renderOnboarding(allRfqs); renderRfqList(); if(window.TMV024AfterLoad) window.TMV024AfterLoad(); }
  catch(err){ document.getElementById("rfq-list").innerHTML=`<p class="err">${escHtml(err.message)}</p>`; }
}
function renderOnboarding(rfqs){
  const card=document.getElementById("onboarding-card");
  if(!card) return;
  const steps=[
    {key:"rfq", label:"İlk talebinizi oluşturun", done:rfqs.length>0},
    {key:"link", label:"Bir tedarikçiye teklif linki gönderin", done:rfqs.some(r=>(r.magic_links||[]).length>0)},
    {key:"quote", label:"Gelen ilk teklifi inceleyin", done:rfqs.some(r=>r.quote_count>0)},
    {key:"award", label:"Bir teklifi onaylayın", done:rfqs.some(r=>r.status==="awarded")}
  ];
  const done=steps.filter(s=>s.done).length;
  if(done===steps.length){card.hidden=true;return;}
  card.hidden=false;
  document.getElementById("onboarding-progress").textContent=done+" / "+steps.length+" tamamlandı";
  const list=document.getElementById("onboarding-steps");
  list.innerHTML="";
  steps.forEach((s,i)=>{
    const row=h("div",{style:"display:flex;gap:8px;align-items:flex-start;padding:4px 0;"});
    row.appendChild(h("span",{style:"font-weight:800;color:"+(s.done?"#15803d":"#94a3b8")+"",},s.done?"✓":String(i+1)));
    row.appendChild(h("span",{class:s.done?"muted":"",style:s.done?"text-decoration:line-through;":""},s.label));
    list.appendChild(row);
  });
  const first=steps.find(s=>!s.done);
  const btn=document.getElementById("onboarding-action");
  const labels={rfq:"İlk talebimi oluştur →",link:"Talebi aç ve tedarikçi davet et →",quote:"Gelen teklifi incele →",award:"Teklifi aç ve onayla →"};
  btn.textContent=labels[first.key]||"Devam et →";
  btn.onclick=async()=>{
    if(first.key==="rfq"){
      const tab=document.querySelector('.tab[data-view="rfqs"]'); if(tab) tab.click();
      const el=document.getElementById("rfq_title"); if(el){ el.scrollIntoView({behavior:"smooth",block:"center"}); el.focus(); }
      return;
    }
    let rfq=null;
    if(first.key==="link") rfq=rfqs.find(r=>r.status==="open" && !(r.magic_links||[]).length);
    else if(first.key==="quote") rfq=rfqs.find(r=>r.status==="open" && (r.magic_links||[]).length>0 && r.quote_count===0);
    else rfq=rfqs.find(r=>r.status!=="awarded" && r.quote_count>0);
    if(!rfq){ const l=document.getElementById("rfq-list"); if(l) l.scrollIntoView({behavior:"smooth"}); return; }
    await openRfq(rfq.id);
    showDetailTab(first.key==="award"?"offers":"suppliers");
  };
}
function showDetailTab(name) {
  const detail = document.getElementById("rfq-detail");
  if (!detail) return;
  detail.querySelectorAll("[data-detail-tab]").forEach(b => {
    const active = b.dataset.detailTab === name;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
  });
  detail.querySelectorAll("[data-detail-panel]").forEach(p => { p.hidden = p.dataset.detailPanel !== name; });
}
function closeRfqDetail() {
  const detail = document.getElementById("rfq-detail");
  if (!detail) return;
  detail.hidden = true;
  detail.innerHTML = "";
  currentRfq = null;
  const card = document.getElementById("rfq-list-card");
  if (card) {
    try { card.scrollIntoView({ behavior: "smooth", block: "start" }); }
    catch (e) { card.scrollIntoView(); }
  }
}
async function openRfq(id) {
  messageUnreadOnly = false;
  currentRfq = await api(`/rfqs/${id}`);
  const detail = document.getElementById("rfq-detail");
  detail.hidden = false;
  detail.innerHTML = "";

  detail.appendChild(h("button", { type: "button", id: "rfq-detail-close", class: "detail-back", onclick: () => closeRfqDetail() }, "← Listeye dön"));
  detail.appendChild(h("h2", {}, currentRfq.title));
  detail.appendChild(h("p", { class: "muted" }, "Kategori: " + (currentRfq.category_label || currentRfq.category || "Diğer") + (currentRfq.description ? " — " + currentRfq.description : "")));
  const deliveryBits=[];
  if(currentRfq.delivery_city||currentRfq.delivery_district)deliveryBits.push("Teslim yeri: "+[currentRfq.delivery_city,currentRfq.delivery_district].filter(Boolean).join(" / "));
  if(currentRfq.desired_delivery_date)deliveryBits.push("İstenen teslim tarihi: "+TMTime.fmtDate(currentRfq.desired_delivery_date));
  if(currentRfq.deadline)deliveryBits.push("Son teklif tarihi: "+TMTime.fmtDateTime(currentRfq.deadline));
  if(deliveryBits.length)detail.appendChild(h("p", { class: "muted", id: "rfq-delivery-info" }, deliveryBits.join(" · ")));

  const itemsList = h("ul", {});
  currentRfq.items.forEach(i => itemsList.appendChild(h("li", {}, `${i.product_name} — ${i.quantity} ${i.unit}`)));
  detail.appendChild(itemsList);

  const activeOffers = currentRfq.active_quote_count !== undefined ? currentRfq.active_quote_count : currentRfq.quote_count;
  const summaryBar = h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 8px;" });
  summaryBar.appendChild(h("span", { class: "badge quoted" }, "Aktif teklif: " + activeOffers));
  if (currentRfq.unread_messages) summaryBar.appendChild(h("span", { class: "badge pending" }, currentRfq.unread_messages + " yeni mesaj"));
  if (currentRfq.award) summaryBar.appendChild(h("span", { class: "badge won" }, "Kazanan: " + currentRfq.award.supplier_name));
  detail.appendChild(summaryBar);

  const openedId = id;
  setTimeout(() => {
    if (!detail.hidden && currentRfq && currentRfq.id === openedId) {
      try { detail.scrollIntoView({ behavior: "smooth", block: "start" }); }
      catch (e) { detail.scrollIntoView(); }
    }
  }, 90);

  const offerSection = h("div", { id: "offer-section" });
  const messagesPanel = h("div", { id: "messages-section" });
  const suppliersPanel = h("div", { id: "invite-section" });
  const reportPanel = h("div", { id: "report-section" });
  const detailTabBar = h("nav", { class: "tabs tm-detail-tabs", role: "tablist", "aria-label": "Talep bölümleri" });
  detail.appendChild(detailTabBar);
  const detailTabs = [
    ["offers", "Teklifler (" + activeOffers + ")", offerSection],
    ["messages", "Mesajlar" + (currentRfq.unread_messages ? ` (${currentRfq.unread_messages} yeni)` : ""), messagesPanel],
    ["suppliers", "Tedarikçiler", suppliersPanel],
    ["report", "Rapor ve İşlemler", reportPanel]
  ];
  detailTabs.forEach(([key, label, panel]) => {
    panel.dataset.detailPanel = key;
    const tab = h("button", { type: "button", class: "tab", role: "tab", onclick: () => showDetailTab(key) }, label);
    tab.dataset.detailTab = key;
    detailTabBar.appendChild(tab);
    detail.appendChild(panel);
  });

  const duplicateBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "Bu Talebi Tekrarla");
  duplicateBtn.addEventListener("click", async () => {
    if (!(await uiConfirm("Bu talebin ürünleri ve ağırlıklarıyla yeni bir açık talep oluşturulsun mu?", {title: "Talebi kopyala", confirmText: "Kopyala"}))) return;
    try {
      const copy = await api(`/rfqs/${id}/duplicate`, { method: "POST" });
      alert("Yeni talep oluşturuldu: " + copy.title);
      await openRfq(copy.id);
    } catch (err) { alert(err.message); }
  });
  const reportBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "PDF / Yazdır");
  reportBtn.addEventListener("click", () => openComparisonReport(id));
  const csvBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "Excel (CSV)");
  csvBtn.addEventListener("click", async () => {
    try { await exportRfqCsv(id); }
    catch (err) { alert(err.message); }
  });
  reportPanel.appendChild(h("h3", {}, "Rapor ve İşlemler"));
  reportPanel.appendChild(h("p", { class: "muted" }, "Teklifleri PDF/Excel olarak indirin, kazanan seçildiyse sipariş formu oluşturun, bu talebi kopyalayın veya yönetin."));
  reportPanel.appendChild(reportBtn);
  reportPanel.appendChild(csvBtn);
  if (currentRfq.award) {
    const orderBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "Sipariş Formu / PDF");
    orderBtn.addEventListener("click", () => openOrderForm(id));
    reportPanel.appendChild(orderBtn);
  }
  reportPanel.appendChild(duplicateBtn);

  suppliersPanel.appendChild(h("h3", {}, "Tedarikçi Seç ve Link Üret"));
  suppliersPanel.appendChild(h("p", { class: "muted" }, "Talep için uygun kategorideki tedarikçileri seçip özel teklif linki oluşturun."));
  suppliersPanel.appendChild(h("p", { class: "muted", style: "margin-top:-4px;" }, "Son teklif tarihine 48 saat ve 6 saat kaldığında, henüz teklif vermeyen tedarikçilere otomatik hatırlatma gönderilir."));
  let convList = null, msgThread = null;

  const importTools = h("div", { style: "border:1px solid #cbd5e1;padding:12px;border-radius:10px;margin:10px 0;background:#f8fafc;" });
  importTools.appendChild(h("div", { style: "font-weight:700;margin-bottom:6px;" }, "Toplu Tedarikçi Yükle"));
  importTools.appendChild(h("p", { class: "muted", style: "margin:0 0 8px;" }, "Excel (.xlsx) veya CSV dosyasıyla birden fazla tedarikçiyi aynı anda ekleyip bu talebe davet edin. Yüklenen firmalar bu talebin kategorisine de eklenir."));
  const importBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "Excel/CSV Yükle");
  const templateBtn = h("button", { type: "button", class: "tm-btn tm-btn-outline" }, "Şablon İndir");
  const fileInput = h("input", { type: "file", accept: ".csv,.xlsx", style: "display:none;" });
  importTools.appendChild(importBtn);
  importTools.appendChild(templateBtn);
  importTools.appendChild(fileInput);
  suppliersPanel.appendChild(importTools);

  templateBtn.addEventListener("click", () => {
    const rows = [
      ["Firma Adı", "E-posta", "Telefon", "Şehir", "Kategori"],
      ["Örnek Tedarikçi A.Ş.", "tedarikci@example.com", "05551234567", "İstanbul", ""]
    ];
    const csvText = "\ufeff" + rows.map(row => row.map(value => '"' + String(value).replace(/"/g, '""') + '"').join(",")).join("\r\n");
    const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "teklifmotoru-tedarikci-sablonu.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  const linksArea = h("div", { style: "margin-top:10px;" });
  function renderInviteLinks(links) {
    linksArea.innerHTML = "";
    linksArea.appendChild(h("h4", {}, "Oluşturulan Linkler:"));
    if (!links || !links.length) {
      linksArea.appendChild(h("p", { class: "muted" }, "Davet linki oluşturulmadı."));
      return;
    }
    links.forEach(l => {
      const fullUrl = l.magic_url || l.url;
      const inp = h("input", { type: "text", value: fullUrl, readonly: "true", style: "width:55%;margin-right:6px;display:inline-block;" });
      const copyBtn = h("button", { type: "button", style: "margin:0 4px 0 0;" }, "Kopyala");
      copyBtn.addEventListener("click", () => {
        inp.select();
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(fullUrl);
        else { try { document.execCommand("copy"); } catch (e) {} }
        copyBtn.textContent = "Kopyalandı ✓";
      });
      const actions = [copyBtn];
      let phone = (l.supplier_phone || "").replace(/\D/g, "");
      if (phone.length === 10) phone = "90" + phone;
      else if (phone.startsWith("0")) phone = "90" + phone.slice(1);
      const msg = "Merhaba " + l.supplier_name + ", '" + currentRfq.title + "' için fiyat teklifi isteğimiz var. Teklif vermek için: " + fullUrl;
      actions.push(h("a", { href: "https://wa.me/" + (phone || "") + "?text=" + encodeURIComponent(msg), target: "_blank", rel: "noopener", style: "display:inline-block;background:#16a34a;color:#fff;padding:9px 13px;border-radius:9px;text-decoration:none;font-size:13px;font-weight:600;margin:0 4px;" }, phone ? "WhatsApp" : "WhatsApp'ta Paylaş"));
      if (l.supplier_email) {
        actions.push(h("a", { href: "mailto:" + l.supplier_email + "?subject=" + encodeURIComponent("Teklif isteği: " + currentRfq.title) + "&body=" + encodeURIComponent(msg), style: "display:inline-block;background:#0f172a;color:#fff;padding:9px 13px;border-radius:9px;text-decoration:none;font-size:13px;font-weight:600;margin:0 4px;" }, "E-posta"));
      }
      const row = h("div", { style: "margin-bottom:10px;padding:10px;background:#f8fafc;border-radius:10px;border:1px solid #e2e8f0;" },
        h("div", { style: "font-weight:bold;font-size:13px;margin-bottom:6px;" }, l.supplier_name + (l.supplier_phone ? " · " + l.supplier_phone : "")),
        inp, ...actions);
      linksArea.appendChild(row);
    });
  }

  const allSups = await api("/suppliers");
  const sups = allSups.filter(s => (s.categories || "").split(",").includes(currentRfq.category));
  const invitedIds = new Set();
  try {
    const invRes = await api(`/rfqs/${id}/invitations`);
    (invRes.invitations || []).forEach(l => invitedIds.add(l.supplier_id));
  } catch (e) {}
  const supBox = h("div", { style: "border:1px solid #cbd5e1;padding:10px;border-radius:10px;margin-bottom:10px;background:#f8fafc;" });
  const checks = [];
  if (!sups.length) {
    supBox.appendChild(h("p", { class: "muted", style: "margin:0;" }, "Bu kategoride uygun tedarikçi yok. 'Tedarikçiler' sekmesinden bu kategoriyi seçerek tedarikçi ekleyin."));
  }
  sups.forEach(s => {
    const alreadyInvited = invitedIds.has(s.id);
    const cb = h("input", { type: "checkbox", value: s.id, style: "width:auto;margin-right:8px;" });
    if (alreadyInvited) cb.disabled = true;
    const lbl = h("label", { class: "checkbox", style: "margin:6px 0;" }, cb, s.name + (s.directory ? " (Dizin)" : "") + (s.email ? " (" + s.email + ")" : "") + (alreadyInvited ? " — Davet edildi" : ""));
    supBox.appendChild(lbl);
    checks.push(cb);
  });
  suppliersPanel.appendChild(supBox);

  importBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) { alert("Dosya en fazla 2 MB olabilir."); fileInput.value = ""; return; }
    const fd = new FormData();
    fd.append("file", file);
    TMUI.busy(importBtn, true, "Yükleniyor...");
    try {
      const res = await fetch(API + "/rfqs/" + id + "/suppliers/import", {
        method: "POST",
        headers: token ? { "Authorization": "Bearer " + token } : {},
        body: fd
      });
      let data = null;
      try { data = await res.json(); } catch (e) {}
      if (!res.ok) {
        const detail = data && data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : "Tedarikçi listesi yüklenemedi.";
        throw new Error(detail);
      }
      let summary = data.imported + " yeni tedarikçi eklendi, " + data.updated + " güncellendi.";
      if (data.skipped) summary += " " + data.skipped + " satır atlandı.";
      summary += data.email_enabled ? " Davet e-postaları gönderildi." : " E-posta şu an kapalı; linkleri kopyalayıp WhatsApp ile paylaşabilirsiniz.";
      if (data.errors && data.errors.length) {
        summary += "\n\nİlk hatalar:\n" + data.errors.slice(0, 5).map(e => "Satır " + e.row + ": " + e.message).join("\n");
      }
      alert(summary);
      renderInviteLinks(data.links || []);
      if (convList) loadRfqConversations(id, convList, msgThread);
      loadSuppliers();
    } catch (err) {
      alert(err.message || "Tedarikçi listesi yüklenemedi.");
    } finally {
      TMUI.busy(importBtn, false);
      fileInput.value = "";
    }
  });

  const generateBtn = h("button", {}, "Linkleri Üret");
  generateBtn.addEventListener("click", async () => {
    const ids = checks.filter(c => c.checked).map(c => parseInt(c.value));
    if (!ids.length) { alert("En az bir tedarikçi seçin"); return; }
    try {
      const res = await api(`/rfqs/${id}/magic-links`, { method: "POST", body: JSON.stringify({ supplier_ids: ids }) });
      renderInviteLinks(res.links || []);
      if (convList) loadRfqConversations(id, convList, msgThread);
    } catch (err) { alert(err.message); }
  });
  suppliersPanel.appendChild(generateBtn);
  suppliersPanel.appendChild(linksArea);

  messagesPanel.appendChild(h("h3", {}, "Tedarikçilerle Mesajlaşma"));
  messagesPanel.appendChild(h("p", { class: "muted" }, "Sorular ve cevaplar platform içinde kalır. Fiyat veya teslim süresi revizyonları tedarikçinin teklif formundan güncellenmelidir."));
  const unreadFilter = h("input", { type: "checkbox", style: "width:auto;" });
  unreadFilter.addEventListener("change", () => { messageUnreadOnly = unreadFilter.checked; loadRfqConversations(id, convList, msgThread); });
  messagesPanel.appendChild(h("label", { class: "checkbox", style: "margin:4px 0 8px;" }, unreadFilter, "Sadece okunmamış sohbetleri göster"));
  convList = h("div", {});
  msgThread = h("div", { style: "margin-top:10px;" });
  messagesPanel.appendChild(convList);
  messagesPanel.appendChild(msgThread);
  await loadRfqConversations(id, convList, msgThread);
  showDetailTab(activeOffers > 0 || currentRfq.quote_count > 0 ? "offers" : "suppliers");

  offerSection.appendChild(h("h3", {}, "Gelen Teklifler ve Puanlar"));
  offerSection.appendChild(h("p", { class: "muted" }, "Teklifler final puanına göre sıralanır. Sistem önerisi yol gösterir; nihai kararı siz verirsiniz. Onaylamak için Onayla, yeniden teklif istemek için Reddet'i kullanın."));
  const [scoreRes, quotesRes] = await Promise.all([api(`/rfqs/${id}/score`), api(`/rfqs/${id}/quotes`)]);
  const quoteById = {};
  (quotesRes.quotes || []).forEach(q => { quoteById[q.id] = q; });
  const rejectedQuotes = (quotesRes.quotes || []).filter(q => q.rejected);
  if (!scoreRes.scores || !scoreRes.scores.length) {
    offerSection.appendChild(h("p", { class: "muted" }, rejectedQuotes.length ? "Değerlendirilecek aktif teklif kalmadı. Reddedilen teklifler aşağıda listeleniyor." : (scoreRes.message || "Henüz teklif yok.")));
  } else {
    const cardsWrap = h("div", {});
    const compareDetails = h("details", { style: "margin-bottom:12px;border:1px solid #e2e8f0;border-radius:10px;padding:10px 12px;background:#fff;" });
    compareDetails.appendChild(h("summary", { style: "cursor:pointer;font-weight:700;" }, "Karşılaştırma tablosu"));
    const compareWrap = h("div", { class: "table-wrap" });
    const compareTable = h("table", {});
    const ctHead = h("thead", {});
    ctHead.innerHTML = "<tr><th>Tedarikçi</th><th>Toplam</th><th>Teslim</th><th>Vade</th><th>Nakliye</th><th>Final</th></tr>";
    compareTable.appendChild(ctHead);
    const tableBody = h("tbody", {});
    compareTable.appendChild(tableBody);
    compareWrap.appendChild(compareTable);
    compareDetails.appendChild(compareWrap);
    scoreRes.scores.forEach((s, idx) => {
      const q = quoteById[s.quote_id] || {};
      const isWinner = !!(currentRfq.award && currentRfq.award.quote_id === s.quote_id);
      const card = h("div", { style: `border:1px solid ${isWinner ? "#10b981" : s.recommended ? "#60a5fa" : "#e2e8f0"};border-radius:14px;padding:14px;margin-bottom:12px;background:${isWinner ? "#f0fdf4" : s.recommended ? "#eff6ff" : "#ffffff"};` });
      card.dataset.quoteId = s.quote_id;
      card.dataset.final = s.final_score;
      card.dataset.total = s.total;
      card.dataset.delivery = s.delivery_days;
      card.dataset.payment = s.payment_terms_days;
      card.dataset.shipping = s.shipping_included ? "1" : "0";
      card.dataset.scorePrice = s.score_price;
      card.dataset.scorePayment = s.score_payment;
      card.dataset.scoreDelivery = s.score_delivery;
      card.dataset.scoreShipping = s.score_shipping;
      const comparisonRow = h("tr", {});
      comparisonRow.dataset.final = s.final_score;
      comparisonRow.dataset.total = s.total;
      comparisonRow.dataset.delivery = s.delivery_days;
      comparisonRow.dataset.payment = s.payment_terms_days;
      comparisonRow.dataset.shipping = s.shipping_included ? "1" : "0";
      comparisonRow.dataset.scorePrice = s.score_price;
      comparisonRow.dataset.scorePayment = s.score_payment;
      comparisonRow.dataset.scoreDelivery = s.score_delivery;
      comparisonRow.dataset.scoreShipping = s.score_shipping;
      comparisonRow.appendChild(h("td", { style: "font-weight:700;" }, s.supplier_name + (isWinner ? " 🏆" : "") + (s.recommended ? " ⭐" : "")));
      comparisonRow.appendChild(h("td", { style: "text-align:right;white-space:nowrap;" }, s.total.toLocaleString("tr-TR") + " TL"));
      comparisonRow.appendChild(h("td", { style: "text-align:right;white-space:nowrap;" }, s.delivery_days + " gün"));
      comparisonRow.appendChild(h("td", { style: "text-align:right;white-space:nowrap;" }, s.payment_terms_days + " gün"));
      comparisonRow.appendChild(h("td", {}, s.shipping_included ? "Dahil" : "Dahil değil"));
      comparisonRow.appendChild(h("td", { style: "text-align:right;font-weight:800;" }, String(s.final_score)));
      tableBody.appendChild(comparisonRow);
      const head = h("div", { style: "display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;" });
      const titleBox = h("div", {});
      titleBox.appendChild(h("div", { style: "font-size:17px;font-weight:800;" }, `Sistem sırası #${idx + 1} · ${s.supplier_name}`));
      const badgeLine = h("div", { style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;" });
      badgeLine.appendChild(h("span", { class: "badge quoted" }, `Final: ${s.final_score} / 100`));
      if (s.recommended) badgeLine.appendChild(h("span", { class: "badge won" }, "⭐ Sistem önerisi"));
      if (isWinner) badgeLine.appendChild(h("span", { class: "badge won" }, "🏆 Onaylandı"));
      if (q.expired) badgeLine.appendChild(h("span", { class: "badge expired" }, "Geçerliliği doldu"));
      titleBox.appendChild(badgeLine);
      head.appendChild(titleBox);
      head.appendChild(h("div", { style: "font-size:21px;font-weight:800;color:#1d4ed8;white-space:nowrap;" }, s.total.toLocaleString("tr-TR") + " TL"));
      card.appendChild(head);
      const metaGrid = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin:12px 0;" });
      const dateText = q.created_at ? TMTime.fmtDateTime(q.created_at) : "-";
      const validText = q.valid_until ? TMTime.fmtDate(q.valid_until) : "Belirtilmedi";
      [["Teslim", s.delivery_days + " gün"], ["Ödeme vadesi", s.payment_terms_days + " gün"], ["Nakliye", s.shipping_included ? "Fiyata dahil" : "Fiyata dahil değil"], ["Teklif geçerliliği", validText], ["Teklif tarihi", dateText]].forEach(([label, value]) => {
        const cell = h("div", { style: "background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:7px 9px;" });
        cell.appendChild(h("div", { class: "muted", style: "font-size:11px;" }, label));
        cell.appendChild(h("strong", { style: "font-size:13px;" }, value));
        metaGrid.appendChild(cell);
      });
      card.appendChild(metaGrid);
      const scoresBox = h("div", { style: "display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;font-size:12px;margin-bottom:10px;" });
      [["Fiyat", s.score_price, "#2563eb"], ["Vade", s.score_payment, "#4f46e5"], ["Teslim hızı", s.score_delivery, "#0d9488"], ["Nakliye", s.score_shipping, "#f59e0b"]].forEach(([label, value, color]) => {
        const line = h("div", {});
        const top = h("div", { style: "display:flex;justify-content:space-between;align-items:center;" });
        top.appendChild(h("span", { class: "muted" }, label));
        top.appendChild(h("strong", {}, Number(value).toFixed(1)));
        line.appendChild(top);
        const bar = h("div", { style: "height:6px;background:#e2e8f0;border-radius:999px;overflow:hidden;margin-top:3px;" });
        bar.appendChild(h("div", { style: `height:100%;width:${Math.max(0, Math.min(100, Number(value)))}%;background:${color};` }));
        line.appendChild(bar);
        scoresBox.appendChild(line);
      });
      card.appendChild(scoresBox);
      const actions = h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;align-items:center;" });
      const detailBox = h("div", { style: "display:none;margin-top:12px;border-top:1px dashed #cbd5e1;padding-top:10px;" });
      const detailBtn = h("button", { type: "button", style: "background:#e2e8f0;color:#0f172a;box-shadow:none;" }, "Teklifi İncele");
      detailBtn.addEventListener("click", () => {
        const isOpen = detailBox.style.display !== "none";
        detailBox.style.display = isOpen ? "none" : "block";
        detailBtn.textContent = isOpen ? "Teklifi İncele" : "Detayı Kapat";
      });
      actions.appendChild(detailBtn);
      if (currentRfq.status !== "awarded") {
        const acceptBtn = h("button", { type: "button", style: "background:#16a34a;" }, "✅ Onayla");
        acceptBtn.addEventListener("click", async () => {
          if (!(await uiConfirm(`${s.supplier_name} teklifi onaylansın mı? Bu seçimle talep kapanır ve diğer tedarikçiler bilgilendirilir.`, {title: "Teklifi onayla", confirmText: "Onayla"}))) return;
          acceptBtn.disabled = true;
          try {
            await api(`/rfqs/${id}/award`, { method: "POST", body: JSON.stringify({ quote_id: s.quote_id }) });
            alert("Teklif onaylandı.");
            await openRfq(id);
          } catch (err) { alert(err.message); acceptBtn.disabled = false; }
        });
        const rejectBtn = h("button", { type: "button", style: "background:#fff;color:#b91c1c;border:1px solid #fca5a5;box-shadow:none;" }, "Reddet");
        rejectBtn.addEventListener("click", async () => {
          const reason = await uiPrompt("Reddetme nedeninizi yazın (isteğe bağlı). Tedarikçi aynı linkten teklifini revize edebilir:", "", {title: "Teklifi reddet", confirmText: "Reddet", placeholder: "İsteğe bağlı"});
          if (reason === null) return;
          rejectBtn.disabled = true;
          try {
            await api(`/rfqs/${id}/quotes/${s.quote_id}/reject`, { method: "POST", body: JSON.stringify({ reason }) });
            alert("Teklif reddedildi. Tedarikçi revize edebilir.");
            await openRfq(id);
          } catch (err) { alert(err.message); rejectBtn.disabled = false; }
        });
        actions.appendChild(acceptBtn);
        actions.appendChild(rejectBtn);
      } else if (isWinner) {
        actions.appendChild(h("span", { class: "badge won" }, "Bu teklif onaylandı"));
      } else {
        actions.appendChild(h("span", { class: "badge lost" }, "Başka teklif onaylandı"));
      }
      card.appendChild(actions);
      detailBox.appendChild(h("h4", { style: "margin:0 0 8px;" }, "Teklif Detayı"));
      const detailTable = h("table", {});
      const dtHead = h("thead", {});
      dtHead.innerHTML = "<tr><th>Ürün</th><th>Miktar</th><th>Birim fiyat</th><th>Satır toplamı</th></tr>";
      detailTable.appendChild(dtHead);
      const dtBody = h("tbody", {});
      currentRfq.items.forEach(it => {
        const qi = (q.items || []).find(x => x.rfq_item_id === it.id);
        const unit = qi ? Number(qi.unit_price) : null;
        dtBody.appendChild(h("tr", {}, h("td", {}, it.product_name), h("td", {}, `${it.quantity} ${it.unit}`), h("td", {}, unit !== null ? unit.toLocaleString("tr-TR") + " TL" : "-"), h("td", {}, unit !== null ? (unit * it.quantity).toLocaleString("tr-TR") + " TL" : "-")));
      });
      detailTable.appendChild(dtBody);
      detailBox.appendChild(detailTable);
      detailBox.appendChild(h("p", { style: "margin:8px 0 2px;" }, h("strong", {}, "Tedarikçi notu: "), q.notes || "Not girilmemiş."));
      const contact = [q.supplier && q.supplier.email, q.supplier && q.supplier.phone].filter(Boolean).join(" · ");
      if (contact) detailBox.appendChild(h("p", { class: "muted", style: "margin:2px 0;" }, "İletişim: " + contact));
      detailBox.appendChild(h("p", { class: "muted", style: "margin:2px 0;" }, "Fiyat değişikliği tedarikçi tarafından teklif formundan yapılmalıdır."));
      card.appendChild(detailBox);
      cardsWrap.appendChild(card);
    });

    const sortKey = h("select", { style: "width:auto;margin:0;min-width:230px;" });
    [["final", "Sistem sırası / Final puanı"], ["total", "Toplam fiyat"], ["delivery", "Teslim süresi"], ["payment", "Ödeme vadesi"], ["shipping", "Nakliye durumu"], ["scorePrice", "Fiyat puanı"], ["scorePayment", "Vade puanı"], ["scoreDelivery", "Teslim puanı"], ["scoreShipping", "Nakliye puanı"]].forEach(([value, label]) => sortKey.appendChild(h("option", { value }, label)));
    const sortDir = h("select", { style: "width:auto;margin:0;min-width:210px;" });
    [["asc", "Artan ↑ (düşük → yüksek)"], ["desc", "Azalan ↓ (yüksek → düşük)"]].forEach(([value, label]) => sortDir.appendChild(h("option", { value }, label)));
    sortDir.value = "desc";
    function sortOfferCards() {
      const key = sortKey.value, dir = sortDir.value;
      const sortItems = (parent) => {
        const items = Array.from(parent.children);
        items.sort((a, b) => {
          const av = parseFloat(a.dataset[key] || "0"), bv = parseFloat(b.dataset[key] || "0");
          return dir === "asc" ? av - bv : bv - av;
        });
        items.forEach(c => parent.appendChild(c));
      };
      sortItems(cardsWrap);
      sortItems(tableBody);
    }
    sortKey.addEventListener("change", () => {
      sortDir.value = ["total", "delivery"].includes(sortKey.value) ? "asc" : "desc";
      sortOfferCards();
    });
    sortDir.addEventListener("change", sortOfferCards);
    const sortBar = h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:10px;margin-bottom:12px;" },
      h("span", { class: "muted", style: "font-weight:600;" }, "Sırala:"), sortKey, sortDir,
      h("span", { class: "muted" }, "Sistem sırası final puanına göre sabittir. Fiyat artan = en düşük önce; teslim artan = en kısa önce."));
    offerSection.appendChild(sortBar);
    offerSection.appendChild(compareDetails);
    offerSection.appendChild(cardsWrap);
    sortOfferCards();
  }
  if (rejectedQuotes.length) {
    const rejectedBox = h("div", { style: "margin-top:16px;" });
    rejectedBox.appendChild(h("h4", {}, `Reddedilen Teklifler (${rejectedQuotes.length})`));
    rejectedBox.appendChild(h("p", { class: "muted" }, "Reddedilen teklifler puanlamaya dahil edilmez. Tedarikçi aynı linkten teklifini revize ederse yeniden aktif listeye döner."));
    rejectedQuotes.forEach(q => {
      const item = h("div", { style: "border:1px dashed #fca5a5;background:#fef2f2;border-radius:10px;padding:10px;margin-bottom:8px;" });
      item.appendChild(h("strong", {}, `${q.supplier.name} · ${Number(q.total).toLocaleString("tr-TR")} TL`));
      item.appendChild(h("div", { class: "muted" }, "Reddetme nedeni: " + (q.rejection_reason || "Belirtilmedi")));
      item.appendChild(h("div", { class: "muted" }, "Tedarikçi revize edebilir. Yeni teklif geldiğinde burada otomatik olarak aktif listeye döner."));
      rejectedBox.appendChild(item);
    });
    offerSection.appendChild(rejectedBox);
  }

  if (currentRfq.award) {
    offerSection.appendChild(h("h3", {}, "Kazanan Tedarikçiyi Değerlendir"));
    const ratingBox = h("div", { style: "border:1px solid #cbd5e1;padding:12px;border-radius:10px;background:#f8fafc;" });
    ratingBox.appendChild(h("p", { class: "muted", style: "margin-top:0;" }, currentRfq.award.supplier_name + " için değerlendirmeniz"));
    const scoreSel = h("select", {});
    [5, 4, 3, 2, 1].forEach(v => scoreSel.appendChild(h("option", { value: String(v) }, "⭐".repeat(v) + " (" + v + ") / 5")));
    scoreSel.value = currentRfq.rating ? String(currentRfq.rating.score) : "5";
    const ratingComment = h("textarea", { placeholder: "Deneyiminizi kısaca anlatın (isteğe bağlı)" });
    ratingComment.value = currentRfq.rating ? currentRfq.rating.comment : "";
    const ratingSave = h("button", { type: "button" }, currentRfq.rating ? "Değerlendirmeyi Güncelle" : "Değerlendirmeyi Kaydet");
    ratingSave.addEventListener("click", async () => {
      ratingSave.disabled = true;
      try {
        await api(`/rfqs/${id}/rating`, { method: "POST", body: JSON.stringify({ score: parseInt(scoreSel.value), comment: ratingComment.value }) });
        alert("Değerlendirme kaydedildi.");
        openRfq(id);
      } catch (err) { alert(err.message); ratingSave.disabled = false; }
    });
    ratingBox.appendChild(h("label", {}, "Puan", scoreSel));
    ratingBox.appendChild(h("label", {}, "Yorum", ratingComment));
    ratingBox.appendChild(ratingSave);
    offerSection.appendChild(ratingBox);
  }
  if (window.TMV023EnhanceOffer) { try { window.TMV023EnhanceOffer(id); } catch (e) {} }
  loadRfqs();
}
document.getElementById("supplier-form").onsubmit=async(e)=>{e.preventDefault();const cats=[...document.querySelectorAll(".sup-cat:checked")].map(c=>c.value);if(!cats.length){alert("Tedarikçi için en az bir kategori seçin.");return}try{await api("/suppliers",{method:"POST",body:JSON.stringify({name:document.getElementById("sup_name").value,email:document.getElementById("sup_email").value||null,phone:document.getElementById("sup_phone").value||null,categories:cats.join(",")})});e.target.reset();loadSuppliers()}catch(err){alert(err.message)}};
function renderSupplierList(){
  const list=document.getElementById("supplier-list");
  const search=(document.getElementById("supplier-search")?.value||"").toLowerCase().trim();
  const sups=allSuppliers.filter(s=>{
    if(!search) return true;
    const cats=(s.categories||"").split(",").filter(Boolean).map(c=>{const x=CATEGORIES.find(y=>y.key===c);return x?x.label:c;}).join(", ");
    return [s.name,s.email,s.phone,s.city,s.about,cats].filter(Boolean).join(" ").toLowerCase().includes(search);
  });
  list.innerHTML="";
  if(!allSuppliers.length){list.appendChild(h("p",{},"Henüz tedarikçi yok."));return;}
  if(!sups.length){list.appendChild(h("p",{class:"muted"},"Aramanıza uygun tedarikçi bulunamadı."));return;}
  sups.forEach(s=>{
    const cats=(s.categories||"").split(",").filter(Boolean).map(c=>{const x=CATEGORIES.find(y=>y.key===c);return x?x.label:c;}).join(", ");
    const row=h("div",{class:"row"});
    row.appendChild(h("strong",{},(s.name||"")+(s.directory?" (Dizin)":"")+(s.city?" · "+s.city:"")));
    const right=h("span",{},(s.email||"")+" "+(s.phone||"")+" ");
    right.appendChild(h("span",{class:"muted"},cats||"Kategori seçilmedi"));
    row.appendChild(right);
    list.appendChild(row);
  });
}
async function loadSuppliers(){
  const list=document.getElementById("supplier-list");
  try { allSuppliers=await api("/suppliers"); renderSupplierList(); }
  catch (err) { list.innerHTML=`<p class="err">${escHtml(err.message)}</p>`; }
}


function parseKobiDeepLink(link) {
  const m = String(link || "").match(/^\/kobi#rfq-(\d+)(?:-(offers|messages)(?:-(\d+))?)?$/);
  if (!m) return null;
  return { rfqId: parseInt(m[1]), kind: m[2] || "detail", supplierId: m[3] ? parseInt(m[3]) : null };
}
async function openKobiDeepLink(link) {
  const target = parseKobiDeepLink(link);
  if (!target) return false;
  await openRfq(target.rfqId);
  if (target.kind === "offers") {
    showDetailTab("offers");
    const el = document.getElementById("offer-section");
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    return true;
  }
  if (target.kind === "messages") {
    showDetailTab("messages");
    const sec = document.getElementById("messages-section");
    if (sec) sec.scrollIntoView({ behavior: "smooth", block: "start" });
    if (target.supplierId) {
      const btn = document.querySelector(`button[data-conv-supplier="${target.supplierId}"]`);
      if (btn) btn.click();
    }
    return true;
  }
  const detail = document.getElementById("rfq-detail");
  if (detail) detail.scrollIntoView({ behavior: "smooth", block: "start" });
  return true;
}
async function openLegacyNotification(n) {
  const title = n.title || "";
  const isMessage = title.endsWith(" mesaj gönderdi");
  const rfqs = await api("/rfqs");
  const rfq = rfqs.find(r => (n.body || "").includes(r.title));
  if (!rfq) {
    const el = document.getElementById("rfq-list");
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    return false;
  }
  await openRfq(rfq.id);
  showDetailTab(isMessage ? "messages" : "offers");
  if (isMessage) {
    const supplierName = title.replace(/ mesaj gönderdi$/, "").trim();
    const convBtn = [...document.querySelectorAll("button[data-conv-supplier]")].find(b => b.dataset.convName === supplierName);
    if (convBtn) { convBtn.click(); return true; }
  }
  const target = document.getElementById("offer-section");
  if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
  return true;
}
window.addEventListener("hashchange", () => {
  if (location.hash && location.hash.startsWith("#rfq-")) openKobiDeepLink("/kobi" + location.hash).catch(() => {});
});

function toggleNotifications(){const p=document.getElementById("notif-panel");p.hidden=!p.hidden;if(!p.hidden)loadNotifications()}
async function loadNotifications(){
  const list=document.getElementById("notif-list");
  const count=document.getElementById("notif-count");
  try{
    const data=await api("/notifications");
    if(count) count.textContent=data.unread?String(data.unread):"";
    const bell=document.getElementById("tm-notif-bell");
    if(bell){bell.style.display="";bell.setAttribute("aria-label",data.unread?`Bildirimler, ${data.unread} okunmamış`:"Bildirimler");bell.title=data.unread?`${data.unread} okunmamış bildirim`:"Bildirimler"}
    list.innerHTML="";
    if(!data.notifications.length) list.appendChild(h("p",{class:"muted"},"Henüz bildiriminiz yok."));
    data.notifications.forEach(n=>{
      const row=h("div",{class:"row"});
      const left=h("div",{});
      left.appendChild(h("strong",{},(n.read?"":"● ")+n.title));
      left.appendChild(h("div",{class:"muted"},n.body));
      const when=n.created_at?TMTime.fmtDateTime(n.created_at):"";
      left.appendChild(h("div",{class:"muted"},when));
      row.appendChild(left);
      if (parseKobiDeepLink(n.link)) {
        const openBtn = h("button", { type: "button" }, "Aç");
        openBtn.addEventListener("click", async () => {
          openBtn.disabled = true;
          try {
            if (!n.read) await api(`/notifications/${n.id}/read`, { method: "POST" });
            await openKobiDeepLink(n.link);
            loadNotifications();
          } catch (err) { alert(err.message); openBtn.disabled = false; }
        });
        row.appendChild(openBtn);
      } else if (n.link === "/kobi") {
        const goBtn = h("button", { type: "button" }, "Aç");
        goBtn.addEventListener("click", async () => {
          goBtn.disabled = true;
          try {
            if (!n.read) await api(`/notifications/${n.id}/read`, { method: "POST" });
            await openLegacyNotification(n);
            loadNotifications();
          } catch (err) { alert(err.message); goBtn.disabled = false; }
        });
        row.appendChild(goBtn);
      } else if (!n.read) {
        const btn = h("button", { type: "button" }, "Okundu");
        btn.addEventListener("click", async () => { try { await api(`/notifications/${n.id}/read`, { method: "POST" }); loadNotifications(); } catch (err) { alert(err.message); } });
        row.appendChild(btn);
      }
      list.appendChild(row);
    });
    list.appendChild(h("p",{class:"muted"},data.email_enabled?"Otomatik e-posta bildirimleri açık.":"Otomatik e-posta şu an kapalı; bildirimler burada görünür."));
  }catch(err){list.innerHTML=`<p class="err">${escHtml(err.message)}</p>`}
}
async function markAllRead(){try{await api("/notifications/read-all",{method:"POST"});loadNotifications()}catch(err){alert(err.message)}}
document.getElementById("pw-new").addEventListener("input",function(){TMUI.renderPasswordRules(document.getElementById("pw-rules"),this.value);});
TMUI.renderPasswordRules(document.getElementById("pw-rules"),"");
document.getElementById("change-pw-form").addEventListener("submit",async(e)=>{
  e.preventDefault();
  const cur=document.getElementById("pw-current").value;
  const np=document.getElementById("pw-new").value;
  const np2=document.getElementById("pw-new2").value;
  if(np!==np2){alert("Girdiğiniz yeni şifreler aynı değil.");return;}
  const errs=passwordErrors(np);
  if(errs.length){alert("Şifre kuralları: "+errs.join(", ")+".");return;}
  const btn=e.target.querySelector("button[type=submit]");
  TMUI.busy(btn,true,"Değiştiriliyor...");
  try{
    const data=await api("/auth/change-password",{method:"POST",body:JSON.stringify({current_password:cur,new_password:np})});
    token=data.token;localStorage.setItem("token",token);
    e.target.reset();TMUI.renderPasswordRules(document.getElementById("pw-rules"),"");
    TMUI.busy(btn,false);
    alert("Şifreniz değiştirildi. Diğer cihazlardaki oturumlar kapatıldı.");
  }catch(err){TMUI.busy(btn,false);alert(err.message);}
});
document.getElementById("rfq-category-filter").innerHTML += CATEGORIES.map(c=>`<option value="${c.key}">${c.label}</option>`).join("");
["rfq-search","rfq-status-filter","rfq-category-filter","rfq-date-filter"].forEach(id=>document.getElementById(id).addEventListener("input",renderRfqList));
document.getElementById("supplier-search").addEventListener("input",renderSupplierList);
document.getElementById("dir_category").innerHTML += CATEGORIES.map(c=>`<option value="${c.key}">${c.label}</option>`).join("");
document.getElementById("directory-form").onsubmit=(e)=>{e.preventDefault();loadDirectory()};
async function loadDirectory(){
  const list=document.getElementById("directory-list");
  try{
    const params=new URLSearchParams();
    const q=document.getElementById("dir_q").value.trim();
    const cat=document.getElementById("dir_category").value;
    if(q) params.set("q",q);
    if(cat) params.set("category",cat);
    const rows=await api("/directory?"+params.toString());
    list.innerHTML="";
    if(!rows.length){list.appendChild(h("p",{class:"muted"},"Aramanıza uygun dizin tedarikçisi bulunamadı."));return}
    rows.forEach(s=>{
      const cats=(s.categories||"").split(",").filter(Boolean).map(c=>{const x=CATEGORIES.find(y=>y.key===c);return x?x.label:c}).join(", ");
      const row=h("div",{class:"row"});
      const left=h("div",{});
      left.appendChild(h("strong",{},s.name));
      if(s.city) left.appendChild(h("span",{class:"muted"}," · "+s.city));
      left.appendChild(h("div",{class:"muted"},cats||"Kategori belirtilmedi"));
      const ratingText = s.rating_count ? `⭐ ${s.rating_avg} / 5 · ${s.rating_count} değerlendirme` : "Henüz değerlendirme yok";
      left.appendChild(h("div",{class:"muted"},ratingText));
      if(s.about) left.appendChild(h("div",{},s.about));
      const contact=[s.email,s.phone].filter(Boolean).join(" · ");
      if(contact) left.appendChild(h("div",{class:"muted"},contact));
      else left.appendChild(h("div",{class:"muted"},"İletişim bilgileri onaylı alıma kadar gizlidir."));
      const actions=h("div",{style:"display:flex;gap:6px;flex-wrap:wrap;align-items:center;"});
      const inviteBtn=h("button",{type:"button"},"Talebe Davet Et");
      inviteBtn.addEventListener("click",function(){ openDirectoryInvite(s); });
      actions.appendChild(inviteBtn);
      row.appendChild(left);
      row.appendChild(actions);
      list.appendChild(row);
    });
  }catch(err){list.innerHTML=`<p class="err">${escHtml(err.message)}</p>`}
}

function closeDirectoryInvite(){ const old=document.getElementById("tm-dir-invite-modal"); if(old) old.remove(); }
async function openDirectoryInvite(s){
  closeDirectoryInvite();
  const overlay=h("div",{id:"tm-dir-invite-modal",style:"position:fixed;inset:0;z-index:4500;background:rgba(15,23,42,.55);display:flex;align-items:flex-start;justify-content:center;padding:22px 12px;overflow-y:auto;"});
  const box=h("div",{style:"width:min(620px,100%);background:#fff;border-radius:16px;padding:18px;margin:auto;box-shadow:0 24px 70px rgba(15,23,42,.35);"});
  const head=h("div",{style:"display:flex;justify-content:space-between;gap:10px;align-items:flex-start;"});
  head.appendChild(h("h3",{style:"margin:0;"},"Talebe Davet Et"));
  const closeTop=h("button",{type:"button"},"Kapat"); closeTop.addEventListener("click",closeDirectoryInvite); head.appendChild(closeTop);
  box.appendChild(head);
  box.appendChild(h("p",{class:"muted"},"Hangi açık talebe davet göndermek istersiniz? Tedarikçi: "+s.name));
  const body=h("div",{}); box.appendChild(body);
  body.appendChild(h("p",{class:"muted"},"Yükleniyor..."));
  overlay.appendChild(box); document.body.appendChild(overlay);
  overlay.addEventListener("click",function(e){ if(e.target===overlay) closeDirectoryInvite(); });
  try{
    const all=await api("/rfqs");
    const open=(Array.isArray(all)?all:[]).filter(r=>r.status==="open" && (!r.deadline || new Date(r.deadline).getTime()>Date.now()));
    body.innerHTML="";
    if(!open.length){ body.appendChild(h("p",{class:"muted"},"Önce açık bir talep oluşturun.")); return; }
    const visible=open.slice(0,10);
    const invList=await Promise.all(visible.map(r=>api(`/rfqs/${r.id}/invitations`).then(x=>x.invitations||[]).catch(()=>[])));
    const list=h("div",{style:"display:grid;gap:8px;"});
    visible.forEach(function(r,idx){
      const invited=(invList[idx]||[]).some(function(l){ return l.supplier_id===s.id; });
      const row=h("div",{style:"display:flex;justify-content:space-between;gap:10px;align-items:center;border:1px solid #e2e8f0;border-radius:10px;padding:10px;background:#f8fafc;"});
      const left=h("div",{});
      left.appendChild(h("strong",{},r.title));
      if(r.deadline) left.appendChild(h("div",{class:"muted"},"Son teklif: "+TMTime.fmtDateTime(r.deadline)));
      row.appendChild(left);
      if(invited){ row.appendChild(h("span",{class:"badge pending"},"Davet edildi")); }
      else {
        const b=h("button",{type:"button"},"Davet Et");
        b.addEventListener("click",async function(){
          b.disabled=true;
          try{
            const res=await api(`/rfqs/${r.id}/magic-links`,{method:"POST",body:JSON.stringify({supplier_ids:[s.id]})});
            const link=(res.links||[])[0];
            body.innerHTML="";
            const ok=h("div",{style:"border:1px solid #BFDBFE;background:#EFF6FF;border-radius:12px;padding:12px;"});
            ok.appendChild(h("strong",{},"Davet linki hazır: "+r.title));
            const url=(link && (link.magic_url || link.url)) || "";
            ok.appendChild(h("div",{style:"word-break:break-all;margin:8px 0;font-size:12px;"},url));
            const copy=h("button",{type:"button"},"Linki Kopyala");
            copy.addEventListener("click",async function(){
              try{
                if(navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(url);
                else { const ta=document.createElement("textarea"); ta.value=url; ta.style.position="fixed"; ta.style.opacity="0"; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
                copy.textContent="Kopyalandı";
              }catch(e){}
            });
            ok.appendChild(copy);
            const close=h("button",{type:"button",style:"margin-left:8px;"},"Kapat"); close.addEventListener("click",closeDirectoryInvite); ok.appendChild(close);
            body.appendChild(ok);
          }catch(err){ b.disabled=false; alert(err.message||"Davet oluşturulamadı"); }
        });
        row.appendChild(b);
      }
      list.appendChild(row);
    });
    body.appendChild(list);
  }catch(err){ body.innerHTML=""; body.appendChild(h("p",{class:"err"},err.message||"Talepler yüklenemedi")); }
}
window.TMV026OpenDirectoryInvite = openDirectoryInvite;

async function loadRfqConversations(rfqId, listEl, threadEl) {
  listEl.innerHTML = "";
  try {
    const allConvs = await api(`/rfqs/${rfqId}/conversations`);
    const convs = messageUnreadOnly
      ? allConvs.filter(c => c.unread > 0)
      : allConvs.filter(c => (c.last_message || c.unread > 0));
    if (!convs.length) {
      listEl.appendChild(h("p", { class: "muted" }, messageUnreadOnly ? "Okunmamış sohbet yok." : "Tedarikçilerinizden gelen sorular burada görünür."));
      return;
    }
    convs.forEach(c => {
      const row = h("div", { class: "row" });
      const left = h("div", {});
      left.appendChild(h("strong", {}, c.supplier_name));
      if (c.unread) left.appendChild(h("span", { class: "badge pending", style: "margin-left:8px;" }, `${c.unread} yeni`));
      if (c.last_message) {
        const who = c.last_sender === "sme" ? "Siz" : "Tedarikçi";
        left.appendChild(h("div", { class: "muted" }, who + ": " + c.last_message));
      } else {
        left.appendChild(h("div", { class: "muted" }, "Henüz mesaj yok."));
      }
      if (c.last_message_at) left.appendChild(h("div", { class: "muted", style: "font-size:11px;" }, TMTime.fmtDateTime(c.last_message_at)));
      const btn = h("button", { type: "button" }, c.last_message ? "Sohbeti Aç" : "Mesaj Gönder");
      btn.dataset.convSupplier = String(c.supplier_id);
      btn.dataset.convName = c.supplier_name;
      btn.addEventListener("click", () => openSmeConversation(rfqId, c.supplier_id, c.supplier_name, listEl, threadEl));
      row.appendChild(left);
      row.appendChild(btn);
      listEl.appendChild(row);
    });
  } catch (err) { listEl.innerHTML = `<p class="err">${err.message}</p>`; }
}

async function openSmeConversation(rfqId, supplierId, supplierName, listEl, threadEl) {
  try {
    const data = await api(`/rfqs/${rfqId}/messages?supplier_id=${supplierId}`);
    threadEl.innerHTML = "";
    threadEl.appendChild(h("h4", { style: "margin:10px 0 6px;" }, "💬 " + supplierName));
    const thread = h("div", { style: "max-height:360px;overflow-y:auto;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:12px;margin-bottom:10px;" });
    if (!data.messages.length) thread.appendChild(h("p", { class: "muted", style: "margin:0;" }, "Henüz mesaj yok. İlk mesajı siz gönderin."));
    data.messages.forEach(m => {
      const mine = m.sender === "sme";
      const bubble = h("div", { style: `margin:6px 0;padding:9px 12px;border-radius:12px;max-width:85%;white-space:pre-wrap;background:${mine ? "#dbeafe" : "#ffffff"};border:1px solid #e2e8f0;margin-left:${mine ? "auto" : "0"};` }, m.body);
      thread.appendChild(bubble);
      thread.appendChild(h("div", { class: "muted", style: `font-size:11px;text-align:${mine ? "right" : "left"};` }, (mine ? "Siz" : supplierName) + " · " + TMTime.fmtDateTime(m.created_at)));
    });
    threadEl.appendChild(thread);
    const input = h("textarea", { placeholder: "Mesajınızı yazın...", style: "min-height:70px;" });
    const send = h("button", { type: "button", style: "margin-top:8px;" }, "Gönder");
    send.addEventListener("click", async () => {
      const body = input.value.trim();
      if (!body) { alert("Mesaj boş olamaz."); return; }
      send.disabled = true;
      try {
        await api(`/rfqs/${rfqId}/messages?supplier_id=${supplierId}`, { method: "POST", body: JSON.stringify({ body }) });
        await openSmeConversation(rfqId, supplierId, supplierName, listEl, threadEl);
      } catch (err) { alert(err.message); send.disabled = false; }
    });
    threadEl.appendChild(h("label", {}, "Mesajınız", input));
    threadEl.appendChild(send);
    await loadRfqConversations(rfqId, listEl, threadEl);
  } catch (err) { threadEl.innerHTML = `<p class="err">${err.message}</p>`; }
}

function escapeReportHtml(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function csvCell(value) {
  let s = String(value == null ? "" : value);
  if (/^[=+\-@]/.test(s)) s = "'" + s;
  return '"' + s.replace(/"/g, '""') + '"';
}
function reportDate(value) {
  if (!value) return "Belirtilmedi";
  return TMTime.fmtDateTime(value) || String(value);
}
function reportMoney(value) {
  return Number(value || 0).toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " TL";
}
function reportNumber(value) {
  return Number(value || 0).toLocaleString("tr-TR", { maximumFractionDigits: 1 });
}
function openComparisonReport(id) {
  const w = window.open("", "_blank");
  if (!w) {
    alert("Rapor penceresi açılamadı. Tarayıcınızın açılır pencerelere izin verdiğinden emin olun.");
    return;
  }
  w.document.write("<!doctype html><html lang='tr'><head><meta charset='utf-8'><title>Rapor hazırlanıyor...</title></head><body style='font-family:Segoe UI,Arial,sans-serif;padding:32px;'>Rapor hazırlanıyor...</body></html>");
  w.document.close();
  (async () => {
    try {
      const [rfq, scoreRes, quoteRes] = await Promise.all([
        api(`/rfqs/${id}`),
        api(`/rfqs/${id}/score`),
        api(`/rfqs/${id}/quotes`)
      ]);
      const scores = scoreRes.scores || [];
      const quotes = quoteRes.quotes || [];
      const quoteById = {};
      quotes.forEach(q => { quoteById[q.id] = q; });
      const sme = JSON.parse(localStorage.getItem("sme") || "{}");
      const items = rfq.items || [];
      const weights = rfq.weights || {};
      const e = escapeReportHtml;
      const winnerName = rfq.award ? rfq.award.supplier_name : "";
      const statusText = rfq.status === "awarded"
        ? "Kazanan seçildi" + (winnerName ? " — " + e(winnerName) : "")
        : "Açık";
      const created = TMTime.fmtDateTime(new Date());
      const scoreRows = scores.map((s, i) => {
        const q = quoteById[s.quote_id] || {};
        const isWinner = !!(rfq.award && rfq.award.quote_id === s.quote_id);
        const recLabel = (s.recommended ? "⭐ Önerilen" : "") + (isWinner ? (s.recommended ? " · " : "") + "🏆 Kazanan" : "");
        return `<tr class="${s.recommended ? "recommended" : ""}">
          <td class="num">${i + 1}</td>
          <td>${e(s.supplier_name)}${recLabel ? ` <span class="winner">${recLabel}</span>` : ""}</td>
          <td class="num">${reportMoney(s.total)}</td>
          <td class="num">${e(s.delivery_days)} gün</td>
          <td class="num">${e(s.payment_terms_days)} gün</td>
          <td>${s.shipping_included ? "Dahil" : "Dahil değil"}</td>
          <td class="num">${reportNumber(s.score_price)}</td>
          <td class="num">${reportNumber(s.score_payment)}</td>
          <td class="num">${reportNumber(s.score_delivery)}</td>
          <td class="num">${reportNumber(s.score_shipping)}</td>
          <td class="num"><strong>${reportNumber(s.final_score)}</strong></td>
        </tr>`;
      }).join("");
      const itemRows = items.map(it => `<tr><td>${e(it.product_name)}</td><td class="num">${e(it.quantity)} ${e(it.unit)}</td></tr>`).join("");
      const priceHeaders = scores.map(s => `<th class="num">${e(s.supplier_name)}</th>`).join("");
      const priceRows = items.map(it => {
        const cells = scores.map(s => {
          const q = quoteById[s.quote_id] || {};
          const qi = (q.items || []).find(x => x.rfq_item_id === it.id);
          return `<td class="num">${qi ? reportMoney(qi.unit_price) : "-"}</td>`;
        }).join("");
        return `<tr><td>${e(it.product_name)}</td><td class="num">${e(it.quantity)} ${e(it.unit)}</td>${cells}</tr>`;
      }).join("");
      const notesHtml = scores.map(s => {
        const q = quoteById[s.quote_id] || {};
        return `<div class="note"><strong>${e(s.supplier_name)}</strong><br>${e(q.notes || "Not girilmemiş.")}</div>`;
      }).join("");
      const html = `<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<title>Teklif Karşılaştırma Raporu</title>
<style>
@page { size: A4 landscape; margin: 12mm; }
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; padding: 28px 32px; line-height: 1.45; font-size: 12px; }
h1 { font-size: 24px; margin: 4px 0 6px; }
h2 { font-size: 15px; margin: 22px 0 8px; padding-bottom: 5px; border-bottom: 1px solid #cbd5e1; }
.brand { font-size: 13px; font-weight: 800; color: #1d4ed8; letter-spacing: 0.04em; text-transform: uppercase; }
.header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; border-bottom: 3px solid #1e3a8a; padding-bottom: 14px; }
.print-btn { background: #2563eb; color: #fff; border: 0; border-radius: 8px; padding: 11px 18px; font-size: 13px; font-weight: 700; cursor: pointer; }
.hint { font-size: 11px; color: #64748b; margin-top: 6px; text-align: right; }
.meta { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 24px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin: 14px 0; }
.label { color: #64748b; font-weight: 600; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 11px; }
th, td { border: 1px solid #cbd5e1; padding: 6px 7px; text-align: left; vertical-align: top; }
th { background: #eaf0f9; font-size: 10px; text-transform: uppercase; letter-spacing: 0.02em; }
td.num, th.num { text-align: right; white-space: nowrap; }
.recommended { background: #ecfdf5; }
.winner { color: #047857; font-weight: 700; }
.note { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 9px 11px; margin: 7px 0; }
.footer { margin-top: 24px; padding-top: 10px; border-top: 1px solid #cbd5e1; color: #64748b; font-size: 10px; }
.empty { color: #64748b; font-style: italic; }
@media print {
  .no-print { display: none !important; }
  body { padding: 0; }
  .meta { background: #fff; }
}
</style>
</head>
<body>
<div class="header">
  <div>
    <div class="brand">TeklifOfisi</div>
    <h1>Teklif Karşılaştırma Raporu</h1>
  </div>
  <div class="no-print" style="text-align:right;">
    <button class="print-btn" onclick="window.print()">🖨️ Yazdır / PDF Kaydet</button>
    <div class="hint">Yazdır penceresinde hedef olarak “PDF olarak kaydet” seçin.</div>
  </div>
</div>
<div class="meta">
  <div><span class="label">Talep:</span> ${e(rfq.title)}</div>
  <div><span class="label">KOBİ:</span> ${e(sme.company_name || "-")}</div>
  <div><span class="label">Kategori:</span> ${e(rfq.category_label || rfq.category || "-")}</div>
  <div><span class="label">Rapor tarihi:</span> ${e(created)}</div>
  <div><span class="label">Son teklif tarihi:</span> ${e(reportDate(rfq.deadline))}</div>
  <div><span class="label">Durum:</span> ${statusText}</div>
</div>
${rfq.description ? `<p><span class="label">Açıklama:</span> ${e(rfq.description)}</p>` : ""}
<p><span class="label">Puanlama ağırlıkları:</span> Fiyat ${e(weights.price)}, Vade ${e(weights.payment)}, Teslim ${e(weights.delivery)}, Nakliye ${e(weights.shipping)}</p>
<h2>Talep Kalemleri</h2>
<table><thead><tr><th>Ürün</th><th class="num">Miktar</th></tr></thead><tbody>${itemRows || '<tr><td colspan="2" class="empty">Kalem yok</td></tr>'}</tbody></table>
<h2>Tedarikçi Karşılaştırması</h2>
${scores.length ? `<table>
<thead><tr><th class="num">Sıra</th><th>Tedarikçi</th><th class="num">Toplam</th><th class="num">Teslim</th><th class="num">Vade</th><th>Nakliye</th><th class="num">Fiyat P.</th><th class="num">Vade P.</th><th class="num">Teslim P.</th><th class="num">Nakliye P.</th><th class="num">Final</th></tr></thead>
<tbody>${scoreRows}</tbody>
</table>` : '<p class="empty">Henüz teklif verilmedi.</p>'}
${scores.length ? `<h2>Kalem Bazında Birim Fiyatlar (KDV Hariç)</h2>
<table><thead><tr><th>Ürün</th><th class="num">Miktar</th>${priceHeaders}</tr></thead><tbody>${priceRows}</tbody></table>` : ""}
${scores.length ? `<h2>Tedarikçi Notları</h2>${notesHtml}` : ""}
<div class="footer">Bu rapor TeklifOfisi üzerindeki son teklif revizyonlarına göre otomatik oluşturulmuştur. Tüm tutarlar KDV hariçtir. Puanlama; fiyat, ödeme vadesi, teslim süresi ve nakliye dahilliğinin belirtilen ağırlıklarına göre hesaplanır. Nihai satın alma kararı KOBİ'ye aittir.</div>
</body>
</html>`;
      w.document.open();
      w.document.write(html);
      w.document.close();
      w.document.title = "Teklif Karşılaştırma Raporu - " + rfq.title;
      w.focus();
    } catch (err) {
      w.document.open();
      w.document.write("<!doctype html><html lang='tr'><head><meta charset='utf-8'><title>Rapor hatası</title></head><body style='font-family:Segoe UI,Arial,sans-serif;padding:32px;'><h2>Rapor oluşturulamadı</h2><p>" + escapeReportHtml(err.message) + "</p></body></html>");
      w.document.close();
    }
  })();
}
function openOrderForm(id) {
  const w = window.open("", "_blank");
  if (!w) {
    alert("Sipariş formu penceresi açılamadı. Tarayıcınızın açılır pencerelere izin verdiğinden emin olun.");
    return;
  }
  w.document.write("<!doctype html><html lang='tr'><head><meta charset='utf-8'><title>Sipariş formu hazırlanıyor...</title></head><body style='font-family:Segoe UI,Arial,sans-serif;padding:32px;'>Sipariş formu hazırlanıyor...</body></html>");
  w.document.close();
  (async () => {
    try {
      const [rfq, quoteRes] = await Promise.all([api(`/rfqs/${id}`), api(`/rfqs/${id}/quotes`)]);
      const award = rfq.award;
      if (!award) throw new Error("Sipariş formu için önce bir teklifin onaylanması gerekir.");
      const quotes = quoteRes.quotes || [];
      const quote = quotes.find(q => q.id === award.quote_id);
      if (!quote) throw new Error("Onaylanan teklif bulunamadı.");
      const sme = JSON.parse(localStorage.getItem("sme") || "{}");
      const e = escapeReportHtml;
      const items = rfq.items || [];
      const qiByItem = {};
      (quote.items || []).forEach(x => { qiByItem[x.rfq_item_id] = x; });
      const rowsHtml = items.map((it, i) => {
        const qi = qiByItem[it.id];
        const unit = qi ? Number(qi.unit_price) : null;
        return `<tr><td class="num">${i + 1}</td><td>${e(it.product_name)}</td><td class="num">${e(it.quantity)} ${e(it.unit)}</td><td class="num">${unit === null ? "-" : reportMoney(unit)}</td><td class="num">${unit === null ? "-" : reportMoney(unit * it.quantity)}</td></tr>`;
      }).join("");
      const total = items.reduce((sum, it) => { const qi = qiByItem[it.id]; return sum + (qi ? Number(qi.unit_price) * it.quantity : 0); }, 0);
      const now = new Date();
      const created = TMTime.fmtDateTime(now);
      const orderNo = "TM-" + rfq.id + "-" + now.getFullYear() + String(now.getMonth() + 1).padStart(2, "0") + String(now.getDate()).padStart(2, "0");
      const html = `<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<title>Sipariş Formu</title>
<style>
@page { size: A4 portrait; margin: 14mm; }
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; color: #0f172a; margin: 0; padding: 28px 32px; line-height: 1.45; font-size: 12px; }
h1 { font-size: 24px; margin: 4px 0 6px; }
h2 { font-size: 15px; margin: 22px 0 8px; padding-bottom: 5px; border-bottom: 1px solid #cbd5e1; }
.brand { font-size: 13px; font-weight: 800; color: #1d4ed8; letter-spacing: 0.04em; text-transform: uppercase; }
.header { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; border-bottom: 3px solid #1e3a8a; padding-bottom: 14px; }
.print-btn { background: #2563eb; color: #fff; border: 0; border-radius: 8px; padding: 11px 18px; font-size: 13px; font-weight: 700; cursor: pointer; }
.hint { font-size: 11px; color: #64748b; margin-top: 6px; text-align: right; }
.parties { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin: 14px 0; }
.party { border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; background: #f8fafc; }
.party h3 { margin: 0 0 6px; font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: #64748b; }
.meta { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 24px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin: 14px 0; }
.label { color: #64748b; font-weight: 600; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 11.5px; }
th, td { border: 1px solid #cbd5e1; padding: 7px 8px; text-align: left; vertical-align: top; }
th { background: #eaf0f9; font-size: 10px; text-transform: uppercase; letter-spacing: 0.02em; }
td.num, th.num { text-align: right; white-space: nowrap; }
.total-row td { font-weight: 800; background: #f8fafc; }
.terms { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; margin-top: 12px; }
.signatures { display: grid; grid-template-columns: 1fr 1fr; gap: 32px; margin-top: 46px; }
.sign { border-top: 1px solid #475569; padding-top: 6px; font-size: 11px; color: #475569; }
.footer { margin-top: 26px; padding-top: 10px; border-top: 1px solid #cbd5e1; color: #64748b; font-size: 10px; }
@media print { .no-print { display: none !important; } body { padding: 0; } .party, .meta, .terms { background: #fff; } }
</style>
</head>
<body>
<div class="header">
  <div>
    <div class="brand">TeklifOfisi</div>
    <h1>Sipariş Formu</h1>
  </div>
  <div class="no-print" style="text-align:right;">
    <button class="print-btn" onclick="window.print()">🖨️ Yazdır / PDF Kaydet</button>
    <div class="hint">Yazdır penceresinde “PDF olarak kaydet” seçin.</div>
  </div>
</div>
<div class="meta">
  <div><span class="label">Sipariş No:</span> ${e(orderNo)}</div>
  <div><span class="label">Form tarihi:</span> ${e(created)}</div>
  <div><span class="label">Talep:</span> ${e(rfq.title)}</div>
  <div><span class="label">Kategori:</span> ${e(rfq.category_label || rfq.category || "-")}</div>
  <div><span class="label">Son teklif tarihi:</span> ${e(reportDate(rfq.deadline))}</div>
  <div><span class="label">Teklif tarihi:</span> ${e(reportDate(quote.created_at))}</div>
</div>
<div class="parties">
  <div class="party"><h3>Alıcı (KOBİ)</h3><strong>${e(sme.company_name || "-")}</strong><br>${e(sme.email || "")}</div>
  <div class="party"><h3>Tedarikçi</h3><strong>${e(quote.supplier.name || "-")}</strong><br>${e(quote.supplier.email || "")}${quote.supplier.phone ? "<br>" + e(quote.supplier.phone) : ""}</div>
</div>
${rfq.description ? `<p><span class="label">Talep açıklaması:</span> ${e(rfq.description)}</p>` : ""}
<h2>Sipariş Kalemleri</h2>
<table>
<thead><tr><th class="num">#</th><th>Ürün</th><th class="num">Miktar</th><th class="num">Birim Fiyat</th><th class="num">Satır Toplamı</th></tr></thead>
<tbody>${rowsHtml || '<tr><td colspan="5" class="empty">Kalem yok</td></tr>'}
<tr class="total-row"><td colspan="4" class="num">GENEL TOPLAM (KDV HARİÇ)</td><td class="num">${reportMoney(total)}</td></tr>
</tbody>
</table>
<div class="terms">
  <div><span class="label">Teslim süresi:</span> ${e(quote.delivery_days)} gün</div>
  <div><span class="label">Ödeme vadesi:</span> ${e(quote.payment_terms_days)} gün</div>
  <div><span class="label">Nakliye:</span> ${quote.shipping_included ? "Fiyata dahil" : "Fiyata dahil değil"}</div>
  <div><span class="label">Tedarikçi notu:</span> ${e(quote.notes || "Not girilmemiş.")}</div>
</div>
<p style="margin-top:12px;font-size:11px;color:#475569;">Bu sipariş formu, TeklifOfisi üzerinde onaylanan teklif bilgileriyle otomatik oluşturulmuştur. Tarafların karşılıklı imzasıyla siparişe dönüşür. Tüm tutarlar KDV hariçtir.</p>
<div class="signatures">
  <div class="sign"><strong>Satın Alıcı (KOBİ)</strong><br><br><br>${e(sme.company_name || "")}</div>
  <div class="sign"><strong>Satıcı (Tedarikçi)</strong><br><br><br>${e(quote.supplier.name || "")}</div>
</div>
<div class="footer">TeklifOfisi · ${e(rfq.title)} · Sipariş No: ${e(orderNo)}</div>
</body>
</html>`;
      w.document.open();
      w.document.write(html);
      w.document.close();
      w.document.title = "Sipariş Formu - " + rfq.title;
      w.focus();
    } catch (err) {
      w.document.open();
      w.document.write("<!doctype html><html lang='tr'><head><meta charset='utf-8'><title>Sipariş formu hatası</title></head><body style='font-family:Segoe UI,Arial,sans-serif;padding:32px;'><h2>Sipariş formu oluşturulamadı</h2><p>" + escapeReportHtml(err.message) + "</p></body></html>");
      w.document.close();
    }
  })();
}
async function exportRfqCsv(id) {
  const [rfq, scoreRes, quoteRes] = await Promise.all([
    api(`/rfqs/${id}`),
    api(`/rfqs/${id}/score`),
    api(`/rfqs/${id}/quotes`)
  ]);
  const scores = scoreRes.scores || [];
  const quotes = quoteRes.quotes || [];
  const quoteById = {};
  quotes.forEach(q => { quoteById[q.id] = q; });
  const sme = JSON.parse(localStorage.getItem("sme") || "{}");
  const items = rfq.items || [];
  const weights = rfq.weights || {};
  const headers = ["Sıra", "Tedarikçi", "Toplam (TL)", "Teslim (gün)", "Vade (gün)", "Nakliye Dahil",
    "Fiyat Puanı", "Vade Puanı", "Teslim Puanı", "Nakliye Puanı", "Final Puanı", "Önerilen", "Kazanan"];
  items.forEach(it => headers.push("Birim fiyat: " + it.product_name + " (" + it.unit + ")"));
  headers.push("Notlar");
  const rows = scores.map((s, i) => {
    const q = quoteById[s.quote_id] || {};
    const row = [i + 1, s.supplier_name, Number(s.total).toFixed(2).replace(".", ","),
      s.delivery_days, s.payment_terms_days, s.shipping_included ? "Evet" : "Hayır",
      Number(s.score_price).toFixed(1).replace(".", ","), Number(s.score_payment).toFixed(1).replace(".", ","),
      Number(s.score_delivery).toFixed(1).replace(".", ","), Number(s.score_shipping).toFixed(1).replace(".", ","),
      Number(s.final_score).toFixed(1).replace(".", ","), s.recommended ? "Evet" : "",
      rfq.award && rfq.award.quote_id === s.quote_id ? "Evet" : ""];
    items.forEach(it => {
      const qi = (q.items || []).find(x => x.rfq_item_id === it.id);
      row.push(qi ? Number(qi.unit_price).toFixed(2).replace(".", ",") : "");
    });
    row.push(q.notes || "");
    return row;
  });
  const metaRows = [
    ["TeklifOfisi Teklif Karşılaştırma Raporu"],
    ["Talep", rfq.title],
    ["KOBİ", sme.company_name || ""],
    ["Kategori", rfq.category_label || rfq.category || ""],
    ["Rapor tarihi", TMTime.fmtDateTime(new Date())],
    ["Puanlama ağırlıkları", "Fiyat " + (weights.price || "") + ", Vade " + (weights.payment || "") + ", Teslim " + (weights.delivery || "") + ", Nakliye " + (weights.shipping || "")],
    []
  ];
  const csv = metaRows.concat([headers], rows).map(r => r.map(csvCell).join(";")).join("\r\n");
  const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const base = (rfq.title || "rfq").replace(/[\\/:*?"<>|]+/g, "_").slice(0, 80);
  a.href = url;
  a.download = base + " - teklif-karsilastirma.csv";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
/* ===== TeklifOfisi v0.23.0-R1+ : Vade Düzeltmeli Nakit Maliyeti / Patron Özeti / Sonuç Geri Bildirimi ===== */
(function () {
  "use strict";
  var RATE_KEY = "tmCashRate";

  function getRate() {
    var v = parseFloat(localStorage.getItem(RATE_KEY) || "4");
    if (!isFinite(v)) v = 4;
    return Math.min(10, Math.max(1, v));
  }
  function saveRate(v) {
    try { localStorage.setItem(RATE_KEY, String(v)); } catch (e) {}
  }
  function fmtRate(v) {
    return Number(v).toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtMoney(value) {
    var s = String(value == null ? "0" : value);
    var neg = s.charAt(0) === "-";
    if (neg) s = s.slice(1);
    var parts = s.split(".");
    var whole = (parts[0] || "0").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    var frac = ((parts[1] || "") + "00").slice(0, 2);
    return (neg ? "-" : "") + whole + "," + frac;
  }
  function money(value) { return fmtMoney(value) + " TL"; }
  function el(tag, css, text) {
    var node = document.createElement(tag);
    if (css) node.style.cssText = css;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function btn(label, css, handler) {
    var b = el("button", css || "", label);
    b.type = "button";
    if (handler) b.addEventListener("click", handler);
    return b;
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    var ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    ta.remove();
    return Promise.resolve();
  }

  function openPreview(title, text, waUrl) {
    var old = document.getElementById("tmv023-preview");
    if (old) old.remove();
    var overlay = el("div", "position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:2000;display:flex;align-items:center;justify-content:center;padding:16px;");
    overlay.id = "tmv023-preview";
    var card = el("div", "background:#fff;border-radius:16px;max-width:580px;width:100%;padding:18px;box-shadow:0 24px 60px rgba(15,23,42,.3);max-height:90vh;overflow:auto;");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    card.appendChild(el("h3", "margin:0 0 8px;font-size:17px;", title));
    var ta = document.createElement("textarea");
    ta.value = text || "";
    ta.style.cssText = "width:100%;min-height:180px;padding:10px;border:1px solid #cbd5e1;border-radius:10px;font-size:14px;line-height:1.5;resize:vertical;";
    card.appendChild(ta);
    card.appendChild(el("p", "font-size:12px;color:#64748b;margin:8px 0 12px;", "Otomatik gönderim yapılmaz. Metni gözden geçirip kendi WhatsApp’ınızdan gönderin. Rakiplerin adı ve kesin tutarı bu metinde yer almaz."));
    var actions = el("div", "display:flex;gap:8px;flex-wrap:wrap;align-items:center;");
    if (waUrl) {
      actions.appendChild(btn("WhatsApp’ta Aç", "background:#16a34a;color:#fff;box-shadow:none;padding:10px 14px;font-size:13px;", function () { window.open(waUrl, "_blank", "noopener"); }));
    } else {
      actions.appendChild(el("span", "font-size:12px;color:#64748b;", "Telefon numarası yok; metni kopyalayıp iletebilirsiniz."));
    }
    var copyBtn = btn("Metni Kopyala", "background:#e2e8f0;color:#0f172a;box-shadow:none;padding:10px 14px;font-size:13px;", async function () {
      try {
        await copyText(ta.value);
        copyBtn.textContent = "Kopyalandı ✓";
        setTimeout(function () { copyBtn.textContent = "Metni Kopyala"; }, 1600);
      } catch (e) {}
    });
    actions.appendChild(copyBtn);
    actions.appendChild(btn("Kapat", "background:#fff;color:#334155;border:1px solid #cbd5e1;box-shadow:none;padding:10px 14px;font-size:13px;", function () {
      overlay.remove();
    }));
    card.appendChild(actions);
    overlay.appendChild(card);
    overlay.addEventListener("click", function (ev) { if (ev.target === overlay) overlay.remove(); });
    overlay.addEventListener("keydown", function (ev) { if (ev.key === "Escape") overlay.remove(); });
    document.body.appendChild(overlay);
  }

  async function openFeedback(id, quoteId) {
    try {
      var rate = getRate().toFixed(2);
      var data = await api("/rfqs/" + id + "/quotes/" + quoteId + "/loss-feedback?monthly_cost_pct=" + encodeURIComponent(rate));
      openPreview("Sonuç Geri Bildirimi (Rakip Bilgisi Gizli)", data.message_text, data.whatsapp_share_url);
    } catch (err) { alert(err.message || "Geri bildirim alınamadı"); }
  }
  async function openPatronSummary(id) {
    try {
      var rate = getRate().toFixed(2);
      var data = await api("/rfqs/" + id + "/patron-summary?monthly_cost_pct=" + encodeURIComponent(rate));
      if (!data.summary_text) { alert(data.warning_text || "Özet üretilemedi"); return; }
      openPreview("Patron Özeti", data.summary_text, data.whatsapp_share_url);
    } catch (err) { alert(err.message || "Özet alınamadı"); }
  }

  function metricRow(label, value) {
    var line = el("div", "display:flex;justify-content:space-between;gap:12px;padding:4px 0;border-bottom:1px dashed #e2e8f0;font-size:13px;");
    line.appendChild(el("span", "color:#64748b;", label));
    line.appendChild(el("strong", "white-space:nowrap;", value));
    return line;
  }
  function badge(text, css) {
    return el("span", "display:inline-flex;align-items:center;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:800;background:" + css + ";", text);
  }

  window.TMV023OpenFeedback = openFeedback;
  window.TMV023OpenPatron = openPatronSummary;
  window.TMV023GetRate = getRate;
  window.TMV023EnhanceOffer = function (id) {
    var section = document.getElementById("offer-section");
    if (!section || !currentRfq || currentRfq.id !== id) return;
    if (section.dataset.tmv023 === "1") return;
    section.dataset.tmv023 = "1";

    var originalNodes = Array.prototype.slice.call(section.childNodes);
    var weightedPane = el("div", "");
    weightedPane.id = "tmv023-weighted-pane";
    originalNodes.forEach(function (node) { weightedPane.appendChild(node); });

    var tabBar = el("div", "display:flex;gap:4px;flex-wrap:wrap;margin:2px 0 12px;");
    tabBar.id = "tmv023-view-switch";
    tabBar.className = "tm-segmented";
    tabBar.setAttribute("role", "tablist");
    var weightedBtn = btn("Ağırlıklı Puan", "background:#2563eb;color:#fff;box-shadow:none;padding:9px 13px;font-size:13px;border-radius:10px;");
    var cashBtn = btn("Vade Düzeltmeli Nakit Maliyeti", "background:#e2e8f0;color:#334155;box-shadow:none;padding:9px 13px;font-size:13px;border-radius:10px;");
    tabBar.appendChild(weightedBtn);
    tabBar.appendChild(cashBtn);
    weightedBtn.id = "tmv023-weighted-tab";
    weightedBtn.className = "tm-segment active";
    cashBtn.id = "tmv023-cash-tab";
    cashBtn.className = "tm-segment";
    var cashPane = el("div", "");
    cashPane.id = "tmv023-cash-pane";
    cashPane.hidden = true;

    var rateBox = el("div", "display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:10px 12px;margin:0 0 10px;");
    rateBox.appendChild(el("span", "font-size:13px;color:#334155;font-weight:700;", "Aylık finansman maliyeti"));
    var slider = document.createElement("input");
    slider.type = "range"; slider.min = "1"; slider.max = "10"; slider.step = "0.1";
    slider.value = String(getRate());
    slider.id = "tmv023-rate-slider";
    slider.setAttribute("aria-label", "Aylık finansman maliyeti yüzdesi");
    slider.style.cssText = "width:170px;max-width:42%;accent-color:#2563eb;margin:0;";
    rateBox.appendChild(slider);
    var rateVal = el("strong", "color:#1e3a8a;", "%" + fmtRate(getRate()));
    rateBox.appendChild(rateVal);
    cashPane.appendChild(rateBox);
    cashPane.appendChild(el("p", "font-size:12px;color:#64748b;margin:0 0 10px;", "KDV hariç TL. Sıralama yalnızca tam, güncel, reddedilmemiş ve nakliyesi dahil teklifler üzerinden yapılır. Ağırlıklı puanlama görünümü değiştirilmedi."));
    var cashTop = el("div", "display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 10px;");
    var patronBtn = btn("Patron Özeti", "background:var(--tm-whatsapp);color:#fff;box-shadow:none;padding:9px 13px;font-size:13px;", function () { openPatronSummary(id); });
    patronBtn.id = "tmv023-patron-btn";
    cashTop.appendChild(patronBtn);
    cashPane.appendChild(cashTop);
    var cashResults = el("div", "");
    cashResults.id = "tmv023-cash-results";
    cashPane.appendChild(cashResults);

    weightedBtn.addEventListener("click", function () {
      weightedPane.hidden = false; cashPane.hidden = true;
      weightedBtn.style.background = "#2563eb"; weightedBtn.style.color = "#fff";
      cashBtn.style.background = "#e2e8f0"; cashBtn.style.color = "#334155";
    });
    cashBtn.addEventListener("click", function () {
      weightedPane.hidden = true; cashPane.hidden = false;
      cashBtn.style.background = "#2563eb"; cashBtn.style.color = "#fff";
      weightedBtn.style.background = "#e2e8f0"; weightedBtn.style.color = "#334155";
      if (!cashLoaded) loadCash();
    });

    var cashLoaded = false;
    slider.addEventListener("input", function () { rateVal.textContent = "%" + fmtRate(slider.value); });
    slider.addEventListener("change", function () {
      saveRate(slider.value);
      cashLoaded = false;
      if (!cashPane.hidden) loadCash();
    });

    async function loadCash() {
      cashLoaded = true;
      cashResults.innerHTML = "";
      cashResults.appendChild(el("p", "color:#64748b;font-size:13px;", "Hesaplanıyor..."));
      try {
        var data = await api("/rfqs/" + id + "/cash-comparison?monthly_cost_pct=" + encodeURIComponent(getRate().toFixed(2)));
        renderCash(data);
      } catch (err) {
        cashLoaded = false;
        cashResults.innerHTML = "";
        cashResults.appendChild(el("p", "color:#991b1b;font-size:13px;", err.message || "Hesaplama alınamadı"));
      }
    }

    function feedbackButton(quoteId) {
      return btn("Sonuç Bildir", "background:#fff;color:#334155;border:1px solid #cbd5e1;box-shadow:none;padding:8px 11px;font-size:12px;margin-top:8px;", function () { openFeedback(id, quoteId); });
    }

    function renderCash(data) {
      cashResults.innerHTML = "";
      var ranked = data.ranked_quotes || [];
      var excluded = data.excluded_quotes || [];
      if (!ranked.length && !excluded.length) {
        cashResults.appendChild(el("p", "color:#64748b;", "Bu talep için henüz teklif yok."));
        return;
      }
      cashResults.appendChild(el("h4", "margin:8px 0 8px;font-size:14px;", "Uygun Teklifler (" + ranked.length + ")"));
      if (!ranked.length) cashResults.appendChild(el("p", "color:#64748b;font-size:13px;", "Sıralamaya uygun (tam, güncel, nakliye dahil) teklif bulunamadı."));
      ranked.forEach(function (q) {
        var card = el("div", "border:1px solid " + (q.is_awarded ? "#16a34a" : "#e2e8f0") + ";border-radius:12px;padding:12px;margin-bottom:10px;background:" + (q.is_awarded ? "#f0fdf4" : "#fff") + ";");
        var head = el("div", "display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center;");
        var left = el("div", "");
        left.appendChild(el("strong", "font-size:14px;", "#" + q.rank + " · " + q.supplier_name));
        var badges = el("div", "display:flex;gap:5px;flex-wrap:wrap;margin-top:3px;");
        badges.appendChild(badge(q.is_awarded ? "Kazanan" : "Uygun", q.is_awarded ? "#dcfce7;color:#166534" : "#dbeafe;color:#1e40af"));
        if (q.payment_terms_days === 0) badges.appendChild(badge("Peşin", "#e2e8f0;color:#334155"));
        left.appendChild(badges);
        head.appendChild(left);
        head.appendChild(el("strong", "font-size:17px;color:#1d4ed8;white-space:nowrap;", money(q.effective_cost_try)));
        card.appendChild(head);
        card.appendChild(metricRow("Kağıt üstündeki fiyat", money(q.nominal_try)));
        card.appendChild(metricRow("Vade", q.payment_terms_days + " gün"));
        card.appendChild(metricRow("Teslim", q.delivery_days + " gün"));
        card.appendChild(metricRow("Vade avantajı", money(q.cash_advantage_try)));
        if (currentRfq.award && !q.is_awarded) card.appendChild(feedbackButton(q.quote_id));
        cashResults.appendChild(card);
      });
      var hintBand = null;
      for (var hi = 0; hi < ranked.length; hi++) {
        var hint = ranked[hi] && ranked[hi].negotiation_hint;
        if (hint && hint.text) { hintBand = hint; break; }
      }
      if (hintBand) {
        var band = el("div", "margin:4px 0 12px;padding:9px 11px;border:1px solid #BFDBFE;border-radius:10px;background:#EFF6FF;color:#1E3A8A;font-size:12px;line-height:1.5;display:flex;gap:7px;align-items:flex-start;flex-wrap:wrap;");
        band.id = "tmv023-negotiation-hint";
        band.appendChild(el("strong", "white-space:nowrap;", "Pazarlık İpucu"));
        band.appendChild(el("span", "flex:1 1 220px;", hintBand.text));
        cashResults.appendChild(band);
      }
      if (excluded.length) {
        cashResults.appendChild(el("h4", "margin:14px 0 8px;font-size:14px;", "Sıralamaya Dahil Edilmeyen Teklifler (" + excluded.length + ")"));
        excluded.forEach(function (q) {
          var card = el("div", "border:1px dashed #cbd5e1;border-radius:12px;padding:11px;margin-bottom:8px;background:#f8fafc;");
          card.appendChild(el("strong", "font-size:13px;", q.supplier_name));
          card.appendChild(el("div", "font-size:12px;color:#92400e;margin-top:4px;", q.exclusion_label || "Uygun değil"));
          if (q.nominal_try) card.appendChild(el("div", "font-size:12px;color:#64748b;margin-top:3px;", "Kağıt üstündeki fiyat: " + money(q.nominal_try)));
          if (currentRfq.award && !q.rejected) card.appendChild(feedbackButton(q.quote_id));
          cashResults.appendChild(card);
        });
      }
    }

    section.appendChild(tabBar);
    section.appendChild(weightedPane);
    section.appendChild(cashPane);

    if (currentRfq.award) {
      var awardId = String(currentRfq.award.quote_id);
      Array.prototype.forEach.call(section.querySelectorAll("[data-quote-id]"), function (card) {
        if (String(card.getAttribute("data-quote-id")) === awardId) return;
        if (card.querySelector("[data-tmv023-feedback]")) return;
        var wrap = el("div", "margin-top:10px;");
        var b = btn("Sonuç Bildir", "background:#fff;color:#334155;border:1px solid #cbd5e1;box-shadow:none;padding:8px 11px;font-size:12px;", function () { openFeedback(id, card.getAttribute("data-quote-id")); });
        b.setAttribute("data-tmv023-feedback", "1");
        wrap.appendChild(b);
        card.appendChild(wrap);
      });
    }
  };
})();
if(token){try{showApp()}catch{logout()}}
</script>
<script>
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js").catch(function () {});
  });
}
</script>
</body>
</html>"""

SUPPLIER_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<meta name="description" content="Tedarikçi teklif formu: üye olmadan fiyat teklifi gönderin."/>
<!--TM_OG_TAGS-->
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Teklif Ver — TeklifOfisi</title>
<style>
:root {
  --bg: #f4f7fb;
  --ink: #0f172a;
  --muted: #64748b;
  --brand: #2563eb;
  --brand-dark: #1e3a8a;
  --accent: #0d9488;
  --card: #ffffff;
  --line: #e2e8f0;
  --soft: #f8fafc;
  --danger: #dc2626;
  --radius: 16px;
  --shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: radial-gradient(circle at top left, #e0ecff 0, transparent 40%), var(--bg);
  color: var(--ink);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--brand); text-decoration: none; }
a:hover { text-decoration: underline; }

.topbar {
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
  color: #fff;
  padding: 14px 24px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.15);
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #fff;
  font-weight: 800;
  font-size: 20px;
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; opacity: 0.95; }
.brand-mark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #38bdf8, #2dd4bf);
  color: #082f49;
  display: grid;
  place-items: center;
  font-weight: 900;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.35);
}
.userbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 14px; }
.userbar .company { font-weight: 600; color: #e2e8f0; }
.userbar span:not(.chip):not(.company) { color: #e2e8f0; }
.chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
  color: #e0f2fe;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
}
.topbar a:not(.brand) { color: #bfdbfe; font-weight: 600; }
.topbar button { background: #ef4444; color: #fff; border: none; padding: 8px 14px; border-radius: 10px; cursor: pointer; font-weight: 600; }

main { max-width: 1060px; margin: 0 auto; padding: 28px 18px 60px; }
.card {
  background: var(--card);
  padding: 24px;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
h1, h2, h3 { letter-spacing: -0.02em; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 20px 0 10px; }

label { display: block; font-size: 14px; font-weight: 600; color: #334155; margin-bottom: 12px; }
input, textarea, select {
  width: 100%;
  padding: 11px 13px;
  border: 1.5px solid #cbd5e1;
  border-radius: 10px;
  font-size: 14px;
  margin-top: 6px;
  background: #fff;
  color: var(--ink);
  font-family: inherit;
  transition: border-color 0.15s, box-shadow 0.15s;
}
input:focus, textarea:focus, select:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.12);
}
textarea { min-height: 84px; resize: vertical; }
button {
  font-family: inherit;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  margin-right: 8px;
  margin-top: 4px;
  transition: transform 0.08s, box-shadow 0.15s, opacity 0.15s;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
}
button:hover { box-shadow: 0 6px 18px rgba(37, 99, 235, 0.35); transform: translateY(-1px); }
button:active { transform: translateY(0); }
button:disabled { opacity: 0.5; cursor: not-allowed; box-shadow: none; }
button:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }

.tabs { display: flex; gap: 4px; margin-bottom: 16px; flex-wrap: wrap; }
.tab {
  background: #e2e8f0;
  color: #475569;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-weight: 600;
  margin-right: 0;
  box-shadow: none;
}
.tab.active { background: var(--brand); color: #fff; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.item-row { display: grid; grid-template-columns: 1fr 110px 90px auto; gap: 8px; margin-bottom: 8px; align-items: center; }
.item-row input, .item-row select { margin-top: 0; }
.row { display: flex; justify-content: space-between; align-items: center; padding: 12px 0; border-bottom: 1px solid var(--line); gap: 12px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 13px; }
.err { color: var(--danger); }

table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px; border-radius: 10px; overflow: hidden; }
th, td { padding: 10px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { background: var(--soft); font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; color: #475569; }
tr:last-child td { border-bottom: none; }

.badge { display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #e0f2fe; color: #075985; }
.badge.pending { background: #fef3c7; color: #92400e; }
.badge.quoted { background: #dbeafe; color: #1e40af; }
.badge.expired { background: #fee2e2; color: #991b1b; }
.badge.won { background: #dcfce7; color: #166534; }
.badge.lost { background: #f1f5f9; color: #475569; }

a.btn { display: inline-block; background: var(--brand); color: #fff; text-decoration: none; padding: 7px 13px; border-radius: 9px; font-size: 13px; font-weight: 600; }
a.btn:hover { background: #1d4ed8; text-decoration: none; }

.checkbox { display: flex; align-items: center; gap: 8px; font-weight: 500; }
.checkbox input { width: auto; margin: 0; }
hr { border: none; border-top: 1px solid var(--line); margin: 18px 0; }

#auth-view { max-width: 460px; margin: 32px auto; }
#auth-view h2 { text-align: center; }
#auth-view .tabs { justify-content: center; }
#auth-view button[type="submit"] { width: 100%; margin-top: 8px; }

@media (max-width: 640px) {
  main { padding: 20px 12px 48px; }
  .card { padding: 18px; }
  .grid-2 { grid-template-columns: 1fr; }
  .item-row { grid-template-columns: 1fr 1fr auto; }
  .item-row .i-name { grid-column: 1 / -1; }
  .item-row .i-qty { grid-column: 1; }
  .item-row .i-unit { grid-column: 2; }
  .item-row button { grid-column: 3; margin: 0; }
  h2 { font-size: 20px; }
  .topbar { padding: 12px 16px; }
  .userbar { font-size: 13px; }
  table { font-size: 12px; }
}

main { max-width: 760px; }
.item-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); }
.item-row input { width: 160px; margin: 0; }
@media (max-width: 640px) { .item-row { flex-direction: column; align-items: stretch; } .item-row input { width: 100%; } }
</style>
</head>
<body>
<header class="topbar">
  <a class="brand" href="/"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/><span>TeklifOfisi</span></a>
  <div class="userbar"><a href="/tedarikci">Tedarikçi Paneli</a></div>
</header>
<main>
<div class="card" id="loading">Yükleniyor…</div>
<div class="card" id="error" hidden></div>
<div id="status-card" class="tm-status-card" hidden></div>
<div class="card" id="form-view" hidden>
<div id="rejected-banner" hidden style="background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;border-radius:10px;padding:12px;margin:12px 0;">
<strong>KOBİ bu teklifi reddetti.</strong>
<div id="rejection-reason" style="margin-top:4px;"></div>
<div style="margin-top:4px;">Talebi gözden geçirip aşağıdaki formdan teklifinizi revize edebilirsiniz.</div>
</div>
<h2 id="title"></h2>
<p id="desc"></p>
<p id="deadline" class="muted"></p>
<p id="delivery-info" class="muted"></p>
<hr/>
<form id="quote-form">
<h3>Kalem Fiyatları (KDV Hariç, Birim Fiyat)</h3>
<div id="item-rows"></div>
<label>Teslim Süresi (gün) <input type="number" id="delivery_days" value="" placeholder="Seçiniz veya yazınız" required/></label>
<div class="tm-pay-chips" id="delivery-chips" aria-label="Teslim süresi hızlı seçim">
<button type="button" class="tm-pay-chip" data-delivery="2">1-2 gün</button>
<button type="button" class="tm-pay-chip" data-delivery="4">3-5 gün</button>
<button type="button" class="tm-pay-chip" data-delivery="7">1 hafta</button>
<button type="button" class="tm-pay-chip" data-delivery="other">Diğer</button>
</div>
<label>Ödeme Şekli <select id="payment_type" required><option value="" selected disabled>Ödeme şekli seçin</option><option value="cash">Peşin (0 gün)</option><option value="single_term">Tek vade</option><option value="installment">Parçalı (çek/senet/taksit)</option></select></label>
<div class="tm-pay-chips" id="payment-chips" aria-label="Ödeme hızlı seçim">
<button type="button" class="tm-pay-chip" data-pay="cash" data-pay-days="0">Peşin</button>
<button type="button" class="tm-pay-chip" data-pay="single_term" data-pay-days="30">30</button>
<button type="button" class="tm-pay-chip" data-pay="single_term" data-pay-days="60">60</button>
<button type="button" class="tm-pay-chip" data-pay="single_term" data-pay-days="90">90</button>
<button type="button" class="tm-pay-chip" data-pay="installment">Parçalı</button>
</div>
<label id="payment_days_wrap" hidden>Ödeme Vadesi (gün) <input type="number" id="payment_terms_days" value="" required/></label>
<div id="payment_schedule_wrap" hidden>
<label>Parçalı Ödeme Planı <textarea id="payment_schedule_text" placeholder="30&#10;60&#10;90&#10;&#10;veya: 30 | 35333.33&#10;60 | 35333.33&#10;90 | 35333.34"></textarea></label>
<div id="payment_schedule_text-note" class="muted"></div>
</div>
<label>Nakliye <select id="shipping_type" required><option value="" selected disabled>Nakliye seçeneği seçin</option><option value="included">Nakliye dahil</option><option value="excluded_priced">Nakliye hariç (tutar girin)</option><option value="buyer_pickup">Alıcı teslim alır</option></select></label>
<label id="shipping_cost_wrap" hidden>Nakliye tutarı (TL) <input type="number" id="shipping_cost_try" min="0.01" step="0.01" placeholder="Örn. 3500"/><span id="shipping_note" class="tm-ship-note">Nakliye peşin sayıldı.</span></label>
<label>Teklif Geçerlilik Tarihi (isteğe bağlı) <input type="date" id="valid_until"/></label>
<label>Not <textarea id="notes"></textarea></label>
</form>
<div class="tm-sticky-summary" id="tm-sticky-summary">
  <div><div class="tm-sticky-label">Anlık Toplam (KDV Hariç)</div><strong id="tm-sticky-total">0,00 TL</strong></div>
  <button type="button" id="tm-sticky-submit">Teklifi Gönder</button>
</div>
<div id="tm-trust-band" class="tm-trust-band" hidden></div>
</div>
<div class="card" id="success" hidden>
<h2>✅ Teklifiniz alındı</h2>
<p>KOBİ sizinle iletişime geçecektir. <a href="/tedarikci">Tedarikçi Paneline git</a></p>
</div>
<div class="card" id="messages-view" hidden>
<h2>Sorular ve Mesajlar</h2>
<p class="muted">Bu konuşma TeklifOfisi içinde kalır. KOBİ'ye sorularınızı buradan yazın; fiyat, vade veya teslim süresi değişikliklerini lütfen yukarıdaki teklif formundan güncelleyin.</p>
<div id="msg-thread"></div>
<form id="msg-form" style="display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap;">
<textarea id="msg-body" placeholder="Mesajınızı yazın..." required style="flex:1;min-width:220px;min-height:70px;"></textarea>
<button type="submit">Gönder</button>
</form>
<p class="muted" id="msg-note">Yazışmalarınız KOBİ panelinde görünür.</p>
</div>
<footer style="text-align:center;color:#64748b;font-size:12px;margin-top:24px;padding:12px;"><a href="/kvkk">KVKK</a> · <a href="/gizlilik">Gizlilik</a> · <a href="/kullanim-sartlari">Kullanım Şartları</a></footer>
</main>
<script src="/ui.js"></script>
<script src="/app.js" defer></script>
<script>
const token=location.pathname.split("/").pop();
async function api(path,opts={}){const res=await fetch("/api"+path,{...opts,headers:{"Content-Type":"application/json",...(opts.headers||{})}});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok)throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));return data}
function tmStatusCard(info, existing){
  const card=document.getElementById("status-card"); if(!card) return false;
  const status=info.public_status||"open";
  if(status==="open" || status==="rejected_open"){ card.hidden=true; return false; }
  card.hidden=false; card.innerHTML="";
  card.className="tm-status-card "+(status==="awarded_winner"?"winner":(status==="submitted_pending"?"pending":"closed"));
  const icon=document.createElement("div"); icon.className="tm-status-icon"; icon.textContent=status==="awarded_winner"?"✓":"i";
  card.appendChild(icon);
  const h2=document.createElement("h2");
  const p=document.createElement("p");
  if(status==="awarded_winner"){
    h2.textContent="Tebrikler, Teklifiniz Seçildi";
    p.textContent=(info.buyer_name||"Alıcı firma")+" sizinle iletişime geçerek sonraki adımları paylaşacaktır.";
  } else if(status==="submitted_pending"){
    h2.textContent="Teklifiniz İletildi";
    p.textContent="Teklifiniz alıcı firmaya iletildi. Sonucu bu bağlantıdan takip edebilirsiniz.";
  } else {
    h2.textContent="Bu Talep Sonuçlandı";
    p.textContent="İlginiz ve teklifiniz için teşekkür ederiz.";
  }
  card.appendChild(h2); card.appendChild(p);
  if(existing && (status==="submitted_pending" || status==="awarded_winner")){
    const meta=document.createElement("div"); meta.className="tm-status-meta";
    function addRow(label,value){
      const row=document.createElement("div"); row.className="tm-status-row";
      const a=document.createElement("span"); a.textContent=label;
      const b=document.createElement("strong"); b.textContent=value;
      row.appendChild(a); row.appendChild(b); meta.appendChild(row);
    }
    if(existing.total!=null) addRow("Toplam (KDV hariç)", Number(existing.total).toLocaleString("tr-TR",{minimumFractionDigits:2,maximumFractionDigits:2})+" TL");
    if(existing.payment_terms_days!=null) addRow("Ödeme vadesi", existing.payment_terms_days+" gün");
    if(existing.delivery_days!=null) addRow("Teslim süresi", existing.delivery_days+" gün");
      if(existing.created_at){ const text=TMTime.fmtDateTime(existing.created_at); if(text) addRow("Gönderim tarihi", text); }
    card.appendChild(meta);
  }
  if(status==="submitted_pending" && info.can_edit){
    const actions=document.createElement("div"); actions.className="tm-status-actions";
    const btn=document.createElement("button"); btn.type="button"; btn.textContent="Teklifi Güncelle";
    btn.addEventListener("click",function(){ card.hidden=true; const f=document.getElementById("form-view"); if(f) f.hidden=false; });
    actions.appendChild(btn); card.appendChild(actions);
    const note=document.createElement("p"); note.className="tm-status-note"; note.textContent="Fiyat, vade veya teslim süresini değiştirmek isterseniz teklifinizi güncelleyebilirsiniz."; card.appendChild(note);
  } else if(status==="awarded_winner"){
    const note=document.createElement("p"); note.className="tm-status-note"; note.textContent="Gizlilik: Diğer tedarikçilerin teklifleri veya sonuçları size gösterilmez."; card.appendChild(note);
    if(info.buyer_email){
      const contact=document.createElement("p"); contact.className="tm-status-note";
      contact.appendChild(document.createTextNode("Alıcı iletişimi: "));
      const mail=document.createElement("a"); mail.href="mailto:"+info.buyer_email; mail.textContent=info.buyer_email;
      contact.appendChild(mail); card.appendChild(contact);
    }
  }
  return true;
}
function syncPaymentUI(){
  if(window.TMPayment) window.TMPayment.syncPayment("payment_type","payment_days_wrap","payment_terms_days","payment_schedule_wrap");
}
function applyPaymentDraft(draft){
  if(window.TMPayment) window.TMPayment.applyDraft("payment_type","payment_days_wrap","payment_terms_days","payment_schedule_wrap","payment_schedule_text",draft||{});
}
window.TM026ApplyPaymentDraft=applyPaymentDraft;
const payTypeEl=document.getElementById("payment_type");
if(payTypeEl) payTypeEl.addEventListener("change",syncPaymentUI);
syncPaymentUI();
if(window.TMPayment) window.TMPayment.bindScheduleHint("payment_schedule_text","payment_schedule_text-note");
function syncMagicShipping(){
  const st=document.getElementById("shipping_type");
  const wrap=document.getElementById("shipping_cost_wrap");
  const inp=document.getElementById("shipping_cost_try");
  const note=document.getElementById("shipping_note");
  const excluded=!!(st && st.value==="excluded_priced");
  if(wrap) wrap.hidden=!excluded;
  if(inp){ inp.disabled=!excluded; inp.required=excluded; if(!excluded) inp.value=""; }
  if(note) note.hidden=!excluded;
}
window.TM026SyncShipping=syncMagicShipping;
const shipTypeEl=document.getElementById("shipping_type");
if(shipTypeEl) shipTypeEl.addEventListener("change",syncMagicShipping);
syncMagicShipping();
document.querySelectorAll("#delivery-chips .tm-pay-chip").forEach(function(btn){
  btn.addEventListener("click",function(){
    document.querySelectorAll("#delivery-chips .tm-pay-chip").forEach(function(b){ b.classList.remove("active"); });
    btn.classList.add("active");
    const v=btn.dataset.delivery||"";
    const input=document.getElementById("delivery_days");
    if(!input) return;
    if(v==="other"){ input.value=""; input.focus(); }
    else { input.value=v; }
    input.dispatchEvent(new Event("input",{bubbles:true}));
  });
});
document.querySelectorAll("#payment-chips .tm-pay-chip").forEach(function(btn){
  btn.addEventListener("click",function(){
    document.querySelectorAll("#payment-chips .tm-pay-chip").forEach(function(b){ b.classList.remove("active"); });
    btn.classList.add("active");
    const sel=document.getElementById("payment_type"); if(!sel) return;
    sel.value=btn.dataset.pay||"";
    if(btn.dataset.pay==="single_term" && btn.dataset.payDays){ const d=document.getElementById("payment_terms_days"); if(d) d.value=btn.dataset.payDays; }
    if(btn.dataset.pay==="cash"){ const d=document.getElementById("payment_terms_days"); if(d) d.value="0"; }
    syncPaymentUI();
  });
});
(async()=>{
  try{
    const info=await api(`/public/magic/${token}`);
    document.getElementById("loading").hidden=true;
    const existing=info.existing_quote;
    document.getElementById("form-view").hidden=false;
    document.getElementById("title").textContent=(info.buyer_name||"Alıcı firma")+" sizden fiyat istiyor";
    document.getElementById("desc").textContent=info.rfq.title+(info.rfq.category_label?" · Kategori: "+info.rfq.category_label:"")+(info.rfq.description?" — "+info.rfq.description:"");
    if(info.rfq.deadline){document.getElementById("deadline").textContent="Son teklif tarihi: "+TMTime.fmtDateTime(info.rfq.deadline)}
    const deliveryBits=[];
    if(info.rfq.delivery_city||info.rfq.delivery_district)deliveryBits.push("Teslim yeri: "+[info.rfq.delivery_city,info.rfq.delivery_district].filter(Boolean).join(" / "));
    if(info.rfq.desired_delivery_date)deliveryBits.push("İstenen teslim tarihi: "+TMTime.fmtDate(info.rfq.desired_delivery_date));
    const deliveryInfo=document.getElementById("delivery-info");
    if(deliveryInfo){deliveryInfo.textContent=deliveryBits.join(" · ");deliveryInfo.hidden=!deliveryBits.length}
    const aiExamples={sebze_meyve:"domates 42 TL, salatalık 25 TL, vade 30 gün, teslim 2 gün",et_tavuk:"tavuk göğüs 180 TL, vade 30 gün, teslim 2 gün",sut_urunleri:"süt 28 TL, yoğurt 65 TL, vade 30 gün",temizlik:"temizlik deterjanı 180 TL, vade 30 gün",ambalaj:"koli 42 TL, streç film 180 TL, vade 30 gün, teslim 2 gün",kuru_gida:"un çuvalı 780 TL, vade 30 gün",icecek:"içecek koli 240 TL, vade 30 gün",diger:"ürün fiyatı 100 TL, vade 30 gün, teslim 2 gün"};
    const aiTextEl=document.getElementById("ai-quote-text");
    if(aiTextEl) aiTextEl.placeholder="Örn: "+(aiExamples[info.rfq.category]||aiExamples.diger);
    const trustBand=document.getElementById("tm-trust-band");
    if(trustBand){trustBand.hidden=false;trustBand.textContent="🔒 Kapalı Zarf Garantisi: Fiyatınızı yalnızca "+(info.buyer_name||"alıcı firma")+" görür; diğer tedarikçilerle paylaşılmaz."}
    if(existing){
      document.getElementById("delivery_days").value=existing.delivery_days;
      applyPaymentDraft({payment_type: existing.payment_type || "single_term",
        payment_terms_days: existing.payment_terms_days, payment_schedule: existing.payment_schedule});
      const shipSel=document.getElementById("shipping_type");
      let shipType=existing.shipping_type;
      if(!shipType) shipType=existing.shipping_included?"included":(Number(existing.shipping_cost_try)>0?"excluded_priced":"buyer_pickup");
      if(shipSel) shipSel.value=shipType;
      syncMagicShipping();
      if(shipType==="excluded_priced"){ const sc=document.getElementById("shipping_cost_try"); if(sc && existing.shipping_cost_try!=null) sc.value=String(existing.shipping_cost_try); }
      if(existing.valid_until){const value=TMTime.toInputDate(existing.valid_until);if(value)document.getElementById("valid_until").value=value}
      document.getElementById("notes").value=existing.notes||"";
      const stickyBtnLabel=document.getElementById("tm-sticky-submit");
      if(stickyBtnLabel) stickyBtnLabel.textContent="Teklifi Güncelle";
    }
    if(info.rejected){
      const rb=document.getElementById("rejected-banner");
      rb.hidden=false;
      const rr=document.getElementById("rejection-reason");
      if(rr) rr.textContent=info.rejection_reason?"Neden: "+info.rejection_reason:"Neden belirtilmedi.";
    }
    const priceByItem={};
    if(existing) existing.items.forEach(it=>{priceByItem[it.rfq_item_id]=it.unit_price});
    const rowsWrap=document.getElementById("item-rows");
    const stickyTotal=document.getElementById("tm-sticky-total");
    function updateTotals(){
      let total=0;
      document.querySelectorAll("#item-rows .item-row").forEach(function(row){
        const p=parseFloat(row.querySelector(".price-input").value);
        const q=parseFloat(row.dataset.quantity);
        const val=(isFinite(p)&&isFinite(q))?p*q:0;
        const lt=row.querySelector(".tm-line-total");
        if(lt) lt.textContent=(isFinite(p)&&isFinite(q))?val.toLocaleString("tr-TR",{minimumFractionDigits:2,maximumFractionDigits:2})+" TL":"";
        total+=val;
      });
      if(stickyTotal) stickyTotal.textContent=total.toLocaleString("tr-TR",{minimumFractionDigits:2,maximumFractionDigits:2})+" TL";
    }
    const stickyBtn=document.getElementById("tm-sticky-submit");
    if(stickyBtn) stickyBtn.onclick=function(){
      const f=document.getElementById("quote-form");
      if(!f) return;
      if(f.requestSubmit) f.requestSubmit();
      else f.dispatchEvent(new Event("submit",{cancelable:true,bubbles:true}));
    };
    info.rfq.items.forEach(it=>{
      const row=document.createElement("div");
      row.className="item-row";
      row.dataset.itemId=it.id;
      row.dataset.quantity=it.quantity;
      const price=priceByItem[it.id]!==undefined?priceByItem[it.id]:"";
      const label=document.createElement("span");
      label.textContent=it.product_name+" — "+it.quantity+" "+it.unit;
      const priceInput=document.createElement("input");
      priceInput.type="number"; priceInput.step="0.01"; priceInput.placeholder="Birim fiyat (TL)";
      priceInput.inputMode="decimal";
      priceInput.className="price-input"; priceInput.required=true; priceInput.value=price===""?"":String(price);
      const lineTotal=document.createElement("span");
      lineTotal.className="tm-line-total";
      const unLabel=document.createElement("label");
      unLabel.className="tm-check"; unLabel.style.cssText="margin:0;white-space:nowrap;font-size:12px;";
      const unCb=document.createElement("input");
      unCb.type="checkbox"; unCb.className="unavailable-input"; unCb.style.cssText="width:auto;margin:0;";
      unLabel.appendChild(unCb); unLabel.appendChild(document.createTextNode(" Bu ürün bende yok"));
      priceInput.addEventListener("input",updateTotals);
      unCb.addEventListener("change",function(){
        priceInput.disabled=unCb.checked; priceInput.required=!unCb.checked;
        if(unCb.checked) priceInput.value="";
        row.classList.toggle("tm-unavailable",unCb.checked);
        updateTotals();
      });
      row.appendChild(label); row.appendChild(priceInput); row.appendChild(lineTotal); row.appendChild(unLabel);
      rowsWrap.appendChild(row);
    });
    updateTotals();
    document.getElementById("quote-form").onsubmit=async(e)=>{
      e.preventDefault();
      const items=[...document.querySelectorAll("#item-rows .item-row")].map(r=>{
        const cb=r.querySelector(".unavailable-input");
        const unavailable=!!(cb && cb.checked);
        const pv=r.querySelector(".price-input").value;
        return {rfq_item_id:parseInt(r.dataset.itemId),is_unavailable:unavailable,unit_price:unavailable?null:parseFloat(pv)};
      });
      if(!items.some(x=>!x.is_unavailable && isFinite(x.unit_price) && x.unit_price>0)){ alert("En az bir ürün için fiyat girin."); return; }
      if(items.some(x=>!x.is_unavailable && !(isFinite(x.unit_price) && x.unit_price>0))){ alert("Fiyatı olmayan ürün için 'Bu ürün bende yok' seçin veya fiyat girin."); return; }
      const deliveryRaw=document.getElementById("delivery_days").value;
      if(deliveryRaw===""){ alert("Teslim süresi zorunludur."); return; }
      const deliveryDays=parseInt(deliveryRaw,10);
      if(!isFinite(deliveryDays)||deliveryDays<0||deliveryDays>365){ alert("Teslim süresi 0-365 gün arasında olmalıdır."); return; }
      const shipType=document.getElementById("shipping_type").value;
      if(!shipType){ alert("Nakliye seçeneğini seçin."); return; }
      let shipCost=null;
      if(shipType==="excluded_priced"){
        shipCost=document.getElementById("shipping_cost_try").value;
        if(!(Number(shipCost)>0)){ alert("Nakliye tutarı sıfırdan büyük olmalıdır."); return; }
      }
      const validDate=document.getElementById("valid_until").value;
      const validUntilDate=validDate?TMTime.fromInputDateTime(validDate+"T23:59"):null;
      const validUntil=validUntilDate?validUntilDate.toISOString():null;
      let pay;
      try{ pay=window.TMPayment?window.TMPayment.readPayment("payment_type","payment_terms_days","payment_schedule_text"):{payment_type:"single_term",payment_terms_days:parseInt(document.getElementById("payment_terms_days").value,10),payment_schedule:null}; }
      catch(err){ alert(err.message); return; }
      const body=Object.assign({delivery_days:deliveryDays,shipping_type:shipType,shipping_included:shipType==="included",shipping_cost_try:shipCost,notes:document.getElementById("notes").value||null,valid_until:validUntil,items},pay);
      try{
        const res=await api(`/public/magic/${token}/quote`,{method:"POST",body:JSON.stringify(body)});
        document.getElementById("form-view").hidden=true;
        const success=document.getElementById("success");
        success.hidden=false;
        const h2=success.querySelector("h2");
        if(h2) h2.textContent=res.updated?"✅ Teklifiniz güncellendi":"✅ Teklifiniz alındı";
      }catch(err){alert(err.message)}
    };
    const hideForm=tmStatusCard(info, existing);
    if(hideForm){
      document.getElementById("form-view").hidden=true;
      // Durum kartı gösteriliyorsa hata kutusunu gizli tut.
      const errBox=document.getElementById("error"); if(errBox) errBox.hidden=true;
    }
  }catch(err){
    document.getElementById("loading").hidden=true;
    const errEl=document.getElementById("error");
    errEl.hidden=false;
    errEl.innerHTML="";
    const eh=document.createElement("h2"); eh.textContent="Hata";
    const ep=document.createElement("p"); ep.textContent=err.message;
    errEl.appendChild(eh); errEl.appendChild(ep);
  }
})();
</script>

<script>
(async()=>{
  const msgToken = location.pathname.split("/").pop();
  const msgView = document.getElementById("messages-view");
  const threadEl = document.getElementById("msg-thread");
  const form = document.getElementById("msg-form");
  const input = document.getElementById("msg-body");
  const note = document.getElementById("msg-note");
  async function loadMessages(){
    try{
      const data=await api(`/public/magic/${msgToken}/messages`);
      msgView.hidden=false;
      threadEl.innerHTML="";
      if(!data.messages.length){
        const empty=document.createElement("p"); empty.className="muted"; empty.textContent="Henüz mesaj yok. KOBİ'ye ilk sorunuzu yazabilirsiniz."; threadEl.appendChild(empty);
      }
      data.messages.forEach(m=>{
        const mine=m.sender==="supplier";
        const wrap=document.createElement("div");
        wrap.style.cssText="display:flex;flex-direction:column;margin:4px 0;";
        const bubble=document.createElement("div");
        bubble.style.cssText=`padding:9px 12px;border-radius:12px;max-width:85%;white-space:pre-wrap;border:1px solid #e2e8f0;background:${mine?"#ccfbf1":"#f8fafc"};margin-left:${mine?"auto":"0"};`;
        bubble.textContent=m.body;
        const meta=document.createElement("div");
        meta.className="muted";
        meta.style.cssText=`font-size:11px;text-align:${mine?"right":"left"};`;
      meta.textContent=(mine?"Siz":"KOBİ")+" · "+TMTime.fmtDateTime(m.created_at);
        wrap.appendChild(bubble); wrap.appendChild(meta); threadEl.appendChild(wrap);
      });
      if(location.hash==="#messages") msgView.scrollIntoView({behavior:"smooth"});
    }catch(err){msgView.hidden=true;}
  }
  form.onsubmit=async(e)=>{
    e.preventDefault();
    const body=input.value.trim();
    if(!body){alert("Mesaj boş olamaz.");return;}
    const btn=form.querySelector("button[type=submit]");
    btn.disabled=true;
    try{
      await api(`/public/magic/${msgToken}/messages`,{method:"POST",body:JSON.stringify({body})});
      input.value="";
      note.textContent="Mesajınız KOBİ panelinde görünecek.";
      await loadMessages();
    }catch(err){alert(err.message)}
    finally{btn.disabled=false}
  };
  loadMessages();
})();
</script>
<script>
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js").catch(function () {});
  });
}
</script>
</body>
</html>"""

SUPPLIER_PORTAL_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<meta name="description" content="Tedarikçi paneli: gelen teklif taleplerini ve verdiğiniz teklifleri takip edin."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Tedarikçi Paneli — TeklifOfisi</title>
<style>
:root {
  --bg: #f4f7fb;
  --ink: #0f172a;
  --muted: #64748b;
  --brand: #2563eb;
  --brand-dark: #1e3a8a;
  --accent: #0d9488;
  --card: #ffffff;
  --line: #e2e8f0;
  --soft: #f8fafc;
  --danger: #dc2626;
  --radius: 16px;
  --shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: radial-gradient(circle at top left, #e0ecff 0, transparent 40%), var(--bg);
  color: var(--ink);
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--brand); text-decoration: none; }
a:hover { text-decoration: underline; }

.topbar {
  background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
  color: #fff;
  padding: 14px 24px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.15);
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #fff;
  font-weight: 800;
  font-size: 20px;
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; opacity: 0.95; }
.brand-mark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #38bdf8, #2dd4bf);
  color: #082f49;
  display: grid;
  place-items: center;
  font-weight: 900;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.35);
}
.userbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 14px; }
.userbar .company { font-weight: 600; color: #e2e8f0; }
.userbar span:not(.chip):not(.company) { color: #e2e8f0; }
.chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
  color: #e0f2fe;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
}
.topbar a:not(.brand) { color: #bfdbfe; font-weight: 600; }
.topbar button { background: #ef4444; color: #fff; border: none; padding: 8px 14px; border-radius: 10px; cursor: pointer; font-weight: 600; }

main { max-width: 1060px; margin: 0 auto; padding: 28px 18px 60px; }
.card {
  background: var(--card);
  padding: 24px;
  border-radius: var(--radius);
  border: 1px solid var(--line);
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
h1, h2, h3 { letter-spacing: -0.02em; }
h2 { font-size: 22px; margin: 0 0 16px; }
h3 { font-size: 16px; margin: 20px 0 10px; }

label { display: block; font-size: 14px; font-weight: 600; color: #334155; margin-bottom: 12px; }
input, textarea, select {
  width: 100%;
  padding: 11px 13px;
  border: 1.5px solid #cbd5e1;
  border-radius: 10px;
  font-size: 14px;
  margin-top: 6px;
  background: #fff;
  color: var(--ink);
  font-family: inherit;
  transition: border-color 0.15s, box-shadow 0.15s;
}
input:focus, textarea:focus, select:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.12);
}
textarea { min-height: 84px; resize: vertical; }
button {
  font-family: inherit;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  margin-right: 8px;
  margin-top: 4px;
  transition: transform 0.08s, box-shadow 0.15s, opacity 0.15s;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
}
button:hover { box-shadow: 0 6px 18px rgba(37, 99, 235, 0.35); transform: translateY(-1px); }
button:active { transform: translateY(0); }
button:disabled { opacity: 0.5; cursor: not-allowed; box-shadow: none; }
button:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }

.tabs { display: flex; gap: 4px; margin-bottom: 16px; flex-wrap: wrap; }
.tab {
  background: #e2e8f0;
  color: #475569;
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-weight: 600;
  margin-right: 0;
  box-shadow: none;
}
.tab.active { background: var(--brand); color: #fff; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.item-row { display: grid; grid-template-columns: 1fr 110px 90px auto; gap: 8px; margin-bottom: 8px; align-items: center; }
.item-row input, .item-row select { margin-top: 0; }
.row { display: flex; justify-content: space-between; align-items: center; padding: 12px 0; border-bottom: 1px solid var(--line); gap: 12px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 13px; }
.err { color: var(--danger); }

table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px; border-radius: 10px; overflow: hidden; }
th, td { padding: 10px 8px; border-bottom: 1px solid var(--line); text-align: left; }
th { background: var(--soft); font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; color: #475569; }
tr:last-child td { border-bottom: none; }

.badge { display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #e0f2fe; color: #075985; }
.badge.pending { background: #fef3c7; color: #92400e; }
.badge.quoted { background: #dbeafe; color: #1e40af; }
.badge.expired { background: #fee2e2; color: #991b1b; }
.badge.won { background: #dcfce7; color: #166534; }
.badge.lost { background: #f1f5f9; color: #475569; }

a.btn { display: inline-block; background: var(--brand); color: #fff; text-decoration: none; padding: 7px 13px; border-radius: 9px; font-size: 13px; font-weight: 600; }
a.btn:hover { background: #1d4ed8; text-decoration: none; }

.checkbox { display: flex; align-items: center; gap: 8px; font-weight: 500; }
.checkbox input { width: auto; margin: 0; }
hr { border: none; border-top: 1px solid var(--line); margin: 18px 0; }

#auth-view { max-width: 460px; margin: 32px auto; }
#auth-view h2 { text-align: center; }
#auth-view .tabs { justify-content: center; }
#auth-view button[type="submit"] { width: 100%; margin-top: 8px; }

@media (max-width: 640px) {
  main { padding: 20px 12px 48px; }
  .card { padding: 18px; }
  .grid-2 { grid-template-columns: 1fr; }
  .item-row { grid-template-columns: 1fr 1fr auto; }
  .item-row .i-name { grid-column: 1 / -1; }
  .item-row .i-qty { grid-column: 1; }
  .item-row .i-unit { grid-column: 2; }
  .item-row button { grid-column: 3; margin: 0; }
  h2 { font-size: 20px; }
  .topbar { padding: 12px 16px; }
  .userbar { font-size: 13px; }
  table { font-size: 12px; }
}

main { max-width: 960px; }

/* PWA: tedarikçi paneli mobil alt gezinme */
.sup-tabbar { display: none; }
@media (max-width: 640px) {
  #panel-view { padding-bottom: calc(84px + env(safe-area-inset-bottom)); }
  #panel-view .card[data-sup-section] { display: none; }
  #panel-view .card[data-sup-section].sup-active { display: block; }
  .sup-tabbar {
    position: fixed; left: 0; right: 0; bottom: 0; z-index: 900;
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; margin: 0;
    padding: 8px 8px calc(8px + env(safe-area-inset-bottom));
    background: rgba(255,255,255,.97); border-top: 1px solid var(--line);
    box-shadow: 0 -8px 24px rgba(15,23,42,.10);
  }
  .sup-tabbar button { border: 0; background: transparent; color: #475569; font-weight: 700; font-size: 11.5px; padding: 11px 4px; border-radius: 10px; cursor: pointer; box-shadow: none; margin: 0; }
  .sup-tabbar button.active { background: var(--brand); color: #fff; }
}
</style>
</head>
<body>
<header class="topbar">
  <a class="brand" href="/"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/><span>TeklifOfisi</span></a>
  <div id="userbar" class="userbar"></div>
</header>
<main>
<section id="auth-view" class="card">
<h2>Tedarikçi Girişi</h2>
<p class="muted">Bağımsız tedarikçi hesabı açabilir veya bir KOBİ sizi listesine eklediyse e-posta adresinizle şifre belirleyebilirsiniz.</p>
<p class="muted">KOBİ misiniz? <a href="/kobi">KOBİ paneline gidin</a></p>
<div class="tabs">
<button class="tab active" data-tab="login">Giriş Yap</button>
<button class="tab" data-tab="register">Bağımsız Kayıt / İlk Şifre</button>
</div>
<form id="auth-form">
<label>E-posta <input type="email" id="email" required/></label>
<label>Şifre <input type="password" id="password" autocomplete="current-password" required/></label>
<div id="signup-fields" hidden>
<div class="muted" style="margin:-4px 0 10px;">
<div>Şifre kuralları:</div>
<div id="sup-pw-rules" class="tm-pw-rules"></div>
</div>
<p class="muted" style="margin-top:-4px;">Bir KOBİ tarafından eklendiyseniz yalnızca e-posta ve şifre yeterlidir. Yeni bağımsız kayıtta firma adı ve en az bir kategori zorunludur; firma adı girerseniz tedarikçi dizininde de görünürsünüz.</p>
<label>Firma Adı <input type="text" id="sup_company"/></label>
<label>Telefon <input type="text" id="sup_phone"/></label>
<label>Şehir <input type="text" id="sup_city" placeholder="Örn. İstanbul"/></label>
<div style="margin:6px 0 14px;padding:10px;border:1px solid #e2e8f0;border-radius:10px;background:#f8fafc;">
<div class="muted" style="font-weight:600;margin-bottom:6px;">İlgilendiğiniz kategoriler</div>
<div id="sup_signup_cats" style="display:grid;grid-template-columns:1fr 1fr;gap:6px 12px;"></div>
</div>
<label>Kısa Tanıtım <textarea id="sup_about" placeholder="Ürünleriniz, hizmetiniz, teslimat bölgeniz..."></textarea></label>
</div>
<button type="submit">Devam Et</button>
</form>
<button type="button" id="sup-show-forgot" style="background:#e2e8f0;color:#334155;box-shadow:none;width:100%;margin:8px 0 0;">Şifremi unuttum</button>
<form id="sup-forgot-form" hidden>
<!--TM_SUP_FORGOT_SUPPORT-->
<div id="sup-forgot-fields">
<label>E-posta <input type="email" id="sup_forgot_email" required/></label>
<p class="muted" style="margin-top:-4px;">Kayıtlı e-posta adresinize 30 dakika geçerli bir sıfırlama bağlantısı gönderilir.</p>
<button type="submit">Sıfırlama Bağlantısı Gönder</button>
</div>
<button type="button" id="sup-hide-forgot" style="background:#e2e8f0;color:#334155;box-shadow:none;">Geri</button>
<p id="sup-forgot-msg" class="muted"></p>
</form>
</section>
<section id="panel-view" hidden>
<div class="card" data-sup-section="profile">
<h2>Performans Puanınız <span id="supplier-rating-badge" class="badge" style="vertical-align:middle;"></span></h2>
<div id="supplier-rating">Yükleniyor...</div>
</div>
<div class="card" data-sup-section="profile">
<h2>Firma Bilgileri</h2>
<p class="muted">Bu bilgiler dizin kartınızda görünür. Telefonunuz yalnızca sizinle onaylı alım yapan KOBİ'lere açılır.</p>
<form id="sup-profile-form">
<label>Firma Adı <input type="text" id="sup_profile_name" required maxlength="200"/></label>
<label>Telefon <input type="text" id="sup_profile_phone" maxlength="50"/></label>
<label>Şehir <input type="text" id="sup_profile_city" maxlength="100"/></label>
<label>Kısa Tanıtım <textarea id="sup_profile_about" maxlength="2000"></textarea></label>
<button type="submit">Bilgileri Kaydet</button>
</form>
</div>
<div class="card" data-sup-section="notifications">
<h2>Bildirimler <span id="sup-notif-count" class="badge" style="vertical-align:middle;"></span></h2>
<button type="button" id="sup-push-btn" style="background:#0f172a;box-shadow:none;">Bildirimleri Aç</button>
<p id="sup-push-status" class="muted" style="margin:6px 0 0;"></p>
<div id="portal-notif-list"></div>
</div>
<div class="card" data-sup-section="profile">
<h2>İlgilendiğim Kategoriler</h2>
<p class="muted">Sadece seçtiğiniz kategorilerdeki teklif talepleri size gösterilir.</p>
<div id="portal-categories" style="display:grid;grid-template-columns:1fr 1fr;gap:6px 12px;margin-bottom:10px;"></div>
<button type="button" id="save-categories">Kategorileri Kaydet</button>
</div>
<div class="card" data-sup-section="profile">
<h2>Şifre Değiştir</h2>
<form id="sup-change-pw-form">
<label>Mevcut şifre <input type="password" id="sup-pw-current" required autocomplete="current-password"/></label>
<label>Yeni şifre <input type="password" id="sup-pw-new" required autocomplete="new-password"/><div id="sup-pw-rules" class="tm-pw-rules"></div></label>
<label>Yeni şifre (tekrar) <input type="password" id="sup-pw-new2" required autocomplete="new-password"/></label>
<button type="submit">Şifremi Değiştir</button>
</form>
<p class="muted" style="margin-bottom:0;">Şifreniz değişince diğer cihazlardaki oturumlar kapanır.</p>
</div>
<div class="card" data-sup-section="incoming">
<h2>Size Gelen Teklif Talepleri <span id="incoming-unread" class="badge" style="vertical-align:middle;"></span></h2>
<div id="incoming-list"></div>
</div>
<div class="card" data-sup-section="quotes">
<h2>Verdiğiniz Teklifler</h2>
<div id="quotes-list"></div>
</div>
<nav id="sup-tabbar" class="sup-tabbar" aria-label="Tedarikçi menüsü">
  <button type="button" data-sup-tab="incoming" class="active">Gelen Talepler</button>
  <button type="button" data-sup-tab="quotes">Tekliflerim</button>
  <button type="button" data-sup-tab="profile">Profil</button>
  <button type="button" data-sup-tab="notifications">Bildirimler</button>
</nav>
</section>
<footer style="text-align:center;color:#64748b;font-size:12px;margin-top:24px;padding:12px;"><a href="/kvkk">KVKK</a> · <a href="/gizlilik">Gizlilik</a> · <a href="/kullanim-sartlari">Kullanım Şartları</a></footer>
</main>
<script src="/ui.js"></script>
<script src="/app.js" defer></script>
<script>
const API="/api";let token=localStorage.getItem("sup_token");let mode="login";
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const escHtml = esc;

function passwordErrors(pw) {
  const e = [];
  if (!pw || pw.length < 8) e.push("en az 8 karakter");
  if (pw && pw.length > 128) e.push("en fazla 128 karakter");
  if (pw && pw === pw.toLowerCase()) e.push("bir büyük harf");
  if (pw && pw === pw.toUpperCase()) e.push("bir küçük harf");
  if (!/[0-9]/.test(pw || "")) e.push("bir rakam");
  if (!Array.from(pw || "").some(c => !"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789ÇĞİÖŞÜçğıöşü".includes(c))) e.push("bir özel karakter");
  return e;
}
const CATEGORIES = [{"key": "sebze_meyve", "label": "Sebze & Meyve"}, {"key": "et_tavuk", "label": "Et & Tavuk"}, {"key": "sut_urunleri", "label": "Süt Ürünleri"}, {"key": "temizlik", "label": "Temizlik & Hijyen"}, {"key": "ambalaj", "label": "Ambalaj"}, {"key": "kuru_gida", "label": "Kuru Gıda"}, {"key": "icecek", "label": "İçecek"}, {"key": "diger", "label": "Diğer"}];
document.querySelectorAll(".tab").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab").forEach(b=>b.classList.remove("active"));btn.classList.add("active");mode=btn.dataset.tab;document.getElementById("signup-fields").hidden=mode!=="register"}});
document.getElementById("signup-fields").hidden=true;
document.getElementById("sup_signup_cats").innerHTML = CATEGORIES.map(c => `<label class="checkbox" style="margin:0;"><input type="checkbox" class="signup-cat" value="${c.key}"/> ${c.label}</label>`).join("");
document.getElementById("password").addEventListener("input",function(){TMUI.renderPasswordRules(document.getElementById("sup-pw-rules"),this.value);});
TMUI.renderPasswordRules(document.getElementById("sup-pw-rules"),"");
async function api(path,opts={}){const headers={"Content-Type":"application/json",...(opts.headers||{})};if(token)headers["Authorization"]="Bearer "+token;const res=await fetch(API+path,{...opts,headers});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok){if(res.status===401&&token){localStorage.removeItem("sup_token");localStorage.removeItem("sup_name");location.reload();return new Promise(()=>{});}throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));}return data}
document.getElementById("auth-form").onsubmit=async(e)=>{
  e.preventDefault();
  const email=document.getElementById("email").value;
  const password=document.getElementById("password").value;
  if(mode==="register"){const errs=passwordErrors(password);if(errs.length){alert("Şifre kuralları: "+errs.join(", ")+".");return;}}
  try{
    let data;
    if(mode==="register"){
      const categories=[...document.querySelectorAll(".signup-cat:checked")].map(c=>c.value);
      data=await api("/supplier/register",{method:"POST",body:JSON.stringify({email,password,company_name:document.getElementById("sup_company").value.trim()||null,phone:document.getElementById("sup_phone").value.trim()||null,city:document.getElementById("sup_city").value.trim()||null,about:document.getElementById("sup_about").value.trim()||null,categories})});
    }else{
      data=await api("/supplier/login",{method:"POST",body:JSON.stringify({email,password})});
    }
    token=data.token;localStorage.setItem("sup_token",token);localStorage.setItem("sup_name",data.name);loadPanel();
  }catch(err){alert(err.message)}
};
document.getElementById("sup-show-forgot").onclick=()=>{document.getElementById("auth-form").hidden=true;document.getElementById("sup-show-forgot").hidden=true;document.querySelector("#auth-view .tabs").hidden=true;document.getElementById("sup-forgot-form").hidden=false;document.getElementById("sup-forgot-msg").textContent="";};
document.getElementById("sup-hide-forgot").onclick=()=>{document.getElementById("auth-form").hidden=false;document.getElementById("sup-show-forgot").hidden=false;document.querySelector("#auth-view .tabs").hidden=false;document.getElementById("sup-forgot-form").hidden=true;};
document.getElementById("sup-forgot-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("sup_forgot_email").value;const msg=document.getElementById("sup-forgot-msg");try{const data=await api("/supplier/forgot-password",{method:"POST",body:JSON.stringify({email})});msg.textContent=data.email_enabled?"Eğer bu e-posta kayıtlıysa 30 dakika geçerli sıfırlama bağlantısı gönderildi. Gelen kutunuzu ve spam klasörünü kontrol edin.":(data.support_message||"Otomatik e-posta şu an kapalı. Şifre sıfırlama için TeklifOfisi yöneticinizle iletişime geçin.");}catch(err){msg.textContent=err.message;}};
async function logout(){try{if(token)await api("/supplier/logout",{method:"POST"});}catch(e){}token=null;localStorage.removeItem("sup_token");localStorage.removeItem("sup_name");location.reload()}
function setSupTab(name){document.querySelectorAll("#sup-tabbar button").forEach(b=>b.classList.toggle("active",b.dataset.supTab===name));document.querySelectorAll("#panel-view [data-sup-section]").forEach(c=>c.classList.toggle("sup-active",c.dataset.supSection===name));}
document.querySelectorAll("#sup-tabbar button").forEach(b=>b.addEventListener("click",()=>setSupTab(b.dataset.supTab)));
document.getElementById("sup-pw-new").addEventListener("input",function(){TMUI.renderPasswordRules(document.getElementById("sup-pw-rules"),this.value);});
TMUI.renderPasswordRules(document.getElementById("sup-pw-rules"),"");
document.getElementById("sup-change-pw-form").addEventListener("submit",async(e)=>{
  e.preventDefault();
  const cur=document.getElementById("sup-pw-current").value;
  const np=document.getElementById("sup-pw-new").value;
  const np2=document.getElementById("sup-pw-new2").value;
  if(np!==np2){alert("Girdiğiniz yeni şifreler aynı değil.");return;}
  const errs=passwordErrors(np);
  if(errs.length){alert("Şifre kuralları: "+errs.join(", ")+".");return;}
  const btn=e.target.querySelector("button[type=submit]");
  TMUI.busy(btn,true,"Değiştiriliyor...");
  try{
    const data=await api("/supplier/change-password",{method:"POST",body:JSON.stringify({current_password:cur,new_password:np})});
    token=data.token;localStorage.setItem("sup_token",token);
    e.target.reset();TMUI.renderPasswordRules(document.getElementById("sup-pw-rules"),"");
    TMUI.busy(btn,false);
    alert("Şifreniz değiştirildi. Diğer cihazlardaki oturumlar kapatıldı.");
  }catch(err){TMUI.busy(btn,false);alert(err.message);}
});
async function loadPanel() {
  document.getElementById("auth-view").hidden = true;
  document.getElementById("panel-view").hidden = false;
  if(!document.querySelector("#panel-view .sup-active")) setSupTab("incoming");
  document.getElementById("userbar").innerHTML = `<span>${escHtml(localStorage.getItem("sup_name") || "")}</span> <button onclick="logout()">Çıkış</button>`;
  loadSupplierNotifications();
  TMUI.initPush({api:api,buttonId:"sup-push-btn",statusId:"sup-push-status",subscribeUrl:"/supplier/notifications/push/subscribe",unsubscribeUrl:"/supplier/notifications/push/unsubscribe"});
  const data = await api("/supplier/panel");
  const ratingEl = document.getElementById("supplier-rating");
  const ratingBadge = document.getElementById("supplier-rating-badge");
  if (ratingEl) {
    if (data.rating_count) {
      ratingEl.innerHTML = `<strong>⭐ ${data.rating_avg} / 5</strong> · ${data.rating_count} değerlendirme`;
      if (ratingBadge) ratingBadge.textContent = "Ortalama " + data.rating_avg;
    } else {
      ratingEl.textContent = "Henüz değerlendirme yok. Tamamlanan işlerden sonra KOBİ'ler sizi puanlayabilir.";
      if (ratingBadge) ratingBadge.textContent = "";
    }
  }
  const incomingUnread = document.getElementById("incoming-unread");
  if (incomingUnread) incomingUnread.textContent = data.unread_messages ? data.unread_messages + " yeni mesaj" : "";
  const catWrap = document.getElementById("portal-categories");
  catWrap.innerHTML = (data.all_categories || []).map(c =>
    `<label class="checkbox" style="margin:0;"><input type="checkbox" class="portal-cat" value="${c.key}" ${(data.categories || []).includes(c.key) ? "checked" : ""}/> ${c.label}</label>`
  ).join("");
  const prof = data.profile || {};
  const profName = document.getElementById("sup_profile_name");
  const profPhone = document.getElementById("sup_profile_phone");
  const profCity = document.getElementById("sup_profile_city");
  const profAbout = document.getElementById("sup_profile_about");
  if (profName) profName.value = prof.name || data.name || "";
  if (profPhone) profPhone.value = prof.phone || "";
  if (profCity) profCity.value = prof.city || "";
  if (profAbout) profAbout.value = prof.about || "";
  const profForm = document.getElementById("sup-profile-form");
  if (profForm) profForm.onsubmit = async (e) => {
    e.preventDefault();
    const name = (profName.value || "").trim();
    if (name.length < 2) { alert("Firma adı en az 2 karakter olmalıdır."); return; }
    try {
      const res = await api("/supplier/profile", { method: "POST", body: JSON.stringify({
        name, phone: profPhone.value.trim() || null, city: profCity.value.trim() || null,
        about: profAbout.value.trim() || null
      })});
      localStorage.setItem("sup_name", (res.profile && res.profile.name) || name);
      alert("Firma bilgileriniz güncellendi.");
      loadPanel();
    } catch (err) { alert(err.message); }
  };
  document.getElementById("save-categories").onclick = async () => {
    const cats = [...document.querySelectorAll(".portal-cat:checked")].map(c => c.value);
    if (!cats.length) { alert("En az bir kategori seçin."); return; }
    try {
      await api("/supplier/categories", { method: "POST", body: JSON.stringify({ categories: cats }) });
      alert("Kategoriler güncellendi.");
      loadPanel();
    } catch (err) { alert(err.message); }
  };
  const inc = document.getElementById("incoming-list");
  if (!data.incoming.length) {
    inc.innerHTML = '<p class="muted">' + ((data.categories && data.categories.length) ? "Henüz size gönderilmiş talep yok." : "Önce ilgilendiğiniz kategorileri seçin; talepler buna göre filtrelenir.") + "</p>";
  } else {
    inc.innerHTML = "";
    data.incoming.forEach(i => {
      const div = document.createElement("div");
      div.className = "row";
      const badgeText = { pending: "Bekliyor", quoted: "Teklif Verildi", rejected: "Reddedildi", expired: "Süresi Doldu" }[i.status];
      const badgeClass = i.status === "rejected" ? "expired" : i.status;
      const rejNote = i.status === "rejected" && i.rejection_reason ? `<div class="muted">Neden: ${esc(i.rejection_reason)}</div>` : "";
      const msgBadge = i.unread_messages ? `<span class="badge pending">${i.unread_messages} yeni mesaj</span> ` : "";
      const lastMsg = i.last_message ? `<div class="muted" style="max-width:420px;">Son mesaj: ${esc(i.last_message)}</div>` : "";
      const quoteAction = i.status === "pending" ? `<a class="btn" href="${i.url}">Teklif Ver</a>` : (((i.status === "quoted" || i.status === "rejected") && i.can_edit) ? `<a class="btn" href="${i.url}">${i.status === "rejected" ? "Teklifi Revize Et" : "Teklifi Güncelle"}</a>` : "");
      div.innerHTML = `<div><strong>${esc(i.rfq_title)}</strong><br><span class="muted">${esc(i.sme_name)}${i.category_label ? " · " + esc(i.category_label) : ""}</span>${lastMsg}${rejNote}</div><div><span class="badge ${badgeClass}">${badgeText}</span> ${msgBadge}<a class="btn" href="${i.url}#messages">Mesajlar</a> ${quoteAction}</div>`;
      inc.appendChild(div);
    });
  }
  const ql = document.getElementById("quotes-list");
  if (!data.my_quotes.length) {
    ql.innerHTML = '<p class="muted">Henüz teklif vermediniz.</p>';
  } else {
    let html = '<table><thead><tr><th>Talep</th><th>KOBİ</th><th>Toplam</th><th>Vade</th><th>Teslim</th><th>Geçerlilik</th><th>Durum</th></tr></thead><tbody>';
    data.my_quotes.forEach(q => {
      const st = { pending: "Değerlendiriliyor", won: "Kazandınız 🎉", lost: "Kazanılmadı", rejected: "Reddedildi – revize edebilirsiniz" }[q.status];
      const badgeClass = q.status === "rejected" ? "expired" : q.status;
      const reason = q.status === "rejected" && q.rejection_reason ? `<div class="muted">Neden: ${esc(q.rejection_reason)}</div>` : "";
      const buyerContact = q.buyer_email ? `<div class="muted">Alıcı: ${esc(q.buyer_email)}</div>` : "";
      const validText = q.valid_until ? TMTime.fmtDate(q.valid_until) : "-";
      html += `<tr><td>${esc(q.rfq_title)}</td><td>${esc(q.sme_name)}${buyerContact}</td><td>${q.total.toLocaleString("tr-TR")} TL</td><td>${q.payment_terms_days} gün</td><td>${q.delivery_days} gün</td><td>${esc(validText)}</td><td><span class="badge ${badgeClass}">${st}</span>${reason}</td></tr>`;
    });
    html += "</tbody></table>";
    ql.innerHTML = html;
  }
}

async function loadSupplierNotifications(){
  const list=document.getElementById("portal-notif-list");
  const badge=document.getElementById("sup-notif-count");
  try{
    const data=await api("/supplier/notifications");
    badge.textContent=data.unread?data.unread+" yeni":"";
    list.innerHTML="";
    if(!data.notifications.length){list.appendChild(Object.assign(document.createElement("p"),{className:"muted",textContent:"Henüz bildiriminiz yok."}))}
    data.notifications.forEach(n=>{
      const row=document.createElement("div"); row.className="row";
      const left=document.createElement("div");
      const title=document.createElement("strong"); title.textContent=(n.read?"":"● ")+n.title; left.appendChild(title);
      const body=document.createElement("div"); body.className="muted"; body.textContent=n.body; left.appendChild(body);
      const dt=document.createElement("div"); dt.className="muted"; dt.textContent=n.created_at?TMTime.fmtDateTime(n.created_at):""; left.appendChild(dt);
      row.appendChild(left);
      const right=document.createElement("div");
      if(n.link && n.link.startsWith("/teklif/")){const a=document.createElement("a"); a.className="btn"; a.href=n.link; a.textContent="Teklifi Gör"; a.style.marginRight="6px"; right.appendChild(a)}
      if(!n.read){const b=document.createElement("button"); b.type="button"; b.textContent="Okundu"; b.onclick=async()=>{try{await api(`/supplier/notifications/${n.id}/read`,{method:"POST"});loadSupplierNotifications()}catch(err){alert(err.message)}}; right.appendChild(b)}
      row.appendChild(right);
      list.appendChild(row);
    });
    const note=document.createElement("p"); note.className="muted";
    note.textContent=data.email_enabled?"Otomatik e-posta bildirimleri açık.":"Otomatik e-posta şu an kapalı; bildirimler burada görünür.";
    list.appendChild(note);
  }catch(err){list.innerHTML=`<p class="err">${escHtml(err.message)}</p>`}
}
if(token){loadPanel().catch(()=>{localStorage.removeItem("sup_token");location.reload()})}
</script>
<script>
if ("serviceWorker" in navigator) {
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js").catch(function () {});
  });
}
</script>
</body>
</html>"""

KVKK_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>KVKK Aydınlatma Metni — TeklifOfisi</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifOfisi</a></header>
<div class="wrap"><div class="card">
<h1>KVKK Aydınlatma Metni</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>Bu aydınlatma metni, 6698 sayılı Kişisel Verilerin Korunması Kanunu kapsamında TeklifOfisi hizmetini kullanan işletmelerin ve tedarikçilerin verilerinin nasıl işlendiğini açıklamak amacıyla hazırlanmıştır.</p>
<h2>İşlenen veriler</h2>
<ul><li>Hesap bilgileri: ad, firma adı, e-posta, telefon</li><li>İşlem verileri: RFQ talepleri, teklifler, ürün ve fiyat bilgileri</li><li>Teknik veriler: oturum bilgileri, IP ve işlem güvenliği kayıtları</li></ul>
<h2>İşleme amaçları</h2>
<p>Teklif taleplerinin yönetilmesi, tedarikçiler ile iletişim kurulması, tekliflerin karşılaştırılması, hizmet güvenliğinin sağlanması ve yasal yükümlülüklerin yerine getirilmesi.</p>
<h2>Hukuki sebepler</h2>
<p>Sözleşmenin kurulması/ifası, hukuki yükümlülüklerin yerine getirilmesi ve meşru menfaat kapsamında işlenir.</p>
<h2>Haklarınız</h2>
<p>KVKK md. 11 kapsamında verilerinize erişme, düzeltme, silme, işlem kısıtlama ve itiraz haklarına sahipsiniz. Başvurularınızı hizmet iletişim kanalları üzerinden iletebilirsiniz.</p>

<p class="muted" style="margin-top:28px;">Bu metin yayına almadan önce hukuk danışmanı tarafından incelenmelidir.</p>
<p style="margin-top:24px;"><a href="/">← Ana sayfaya dön</a></p>
</div></div>
</body>
</html>"""

PRIVACY_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Gizlilik Politikası — TeklifOfisi</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifOfisi</a></header>
<div class="wrap"><div class="card">
<h1>Gizlilik Politikası</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>TeklifOfisi, KOBİ'lerin tedarikçilerden teklif toplamasını ve karşılaştırmasını sağlayan bir web uygulamasıdır.</p>
<h2>Verilerin saklanması</h2>
<p>Veriler, hizmetin sunulduğu barındırma ortamında saklanır. Uygulama cihazınızda oturum bilgilerini tarayıcı depolamasında tutabilir.</p>
<h2>Veri paylaşımı</h2>
<p>RFQ kapsamında paylaştığınız ürün ve teklif bilgileri, ilgili KOBİ ve tedarikçilerle hizmetin işleyişi için paylaşılır. Pazarlama amacıyla üçüncü taraflara satılmaz.</p>
<h2>Çerezler ve yerel depolama</h2>
<p>Oturumun korunması için tarayıcı yerel depolaması kullanılır. Uygulamayı cihazınıza eklediğinizde çevrimdışı kabuk dosyaları önbelleğe alınabilir.</p>
<h2>İletişim</h2>
<p>Gizlilikle ilgili sorularınız için hizmet sağlayıcı üzerinden bizimle iletişime geçebilirsiniz.</p>

<p class="muted" style="margin-top:28px;">Bu metin yayına almadan önce hukuk danışmanı tarafından incelenmelidir.</p>
<p style="margin-top:24px;"><a href="/">← Ana sayfaya dön</a></p>
</div></div>
</body>
</html>"""

TERMS_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-status-bar-style" content="default"/>
<meta name="apple-mobile-web-app-title" content="TeklifOfisi"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Kullanım Şartları — TeklifOfisi</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifOfisi</a></header>
<div class="wrap"><div class="card">
<h1>Kullanım Şartları</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>TeklifOfisi'ni kullanarak aşağıdaki şartları kabul etmiş olursunuz.</p>
<h2>Hizmetin kapsamı</h2>
<p>Platform, KOBİ'lerin teklif talebi oluşturmasına, tedarikçilerin yapılandırılmış teklif göndermesine ve tarafların teklifleri karşılaştırmasına olanak tanır. Platform satış sözleşmesinin tarafı değildir.</p>
<h2>Sorumluluklar</h2>
<ul><li>Verdiğiniz bilgilerin doğru ve güncel olmasından siz sorumlusunuz.</li><li>Tedarikçiler teklif ve ürün bilgilerinden; KOBİ'ler ise taleplerinden sorumludur.</li><li>Platform üzerinden hukuka aykırı içerik paylaşılamaz.</li></ul>
<h2>Değişiklikler</h2>
<p>Hizmet ve bu şartlar zaman zaman güncellenebilir; güncel metin bu sayfada yayımlanır.</p>

<p class="muted" style="margin-top:28px;">Bu metin yayına almadan önce hukuk danışmanı tarafından incelenmelidir.</p>
<p style="margin-top:24px;"><a href="/">← Ana sayfaya dön</a></p>
</div></div>
</body>
</html>"""

ICON_192_B64 = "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"

ICON_512_B64 = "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"

UI_JS = r"""(function () {
  if (window.TMUI) return;
  const css = `
  :where(a,button,input,select,textarea,[tabindex]):focus-visible{outline:3px solid rgba(37,99,235,.55);outline-offset:2px;}
  .tm-toast-wrap{position:fixed;top:18px;right:18px;z-index:100000;display:flex;flex-direction:column;gap:8px;max-width:min(420px,calc(100vw - 32px));pointer-events:none;}
  .tm-toast{pointer-events:auto;background:#0f172a;color:#fff;border-radius:12px;padding:12px 16px;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;box-shadow:0 10px 30px rgba(15,23,42,.28);border-left:4px solid #38bdf8;transition:opacity .2s,transform .2s;}
  .tm-toast.tm-toast-out{opacity:0;transform:translateY(-8px);}
  .tm-modal-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.58);z-index:100001;display:flex;align-items:center;justify-content:center;padding:18px;}
  .tm-modal{background:#fff;color:#0f172a;border-radius:16px;box-shadow:0 24px 70px rgba(15,23,42,.35);width:min(460px,100%);padding:22px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;}
  .tm-modal h3{margin:0 0 8px;font-size:20px;letter-spacing:-.02em;}
  .tm-modal p{margin:0 0 14px;color:#475569;line-height:1.5;}
  .tm-modal-input{width:100%;box-sizing:border-box;border:1.5px solid #cbd5e1;border-radius:10px;padding:11px 12px;font-size:14px;font-family:inherit;margin-bottom:14px;}
  .tm-modal-input:focus{outline:none;border-color:#2563eb;box-shadow:0 0 0 4px rgba(37,99,235,.12);}
  .tm-modal-actions{display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;}
  .tm-modal button{font-family:inherit;border:0;border-radius:10px;padding:10px 16px;font-size:14px;font-weight:600;cursor:pointer;}
  .tm-modal button.tm-cancel{background:#e2e8f0;color:#334155;}
  .tm-modal button.tm-secondary{background:#e2e8f0;color:#334155;}
  .tm-modal button.tm-ok{background:#2563eb;color:#fff;}
  .tm-modal button.tm-danger{background:#dc2626;color:#fff;}
  .tm-pw-wrap{position:relative;}
  .tm-pw-wrap input{padding-right:78px !important;}
  .tm-pw-toggle{position:absolute;right:8px;top:50%;transform:translateY(-50%);border:0;background:transparent;color:#2563eb;font-size:12px;font-weight:700;cursor:pointer;padding:6px 8px;margin:0;box-shadow:none;width:auto;}
  .tm-pw-rules{display:flex;flex-direction:column;gap:1px;font-size:11.5px;line-height:1.45;margin-top:2px;}
  .tm-pw-rule{color:#94a3b8;}
  .tm-pw-rule.ok{color:#15803d;font-weight:600;}
  .tm-detail-tabs{display:flex;gap:6px;flex-wrap:wrap;margin:2px 0 14px;}
  .tm-detail-tabs .tab{white-space:nowrap;}
  @media (max-width:640px){
    html,body{overflow-x:hidden;}
    input,textarea,select{font-size:16px;}
    .tm-toast-wrap{top:10px;right:10px;left:10px;max-width:none;}
    .tm-detail-tabs{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:4px;}
    .tm-detail-tabs .tab{flex:0 0 auto;}
    #rfq-detail table,#quotes-list table{display:block;overflow-x:auto;white-space:nowrap;-webkit-overflow-scrolling:touch;}
  }
  `;
  const style = document.createElement("style");
  style.id = "tmui-style";
  style.textContent = css;
  document.head.appendChild(style);

  let toastWrap = null;
  function ensureToastWrap() {
    if (toastWrap && document.body.contains(toastWrap)) return toastWrap;
    toastWrap = document.createElement("div");
    toastWrap.className = "tm-toast-wrap";
    toastWrap.setAttribute("aria-live", "polite");
    toastWrap.setAttribute("aria-atomic", "false");
    document.body.appendChild(toastWrap);
    return toastWrap;
  }
  function toast(message) {
    const wrap = ensureToastWrap();
    const el = document.createElement("div");
    el.className = "tm-toast";
    el.textContent = String(message == null ? "" : message);
    wrap.appendChild(el);
    setTimeout(() => { el.classList.add("tm-toast-out"); setTimeout(() => el.remove(), 220); }, 4200);
  }
  window.alert = function (message) { toast(message); };

  function openModal(opts) {
    return new Promise((resolve) => {
      const previousFocus = document.activeElement;
      const backdrop = document.createElement("div");
      backdrop.className = "tm-modal-backdrop";
      const modal = document.createElement("div");
      modal.className = "tm-modal";
      modal.setAttribute("role", "dialog");
      modal.setAttribute("aria-modal", "true");
      const titleId = "tm-modal-title-" + Date.now();
      modal.setAttribute("aria-labelledby", titleId);
      const title = document.createElement("h3");
      title.id = titleId;
      title.textContent = opts.title || "Onay";
      const message = document.createElement("p");
      message.textContent = opts.message || "";
      modal.appendChild(title);
      modal.appendChild(message);
      let input = null;
      if (opts.input) {
        input = document.createElement("input");
        input.className = "tm-modal-input";
        input.type = "text";
        input.value = opts.defaultValue || "";
        input.placeholder = opts.placeholder || "";
        modal.appendChild(input);
      }
      const actions = document.createElement("div");
      actions.className = "tm-modal-actions";
      let cancel = null;
      let ok = null;
      if (Array.isArray(opts.actions) && opts.actions.length) {
        opts.actions.forEach((action) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = action.value === "cancel" ? "tm-cancel" : (action.primary ? "tm-ok" : "tm-secondary");
          btn.textContent = action.label || String(action.value || "Tamam");
          btn.addEventListener("click", () => close(action.value));
          actions.appendChild(btn);
          if (action.value === "cancel") cancel = btn;
          if (action.primary) ok = btn;
          if (!ok && action.value !== "cancel") ok = btn;
        });
      } else {
        cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "tm-cancel";
        cancel.textContent = opts.cancelText || "Vazgeç";
        ok = document.createElement("button");
        ok.type = "button";
        ok.className = "tm-ok" + (opts.danger ? " tm-danger" : "");
        ok.textContent = opts.confirmText || "Tamam";
        actions.appendChild(cancel);
        actions.appendChild(ok);
      }
      modal.appendChild(actions);
      backdrop.appendChild(modal);
      document.body.appendChild(backdrop);
      const previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      function close(value) {
        document.removeEventListener("keydown", onKey);
        document.body.style.overflow = previousOverflow;
        backdrop.remove();
        if (previousFocus && typeof previousFocus.focus === "function") {
          try { previousFocus.focus(); } catch (err) {}
        }
        resolve(value);
      }
      function onKey(e) {
        if (e.key === "Escape") { e.preventDefault(); close(opts.input ? null : (Array.isArray(opts.actions) ? "cancel" : false)); }
        else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ok.click(); }
      }
      if (cancel && !Array.isArray(opts.actions)) cancel.addEventListener("click", () => close(opts.input ? null : false));
      if (ok && (!Array.isArray(opts.actions))) ok.addEventListener("click", () => close(opts.input ? input.value : true));
      backdrop.addEventListener("mousedown", (e) => { if (e.target === backdrop) close(opts.input ? null : (Array.isArray(opts.actions) ? "cancel" : false)); });
      document.addEventListener("keydown", onKey);
      setTimeout(() => { if (input) { input.focus(); input.select(); } else ok.focus(); }, 0);
    });
  }
  window.uiConfirm = function (message, opts = {}) {
    return openModal({ title: opts.title || "Onay", message, confirmText: opts.confirmText || "Tamam", cancelText: opts.cancelText || "Vazgeç", danger: !!opts.danger, input: false });
  };
  window.uiPrompt = function (message, defaultValue = "", opts = {}) {
    return openModal({ title: opts.title || "Bilgi", message, confirmText: opts.confirmText || "Tamam", cancelText: opts.cancelText || "Vazgeç", danger: !!opts.danger, input: true, defaultValue, placeholder: opts.placeholder || "" });
  };
  window.uiChoice = function (message, opts = {}) {
    return openModal({ title: opts.title || "Seçim", message, input: false, actions: opts.actions || [] });
  };

  function enhancePasswordInputs(root) {
    (root || document).querySelectorAll('input[type="password"]').forEach(inp => {
      if (inp.closest(".tm-pw-wrap")) return;
      const wrap = document.createElement("div");
      wrap.className = "tm-pw-wrap";
      inp.parentNode.insertBefore(wrap, inp);
      wrap.appendChild(inp);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tm-pw-toggle";
      btn.textContent = "Göster";
      btn.setAttribute("aria-label", "Şifreyi göster");
      btn.addEventListener("click", () => {
        const show = inp.type === "password";
        inp.type = show ? "text" : "password";
        btn.textContent = show ? "Gizle" : "Göster";
        btn.setAttribute("aria-label", show ? "Şifreyi gizle" : "Şifreyi göster");
      });
      wrap.appendChild(btn);
    });
  }
  function passwordRuleState(pw) {
    pw = pw || "";
    return [
      { label: "En az 8 karakter", ok: pw.length >= 8 },
      { label: "Bir büyük harf", ok: pw.length > 0 && pw !== pw.toLowerCase() },
      { label: "Bir küçük harf", ok: pw.length > 0 && pw !== pw.toUpperCase() },
      { label: "Bir rakam", ok: /[0-9]/.test(pw) },
      { label: "Bir özel karakter", ok: Array.from(pw).some(c => !"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789ÇĞİÖŞÜçğıöşü".includes(c)) }
    ];
  }
  function renderPasswordRules(container, pw) {
    if (!container) return;
    const rules = passwordRuleState(pw);
    container.innerHTML = "";
    rules.forEach(rule => {
      const row = document.createElement("div");
      row.className = "tm-pw-rule" + (rule.ok ? " ok" : "");
      row.textContent = (rule.ok ? "✓ " : "○ ") + rule.label;
      container.appendChild(row);
    });
  }
  function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - base64String.length % 4) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; ++i) outputArray[i] = rawData.charCodeAt(i);
    return outputArray;
  }
  async function initPush(opts) {
    if (!opts) return;
    const btn = document.getElementById(opts.buttonId);
    const status = document.getElementById(opts.statusId);
    if (!btn || btn.dataset.pushInit === "1") return;
    btn.dataset.pushInit = "1";
    const supported = ("serviceWorker" in navigator) && ("PushManager" in window) && ("Notification" in window);
    if (!supported) {
      btn.textContent = "Bu cihaz desteklemiyor";
      btn.disabled = true;
      if (status) status.textContent = "Tarayıcı bildirimleri desteklemiyor.";
      return;
    }
    if (Notification.permission === "denied") {
      btn.textContent = "Bildirimler engelli";
      btn.disabled = true;
      if (status) status.textContent = "Bildirim iznini tarayıcı ayarlarından açabilirsin.";
      return;
    }
    let cfg = { enabled: false, public_key: "" };
    try { cfg = await opts.api("/push/config"); } catch (e) {}
    if (!cfg || !cfg.enabled || !cfg.public_key) {
      btn.textContent = "Cihaz bildirimleri henüz kapalı";
      btn.disabled = true;
      if (status) status.textContent = "Sunucuda bildirim ayarları yapılandırılmadı.";
      return;
    }
    async function currentSub() {
      try {
        const reg = await navigator.serviceWorker.ready;
        return await reg.pushManager.getSubscription();
      } catch (e) { return null; }
    }
    async function refresh() {
      const sub = await currentSub();
      if (Notification.permission === "granted" && sub) {
        try { await opts.api(opts.subscribeUrl, { method: "POST", body: JSON.stringify(sub.toJSON()) }); } catch (e) {}
        btn.textContent = "Bildirimleri Kapat";
        if (status) status.textContent = "Bu cihazda bildirimler açık.";
      } else {
        btn.textContent = "Bildirimleri Aç";
        if (status) status.textContent = "Yeni teklif ve mesajlarda bu cihaza bildirim gelsin.";
      }
      btn.disabled = false;
    }
    btn.addEventListener("click", async function () {
      if (btn.dataset.pushBusy === "1") return;
      btn.dataset.pushBusy = "1";
      btn.disabled = true;
      try {
        const reg = await navigator.serviceWorker.ready;
        let sub = await reg.pushManager.getSubscription();
        if (sub) {
          await opts.api(opts.unsubscribeUrl, { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) });
          await sub.unsubscribe();
          if (status) status.textContent = "Bu cihazda bildirimler kapatıldı.";
        } else {
          const perm = await Notification.requestPermission();
          if (perm !== "granted") throw new Error("Bildirim izni verilmedi.");
          sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlBase64ToUint8Array(cfg.public_key) });
          await opts.api(opts.subscribeUrl, { method: "POST", body: JSON.stringify(sub.toJSON()) });
          if (status) status.textContent = "Bildirimler açıldı.";
        }
      } catch (e) {
        if (status) status.textContent = e.message || "Bildirim ayarı yapılamadı.";
      } finally {
        btn.dataset.pushBusy = "";
        await refresh().catch(function () { btn.disabled = false; });
      }
    });
    await refresh();
  }
  window.TMUI = { toast, confirm: window.uiConfirm, prompt: window.uiPrompt, enhancePasswordInputs, renderPasswordRules, passwordRuleState, initPush };
  window.TMUI.busy = function (btn, busy, text) {
    if (!btn) return;
    if (busy) {
      if (btn.dataset.tmBusy) return;
      btn.dataset.tmBusy = "1";
      btn.dataset.tmOldText = btn.textContent;
      btn.disabled = true;
      btn.textContent = text || "İşleniyor...";
    } else if (btn.dataset.tmBusy) {
      btn.disabled = false;
      if (btn.dataset.tmOldText) btn.textContent = btn.dataset.tmOldText;
      delete btn.dataset.tmBusy;
      delete btn.dataset.tmOldText;
    }
  };
  enhancePasswordInputs();
})();"""

RESET_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="robots" content="noindex,nofollow"/>
<meta name="theme-color" content="#1e3a8a"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Şifre Sıfırla — TeklifOfisi</title>
<style>
:root { --ink:#0f172a; --muted:#64748b; --brand:#2563eb; --line:#e2e8f0; --bg:#f4f7fb; }
* { box-sizing:border-box; }
body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif; background:radial-gradient(circle at top left,#e0ecff 0,transparent 40%),var(--bg); color:var(--ink); line-height:1.55; }
a { color:var(--brand); }
.topbar { background:linear-gradient(135deg,#0f172a,#1e3a8a); color:#fff; padding:14px 24px; display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap; }
.brand { display:flex; align-items:center; gap:10px; color:#fff; font-weight:800; font-size:20px; text-decoration:none; }
.brand-mark { width:34px; height:34px; border-radius:10px; background:linear-gradient(135deg,#38bdf8,#2dd4bf); color:#082f49; display:grid; place-items:center; font-weight:900; }
.topbar a:not(.brand) { color:#bfdbfe; font-weight:600; text-decoration:none; }
main { max-width:520px; margin:40px auto; padding:0 16px; }
.card { background:#fff; padding:28px; border-radius:16px; border:1px solid var(--line); box-shadow:0 12px 32px rgba(15,23,42,.08); margin-bottom:18px; }
h1,h2 { letter-spacing:-.02em; margin:0 0 14px; }
h2 { font-size:23px; }
p { margin:8px 0; }
.muted { color:var(--muted); font-size:13px; }
label { display:block; font-size:14px; font-weight:600; color:#334155; margin-bottom:12px; }
input { width:100%; padding:11px 13px; border:1.5px solid #cbd5e1; border-radius:10px; font-size:14px; margin-top:6px; font-family:inherit; }
input:focus { outline:none; border-color:var(--brand); box-shadow:0 0 0 4px rgba(37,99,235,.12); }
button, .btn { display:inline-block; font-family:inherit; background:linear-gradient(135deg,#2563eb,#1d4ed8); color:#fff; border:none; padding:11px 18px; border-radius:10px; cursor:pointer; font-size:14px; font-weight:600; text-decoration:none; box-shadow:0 4px 12px rgba(37,99,235,.25); }
button { width:100%; margin-top:4px; }
button:disabled { opacity:.5; cursor:not-allowed; }
.btn { width:auto; margin-right:6px; }
footer { text-align:center; color:#64748b; font-size:12px; margin-top:24px; }
</style>
</head>
<body>
<header class="topbar">
  <a class="brand" href="/"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/><span>TeklifOfisi</span></a>
  <div><a href="/kobi">KOBİ Girişi</a> &nbsp;·&nbsp; <a href="/tedarikci">Tedarikçi Girişi</a></div>
</header>
<main>
<section class="card" id="loading">Yükleniyor…</section>
<section class="card" id="error" hidden></section>
<section class="card" id="reset-view" hidden>
  <h2>Yeni şifre belirle</h2>
  <p id="reset-info" class="muted"></p>
  <form id="reset-form">
    <label>Yeni şifre <input type="password" id="new_password" autocomplete="new-password" required/></label>
    <label>Yeni şifre (tekrar) <input type="password" id="new_password2" autocomplete="new-password" required/></label>
    <div class="muted"><div>Şifre kuralları:</div><div id="reset-pw-rules" class="tm-pw-rules"></div></div>
    <button type="submit">Şifreyi Sıfırla</button>
  </form>
</section>
<section class="card" id="success" hidden>
  <h2>✅ Şifreniz güncellendi</h2>
  <p>Yeni şifrenizle giriş yapabilirsiniz.</p>
  <a class="btn" id="login-link" href="/kobi">Giriş sayfasına git</a>
</section>
<footer><a href="/kvkk">KVKK</a> · <a href="/gizlilik">Gizlilik</a> · <a href="/kullanim-sartlari">Kullanım Şartları</a></footer>
</main>
<script src="/ui.js"></script>
<script src="/app.js" defer></script>
<script>
const resetToken = new URLSearchParams(location.search).get("token") || "";
async function resetApi(path, opts = {}) {
  const res = await fetch("/api" + path, { ...opts, headers: { "Content-Type": "application/json", ...(opts.headers || {}) } });
  const text = await res.text();
  let data;
  try { data = JSON.parse(text); } catch (e) { data = { detail: text }; }
  if (!res.ok) throw new Error(data.detail || "İstek başarısız");
  return data;
}
function escapeResetHtml(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function passwordErrors(pw) {
  const e = [];
  if (!pw || pw.length < 8) e.push("en az 8 karakter");
  if (pw && pw.length > 128) e.push("en fazla 128 karakter");
  if (pw && pw === pw.toLowerCase()) e.push("bir büyük harf");
  if (pw && pw === pw.toUpperCase()) e.push("bir küçük harf");
  if (!/[0-9]/.test(pw || "")) e.push("bir rakam");
  if (!Array.from(pw || "").some(c => !"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789ÇĞİÖŞÜçğıöşü".includes(c))) e.push("bir özel karakter");
  return e;
}
(async () => {
  try {
    if (!resetToken) throw new Error("Sıfırlama bağlantısı eksik veya geçersiz.");
    const info = await resetApi(`/password-reset/${encodeURIComponent(resetToken)}`);
    document.getElementById("loading").hidden = true;
    document.getElementById("reset-view").hidden = false;
    document.getElementById("reset-info").textContent = (info.role === "supplier" ? "Tedarikçi" : "KOBİ") + " hesabı · " + info.email;
    document.getElementById("new_password").addEventListener("input", function () { TMUI.renderPasswordRules(document.getElementById("reset-pw-rules"), this.value); });
    TMUI.renderPasswordRules(document.getElementById("reset-pw-rules"), "");
    document.getElementById("reset-form").onsubmit = async (e) => {
      e.preventDefault();
      const p1 = document.getElementById("new_password").value;
      const p2 = document.getElementById("new_password2").value;
      if (p1 !== p2) { alert("Girdiğiniz şifreler aynı değil."); return; }
      const errs = passwordErrors(p1);
      if (errs.length) { alert("Şifre kuralları: " + errs.join(", ") + "."); return; }
      const btn = document.querySelector("#reset-form button[type=submit]");
      btn.disabled = true;
      try {
        const result = await resetApi("/password-reset/confirm", { method: "POST", body: JSON.stringify({ token: resetToken, new_password: p1 }) });
        document.getElementById("reset-view").hidden = true;
        document.getElementById("success").hidden = false;
        const link = document.getElementById("login-link");
        link.href = result.login_url || "/kobi";
        link.textContent = result.role === "supplier" ? "Tedarikçi girişine git" : "KOBİ girişine git";
      } catch (err) { alert(err.message); btn.disabled = false; }
    };
  } catch (err) {
    document.getElementById("loading").hidden = true;
    const el = document.getElementById("error");
    el.hidden = false;
    el.innerHTML = "<h2>Bağlantı kullanılamıyor</h2><p>" + escapeResetHtml(err.message) + "</p><p><a class=\"btn\" href=\"/kobi\">KOBİ girişi</a> <a class=\"btn\" href=\"/tedarikci\">Tedarikçi girişi</a></p>";
  }
})();
</script>
</body>
</html>"""

ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#0f172a"/>
<meta name="robots" content="noindex,nofollow"/>
<link rel="icon" href="/icon-192.png"/>
<title>Yönetim Paneli — TeklifOfisi</title>
<style>
:root{--bg:#f1f5f9;--ink:#0f172a;--muted:#64748b;--brand:#2563eb;--line:#e2e8f0;--card:#fff;--danger:#dc2626;--radius:14px;--shadow:0 10px 30px rgba(15,23,42,.07)}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:var(--bg);color:var(--ink);line-height:1.5;-webkit-font-smoothing:antialiased}
[hidden]{display:none !important}
button,input,select{font-family:inherit}
a{color:var(--brand);text-decoration:none}
.topbar{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:12px 22px;display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;position:sticky;top:0;z-index:40;box-shadow:0 2px 12px rgba(15,23,42,.18)}
.brand{display:flex;align-items:center;gap:10px;color:#fff;font-weight:800;font-size:19px;letter-spacing:-.02em}
.brand:hover{text-decoration:none}
.brand-mark{width:32px;height:32px;border-radius:9px;background:linear-gradient(135deg,#38bdf8,#2dd4bf);color:#082f49;display:grid;place-items:center;font-weight:900;font-size:13px}
.tag{font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;background:rgba(255,255,255,.14);color:#bae6fd;border-radius:999px;padding:3px 9px}
.userbar{display:flex;align-items:center;gap:10px;font-size:13px;flex-wrap:wrap}
.admin-email{color:#e2e8f0;font-weight:600}
.chip{font-size:11px;font-weight:700;background:rgba(255,255,255,.12);color:#e0f2fe;padding:3px 9px;border-radius:999px}
.logout-btn{border:0;border-radius:9px;background:#ef4444;color:#fff;font-weight:600;font-size:13px;padding:7px 13px;cursor:pointer}
.shell{display:flex;max-width:1400px;margin:0 auto;align-items:flex-start}
.sidenav{width:220px;flex:0 0 220px;padding:20px 12px;position:sticky;top:61px;display:flex;flex-direction:column;gap:4px}
.sidenav button{border:0;background:transparent;text-align:left;padding:11px 14px;border-radius:10px;font-size:14px;font-weight:600;color:#475569;cursor:pointer}
.sidenav button:hover{background:#e2e8f0}
.sidenav button.active{background:#0f172a;color:#fff}
.content{flex:1;min-width:0;padding:24px 22px 70px}
h1{font-size:24px;margin:0 0 4px;letter-spacing:-.02em}
h2{font-size:17px;margin:0 0 12px;letter-spacing:-.01em}
.muted{color:var(--muted);font-size:13.5px}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:20px;margin-bottom:18px}
.stat-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:16px 0 20px}
.stat{background:#fff;border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;box-shadow:var(--shadow)}
.stat-label{font-size:12px;font-weight:700;color:#64748b;text-transform:uppercase;letter-spacing:.04em}
.stat-value{font-size:28px;font-weight:800;letter-spacing:-.03em;margin-top:2px}
.stat-sub{font-size:12px;color:#64748b;min-height:18px}
.two-col{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media (max-width:900px){.two-col{grid-template-columns:1fr}}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:14px 0}
input,select{width:100%;border:1.5px solid #cbd5e1;border-radius:10px;padding:10px 12px;font-size:14px;background:#fff;color:var(--ink)}
input:focus,select:focus{outline:none;border-color:#2563eb;box-shadow:0 0 0 4px rgba(37,99,235,.12)}
label{display:block;font-weight:600;font-size:13px;margin-bottom:12px}
label input{margin-top:5px;font-weight:400}
.btn{border:0;border-radius:10px;padding:10px 16px;font-size:13.5px;font-weight:700;cursor:pointer;background:#e2e8f0;color:#334155;display:inline-block;width:auto}
.btn:hover{filter:brightness(.97)}
.btn:disabled{opacity:.55;cursor:not-allowed}
.btn.primary{background:#2563eb;color:#fff}
.btn.danger{background:#dc2626;color:#fff}
.btn.ghost{background:#fff;border:1px solid #cbd5e1}
.btn.small{padding:6px 11px;font-size:12px;border-radius:8px}
.btn.wide{width:100%;padding:12px;font-size:15px;margin-top:4px}
.table-card{padding:0;overflow:hidden}
.table-wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th{text-align:left;font-size:11px;letter-spacing:.05em;text-transform:uppercase;color:#64748b;font-weight:700;padding:11px 14px;background:#f8fafc;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:11px 14px;border-bottom:1px solid #f1f5f9;vertical-align:middle}
tr:last-child td{border-bottom:0}
td.nowrap{white-space:nowrap}
.strong{font-weight:700}
.badge{display:inline-flex;align-items:center;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:700;background:#e2e8f0;color:#334155;white-space:nowrap}
.badge.ok{background:#dcfce7;color:#166534}
.badge.warn{background:#fef3c7;color:#92400e}
.badge.red{background:#fee2e2;color:#991b1b}
.badge.blue{background:#dbeafe;color:#1e40af}
.empty{padding:22px;text-align:center;color:#94a3b8;font-size:13.5px}
.list-row{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-bottom:1px solid #f1f5f9;font-size:13.5px}
.list-row:last-child{border-bottom:0}
.list-row .sub{color:#94a3b8;font-size:12px}
.panel-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:6px}
.login-wrap{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;background:radial-gradient(circle at top left,#dbeafe 0,transparent 45%),#f1f5f9}
.login-card{width:100%;max-width:420px;background:#fff;border:1px solid var(--line);border-radius:20px;box-shadow:0 24px 60px rgba(15,23,42,.14);padding:30px}
.login-card .brand-row{display:flex;align-items:center;gap:10px;margin-bottom:20px}
.login-card .logo{width:42px;height:42px;border-radius:12px;background:linear-gradient(135deg,#0f172a,#1e40af);color:#fff;display:grid;place-items:center;font-weight:900;font-size:14px}
.login-card .brand-row strong{display:block;font-size:16px}
.login-card .brand-row span{display:block;font-size:12px;color:#64748b;font-weight:600}
.login-card h1{font-size:23px;margin:0 0 6px}
.login-card p{margin:0 0 18px}
.back-link{display:block;margin-top:18px;font-size:13px;font-weight:600;text-align:center}
.error-box{background:#fef2f2;border:1px solid #fecaca;color:#991b1b;border-radius:10px;padding:9px 12px;font-size:13px;margin-bottom:12px}
.secret-box{display:flex;align-items:center;justify-content:space-between;gap:10px;background:#0f172a;color:#a5f3fc;border-radius:12px;padding:14px 16px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:16px;letter-spacing:.02em;word-break:break-all;margin:12px 0}
.secret-box button{flex:0 0 auto}
.secret-box .btn.primary{background:#0ea5e9;color:#082f49}
.modal-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.6);z-index:1000;display:flex;align-items:center;justify-content:center;padding:18px}
.modal{background:#fff;border-radius:18px;box-shadow:0 26px 70px rgba(15,23,42,.4);width:min(470px,100%);padding:24px;max-height:90vh;overflow:auto}
.modal h2{margin:0 0 8px;font-size:19px}
.modal p{margin:0 0 14px;font-size:14px;color:#475569;line-height:1.55}
.detail-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px 16px;margin:8px 0 4px;font-size:13px;}
.modal-actions{display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-top:6px}
.pw-rules{display:flex;flex-direction:column;gap:1px;font-size:12px;margin-top:4px;font-weight:500}
.pw-rule{color:#94a3b8}
.pw-rule.ok{color:#15803d;font-weight:700}
.note{font-size:12.5px;color:#64748b;margin:0 0 12px}
@media (max-width:820px){
  .shell{flex-direction:column}
  .sidenav{width:100%;flex:none;position:sticky;top:57px;z-index:30;flex-direction:row;overflow-x:auto;background:#fff;border-bottom:1px solid var(--line);padding:8px 10px;gap:4px;-webkit-overflow-scrolling:touch}
  .sidenav button{white-space:nowrap;padding:8px 13px}
  .content{width:100%;padding:18px 14px 70px}
  .topbar{padding:11px 14px}
  .admin-email{max-width:170px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
}
@media (max-width:640px){input,select{font-size:16px}.stat-value{font-size:24px}}
</style>
</head>
<body>
<section id="login-view" class="login-wrap">
  <div class="login-card">
    <div class="brand-row"><img class="logo" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;display:block;"/><div><strong>TeklifOfisi</strong><span>Yönetim Paneli</span></div></div>
    <h1>Yönetici girişi</h1>
    <p class="muted">Bu alan yalnızca yetkili yöneticiler içindir.</p>
    <div id="login-error" class="error-box" hidden></div>
    <form id="login-form">
      <label>E-posta <input type="email" id="login-email" autocomplete="username" required/></label>
      <label>Şifre <input type="password" id="login-password" autocomplete="current-password" required/></label>
      <div id="twofa-row" hidden>
        <label>Doğrulama kodu (6 haneli) <input type="text" id="login-code" inputmode="numeric" autocomplete="one-time-code" maxlength="14" placeholder="123456"/></label>
        <p class="note" style="margin-top:-6px;">Authenticator uygulamanızdaki 6 haneli kodu veya bir kurtarma kodunu girin.</p>
      </div>
      <button type="submit" class="btn primary wide">Giriş Yap</button>
    </form>
    <a class="back-link" href="/">← Ana sayfaya dön</a>
  </div>
</section>

<div id="admin-app" hidden>
<header class="topbar">
  <a class="brand" href="/yonetim"><img class="brand-mark" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;box-shadow:none;display:block;"/> TeklifOfisi <span class="tag">Yönetim</span></a>
  <div class="userbar"><span id="admin-email-label" class="admin-email"></span><span id="version-chip" class="chip"></span><button type="button" id="logout-btn" class="logout-btn">Çıkış</button></div>
</header>
<div class="shell">
  <nav class="sidenav" aria-label="Yönetim menüsü">
    <button type="button" data-view="overview" class="active">Genel Bakış</button>
    <button type="button" data-view="smes">KOBİ'ler</button>
    <button type="button" data-view="suppliers">Tedarikçiler</button>
    <button type="button" data-view="rfqs">Talepler</button>
    <button type="button" data-view="admins">Yöneticiler</button>
    <button type="button" data-view="audit">İşlem Kayıtları</button>
  </nav>
  <main class="content">
    <section data-panel="overview">
      <h1>Genel Bakış</h1>
      <p class="muted">Platformun anlık durumu ve son hareketler.</p>
      <div id="service-strip" style="margin-top:10px;"></div>
      <div id="stat-grid" class="stat-grid"></div>
      <div class="two-col">
        <div class="card"><h2>Son KOBİ kayıtları</h2><div id="recent-smes"></div></div>
        <div class="card"><h2>Son talepler</h2><div id="recent-rfqs"></div></div>
      </div>
    </section>
    <section data-panel="smes" hidden>
      <div class="panel-head"><div><h1>KOBİ'ler</h1><p class="muted">Kayıtlı KOBİ hesapları. Mevcut şifreler görüntülenemez; gerekirse güvenli geçici şifre oluşturulur.</p></div><div style="display:flex;gap:8px;flex-wrap:wrap;"><button type="button" class="btn ghost small" data-export="smes.csv">CSV indir</button><button type="button" class="btn ghost small" id="refresh-smes">Yenile</button></div></div>
      <div class="toolbar"><input type="search" id="sme-search" placeholder="Firma veya e-posta ara"/><span id="sme-count" class="muted"></span></div>
      <div class="card table-card"><div class="table-wrap"><table><thead><tr><th>Firma</th><th>E-posta</th><th>Kayıt</th><th>Talep</th><th>Tedarikçi</th><th>Durum</th><th>İşlem</th></tr></thead><tbody id="sme-rows"></tbody></table></div></div>
    </section>
    <section data-panel="suppliers" hidden>
      <div class="panel-head"><div><h1>Tedarikçiler</h1><p class="muted">Tedarikçi paneli hesabı olan e-postalar. Aynı e-posta birden fazla KOBİ listesinde yer alabilir.</p></div><div style="display:flex;gap:8px;flex-wrap:wrap;"><button type="button" class="btn ghost small" data-export="suppliers.csv">CSV indir</button><button type="button" class="btn ghost small" id="refresh-suppliers">Yenile</button></div></div>
      <div class="toolbar"><input type="search" id="supplier-search" placeholder="Firma, e-posta, şehir veya kategori ara"/><span id="supplier-count" class="muted"></span></div>
      <div class="card table-card"><div class="table-wrap"><table><thead><tr><th>Firma</th><th>E-posta</th><th>Şehir</th><th>Kategoriler</th><th>KOBİ bağlantısı</th><th>Kayıt</th><th>Durum</th><th>İşlem</th></tr></thead><tbody id="supplier-rows"></tbody></table></div></div>
    </section>
    <section data-panel="rfqs" hidden>
      <div class="panel-head"><div><h1>Talepler</h1><p class="muted">Tüm KOBİ'lerin oluşturduğu talepler. Teklif tutarları ve içerikleri burada gösterilmez.</p></div><div style="display:flex;gap:8px;flex-wrap:wrap;"><button type="button" class="btn ghost small" data-export="rfqs.csv">CSV indir</button><button type="button" class="btn ghost small" id="refresh-rfqs">Yenile</button></div></div>
      <div class="toolbar"><input type="search" id="rfq-search" placeholder="Talep başlığı, firma veya e-posta ara"/><select id="rfq-status" style="max-width:180px;"><option value="">Tüm durumlar</option><option value="open">Açık</option><option value="awarded">Kazanan seçildi</option></select><span id="rfq-count" class="muted"></span></div>
      <div class="card table-card"><div class="table-wrap"><table><thead><tr><th>Talep</th><th>KOBİ</th><th>Kategori</th><th>Durum</th><th>Teklif</th><th>Oluşturma</th><th>Son tarih</th></tr></thead><tbody id="rfq-rows"></tbody></table></div></div>
    </section>
    <section data-panel="admins" hidden>
      <h1>Yöneticiler</h1>
      <p class="muted">Yönetim paneline erişebilen hesaplar.</p>
      <div class="two-col" style="margin-top:16px;">
        <div class="card">
          <h2>Yeni yönetici ekle</h2>
          <p class="note">Yeni yönetici için güçlü bir geçici şifre otomatik oluşturulur ve ekledikten sonra yalnızca bir kez gösterilir.</p>
          <form id="add-admin-form">
            <label>E-posta <input type="email" id="new-admin-email" required autocomplete="off"/></label>
            <button type="submit" class="btn primary">Yönetici Ekle</button>
          </form>
        </div>
        <div class="card">
          <h2>Kendi şifremi değiştir</h2>
          <form id="change-password-form">
            <label>Mevcut şifre <input type="password" id="current-password" required autocomplete="current-password"/></label>
            <label>Yeni şifre <input type="password" id="new-admin-password" required autocomplete="new-password"/><div id="new-admin-pw-rules" class="pw-rules"></div></label>
            <label>Yeni şifre (tekrar) <input type="password" id="new-admin-password2" required autocomplete="new-password"/></label>
            <button type="submit" class="btn primary">Şifremi Değiştir</button>
          </form>
        </div>
      </div>
      <div class="card table-card" style="margin-top:4px;"><div class="table-wrap"><table><thead><tr><th>E-posta</th><th>İlk kayıt</th><th>Son giriş</th></tr></thead><tbody id="admin-rows"></tbody></table></div></div>
      <div class="card" id="twofa-card" style="margin-top:4px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <h2 style="margin:0;">İki adımlı doğrulama (2FA)</h2>
          <span id="twofa-status" class="badge">Kontrol ediliyor...</span>
        </div>
        <p class="note" id="twofa-note" style="margin-top:8px;">Yönetim girişini Google Authenticator / Microsoft Authenticator gibi bir uygulamayla ikinci adıma çıkarın.</p>
        <div id="twofa-setup-box" hidden>
          <div style="display:flex;gap:18px;flex-wrap:wrap;align-items:flex-start;">
            <img id="twofa-qr" alt="2FA kurulum QR kodu" style="width:180px;height:180px;border:1px solid #e2e8f0;border-radius:10px;background:#fff;"/>
            <div style="flex:1;min-width:240px;">
              <p class="note">QR kodu authenticator uygulamanızla tarayın veya aşağıdaki kodu elle girin.</p>
              <div class="secret-box" style="margin:0 0 12px;font-size:13px;padding:11px 13px;"><span id="twofa-secret"></span><button type="button" class="btn small primary" id="twofa-copy">Kopyala</button></div>
              <label>Uygulamadaki 6 haneli kod <input type="text" id="twofa-code" inputmode="numeric" autocomplete="one-time-code" maxlength="8" style="max-width:220px;"/></label>
              <button type="button" class="btn primary" id="twofa-enable-btn">Doğrula ve Aç</button>
            </div>
          </div>
        </div>
        <div id="twofa-enabled-box" hidden>
          <button type="button" class="btn danger small" id="twofa-disable-btn">2FA'yı Kapat</button>
          <div id="twofa-disable-box" hidden style="margin-top:12px;max-width:420px;">
            <label>Mevcut şifre <input type="password" id="twofa-disable-password" autocomplete="current-password"/></label>
            <label>Uygulamadaki kod veya kurtarma kodu <input type="text" id="twofa-disable-code" autocomplete="one-time-code"/></label>
            <button type="button" class="btn danger small" id="twofa-disable-confirm">2FA'yı Kapat</button>
          </div>
        </div>
        <button type="button" class="btn primary" id="twofa-setup-btn">2FA'yı Aç</button>
      </div>
    </section>
    <section data-panel="audit" hidden>
      <div class="panel-head"><div><h1>İşlem Kayıtları</h1><p class="muted">Yönetim panelinde yapılan işlemlerin denetim kaydı.</p></div><button type="button" class="btn ghost small" id="refresh-audit">Yenile</button></div>
      <div class="card table-card" style="margin-top:12px;"><div class="table-wrap"><table><thead><tr><th>Tarih</th><th>Yönetici</th><th>İşlem</th><th>Hedef</th><th>Detay</th></tr></thead><tbody id="audit-rows"></tbody></table></div></div>
    </section>
  </main>
</div>
</div>

<div id="modal-backdrop" class="modal-backdrop" hidden>
  <div class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
    <h2 id="modal-title"></h2>
    <p id="modal-message"></p>
    <div id="modal-secret-wrap" hidden>
      <div class="secret-box"><span id="modal-secret"></span><button type="button" class="btn small primary" id="modal-copy">Kopyala</button></div>
      <p class="note" id="modal-secret-note"></p>
    </div>
    <div class="modal-actions">
      <button type="button" class="btn ghost" id="modal-cancel">Vazgeç</button>
      <button type="button" class="btn primary" id="modal-ok">Onayla</button>
    </div>
  </div>
</div>

<div id="detail-backdrop" class="modal-backdrop" hidden>
  <div class="modal" role="dialog" aria-modal="true" aria-labelledby="detail-title" style="width:min(660px,100%);">
    <h2 id="detail-title"></h2>
    <div id="detail-body"></div>
    <div class="modal-actions"><button type="button" class="btn primary" id="detail-close">Kapat</button></div>
  </div>
</div>

<script src="/ui.js"></script>
<script>
(function () {
  "use strict";
  var API = "/api";
  var adminToken = localStorage.getItem("admin_token") || "";
  var currentView = "overview";
  var currentAdmin = null;
  var twofaStep = false;
  var pendingAdminEmail = "";
  var pendingAdminPassword = "";
  var modalMode = "confirm";
  var modalRun = null;
  var modalDone = null;
  var smeTimer = null;
  var supplierTimer = null;
  var rfqTimer = null;

  var loginView = document.getElementById("login-view");
  var appView = document.getElementById("admin-app");
  var loginError = document.getElementById("login-error");

  var modalBackdrop = document.getElementById("modal-backdrop");
  var modalTitle = document.getElementById("modal-title");
  var modalMessage = document.getElementById("modal-message");
  var modalSecretWrap = document.getElementById("modal-secret-wrap");
  var modalSecret = document.getElementById("modal-secret");
  var modalSecretNote = document.getElementById("modal-secret-note");
  var modalCancel = document.getElementById("modal-cancel");
  var modalOk = document.getElementById("modal-ok");
  var modalCopy = document.getElementById("modal-copy");

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function parseUtc(iso) {
    if (!iso) return null;
    var s = String(iso);
    return new Date(/[zZ]$|[+-]\d\d:\d\d$/.test(s) ? s : s + "Z");
  }
  function fmtDate(iso) {
    return window.TMTime ? (TMTime.fmtDateTime(iso) || "—") : "—";
  }
  function actionLabel(a) {
    return ({
      admin_login: "Yönetici girişi",
      sme_password_reset: "KOBİ şifresi sıfırlandı",
      supplier_password_reset: "Tedarikçi şifresi sıfırlandı",
      admin_added: "Yönetici eklendi",
      admin_password_changed: "Yönetici şifresi değiştirildi",
      admin_logout: "Yönetici çıkışı",
      admin_2fa_enabled: "Yönetici 2FA açtı",
      admin_2fa_disabled: "Yönetici 2FA kapattı",
      sme_activated: "KOBİ aktifleştirildi",
      sme_deactivated: "KOBİ pasife alındı",
      supplier_activated: "Tedarikçi aktifleştirildi",
      supplier_deactivated: "Tedarikçi pasife alındı"
    })[a] || a;
  }
  function toast(msg) {
    if (window.TMUI && TMUI.toast) TMUI.toast(msg);
    else alert(msg);
  }

  async function api(path, opts) {
    opts = opts || {};
    var headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    if (adminToken) headers.Authorization = "Bearer " + adminToken;
    var res;
    try {
      res = await fetch(API + path, Object.assign({}, opts, { headers: headers }));
    } catch (e) {
      throw new Error("Sunucuya ulaşılamadı. Bağlantınızı kontrol edin.");
    }
    var data = null;
    try { data = await res.json(); } catch (e) {}
    if (res.status === 401) {
      var authErr = new Error((data && data.detail) || "Oturumunuz sona erdi. Lütfen tekrar giriş yapın.");
      authErr.auth = true;
      if (!appView.hidden) logout("Oturumunuz sona erdi. Lütfen tekrar giriş yapın.");
      throw authErr;
    }
    if (!res.ok) {
      var msg = "İşlem başarısız oldu.";
      if (data && typeof data.detail === "string") msg = data.detail;
      else if (data && Array.isArray(data.detail)) msg = data.detail.map(function (d) { return d.msg || ""; }).join(" ");
      throw new Error(msg);
    }
    return data;
  }

  function logout(message) {
    adminToken = "";
    currentAdmin = null;
    localStorage.removeItem("admin_token");
    appView.hidden = true;
    loginView.hidden = false;
    document.getElementById("login-password").value = "";
    document.getElementById("login-email").value = "";
    var codeRow = document.getElementById("twofa-row");
    if (codeRow) codeRow.hidden = true;
    var codeInput = document.getElementById("login-code");
    if (codeInput) codeInput.value = "";
    twofaStep = false;
    pendingAdminEmail = "";
    pendingAdminPassword = "";
    var loginBtn = document.querySelector("#login-form button[type=submit]");
    if (loginBtn) loginBtn.textContent = "Giriş Yap";
    loginError.hidden = true;
    if (message) {
      loginError.textContent = message;
      loginError.hidden = false;
    }
  }

  function showApp(admin) {
    currentAdmin = admin;
    loginView.hidden = true;
    appView.hidden = false;
    document.getElementById("admin-email-label").textContent = admin.email;
    switchView("overview");
  }

  function switchView(view) {
    currentView = view;
    document.querySelectorAll(".sidenav button").forEach(function (b) {
      b.classList.toggle("active", b.dataset.view === view);
    });
    document.querySelectorAll("[data-panel]").forEach(function (p) {
      p.hidden = p.dataset.panel !== view;
    });
    if (view === "overview") loadOverview();
    else if (view === "smes") loadSmes();
    else if (view === "suppliers") loadSuppliers();
    else if (view === "rfqs") loadRfqs();
    else if (view === "admins") { loadAdmins(); loadTwofa(); }
    else if (view === "audit") loadAudit();
    window.scrollTo(0, 0);
  }

  /* ---------- modal ---------- */
  function setModalLoading(busy) {
    modalOk.disabled = !!busy;
    modalCancel.disabled = !!busy;
    modalOk.textContent = busy ? "İşleniyor..." : (modalOk.dataset.label || "Onayla");
  }
  function openModal() {
    modalBackdrop.hidden = false;
    document.body.style.overflow = "hidden";
    setTimeout(function () { try { modalOk.hidden ? modalCancel.focus() : modalOk.focus(); } catch (e) {} }, 0);
  }
  function closeModal() {
    modalBackdrop.hidden = true;
    document.body.style.overflow = "";
    modalMode = "confirm";
    modalOk.hidden = false;
    modalOk.disabled = false;
    modalCancel.hidden = false;
    modalCancel.disabled = false;
    modalCancel.textContent = "Vazgeç";
    modalSecretWrap.hidden = true;
    modalSecret.textContent = "";
    modalSecretNote.textContent = "";
    modalRun = null;
    modalDone = null;
  }
  function confirmAction(opts) {
    modalMode = "confirm";
    modalRun = opts.run || null;
    modalDone = opts.onDone || null;
    modalTitle.textContent = opts.title || "Onay";
    modalMessage.textContent = opts.message || "";
    modalSecretWrap.hidden = true;
    modalCancel.hidden = false;
    modalCancel.textContent = "Vazgeç";
    modalOk.hidden = false;
    modalOk.dataset.label = opts.confirmText || "Onayla";
    modalOk.textContent = opts.confirmText || "Onayla";
    modalOk.className = "btn " + (opts.danger ? "danger" : "primary");
    modalOk.disabled = false;
    modalCancel.disabled = false;
    openModal();
  }
  function showSecret(opts) {
    modalMode = "secret";
    modalRun = null;
    modalDone = null;
    modalTitle.textContent = opts.title || "Geçici şifre";
    modalMessage.textContent = opts.message || "";
    modalSecret.textContent = opts.secret || "";
    modalSecretWrap.hidden = false;
    modalSecretNote.textContent = opts.note || "Bu şifreyi güvenli bir kanaldan kullanıcıya iletin. Pencere kapatıldıktan sonra şifre tekrar görüntülenemez; gerekirse yeni bir sıfırlama yapabilirsiniz.";
    modalCancel.textContent = "Kapat";
    modalCancel.hidden = false;
    modalOk.hidden = true;
    openModal();
  }
  modalCancel.addEventListener("click", function () { closeModal(); });
  modalOk.addEventListener("click", async function () {
    if (modalMode !== "confirm" || !modalRun) return;
    setModalLoading(true);
    var run = modalRun;
    try {
      var result = await run();
      if (result && result.secret) {
        showSecret({ title: "Geçici şifre", message: result.message, secret: result.secret });
      } else {
        closeModal();
      }
    } catch (err) {
      setModalLoading(false);
      if (err && err.auth) { closeModal(); return; }
      toast(err.message || "İşlem başarısız oldu.");
    }
  });
  modalCopy.addEventListener("click", async function () {
    var text = modalSecret.textContent || "";
    try {
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
      else {
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      toast("Şifre kopyalandı.");
    } catch (e) {
      toast("Kopyalanamadı. Şifreyi elle seçip kopyalayın.");
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !modalBackdrop.hidden) {
      if (modalMode === "confirm" && modalOk.disabled) return;
      closeModal();
    }
  });

  /* ---------- login ---------- */
  document.getElementById("login-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var btn = e.target.querySelector("button[type=submit]");
    var email = twofaStep ? pendingAdminEmail : document.getElementById("login-email").value.trim();
    var password = twofaStep ? pendingAdminPassword : document.getElementById("login-password").value;
    var code = document.getElementById("login-code").value.trim();
    loginError.hidden = true;
    if (twofaStep && !code) {
      loginError.textContent = "Uygulamadaki 6 haneli doğrulama kodunu girin.";
      loginError.hidden = false;
      return;
    }
    TMUI.busy(btn, true, "Giriş yapılıyor...");
    try {
      var payload = { email: email, password: password };
      if (twofaStep) payload.code = code;
      var res = await fetch(API + "/admin/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      var data = null;
      try { data = await res.json(); } catch (err) {}
      if (!res.ok) throw new Error((data && typeof data.detail === "string") ? data.detail : "Giriş yapılamadı.");
      if (data.two_factor_required) {
        twofaStep = true;
        pendingAdminEmail = email;
        pendingAdminPassword = password;
        if (btn.dataset.tmBusy) {
          btn.textContent = "Doğrula";
        }
        document.getElementById("twofa-row").hidden = false;
        document.getElementById("login-code").value = "";
        document.getElementById("login-password").value = "";
        document.getElementById("login-code").focus();
        loginError.textContent = "İki adımlı doğrulama açık. Authenticator uygulamanızdaki 6 haneli kodu girin.";
        loginError.hidden = false;
        return;
      }
      twofaStep = false;
      document.getElementById("twofa-row").hidden = true;
      document.getElementById("login-password").value = "";
      document.getElementById("login-code").value = "";
      if (data.used_recovery_code) toast("Kurtarma kodu kullanıldı. Kalan kod: " + (data.recovery_codes_left || 0));
      showApp(data.admin);
    } catch (err) {
      loginError.textContent = err.message || "Giriş yapılamadı.";
      loginError.hidden = false;
      if (twofaStep) {
        document.getElementById("login-code").value = "";
        document.getElementById("login-code").focus();
      }
    } finally {
      TMUI.busy(btn, false);
      btn.textContent = twofaStep ? "Doğrula" : "Giriş Yap";
    }
  });
  document.getElementById("logout-btn").addEventListener("click", async function () {
    try { await api("/admin/logout", { method: "POST" }); } catch (e) {}
    logout("");
    toast("Çıkış yapıldı.");
  });

  /* ---------- overview ---------- */
  async function loadOverview() {
    try {
      var s = await api("/admin/stats");
      document.getElementById("version-chip").textContent = "v" + s.version;
      document.getElementById("service-strip").innerHTML =
        '<span class="badge blue">Sürüm ' + esc(s.version) + '</span> ' +
        '<span class="badge">' + esc(String(s.database || "").toUpperCase()) + '</span> ' +
        '<span class="badge ' + (s.email_enabled ? "ok" : "warn") + '">E-posta ' + (s.email_enabled ? "açık" : "kapalı") + '</span>';
      var cards = [
        { label: "KOBİ hesabı", value: s.smes, sub: (typeof s.active_smes === "number" ? s.active_smes + " aktif · " : "") + s.new_smes_7d + " yeni (7 gün)" },
        { label: "Tedarikçi hesabı", value: s.supplier_accounts, sub: (typeof s.active_supplier_accounts === "number" ? s.active_supplier_accounts + " aktif · " : "") + s.supplier_rows + " tedarikçi kaydı" },
        { label: "Talep", value: s.rfqs, sub: s.open_rfqs + " açık" },
        { label: "Teklif", value: s.quotes, sub: "toplam gelen teklif" },
        { label: "Kazanan işlem", value: s.awarded_rfqs, sub: "sonuçlanan talep" },
        { label: "Son 7 gün", value: s.new_rfqs_7d, sub: "yeni talep" }
      ];
      document.getElementById("stat-grid").innerHTML = cards.map(function (c) {
        return '<div class="stat"><div class="stat-label">' + esc(c.label) + '</div><div class="stat-value">' + esc(c.value) + '</div><div class="stat-sub">' + esc(c.sub) + '</div></div>';
      }).join("");
      var rs = s.recent_smes || [];
      document.getElementById("recent-smes").innerHTML = rs.length ? rs.map(function (x) {
        return '<div class="list-row"><span><strong>' + esc(x.company_name) + '</strong><br><span class="sub">' + esc(x.email) + '</span></span><span class="sub">' + esc(fmtDate(x.created_at)) + '</span></div>';
      }).join("") : '<div class="empty">Henüz KOBİ yok.</div>';
      var rq = s.recent_rfqs || [];
      document.getElementById("recent-rfqs").innerHTML = rq.length ? rq.map(function (x) {
        var badge = x.status === "awarded" ? '<span class="badge ok">Kazanan seçildi</span>' : '<span class="badge blue">Açık</span>';
        return '<div class="list-row"><span><strong>' + esc(x.title) + '</strong><br><span class="sub">' + esc(x.sme_company || "") + '</span></span><span class="sub" style="text-align:right;">' + badge + '<br>' + esc(fmtDate(x.created_at)) + '</span></div>';
      }).join("") : '<div class="empty">Henüz talep yok.</div>';
    } catch (err) {
      if (!err.auth) toast(err.message);
    }
  }

  /* ---------- KOBİ list ---------- */
  async function loadSmes() {
    var q = document.getElementById("sme-search").value.trim();
    var tbody = document.getElementById("sme-rows");
    try {
      var data = await api("/admin/smes?q=" + encodeURIComponent(q));
      var items = data.items || [];
      document.getElementById("sme-count").textContent = data.total + " hesap";
      tbody.innerHTML = items.length ? items.map(function (x) {
        var active = x.is_active !== false;
        var status = active ? '<span class="badge ok">Aktif</span>' : '<span class="badge red">Pasif</span>';
        return '<tr>' +
          '<td class="strong">' + esc(x.company_name) + '</td>' +
          '<td>' + esc(x.email) + '</td>' +
          '<td class="nowrap">' + esc(fmtDate(x.created_at)) + '</td>' +
          '<td>' + esc(x.rfq_count) + '</td>' +
          '<td>' + esc(x.supplier_count) + '</td>' +
          '<td>' + status + '</td>' +
          '<td class="nowrap"><div style="display:flex;gap:6px;flex-wrap:wrap;">' +
          '<button type="button" class="btn small" data-admin-action="sme-detail" data-id="' + esc(x.id) + '">Detay</button>' +
          '<button type="button" class="btn small' + (active ? '' : ' primary') + '" data-admin-action="' + (active ? 'sme-deactivate' : 'sme-activate') + '" data-id="' + esc(x.id) + '" data-email="' + esc(x.email) + '" data-name="' + esc(x.company_name) + '">' + (active ? 'Pasife Al' : 'Aktifleştir') + '</button>' +
          '<button type="button" class="btn small" data-reset-kind="sme" data-id="' + esc(x.id) + '" data-email="' + esc(x.email) + '" data-name="' + esc(x.company_name) + '">Şifre Sıfırla</button>' +
          '</div></td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="7"><div class="empty">' + (q ? "Aramaya uygun KOBİ bulunamadı." : "Henüz KOBİ yok.") + '</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="7"><div class="empty">' + esc(err.message) + '</div></td></tr>';
    }
  }

  /* ---------- Tedarikçi list ---------- */
  async function loadSuppliers() {
    var q = document.getElementById("supplier-search").value.trim();
    var tbody = document.getElementById("supplier-rows");
    try {
      var data = await api("/admin/supplier-accounts?q=" + encodeURIComponent(q));
      var items = data.items || [];
      document.getElementById("supplier-count").textContent = data.total + " hesap";
      tbody.innerHTML = items.length ? items.map(function (x) {
        var owner = x.sme_count ? (x.sme_count + " KOBİ") : "—";
        if (x.directory) owner += ' <span class="badge blue">Dizin</span>';
        var active = x.is_active !== false;
        var status = active ? '<span class="badge ok">Aktif</span>' : '<span class="badge red">Pasif</span>';
        return '<tr>' +
          '<td class="strong">' + esc(x.name) + '</td>' +
          '<td>' + esc(x.email) + '</td>' +
          '<td>' + esc(x.city || "—") + '</td>' +
          '<td>' + esc((x.categories || []).join(", ") || "—") + '</td>' +
          '<td>' + owner + '</td>' +
          '<td class="nowrap">' + esc(fmtDate(x.created_at)) + '</td>' +
          '<td>' + status + '</td>' +
          '<td class="nowrap"><div style="display:flex;gap:6px;flex-wrap:wrap;">' +
          '<button type="button" class="btn small" data-admin-action="supplier-detail" data-email="' + esc(x.email) + '">Detay</button>' +
          '<button type="button" class="btn small' + (active ? '' : ' primary') + '" data-admin-action="' + (active ? 'supplier-deactivate' : 'supplier-activate') + '" data-email="' + esc(x.email) + '" data-name="' + esc(x.name) + '">' + (active ? 'Pasife Al' : 'Aktifleştir') + '</button>' +
          '<button type="button" class="btn small" data-reset-kind="supplier" data-email="' + esc(x.email) + '" data-name="' + esc(x.name) + '">Şifre Sıfırla</button>' +
          '</div></td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="8"><div class="empty">' + (q ? "Aramaya uygun tedarikçi hesabı bulunamadı." : "Henüz tedarikçi hesabı yok.") + '</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="8"><div class="empty">' + esc(err.message) + '</div></td></tr>';
    }
  }

  /* ---------- Talepler ---------- */
  async function loadRfqs() {
    var q = document.getElementById("rfq-search").value.trim();
    var status = document.getElementById("rfq-status").value;
    var tbody = document.getElementById("rfq-rows");
    try {
      var data = await api("/admin/rfqs?q=" + encodeURIComponent(q) + "&status=" + encodeURIComponent(status));
      var items = data.items || [];
      document.getElementById("rfq-count").textContent = data.total + " talep";
      tbody.innerHTML = items.length ? items.map(function (x) {
        var badge = x.status === "awarded" ? '<span class="badge ok">Kazanan seçildi</span>' : '<span class="badge blue">Açık</span>';
        return '<tr>' +
          '<td class="strong">' + esc(x.title) + '</td>' +
          '<td>' + esc(x.sme_company) + '<br><span class="muted" style="font-size:12px;">' + esc(x.sme_email) + '</span></td>' +
          '<td>' + esc(x.category_label) + '</td>' +
          '<td>' + badge + '</td>' +
          '<td>' + esc(x.quote_count) + '</td>' +
          '<td class="nowrap">' + esc(fmtDate(x.created_at)) + '</td>' +
          '<td class="nowrap">' + esc(x.deadline ? fmtDate(x.deadline) : "—") + '</td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="7"><div class="empty">' + (q || status ? "Filtreye uygun talep bulunamadı." : "Henüz talep yok.") + '</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="7"><div class="empty">' + esc(err.message) + '</div></td></tr>';
    }
  }

  /* ---------- Şifre sıfırlama ---------- */
  document.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest("button[data-reset-kind]") : null;
    if (!btn) return;
    var kind = btn.dataset.resetKind;
    var name = btn.dataset.name || btn.dataset.email;
    var email = btn.dataset.email;
    var id = btn.dataset.id;
    var label = kind === "sme" ? "KOBİ" : "tedarikçi";
    confirmAction({
      title: "Şifre sıfırla",
      message: name + " (" + email + ") " + label + " hesabının şifresi sıfırlanacak. Yeni geçici şifre otomatik oluşturulur ve yalnızca şimdi gösterilir. Mevcut şifre geçersiz olur.",
      confirmText: "Şifreyi Sıfırla",
      danger: true,
      run: async function () {
        var res;
        if (kind === "sme") {
          res = await api("/admin/smes/" + encodeURIComponent(id) + "/reset-password", { method: "POST", body: "{}" });
          loadSmes();
          return { secret: res.temporary_password, message: name + " (" + res.email + ") KOBİ hesabı için yeni geçici şifre oluşturuldu." };
        }
        res = await api("/admin/supplier-accounts/reset-password", { method: "POST", body: JSON.stringify({ email: email }) });
        loadSuppliers();
        return { secret: res.temporary_password, message: name + " (" + res.email + ") tedarikçi paneli için yeni geçici şifre oluşturuldu." };
      }
    });
  });

  /* ---------- Hesap detayı, pasifleştirme ve CSV ---------- */
  var detailBackdrop = document.getElementById("detail-backdrop");
  function closeDetailModal() {
    detailBackdrop.hidden = true;
    document.body.style.overflow = "";
  }
  function openDetailModal(title, html) {
    document.getElementById("detail-title").textContent = title;
    document.getElementById("detail-body").innerHTML = html;
    detailBackdrop.hidden = false;
    document.body.style.overflow = "hidden";
    document.getElementById("detail-close").focus();
  }
  document.getElementById("detail-close").addEventListener("click", closeDetailModal);
  detailBackdrop.addEventListener("mousedown", function (e) { if (e.target === detailBackdrop) closeDetailModal(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !detailBackdrop.hidden) closeDetailModal(); });

  async function downloadAdminCsv(file) {
    try {
      var res = await fetch(API + "/admin/export/" + file, { headers: { Authorization: "Bearer " + adminToken } });
      if (res.status === 401) { logout("Oturumunuz sona erdi. Lütfen tekrar giriş yapın."); return; }
      if (!res.ok) {
        var msg = "İndirme başarısız oldu.";
        try { var d = await res.json(); if (d && d.detail) msg = d.detail; } catch (e) {}
        throw new Error(msg);
      }
      var blob = await res.blob();
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = file;
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
      toast("CSV indirildi.");
    } catch (err) { toast(err.message || "İndirme başarısız oldu."); }
  }

  function showSmeDetail(d) {
    var s = d.sme || {};
    var html = '<p><span class="badge ' + (s.is_active ? 'ok' : 'red') + '">' + (s.is_active ? 'Aktif' : 'Pasif') + '</span></p>' +
      '<div class="detail-grid">' +
      '<div><span class="muted">Firma</span><br><strong>' + esc(s.company_name) + '</strong></div>' +
      '<div><span class="muted">E-posta</span><br><strong>' + esc(s.email) + '</strong></div>' +
      '<div><span class="muted">Kayıt</span><br>' + esc(fmtDate(s.created_at)) + '</div>' +
      '<div><span class="muted">Talep / Tedarikçi</span><br>' + esc(s.rfq_count) + ' talep · ' + esc(s.supplier_count) + ' tedarikçi</div>' +
      '</div>' +
      '<h3 style="margin:16px 0 6px;font-size:15px;">Talepler</h3>' +
      ((d.rfqs || []).length ? '<div class="table-wrap"><table><thead><tr><th>Talep</th><th>Durum</th><th>Teklif</th><th>Tarih</th></tr></thead><tbody>' +
        d.rfqs.map(function (r) { return '<tr><td>' + esc(r.title) + '</td><td>' + (r.status === 'awarded' ? 'Kazanan seçildi' : 'Açık') + '</td><td>' + esc(r.quote_count) + '</td><td class="nowrap">' + esc(fmtDate(r.created_at)) + '</td></tr>'; }).join('') +
        '</tbody></table></div>' : '<p class="muted">Henüz talep yok.</p>') +
      '<h3 style="margin:16px 0 6px;font-size:15px;">Tedarikçi Listesi</h3>' +
      ((d.suppliers || []).length ? '<div class="table-wrap"><table><thead><tr><th>Firma</th><th>E-posta</th><th>Telefon</th><th>Durum</th></tr></thead><tbody>' +
        d.suppliers.map(function (x) { return '<tr><td>' + esc(x.name) + '</td><td>' + esc(x.email || '—') + '</td><td>' + esc(x.phone || '—') + '</td><td>' + (x.is_active ? 'Aktif' : 'Pasif') + '</td></tr>'; }).join('') +
        '</tbody></table></div>' : '<p class="muted">Henüz tedarikçi eklenmemiş.</p>');
    openDetailModal(s.company_name || "KOBİ Detayı", html);
  }

  function showSupplierDetail(d) {
    var html = '<p><span class="badge ' + (d.is_active ? 'ok' : 'red') + '">' + (d.is_active ? 'Aktif' : 'Pasif') + '</span></p>' +
      '<div class="detail-grid">' +
      '<div><span class="muted">Firma</span><br><strong>' + esc(d.name) + '</strong></div>' +
      '<div><span class="muted">E-posta</span><br><strong>' + esc(d.email) + '</strong></div>' +
      '<div><span class="muted">Kategoriler</span><br>' + esc((d.categories || []).join(", ") || "—") + '</div>' +
      '</div>' +
      '<h3 style="margin:16px 0 6px;font-size:15px;">Bağlı Kayıtlar</h3>' +
      ((d.rows || []).length ? '<div class="table-wrap"><table><thead><tr><th>Firma</th><th>Bağlı KOBİ</th><th>Şehir</th><th>Telefon</th><th>Durum</th></tr></thead><tbody>' +
        d.rows.map(function (x) { return '<tr><td>' + esc(x.name) + '</td><td>' + esc(x.sme_company || 'Dizin') + '</td><td>' + esc(x.city || '—') + '</td><td>' + esc(x.phone || '—') + '</td><td>' + (x.is_active ? 'Aktif' : 'Pasif') + '</td></tr>'; }).join('') +
        '</tbody></table></div>' : '<p class="muted">Kayıt yok.</p>');
    openDetailModal(d.name || d.email, html);
  }

  document.addEventListener("click", async function (e) {
    var exportBtn = e.target.closest ? e.target.closest("button[data-export]") : null;
    if (exportBtn) { downloadAdminCsv(exportBtn.dataset.export); return; }
    var btn = e.target.closest ? e.target.closest("button[data-admin-action]") : null;
    if (!btn) return;
    var action = btn.dataset.adminAction;
    try {
      if (action === "sme-detail" || action === "supplier-detail") {
        var data = action === "sme-detail"
          ? await api("/admin/smes/" + encodeURIComponent(btn.dataset.id))
          : await api("/admin/supplier-accounts/" + encodeURIComponent(btn.dataset.email));
        if (action === "sme-detail") showSmeDetail(data); else showSupplierDetail(data);
        return;
      }
      var kind = action.indexOf("supplier") === 0 ? "supplier" : "sme";
      var activating = action.indexOf("activate") >= 0;
      var id = btn.dataset.id || "";
      var email = btn.dataset.email || "";
      var name = btn.dataset.name || email;
      confirmAction({
        title: activating ? "Hesabı aktifleştir" : "Hesabı pasife al",
        message: activating
          ? name + " (" + email + ") hesabı yeniden aktifleştirilecek. Kullanıcı tekrar giriş yapabilecek."
          : name + " (" + email + ") hesabı pasife alınacak. Kullanıcı giriş yapamayacak ve açık oturumları kapanacak. Veriler silinmez; daha sonra tekrar aktifleştirilebilir.",
        confirmText: activating ? "Aktifleştir" : "Pasife Al",
        danger: !activating,
        run: async function () {
          if (kind === "sme") {
            await api("/admin/smes/" + encodeURIComponent(id) + "/set-active", { method: "POST", body: JSON.stringify({ active: activating }) });
            await loadSmes();
          } else {
            await api("/admin/supplier-accounts/set-active", { method: "POST", body: JSON.stringify({ email: email, active: activating }) });
            await loadSuppliers();
          }
          toast(activating ? "Hesap aktifleştirildi." : "Hesap pasife alındı.");
          return {};
        }
      });
    } catch (err) { if (!err.auth) toast(err.message); }
  });

  /* ---------- Yöneticiler ---------- */
  async function loadAdmins() {
    var tbody = document.getElementById("admin-rows");
    try {
      var data = await api("/admin/admins");
      var items = data.items || [];
      tbody.innerHTML = items.map(function (a) {
        return '<tr><td class="strong">' + esc(a.email) + '</td><td class="nowrap">' + esc(fmtDate(a.created_at)) + '</td><td class="nowrap">' + esc(a.last_login_at ? fmtDate(a.last_login_at) : "—") + '</td></tr>';
      }).join("") || '<tr><td colspan="3"><div class="empty">Henüz yönetici yok.</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="3"><div class="empty">' + esc(err.message) + '</div></td></tr>';
    }
  }
  document.getElementById("add-admin-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var input = document.getElementById("new-admin-email");
    var email = input.value.trim();
    if (!email) return;
    var btn = e.target.querySelector("button[type=submit]");
    TMUI.busy(btn, true, "Ekleniyor...");
    try {
      var res = await api("/admin/admins", { method: "POST", body: JSON.stringify({ email: email }) });
      input.value = "";
      TMUI.busy(btn, false);
      loadAdmins();
      showSecret({ title: "Yönetici eklendi", message: res.admin.email + " yönetici olarak eklendi. Giriş için geçici şifre:", secret: res.temporary_password });
    } catch (err) {
      TMUI.busy(btn, false);
      toast(err.message);
    }
  });
  document.getElementById("new-admin-password").addEventListener("input", function () {
    TMUI.renderPasswordRules(document.getElementById("new-admin-pw-rules"), this.value);
  });
  TMUI.renderPasswordRules(document.getElementById("new-admin-pw-rules"), "");
  document.getElementById("change-password-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var cur = document.getElementById("current-password").value;
    var np = document.getElementById("new-admin-password").value;
    var np2 = document.getElementById("new-admin-password2").value;
    if (np !== np2) { toast("Girdiğiniz yeni şifreler aynı değil."); return; }
    var rules = TMUI.passwordRuleState(np);
    if (rules.some(function (r) { return !r.ok; })) { toast("Yeni şifre kuralları karşılanmıyor."); return; }
    var btn = e.target.querySelector("button[type=submit]");
    TMUI.busy(btn, true, "Değiştiriliyor...");
    try {
      var res = await api("/admin/me/password", { method: "POST", body: JSON.stringify({ current_password: cur, new_password: np }) });
      adminToken = res.token;
      localStorage.setItem("admin_token", adminToken);
      e.target.reset();
      TMUI.renderPasswordRules(document.getElementById("new-admin-pw-rules"), "");
      TMUI.busy(btn, false);
      toast("Yönetici şifreniz değiştirildi.");
    } catch (err) {
      TMUI.busy(btn, false);
      toast(err.message);
    }
  });

  /* ---------- İki adımlı doğrulama (2FA) ---------- */
  async function loadTwofa() {
    try {
      var s = await api("/admin/me/2fa");
      var status = document.getElementById("twofa-status");
      var setupBtn = document.getElementById("twofa-setup-btn");
      var enabledBox = document.getElementById("twofa-enabled-box");
      var setupBox = document.getElementById("twofa-setup-box");
      if (!status) return;
      if (s.enabled) {
        status.textContent = "Açık"; status.className = "badge ok";
        setupBtn.hidden = true; setupBox.hidden = true; enabledBox.hidden = false;
        document.getElementById("twofa-note").textContent = "Yönetim girişinde şifreden sonra authenticator uygulamasındaki 6 haneli kod istenir.";
      } else {
        status.textContent = "Kapalı"; status.className = "badge warn";
        setupBtn.hidden = false; enabledBox.hidden = true; setupBox.hidden = true;
        document.getElementById("twofa-note").textContent = "Yönetim girişini Google Authenticator / Microsoft Authenticator gibi bir uygulamayla ikinci adıma çıkarın.";
      }
    } catch (err) { if (!err.auth) toast(err.message); }
  }
  var twofaSetupBtn = document.getElementById("twofa-setup-btn");
  if (twofaSetupBtn) {
    twofaSetupBtn.addEventListener("click", async function () {
      var btn = this; btn.disabled = true;
      try {
        var data = await api("/admin/me/2fa/setup", { method: "POST", body: "{}" });
        document.getElementById("twofa-secret").textContent = data.secret;
        var qr = document.getElementById("twofa-qr");
        if (data.qr_data_uri) { qr.src = data.qr_data_uri; qr.hidden = false; } else { qr.hidden = true; }
        document.getElementById("twofa-setup-box").hidden = false;
        btn.hidden = true;
        document.getElementById("twofa-code").value = "";
        document.getElementById("twofa-status").textContent = "Kurulum bekliyor";
        document.getElementById("twofa-status").className = "badge warn";
      } catch (err) { toast(err.message); } finally { btn.disabled = false; }
    });
  }
  var twofaCopyBtn = document.getElementById("twofa-copy");
  if (twofaCopyBtn) {
    twofaCopyBtn.addEventListener("click", async function () {
      var text = document.getElementById("twofa-secret").textContent || "";
      try {
        if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
        else { var ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
        toast("Kod kopyalandı.");
      } catch (e) { toast("Kopyalanamadı. Kodu elle seçip kopyalayın."); }
    });
  }
  var twofaEnableBtn = document.getElementById("twofa-enable-btn");
  if (twofaEnableBtn) {
    twofaEnableBtn.addEventListener("click", async function () {
      var code = document.getElementById("twofa-code").value.trim();
      if (!code) { toast("Uygulamadaki 6 haneli kodu girin."); return; }
      var btn = this; btn.disabled = true;
      try {
        var data = await api("/admin/me/2fa/enable", { method: "POST", body: JSON.stringify({ code: code }) });
        document.getElementById("twofa-setup-box").hidden = true;
        await loadTwofa();
        showSecret({ title: "2FA açıldı", message: "Kurtarma kodlarını güvenli bir yere kaydedin. Telefonunu kaybedersen bu kodlardan biriyle giriş yapabilirsin. Her kod yalnızca bir kez kullanılabilir.", secret: (data.recovery_codes || []).join("   "), note: "Bu kodlar bir daha gösterilmeyecek. Birini kopyalayıp güvenli bir yerde saklayın." });
      } catch (err) { toast(err.message); } finally { btn.disabled = false; }
    });
  }
  var twofaDisableBtn = document.getElementById("twofa-disable-btn");
  if (twofaDisableBtn) {
    twofaDisableBtn.addEventListener("click", function () {
      document.getElementById("twofa-disable-box").hidden = false;
      document.getElementById("twofa-disable-password").focus();
    });
  }
  var twofaDisableConfirm = document.getElementById("twofa-disable-confirm");
  if (twofaDisableConfirm) {
    twofaDisableConfirm.addEventListener("click", async function () {
      var password = document.getElementById("twofa-disable-password").value;
      var code = document.getElementById("twofa-disable-code").value.trim();
      if (!password || !code) { toast("Mevcut şifre ve doğrulama kodunu girin."); return; }
      var btn = this; btn.disabled = true;
      try {
        var data = await api("/admin/me/2fa/disable", { method: "POST", body: JSON.stringify({ password: password, code: code }) });
        if (data.token) { adminToken = data.token; localStorage.setItem("admin_token", adminToken); }
        document.getElementById("twofa-disable-box").hidden = true;
        document.getElementById("twofa-disable-password").value = "";
        document.getElementById("twofa-disable-code").value = "";
        toast("İki adımlı doğrulama kapatıldı.");
        await loadTwofa();
      } catch (err) { toast(err.message); } finally { btn.disabled = false; }
    });
  }

  /* ---------- İşlem kayıtları ---------- */
  async function loadAudit() {
    var tbody = document.getElementById("audit-rows");
    try {
      var data = await api("/admin/audit?limit=100");
      var items = data.items || [];
      tbody.innerHTML = items.length ? items.map(function (a) {
        return '<tr>' +
          '<td class="nowrap">' + esc(fmtDate(a.created_at)) + '</td>' +
          '<td>' + esc(a.admin_email) + '</td>' +
          '<td>' + esc(actionLabel(a.action)) + '</td>' +
          '<td>' + esc(a.target || "—") + '</td>' +
          '<td>' + esc(a.detail || "—") + '</td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="5"><div class="empty">Henüz işlem kaydı yok.</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="5"><div class="empty">' + esc(err.message) + '</div></td></tr>';
    }
  }

  /* ---------- olay bağlantıları ---------- */
  document.querySelectorAll(".sidenav button").forEach(function (b) {
    b.addEventListener("click", function () { switchView(b.dataset.view); });
  });
  document.getElementById("sme-search").addEventListener("input", function () {
    clearTimeout(smeTimer);
    smeTimer = setTimeout(loadSmes, 300);
  });
  document.getElementById("supplier-search").addEventListener("input", function () {
    clearTimeout(supplierTimer);
    supplierTimer = setTimeout(loadSuppliers, 300);
  });
  document.getElementById("rfq-search").addEventListener("input", function () {
    clearTimeout(rfqTimer);
    rfqTimer = setTimeout(loadRfqs, 300);
  });
  document.getElementById("rfq-status").addEventListener("change", loadRfqs);
  document.getElementById("refresh-smes").addEventListener("click", loadSmes);
  document.getElementById("refresh-suppliers").addEventListener("click", loadSuppliers);
  document.getElementById("refresh-rfqs").addEventListener("click", loadRfqs);
  document.getElementById("refresh-audit").addEventListener("click", loadAudit);

  (async function init() {
    if (adminToken) {
      try {
        var data = await api("/admin/me");
        showApp(data.admin);
        return;
      } catch (e) {
        if (e && e.auth) return;
      }
    }
    loginView.hidden = false;
  })();
})();
</script>
</body>
</html>
"""

APP_JS = r"""(function () {
  "use strict";
  if (window.__TM_APP_JS__) return;
  window.__TM_APP_JS__ = true;

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    });
  }

  var deferredPrompt = null;
  var shown = false;

  var style = document.createElement("style");
  style.textContent = [
    ".tm-install-wrap{position:fixed;left:8px;right:8px;top:calc(64px + env(safe-area-inset-top));z-index:1100;display:flex;align-items:stretch;border-radius:12px;overflow:hidden;box-shadow:0 10px 28px rgba(15,23,42,.22);}",
    ".tm-install-btn{border:0;border-radius:999px 0 0 999px;background:#0f172a;color:#fff;font:700 13.5px/1 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;padding:12px 14px 12px 16px;box-shadow:0 10px 28px rgba(15,23,42,.32);cursor:pointer;display:inline-flex;align-items:center;gap:8px;}",
    ".tm-install-btn:active{transform:scale(.98);}",
    ".tm-install-x{border:0;border-left:1px solid rgba(255,255,255,.18);border-radius:0 999px 999px 0;background:#0f172a;color:#cbd5e1;font:700 17px/1 Arial,sans-serif;padding:0 12px;cursor:pointer;box-shadow:0 10px 28px rgba(15,23,42,.32);}",
    ".tm-install-x:hover{color:#fff;}",
    ".tm-install-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.6);z-index:100002;display:flex;align-items:center;justify-content:center;padding:18px;}",
    ".tm-install-sheet{background:#fff;color:#0f172a;border-radius:18px;box-shadow:0 26px 70px rgba(15,23,42,.4);width:min(430px,100%);padding:24px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;}",
    ".tm-install-sheet h3{margin:0 0 8px;font-size:19px;}",
    ".tm-install-sheet p{margin:0 0 12px;color:#475569;font-size:14px;line-height:1.55;}",
    ".tm-install-sheet ol{margin:0 0 16px;padding-left:20px;color:#334155;font-size:14px;line-height:1.7;}",
    ".tm-install-sheet button{width:100%;border:0;border-radius:11px;background:#2563eb;color:#fff;font-weight:700;font-size:14px;padding:12px;cursor:pointer;}",
    "@media (max-width:1023px){.tm-install-btn{padding:11px 12px 11px 14px;font-size:13px;}.tm-install-x{padding:0 10px;}}",
    "/* Yüzen PWA şeridi mobilde üstte; safe-area-inset-bottom alt gezinme çubuğunda kullanılmaya devam eder. */"
  ].join("");
  document.head.appendChild(style);

  function isStandalone() {
    return (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || window.navigator.standalone === true;
  }
  function isIOS() {
    return /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  }
  function showHelp() {
    var steps = isIOS() ? [
      "Safari'nin altındaki <strong>Paylaş</strong> düğmesine dokunun.",
      "<strong>Ana Ekrana Ekle</strong> seçeneğini seçin.",
      "Sağ üstteki <strong>Ekle</strong> düğmesine dokunun."
    ] : [
      "Tarayıcı menüsünü açın.",
      "<strong>Uygulamayı yükle</strong> veya <strong>Ana ekrana ekle</strong> seçeneğini seçin."
    ];
    var backdrop = document.createElement("div");
    backdrop.className = "tm-install-backdrop";
    var sheet = document.createElement("div");
    sheet.className = "tm-install-sheet";
    sheet.setAttribute("role", "dialog");
    sheet.setAttribute("aria-modal", "true");
    sheet.innerHTML = "<h3>Telefonuna uygulama olarak ekle</h3><p>TeklifOfisi'ni ana ekranından tek dokunuşla aç; uygulama gibi tam ekran çalışır.</p><ol><li>" + steps.join("</li><li>") + "</li></ol><button type='button'>Anladım</button>";
    backdrop.appendChild(sheet);
    document.body.appendChild(backdrop);
    function close() { backdrop.remove(); }
    sheet.querySelector("button").addEventListener("click", close);
    backdrop.addEventListener("click", function (e) { if (e.target === backdrop) close(); });
    document.addEventListener("keydown", function onKey(e) {
      if (e.key === "Escape") { close(); document.removeEventListener("keydown", onKey); }
    });
  }
  function mountButton() {
    if (shown || isStandalone()) return;
    // Yalnızca giriş yapılmış KOBİ panelinde ve mobilde (<1024px) görünür.
    // Public sayfalarda ve masaüstünde yüzen PWA çubuğu tamamen kapalıdır.
    if (!(window.matchMedia && window.matchMedia("(max-width: 1023px)").matches)) return;
    if (!(document.body && document.body.classList.contains("tm-v024") && document.body.classList.contains("tm-app-ready"))) return;
    try {
      var hiddenUntil = parseInt(localStorage.getItem("tm_install_hidden_until") || "0", 10);
      if (hiddenUntil > Date.now()) return;
    } catch (e) {}
    shown = true;
    var wrap = document.createElement("div");
    wrap.className = "tm-install-wrap";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tm-install-btn";
    btn.textContent = "Uygulamayı Yükle";
    btn.setAttribute("aria-label", "TeklifOfisi'ni uygulama olarak yükle");
    btn.addEventListener("click", async function () {
      if (deferredPrompt) {
        var ev = deferredPrompt;
        deferredPrompt = null;
        ev.prompt();
        try { await ev.userChoice; } catch (e) {}
        if (!isStandalone()) { wrap.remove(); shown = false; }
      } else {
        showHelp();
      }
    });
    var close = document.createElement("button");
    close.type = "button";
    close.className = "tm-install-x";
    close.setAttribute("aria-label", "Uygulamayı yükle düğmesini 7 gün gizle");
    close.textContent = "×";
    close.addEventListener("click", function () {
      try { localStorage.setItem("tm_install_hidden_until", String(Date.now() + 14 * 86400000)); } catch (e) {}
      wrap.remove();
      shown = false;
    });
    wrap.appendChild(btn);
    wrap.appendChild(close);
    document.body.appendChild(wrap);
  }

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferredPrompt = e;
    mountButton();
  });
  // Giriş sonrası (body'ye tm-app-ready eklenince) mobilde şeridi yeniden dene.
  try {
    var mo = new MutationObserver(function () { if (deferredPrompt) mountButton(); });
    mo.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  } catch (e) {}
  window.addEventListener("appinstalled", function () {
    deferredPrompt = null;
    var b = document.querySelector(".tm-install-wrap");
    if (b) b.remove();
    shown = false;
  });
  window.TMShowInstall = function () {
    if (deferredPrompt) {
      var ev = deferredPrompt; deferredPrompt = null;
      ev.prompt();
      try { ev.userChoice; } catch (e) {}
    } else {
      showHelp();
    }
  };
})();"""

OFFLINE_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Çevrimdışı — TeklifOfisi</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:radial-gradient(circle at top left,#dbeafe 0,transparent 45%),#f4f7fb;color:#0f172a;line-height:1.6}
.box{max-width:440px;width:100%;background:#fff;border:1px solid #e2e8f0;border-radius:20px;box-shadow:0 24px 60px rgba(15,23,42,.12);padding:32px;text-align:center}
.logo{width:52px;height:52px;border-radius:14px;background:linear-gradient(135deg,#38bdf8,#2dd4bf);color:#082f49;display:grid;place-items:center;font-weight:900;font-size:22px;margin:0 auto 14px}
h1{font-size:23px;margin:0 0 8px;letter-spacing:-.02em}
p{color:#475569;font-size:14.5px;margin:0 0 14px}
button{width:100%;border:0;border-radius:11px;background:#2563eb;color:#fff;font-weight:700;font-size:15px;padding:12px;cursor:pointer;margin-bottom:10px}
a{color:#2563eb;font-size:13.5px;font-weight:600;text-decoration:none}
.muted{font-size:12.5px;color:#94a3b8;margin-top:16px}
</style>
</head>
<body>
<div class="box">
  <img class="logo" src="/icon-192.png" alt="" style="object-fit:cover;background:transparent;display:block;"/>
  <h1>Bağlantı yok</h1>
  <p>İnternet bağlantınız yok gibi görünüyor. Bağlantı geri geldiğinde tekrar deneyin.</p>
  <button type="button" onclick="location.reload()">Tekrar Dene</button>
  <div><a href="/">Ana sayfaya dön</a></div>
  <p class="muted">Daha önce açtığınız sayfalar çevrimdışı görüntülenebilir; veri göndermek için bağlantı gerekir.</p>
</div>
</body>
</html>"""

SW_JS = r"""const CACHE = 'teklifmotoru-v4';
const CORE = ['/', '/kobi', '/tedarikci', '/cevrimdisi', '/ui.js', '/app.js', '/manifest.json', '/icon-192.png', '/icon-512.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) =>
      Promise.all(CORE.map((u) => cache.add(new Request(u, { cache: 'reload' })).catch(() => {})))
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/yonetim' || url.pathname.startsWith('/yonetim/')) return;
  const sensitive = url.pathname.startsWith('/sifre-sifirla') || url.pathname.startsWith('/teklif/');
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).then((res) => {
        if (res && res.ok && !sensitive) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      }).catch(async () => {
        if (!sensitive) {
          const hit = await caches.match(req, { ignoreSearch: true });
          if (hit) return hit;
        }
        const offline = await caches.match('/cevrimdisi');
        if (offline) return offline;
        return new Response('Çevrimdışısınız.', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
      })
    );
    return;
  }
  event.respondWith(
    fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
      }
      return res;
    }).catch(async () => {
      const hit = await caches.match(req);
      if (hit) return hit;
      return new Response('', { status: 503 });
    })
  );
});

self.addEventListener('push', (event) => {
  let data = { title: 'TeklifOfisi', body: 'Yeni bir bildiriminiz var.', url: '/', tag: 'tm' };
  try {
    if (event.data) data = Object.assign(data, event.data.json());
  } catch (e) {
    if (event.data) data.body = event.data.text();
  }
  event.waitUntil(self.registration.showNotification(data.title || 'TeklifOfisi', {
    body: data.body || '',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    tag: data.tag || undefined,
    data: { url: data.url || '/' }
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const raw = (event.notification.data && event.notification.data.url) || '/';
  const target = new URL(raw, self.location.origin).href;
  event.waitUntil((async () => {
    const wins = await clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of wins) {
      if (c.url === target) { await c.focus(); return; }
    }
    await clients.openWindow(target);
  })());
});"""

MANIFEST = {
    'id': '/',
    'name': 'TeklifOfisi — KOBİ Teklif Yönetimi',
    'short_name': 'TeklifOfisi',
    'description': "KOBİ'ler için tedarikçi teklif yönetimi ve karşılaştırma paneli.",
    'start_url': '/?source=pwa',
    'scope': '/',
    'display': 'standalone',
    'display_override': ['standalone', 'minimal-ui'],
    'background_color': '#f4f7fb',
    'theme_color': '#1e3a8a',
    'lang': 'tr',
    'dir': 'ltr',
    'orientation': 'any',
    'categories': ['business', 'productivity'],
    'icons': [
        {'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
        {'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
        {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
        {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
      ],
    'shortcuts': [
        {'name': 'KOBİ Paneli', 'short_name': 'KOBİ', 'url': '/kobi',
         'icons': [{'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png'}]},
        {'name': 'Tedarikçi Paneli', 'short_name': 'Tedarikçi', 'url': '/tedarikci',
         'icons': [{'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png'}]},
    ],
}

# ---------- v0.23.0-R1+ : public "Peşin mi Vadeli mi?" aracı ----------
HESAPLA_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<meta name="description" content="KDV hariç iki teklifi vade, nakliye ve aylık finansman maliyetine göre karşılaştırın. Hesap açmadan bugünkü nakit maliyetini görün."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<link rel="icon" type="image/png" href="/icon-192.png"/>
<title>Peşin mi Vadeli mi? — TeklifOfisi</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"WebApplication","name":"TeklifOfisi Vade Hesaplayıcı","url":"https://teklifofisi.com/hesapla","applicationCategory":"BusinessApplication","operatingSystem":"All","inLanguage":"tr-TR","description":"KDV hariç iki teklifin vade, nakliye ve aylık finansman maliyetine göre bugünkü nakit maliyetini karşılaştırır.","offers":{"@type":"Offer","price":"0","priceCurrency":"TRY"}}
</script>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[{"@type":"Question","name":"Vade düzeltmeli nakit maliyeti nedir?","acceptedAnswer":{"@type":"Answer","text":"Vadeli bir teklifin, aylık finansman maliyeti dikkate alınarak bugünkü nakit karşılığıdır."}},{"@type":"Question","name":"Hesaplama KDV dahil mi?","acceptedAnswer":{"@type":"Answer","text":"Hayır. Hesaplama KDV hariç TL tutarlarla yapılır."}},{"@type":"Question","name":"Hangi oranı kullanmalıyım?","acceptedAnswer":{"@type":"Answer","text":"Kendi aylık ticari kredi veya alternatif getiri oranınızı girin; varsayılan aylık %4'tür."}}]}
</script>
<style>
:root{--bg:#f4f7fb;--ink:#0f172a;--muted:#64748b;--brand:#2563eb;--brand-dark:#1e3a8a;--accent:#0d9488;--card:#fff;--line:#e2e8f0;--soft:#f8fafc;--danger:#dc2626;--radius:16px;--shadow:0 12px 32px rgba(15,23,42,.08)}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:radial-gradient(circle at top left,#e0ecff 0,transparent 40%),var(--bg);color:var(--ink);line-height:1.55}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
.topbar{background:linear-gradient(135deg,#0f172a 0%,#1e3a8a 100%);color:#fff;padding:14px 20px;display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:10px;color:#fff;font-weight:800;font-size:20px}
.brand-mark{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#38bdf8,#2dd4bf);color:#082f49;display:grid;place-items:center;font-weight:900}
.topbar a{color:#bfdbfe;font-weight:600}
main{max-width:980px;margin:0 auto;padding:26px 16px 60px}
.hero{text-align:center;margin-bottom:20px}
.hero h1{font-size:clamp(26px,5vw,38px);line-height:1.15;margin:0 0 10px;letter-spacing:-.02em}
.hero p{color:var(--muted);max-width:720px;margin:0 auto;font-size:15px}
.card{background:var(--card);padding:20px;border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow)}
.offer-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.offer-head{display:flex;align-items:center;gap:8px;margin-bottom:10px}
.offer-tag{width:30px;height:30px;border-radius:9px;background:#dbeafe;color:#1e40af;display:grid;place-items:center;font-weight:800}
.field{margin-bottom:11px}
label{display:block;font-size:12px;font-weight:700;color:#334155;margin-bottom:4px}
input[type=number],input[type=text]{width:100%;padding:10px 11px;border:1px solid #cbd5e1;border-radius:10px;font-size:15px;background:#fff;color:var(--ink)}
.field select,.field textarea{width:100%;padding:10px 11px;border:1px solid #cbd5e1;border-radius:10px;font-size:14px;background:#fff;color:var(--ink);font-family:inherit}
.field textarea{min-height:96px;resize:vertical;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px}
input:focus{outline:2px solid #93c5fd;outline-offset:1px;border-color:var(--brand)}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.check{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:600;color:#334155;margin:8px 0}
.check input{width:18px;height:18px;accent-color:var(--brand)}
.rate-box{margin-top:14px;padding:14px;border:1px solid var(--line);border-radius:12px;background:var(--soft)}
.rate-top{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.rate-value{font-weight:800;color:var(--brand-dark)}
input[type=range]{width:100%;accent-color:var(--brand);margin:8px 0 2px}
.note{font-size:12px;color:var(--muted);margin:4px 0 0}
.preset-note{font-size:12px;color:#475569;background:#f8fafc;border:1px solid var(--line);border-radius:9px;padding:8px 10px;margin:0 0 12px;line-height:1.45}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
button{cursor:pointer;border:none;border-radius:11px;padding:12px 16px;font-size:14px;font-weight:800;box-shadow:0 8px 20px rgba(15,23,42,.12);transition:transform .12s ease,opacity .12s ease}
button:hover{transform:translateY(-1px)}
button:disabled{opacity:.6;cursor:not-allowed;transform:none}
.btn-primary{background:linear-gradient(135deg,#2563eb,#1e3a8a);color:#fff}
.btn-share{background:#16a34a;color:#fff}
.btn-soft{background:#e2e8f0;color:#0f172a;box-shadow:none}
.btn-ghost{background:#fff;color:#334155;border:1px solid #cbd5e1;box-shadow:none}
.results{margin-top:18px}
.result-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.result-card{border:1px solid var(--line);border-radius:14px;padding:15px;background:#fff}
.result-card.win{border-color:#16a34a;background:#f0fdf4}
.result-label{font-weight:800;font-size:15px;margin-bottom:8px;display:flex;justify-content:space-between;gap:8px;align-items:center}
.metric{display:flex;justify-content:space-between;gap:12px;font-size:14px;padding:5px 0;border-bottom:1px dashed #e2e8f0}
.metric:last-child{border-bottom:0}
.metric strong{white-space:nowrap}
.win-badge{font-size:11px;font-weight:800;background:#dcfce7;color:#166534;border-radius:999px;padding:2px 8px;white-space:nowrap}
.summary{margin-top:14px;padding:14px 16px;border-radius:12px;background:#eff6ff;border:1px solid #bfdbfe;font-weight:600;color:#1e3a8a}
.error{margin-top:14px;padding:12px 14px;border-radius:11px;background:#fef2f2;border:1px solid #fecaca;color:#991b1b;font-weight:600}
.cta{margin-top:18px;display:flex;gap:10px;justify-content:center;flex-wrap:wrap}
.foot{text-align:center;color:var(--muted);font-size:12px;margin-top:26px;padding:12px}
@media (max-width:760px){.offer-grid,.result-grid{grid-template-columns:1fr}main{padding:18px 12px 50px}.card{padding:16px}.row2{grid-template-columns:1fr 1fr}}
</style>
</head>
<body>
<header class="topbar">
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifOfisi</span></a>
  <nav class="tm-public-nav" aria-label="Üst menü"><a href="/hesapla">Vade Hesaplayıcı</a> <a href="/kobi">KOBİ Girişi</a></nav>
</header>
<main>
  <section class="hero">
    <h1>Peşin mi Vadeli mi?</h1>
    <p>İki teklifi yalnızca fiyatına göre değil; vadesine, nakliyesine ve gecikmenin aylık maliyetine göre karşılaştırın. Hesap açmanız gerekmez.</p>
  </section>
  <section class="card" aria-label="Teklif karşılaştırma formu">
    <p class="preset-note" id="preset-note">Örnek senaryo yüklü — kendi rakamlarınızı yazabilirsiniz.</p>
    <form id="calc-form" novalidate>
      <div class="offer-grid">
        <div>
          <div class="offer-head"><span class="offer-tag">A</span><strong>Teklif A</strong></div>
          <div class="field"><label for="a-label">Teklif adı</label><input id="a-label" type="text" maxlength="60" value="Teklif A" autocomplete="off"/></div>
          <div class="row2">
            <div class="field"><label for="a-price">Fiyat (KDV hariç, TL)</label><input id="a-price" type="number" inputmode="decimal" min="0" step="0.01" placeholder="100000" value="100000" required/></div>
            <div class="field" id="a-days-wrap"><label for="a-days">Vade (gün)</label><input id="a-days" type="number" inputmode="numeric" min="0" max="365" step="1" value="0" required/></div>
          </div>
          <div class="field"><label for="a-paytype">Ödeme şekli</label><select id="a-paytype"><option value="cash" selected>Peşin (0 gün)</option><option value="single_term">Tek vade</option><option value="installment">Parçalı (çek/senet/taksit)</option></select></div>
          <div class="field" id="a-schedule-wrap" hidden><label for="a-schedule">Parçalı plan (gün | tutar veya gün | %)</label><textarea id="a-schedule" rows="4" placeholder="30&#10;60&#10;90"></textarea><div class="note" id="a-schedule-note"></div></div>
          <label class="check"><input id="a-ship-inc" type="checkbox" checked/> Nakliye fiyata dahil</label>
          <div class="field" id="a-ship-wrap" hidden><label for="a-ship-amount">Nakliye tutarı (TL)</label><input id="a-ship-amount" type="number" inputmode="decimal" min="0" step="0.01" value="0"/></div>
        </div>
        <div>
          <div class="offer-head"><span class="offer-tag">B</span><strong>Teklif B</strong></div>
          <div class="field"><label for="b-label">Teklif adı</label><input id="b-label" type="text" maxlength="60" value="Teklif B" autocomplete="off"/></div>
          <div class="row2">
            <div class="field"><label for="b-price">Fiyat (KDV hariç, TL)</label><input id="b-price" type="number" inputmode="decimal" min="0" step="0.01" placeholder="106000" value="106000" required/></div>
            <div class="field" id="b-days-wrap"><label for="b-days">Vade (gün)</label><input id="b-days" type="number" inputmode="numeric" min="0" max="365" step="1" value="60" required/></div>
          </div>
          <div class="field"><label for="b-paytype">Ödeme şekli</label><select id="b-paytype"><option value="cash">Peşin (0 gün)</option><option value="single_term" selected>Tek vade</option><option value="installment">Parçalı (çek/senet/taksit)</option></select></div>
          <div class="field" id="b-schedule-wrap" hidden><label for="b-schedule">Parçalı plan (gün | tutar veya gün | %)</label><textarea id="b-schedule" rows="4" placeholder="30&#10;60&#10;90"></textarea><div class="note" id="b-schedule-note"></div></div>
          <label class="check"><input id="b-ship-inc" type="checkbox" checked/> Nakliye fiyata dahil</label>
          <div class="field" id="b-ship-wrap" hidden><label for="b-ship-amount">Nakliye tutarı (TL)</label><input id="b-ship-amount" type="number" inputmode="decimal" min="0" step="0.01" value="0"/></div>
        </div>
      </div>
      <div class="rate-box">
        <div class="rate-top"><label for="rate" style="margin:0;">Aylık finansman maliyeti</label><span class="rate-value" id="rate-value">%4,00</span></div>
        <input id="rate" type="range" min="1" max="10" step="0.1" value="4" aria-label="Aylık finansman maliyeti yüzdesi"/>
        <p class="note">Kendi aylık ticari kredi veya mevduat getirinize göre ayarlayın (KDV hariç TL).</p>
      </div>
      <div class="actions">
        <button type="submit" class="btn-primary" id="calc-btn">Karşılaştır</button>
        <button type="button" class="btn-ghost" id="reset-btn">Temizle</button>
      </div>
    </form>
    <div id="error" class="error" role="alert" hidden></div>
    <section class="results" id="results" aria-live="polite" hidden>
      <div class="result-grid" id="result-grid"></div>
      <div class="summary" id="summary"></div>
      <div class="actions">
        <button type="button" class="btn-share" id="share-btn">Sonucu WhatsApp’ta Paylaş</button>
        <button type="button" class="btn-soft" id="copy-btn">Özeti Kopyala</button>
      </div>
    </section>
  </section>
  <div class="cta">
    <p class="preset-note" style="width:100%;text-align:center;margin:0 0 4px;">Bu kıyaslamayı tek tek elle değil, tedarikçilerinden 1 dakikada otomatik topla.</p>
    <a id="tm-hesapla-cta" class="btn-primary" style="display:inline-block;padding:12px 16px;border-radius:11px;color:#fff;font-weight:800;box-shadow:0 8px 20px rgba(15,23,42,.12);" href="/kobi?from=hesapla&amp;monthly_cost_pct=4">Bu Hesaplamayla Gerçek Talep Oluştur</a>
  </div>
  <footer class="tm-shared-footer"><span>&copy; 2026 TeklifOfisi</span><span><a href="/hesapla">Vade Hesaplayıcı</a> &middot; <a href="/kobi">KOBİ Girişi</a> &middot; <a href="/tedarikci">Tedarikçi Girişi</a></span><span><a href="/kvkk">KVKK</a> &middot; <a href="/gizlilik">Gizlilik</a> &middot; <a href="/kullanim-sartlari">Kullanım Şartları</a></span></footer>
</main>
<script>
(function () {
  var form = document.getElementById("calc-form");
  var results = document.getElementById("results");
  var errorBox = document.getElementById("error");
  var grid = document.getElementById("result-grid");
  var summary = document.getElementById("summary");
  var rateInput = document.getElementById("rate");
  var rateValue = document.getElementById("rate-value");
  var calcBtn = document.getElementById("calc-btn");
  var shareBtn = document.getElementById("share-btn");
  var copyBtn = document.getElementById("copy-btn");
  var last = null;

  function fmtMoney(value) {
    var s = String(value == null ? "0" : value);
    var neg = s.charAt(0) === "-";
    if (neg) s = s.slice(1);
    var parts = s.split(".");
    var whole = (parts[0] || "0").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    var frac = ((parts[1] || "") + "00").slice(0, 2);
    return (neg ? "-" : "") + whole + "," + frac;
  }
  function fmtRate(v) {
    return Number(v).toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function syncShip(which) {
    var inc = document.getElementById(which + "-ship-inc");
    var wrap = document.getElementById(which + "-ship-wrap");
    if (wrap) wrap.hidden = inc.checked;
  }
  ["a", "b"].forEach(function (which) {
    var inc = document.getElementById(which + "-ship-inc");
    if (inc) inc.addEventListener("change", function () { syncShip(which); });
    syncShip(which);
    if (window.TMPayment) {
      var paySel = document.getElementById(which + "-paytype");
      if (paySel) paySel.addEventListener("change", function () {
        window.TMPayment.syncPayment(which + "-paytype", which + "-days-wrap", which + "-days", which + "-schedule-wrap");
      });
      window.TMPayment.syncPayment(which + "-paytype", which + "-days-wrap", which + "-days", which + "-schedule-wrap");
      window.TMPayment.bindScheduleHint(which + "-schedule", which + "-schedule-note");
    }
  });
  function updateRate() {
    rateValue.textContent = "%" + fmtRate(rateInput.value);
    var cta = document.getElementById("tm-hesapla-cta");
    if (cta) cta.href = "/kobi?from=hesapla&monthly_cost_pct=" + encodeURIComponent(String(rateInput.value));
  }
  rateInput.addEventListener("input", updateRate);
  updateRate();
  function readOffer(which) {
    var price = document.getElementById(which + "-price").value;
    var included = document.getElementById(which + "-ship-inc").checked;
    var shipping = included ? "0" : document.getElementById(which + "-ship-amount").value;
    if (price === "") throw new Error("Lütfen iki teklifin fiyatını girin.");
    var pay = window.TMPayment
      ? window.TMPayment.readPayment(which + "-paytype", which + "-days", which + "-schedule")
      : {payment_type: "single_term", payment_terms_days: parseInt(document.getElementById(which + "-days").value, 10), payment_schedule: null};
    return Object.assign({
      label: document.getElementById(which + "-label").value || (which === "a" ? "Teklif A" : "Teklif B"),
      price_try: String(price),
      shipping_included: included,
      shipping_amount_try: String(shipping === "" ? "0" : shipping)
    }, pay);
  }
  function errorMessage(err) {
    return err && err.message ? err.message : "İstek başarısız";
  }
  function render(data) {
    last = data;
    grid.innerHTML = "";
    [["A", data.offer_a], ["B", data.offer_b]].forEach(function (pair) {
      var key = pair[0], offer = pair[1];
      var card = document.createElement("div");
      card.className = "result-card" + (data.winner === key ? " win" : "");
      var head = document.createElement("div");
      head.className = "result-label";
      var name = document.createElement("span");
      name.textContent = offer.label;
      head.appendChild(name);
      if (data.winner === key) {
        var badge = document.createElement("span");
        badge.className = "win-badge";
        badge.textContent = "Bugünkü nakitte daha avantajlı";
        head.appendChild(badge);
      }
      card.appendChild(head);
      [["Ödeme", offer.payment_type === "installment"
          ? "Parçalı: " + (offer.payment_schedule || []).map(function(x){return x.days;}).join("/") + " gün"
          : (offer.payment_type === "cash" ? "Peşin" : (offer.payment_terms_days + " gün vade"))],
       ["Kağıt üstündeki fiyat", fmtMoney(offer.nominal_try) + " TL"],
       ["Bugünkü nakit maliyeti", fmtMoney(offer.effective_cost_try) + " TL"],
       ["Vade avantajı", fmtMoney(offer.cash_advantage_try) + " TL"]].forEach(function (row) {
        var line = document.createElement("div");
        line.className = "metric";
        var label = document.createElement("span");
        label.textContent = row[0];
        var val = document.createElement("strong");
        val.textContent = row[1];
        line.appendChild(label); line.appendChild(val); card.appendChild(line);
      });
      grid.appendChild(card);
    });
    renderSummary(data);
    results.hidden = false;
    errorBox.hidden = true;
  }
  function strongNode(text) {
    var s = document.createElement("strong");
    s.textContent = text;
    return s;
  }
  function renderSummary(data) {
    summary.innerHTML = "";
    var rate = String(data.monthly_cost_pct || "4.00").replace(".", ",");
    var base = "Aylık %" + rate + " finansman maliyeti varsayımıyla (KDV hariç): ";
    if (data.winner === "EQUAL") {
      summary.appendChild(document.createTextNode(base + "İki teklif bugünkü nakit maliyetinde eşit."));
      return;
    }
    var wKey = data.winner;
    var w = data["offer_" + (wKey === "A" ? "a" : "b")];
    var o = data["offer_" + (wKey === "A" ? "b" : "a")];
    var advantage = fmtMoney(data.winner_advantage_try) + " TL";
    if (parseFloat(w.nominal_try) > parseFloat(o.nominal_try)) {
      var diff = fmtMoney(Math.abs(parseFloat(data.nominal_diff_try))) + " TL";
      summary.appendChild(document.createTextNode(base + "Kağıt üstünde "));
      summary.appendChild(strongNode(o.label));
      summary.appendChild(document.createTextNode(" " + diff + " ucuz; ancak vade/nakliye hesaba katıldığında "));
      summary.appendChild(strongNode(w.label));
      summary.appendChild(document.createTextNode(" bugünkü nakitte "));
      summary.appendChild(strongNode(advantage));
      summary.appendChild(document.createTextNode(" daha avantajlı."));
    } else {
      summary.appendChild(document.createTextNode(base));
      summary.appendChild(strongNode(w.label));
      summary.appendChild(document.createTextNode(" bugünkü nakit maliyetinde "));
      summary.appendChild(strongNode(advantage));
      summary.appendChild(document.createTextNode(" daha avantajlı."));
    }
  }
  form.addEventListener("submit", async function (ev) {
    ev.preventDefault();
    errorBox.hidden = true;
    results.hidden = true;
    calcBtn.disabled = true;
    calcBtn.textContent = "Hesaplanıyor...";
    try {
      var payload = {
        monthly_cost_pct: String(rateInput.value),
        offer_a: readOffer("a"),
        offer_b: readOffer("b")
      };
      var res = await fetch("/api/public/effective-cost-calc", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      var text = await res.text();
      var data = {};
      try { data = JSON.parse(text); } catch (e) { data = { detail: text }; }
      if (!res.ok) {
        var msg = Array.isArray(data.detail) ? data.detail.map(function (x) { return x.msg || ""; }).join("; ") : (data.detail || "İstek başarısız");
        throw new Error(msg);
      }
      render(data);
    } catch (err) {
      errorBox.textContent = errorMessage(err);
      errorBox.hidden = false;
    } finally {
      calcBtn.disabled = false;
      calcBtn.textContent = "Karşılaştır";
    }
  });
  var autoTimer = null;
  function scheduleAuto() {
    clearTimeout(autoTimer);
    autoTimer = setTimeout(function () {
      if (!document.getElementById("a-price").value || !document.getElementById("b-price").value) return;
      if (form.requestSubmit) form.requestSubmit();
      else form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
    }, 250);
  }
  form.querySelectorAll("input,select,textarea").forEach(function (inp) {
    inp.addEventListener("input", scheduleAuto);
    inp.addEventListener("change", scheduleAuto);
  });
  var ctaLink = document.getElementById("tm-hesapla-cta");
  if (ctaLink) ctaLink.addEventListener("click", function () {
    try {
      var blob = new Blob([JSON.stringify({ event: "hesapla_cta_click" })], { type: "application/json" });
      if (navigator.sendBeacon) navigator.sendBeacon("/api/public/calc-event", blob);
      else fetch("/api/public/calc-event", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ event: "hesapla_cta_click" }), keepalive: true }).catch(function () {});
    } catch (e) {}
  });
  document.getElementById("reset-btn").addEventListener("click", function () {
    form.reset();
    document.getElementById("a-label").value = "Teklif A";
    document.getElementById("b-label").value = "Teklif B";
    document.getElementById("a-price").value = "";
    document.getElementById("b-price").value = "";
    document.getElementById("a-days").value = "0";
    document.getElementById("b-days").value = "60";
    document.getElementById("a-paytype").value = "cash";
    document.getElementById("b-paytype").value = "single_term";
    document.getElementById("a-schedule").value = "";
    document.getElementById("b-schedule").value = "";
    document.getElementById("rate").value = "4";
    syncShip("a"); syncShip("b"); updateRate();
    if (window.TMPayment) {
      window.TMPayment.syncPayment("a-paytype", "a-days-wrap", "a-days", "a-schedule-wrap");
      window.TMPayment.syncPayment("b-paytype", "b-days-wrap", "b-days", "b-schedule-wrap");
      window.TMPayment.bindScheduleHint("a-schedule", "a-schedule-note");
      window.TMPayment.bindScheduleHint("b-schedule", "b-schedule-note");
    }
    results.hidden = true; errorBox.hidden = true; last = null;
  });
  setTimeout(function () {
    if (form.requestSubmit) form.requestSubmit();
    else form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
  }, 0);
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    var ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    ta.remove();
    return Promise.resolve();
  }
  shareBtn.addEventListener("click", function () {
    if (last && last.whatsapp_share_url) window.open(last.whatsapp_share_url, "_blank", "noopener");
  });
  copyBtn.addEventListener("click", async function () {
    if (!last) return;
    try {
      await copyText(last.summary_text + "\n" + last.whatsapp_share_url.replace("https://wa.me/?text=", ""));
      copyBtn.textContent = "Kopyalandı ✓";
      setTimeout(function () { copyBtn.textContent = "Özeti Kopyala"; }, 1600);
    } catch (e) {}
  });
})();
</script>
</body>
</html>"""


class EffectiveCostOfferIn(BaseModel):
    label: Any = None
    price_try: Any = None
    payment_terms_days: Any = None
    payment_type: Any = None
    payment_schedule: Any = None
    shipping_included: Any = None
    shipping_amount_try: Any = "0"


class EffectiveCostCalcIn(BaseModel):
    monthly_cost_pct: Any = "4.00"
    offer_a: EffectiveCostOfferIn
    offer_b: EffectiveCostOfferIn


def _v023_rate(raw) -> Decimal:
    try:
        rate = to_decimal(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if rate < MIN_RATE or rate > MAX_RATE:
        raise HTTPException(status_code=422, detail="Aylık finansman oranı %1-%10 arasında olmalıdır")
    return rate


def _v023_rate_str(rate: Decimal) -> str:
    return f"{rate.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _v023_rate_tr(rate: Decimal) -> str:
    return _v023_rate_str(rate).replace(".", ",")


def _v023_fmt_money(value) -> str:
    d = to_decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = f"{d:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _v023_parse_public_offer(data: EffectiveCostOfferIn, fallback_label: str) -> dict:
    raw_label = data.label
    if raw_label is None or (isinstance(raw_label, str) and not raw_label.strip()):
        label = fallback_label
    elif isinstance(raw_label, str):
        label = raw_label.strip()
    else:
        raise HTTPException(status_code=422, detail="Teklif adı metin olmalıdır")
    if len(label) > 60:
        raise HTTPException(status_code=422, detail="Teklif adı en fazla 60 karakter olabilir")
    try:
        price = to_decimal(data.price_try)
        if price < 0 or price > MAX_AMOUNT:
            raise ValueError("Fiyat geçerli aralık dışında")
        if not isinstance(data.shipping_included, bool):
            raise ValueError("Nakliye dahil alanı true/false olmalıdır")
        shipping_amount = Decimal("0")
        if not data.shipping_included:
            shipping_amount = to_decimal(data.shipping_amount_try)
            if shipping_amount < 0 or shipping_amount > MAX_AMOUNT:
                raise ValueError("Nakliye tutarı geçerli aralık dışında")
        nominal = price + (Decimal("0") if data.shipping_included else shipping_amount)
        if nominal > MAX_AMOUNT:
            raise ValueError("Toplam tutar geçerli aralık dışında")
        ptype = str(data.payment_type or "single_term").strip().lower()
        if ptype not in PAYMENT_TYPES:
            raise ValueError("Geçersiz ödeme tipi")
        days = data.payment_terms_days
        schedule = None
        equal_split = False
        if ptype == "cash":
            days = 0
        elif ptype == "single_term":
            if isinstance(days, bool) or not isinstance(days, int):
                raise ValueError("Vade tam sayı olmalıdır")
            if days < 0 or days > 365:
                raise ValueError("Vade 0-365 gün arasında olmalıdır")
        else:
            normalized = normalize_payment_schedule(nominal, data.payment_schedule)
            schedule = normalized["schedule"]
            if len(schedule) < 2:
                raise ValueError("Parçalı ödemede en az iki taksit olmalıdır")
            equal_split = bool(normalized["equal_split"])
            days = max(row["days"] for row in schedule)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"label": label, "nominal": nominal, "payment_terms_days": days,
            "payment_type": ptype, "payment_schedule": schedule,
            "payment_schedule_equal_split": equal_split,
            "shipping_included": data.shipping_included, "shipping_amount": shipping_amount}


@app.post("/api/public/effective-cost-calc")
def public_effective_cost_calc(data: EffectiveCostCalcIn):
    rate = _v023_rate(data.monthly_cost_pct)
    offer_a = _v023_parse_public_offer(data.offer_a, "Teklif A")
    offer_b = _v023_parse_public_offer(data.offer_b, "Teklif B")
    try:
        calc_a = calculate_effective_cost_for_payment(
            offer_a["nominal"], offer_a["payment_terms_days"], rate,
            payment_type=offer_a["payment_type"],
            payment_schedule=offer_a["payment_schedule"])
        calc_b = calculate_effective_cost_for_payment(
            offer_b["nominal"], offer_b["payment_terms_days"], rate,
            payment_type=offer_b["payment_type"],
            payment_schedule=offer_b["payment_schedule"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    eff_a = to_decimal(calc_a["effective_cost_try"])
    eff_b = to_decimal(calc_b["effective_cost_try"])
    nom_a = to_decimal(calc_a["nominal_try"])
    nom_b = to_decimal(calc_b["nominal_try"])
    if eff_a < eff_b:
        winner = "A"
    elif eff_b < eff_a:
        winner = "B"
    else:
        winner = "EQUAL"
    nominal_diff = (nom_a - nom_b).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    effective_diff = (eff_a - eff_b).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    winner_advantage = abs(effective_diff)
    rate_tr = _v023_rate_tr(rate)
    summary = f"Aylık %{rate_tr} finansman maliyeti varsayımıyla (KDV hariç): "
    if winner == "EQUAL":
        summary += "İki teklif bugünkü nakit maliyetinde eşit."
    else:
        winner_offer = offer_a if winner == "A" else offer_b
        other_offer = offer_b if winner == "A" else offer_a
        winner_label = winner_offer["label"]
        other_label = other_offer["label"]
        if nom_a != nom_b:
            cheaper_nominal = offer_a if nom_a < nom_b else offer_b
            if cheaper_nominal is not winner_offer:
                diff_nom = (nom_a - nom_b).copy_abs().quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                summary += (f"Kağıt üstünde {cheaper_nominal['label']} {_v023_fmt_money(diff_nom)} TL ucuz; "
                            f"ancak vade/nakliye hesaba katıldığında {winner_label} bugünkü nakitte "
                            f"{_v023_fmt_money(winner_advantage)} TL daha avantajlı.")
            else:
                summary += (f"{winner_label} bugünkü nakit maliyetinde {_v023_fmt_money(winner_advantage)} TL daha avantajlı.")
        else:
            summary += (f"{winner_label} bugünkü nakit maliyetinde {_v023_fmt_money(winner_advantage)} TL daha avantajlı.")
    share_text = summary + "\n" + _base_url() + "/hesapla"
    logger.info("calc_event event=hesapla_submit")
    return {
        "monthly_cost_pct": _v023_rate_str(rate),
        "basis": "TRY_EXCL_VAT",
        "offer_a": {"label": offer_a["label"],
                    "payment_type": offer_a["payment_type"],
                    "payment_terms_days": offer_a["payment_terms_days"],
                    "payment_schedule": offer_a["payment_schedule"],
                    "payment_schedule_equal_split": offer_a["payment_schedule_equal_split"],
                    **calc_a},
        "offer_b": {"label": offer_b["label"],
                    "payment_type": offer_b["payment_type"],
                    "payment_terms_days": offer_b["payment_terms_days"],
                    "payment_schedule": offer_b["payment_schedule"],
                    "payment_schedule_equal_split": offer_b["payment_schedule_equal_split"],
                    **calc_b},
        "winner": winner,
        "nominal_diff_try": f"{nominal_diff:.2f}",
        "effective_diff_try": f"{effective_diff:.2f}",
        "winner_advantage_try": f"{winner_advantage:.2f}",
        "summary_text": summary,
        "whatsapp_share_url": "https://wa.me/?text=" + urllib.parse.quote(share_text),
    }


@app.get("/api/kobi/overview-stats")
def kobi_overview_stats(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    """KOBİ Genel Bakış KPI'ları; yalnızca mevcut tablolardan salt okunur özet."""
    rfqs = db.query(Rfq).filter(Rfq.sme_id == sme.id).all()
    rfq_ids = [r.id for r in rfqs]
    quotes = db.query(Quote).filter(Quote.rfq_id.in_(rfq_ids)).all() if rfq_ids else []
    links = db.query(MagicLink).filter(MagicLink.rfq_id.in_(rfq_ids)).all() if rfq_ids else []
    cutoff = utcnow() - timedelta(days=30)
    quotes_last_30 = sum(1 for q in quotes if q.created_at and q.created_at >= cutoff)
    invited_pairs = {(l.rfq_id, l.supplier_id) for l in links}
    quote_pairs = {(q.rfq_id, q.supplier_id) for q in quotes}
    respondents = len(invited_pairs & quote_pairs)
    response_rate = round(100.0 * respondents / len(invited_pairs), 1) if invited_pairs else 0.0
    award_rows = db.query(Award).join(Rfq, Award.rfq_id == Rfq.id).filter(
        Rfq.sme_id == sme.id).all()
    awards = len(award_rows)
    # Son Hareketler: gerçek iş olayları (talep, davet, hatırlatma, teklif,
    # onay) — bildirim kaydı boş olsa bile akış dolu görünür.
    rfq_by_id = {r.id: r for r in rfqs}
    activities = []
    for r in rfqs:
        if r.created_at:
            activities.append({"kind": "rfq", "title": "Yeni talep oluşturuldu",
                               "body": r.title, "created_at": r.created_at})
    for l in links:
        rfq = rfq_by_id.get(l.rfq_id)
        if not rfq or not l.supplier:
            continue
        if l.created_at:
            activities.append({"kind": "invite", "title": "Tedarikçi davet edildi",
                               "body": l.supplier.name + " · " + rfq.title,
                               "created_at": l.created_at})
        if l.last_reminded_at:
            activities.append({"kind": "remind", "title": "WhatsApp hatırlatması gönderildi",
                               "body": l.supplier.name + " · " + rfq.title,
                               "created_at": l.last_reminded_at})
    for q in quotes:
        rfq = rfq_by_id.get(q.rfq_id)
        if not rfq or not q.created_at:
            continue
        supplier_name = q.supplier.name if q.supplier else "Tedarikçi"
        if bool(q.entered_by_sme):
            title = "Manuel teklif girildi"
        else:
            title = "Teklif geldi"
        activities.append({"kind": "quote", "title": title,
                           "body": supplier_name + " · " + rfq.title,
                           "created_at": q.created_at})
    quote_by_id = {q.id: q for q in quotes}
    for a in award_rows:
        rfq = rfq_by_id.get(a.rfq_id)
        q = quote_by_id.get(a.quote_id)
        if rfq and a.awarded_at:
            activities.append({"kind": "award", "title": "Talep onaylandı",
                               "body": ((q.supplier.name if q and q.supplier else "Tedarikçi")
                                        + " · " + rfq.title),
                               "created_at": a.awarded_at})
    activities.sort(key=lambda x: x["created_at"], reverse=True)
    recent_activity = [
        {"id": str(i + 1), "kind": a["kind"], "title": a["title"], "body": a["body"],
         "link": "", "read": True,
         "created_at": a["created_at"].isoformat() if a["created_at"] else None}
        for i, a in enumerate(activities[:8])
    ]
    return {
        "active_rfqs": sum(
            1 for r in rfqs
            if r.status == "open" and (r.deadline is None or r.deadline > utcnow())
        ),
        "decision_pending": sum(1 for r in rfqs if r.status == "open" and any(q.rfq_id == r.id for q in quotes)),
        "quotes_total": len(quotes),
        "quotes_last_30_days": quotes_last_30,
        "awards": awards,
        "invitations": len(invited_pairs),
        "respondents": respondents,
        "response_rate": response_rate,
        "recent_activity": recent_activity,
    }


@app.post("/api/kobi/events")
def kobi_product_event(data: ProductEventIn,
                       sme: Sme = Depends(get_current_sme),
                       db: Session = Depends(get_db)):
    """İstemciden sınırlı ürün olayı: yalnızca ai_draft_applied / invite_sent."""
    name = (data.event_name or data.event or "").strip()
    if name not in ("ai_draft_applied", "invite_sent"):
        raise HTTPException(status_code=400, detail="Bu olay istemciden kaydedilemez")
    meta = data.meta if isinstance(data.meta, dict) else {}
    if name == "invite_sent" and meta.get("channel") != "whatsapp":
        raise HTTPException(status_code=400, detail="Geçersiz davet kanalı")
    ok = record_product_event(db, name, meta)
    if not ok:
        raise HTTPException(status_code=400, detail="Olay kaydedilemedi")
    return {"ok": True}


# ---------- v0.25.0 : çift taraflı AI (Hızlı RFQ + Hızlı Teklif) ----------
AI_USAGE_STATUSES = ("ok", "error", "invalid_output")


class AiRfqItemOut(BaseModel):
    product_name: str
    quantity: Optional[str] = None
    unit: Optional[str] = None
    confidence: str = "low"
    source_excerpt: Optional[str] = None
    unparsed_note: Optional[str] = None


class AiRfqDraftOut(BaseModel):
    title_suggestion: Optional[str] = None
    category_suggestion: Optional[str] = None
    deadline_suggestion_iso: Optional[str] = None
    items: List[AiRfqItemOut]
    warnings: List[str]
    remaining_daily_quota: int


class AiQuoteItemOut(BaseModel):
    rfq_item_id: int
    unit_price: Optional[str] = None
    is_unavailable: bool = False
    confidence: str
    matched_excerpt: Optional[str] = None
    unparsed_note: Optional[str] = None


class AiQuoteDraftOut(BaseModel):
    items: List[AiQuoteItemOut]
    payment_terms_days: Optional[int] = None
    payment_type: Optional[str] = None
    payment_schedule: Optional[List[dict]] = None
    delivery_days: Optional[int] = None
    shipping_included: Optional[bool] = None
    notes_suggestion: Optional[str] = None
    unmatched_lines: List[str]
    warnings: List[str]
    remaining_daily_quota: int


def _ai_detect_image(data: bytes):
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


AI_ALLOWED_AUDIO_MIMES = {
    "audio/webm", "audio/ogg", "audio/opus", "audio/mp4",
    "audio/m4a", "audio/x-m4a", "audio/mpeg", "audio/wav",
}


def _ai_detect_audio(data: bytes):
    """Ses dosyasının türünü yalnızca magic-byte üzerinden belirler."""
    if not data:
        return None
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "audio/mp4"
    if data[:3] == b"ID3":
        return "audio/mpeg"
    if len(data) >= 2 and data[0] == 0xFF and data[1] in (0xFB, 0xF3, 0xF2):
        return "audio/mpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    return None


def _ai_parse_form_input(raw_text, image, audio=None):
    text = (raw_text or "").strip()
    if len(text) > 4000:
        raise HTTPException(status_code=422, detail="Metin en fazla 4000 karakter olabilir.")
    data = b""
    mime = None
    if image is not None:
        try:
            size = getattr(image, "size", None)
            if size is not None and size > AI_MAX_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Görsel izin verilen boyuttan büyük.")
            data = image.file.read(AI_MAX_IMAGE_BYTES + 1)
        finally:
            try:
                image.file.seek(0)
            except Exception:
                pass
        if len(data) > AI_MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Görsel izin verilen boyuttan büyük.")
        mime = _ai_detect_image(data)
        if not mime:
            raise HTTPException(status_code=400, detail="Yalnızca gerçek JPEG, PNG veya WebP görselleri kabul edilir.")
    audio_data = b""
    audio_mime = None
    if audio is not None:
        declared_mime = (getattr(audio, "content_type", "") or "").split(";")[0].strip().lower()
        if declared_mime and declared_mime not in AI_ALLOWED_AUDIO_MIMES and declared_mime != "application/octet-stream":
            raise HTTPException(status_code=400, detail="Desteklenmeyen ses dosyası türü.")
        try:
            size = getattr(audio, "size", None)
            if size is not None and size > AI_MAX_AUDIO_BYTES:
                raise HTTPException(status_code=413, detail="Ses dosyası izin verilen boyuttan büyük.")
            audio_data = audio.file.read(AI_MAX_AUDIO_BYTES + 1)
        finally:
            try:
                audio.file.seek(0)
            except Exception:
                pass
        if len(audio_data) > AI_MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Ses dosyası izin verilen boyuttan büyük.")
        if not audio_data:
            raise HTTPException(status_code=400, detail="Ses dosyası boş olamaz.")
        audio_mime = _ai_detect_audio(audio_data)
        if not audio_mime:
            raise HTTPException(status_code=400, detail="Desteklenmeyen veya bozuk ses dosyası.")
    if not text and not data and not audio_data:
        raise HTTPException(status_code=422, detail="Metin, görsel veya ses kaydından en az biri gerekli.")
    if audio_data:
        input_type = "mixed" if (text or data) else "audio"
    else:
        input_type = "text_and_image" if (text and data) else ("image" if data else "text")
    return {
        "text": text, "image_bytes": data or None, "mime": mime,
        "audio_bytes": audio_data or None, "audio_mime": audio_mime,
        "input_type": input_type,
    }


def _ai_period_starts(now=None):
    now = now or utcnow()
    return (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            now.replace(hour=0, minute=0, second=0, microsecond=0))


def _ai_count(db, since, scope=None, sme_id=None, magic_link_id=None):
    q = db.query(AiUsageLog).filter(AiUsageLog.created_at >= since,
                                    AiUsageLog.status.in_(AI_USAGE_STATUSES))
    if scope:
        q = q.filter(AiUsageLog.scope == scope)
    if sme_id is not None:
        q = q.filter(AiUsageLog.sme_id == sme_id)
    if magic_link_id is not None:
        q = q.filter(AiUsageLog.magic_link_id == magic_link_id)
    return q.count()


def _ai_log(db, scope, provider, model, input_type, status, latency_ms,
            sme_id=None, magic_link_id=None, input_tokens=None, output_tokens=None):
    """Yalnızca kota/maliyet metadatası yazar; ham metin/görsel/fiyat yazmaz."""
    try:
        db.add(AiUsageLog(scope=scope, sme_id=sme_id, magic_link_id=magic_link_id,
                          provider=provider, model=model, input_type=input_type,
                          input_tokens=input_tokens, output_tokens=output_tokens,
                          status=status, latency_ms=int(latency_ms)))
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass


def _ai_clean_str(value, max_len=300):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    s = value.strip()
    return s[:max_len] if s else None


def _ai_int_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            d = to_decimal(value)
            if d != d.to_integral_value():
                return None
            return int(d)
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
    except Exception:
        return None
    return None


def _ai_confidence(value):
    s = str(value or "").strip().lower()
    return s if s in ("high", "medium", "low") else "low"


def _ai_iso_or_none(value):
    s = _ai_clean_str(value, 64)
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            # AI'ın saat dilimsiz takvim önerisi Türkiye yerel saati kabul edilir.
            dt = dt.replace(tzinfo=EUROPE_ISTANBUL)
        return dt.isoformat()
    except Exception:
        return None


def _ai_normalize_rfq(data: dict) -> dict:
    warnings = []
    raw_warnings = data.get("warnings")
    if isinstance(raw_warnings, list):
        for w in raw_warnings:
            s = _ai_clean_str(w, 300)
            if s and s not in warnings:
                warnings.append(s)
    title = _ai_clean_str(data.get("title_suggestion"), 200)
    raw_cat = _ai_clean_str(data.get("category_suggestion"), 100)
    category = None
    if raw_cat:
        if raw_cat in CATEGORY_LABELS.values():
            category = raw_cat
        elif raw_cat in CATEGORY_LABELS:
            category = CATEGORY_LABELS[raw_cat]
        else:
            warnings.append("Kategori önerisi tanınamadı; lütfen siz seçin.")
    deadline = _ai_iso_or_none(data.get("deadline_suggestion_iso"))
    if data.get("deadline_suggestion_iso") and not deadline:
        warnings.append("Son teklif tarihi önerisi okunamadı; lütfen siz seçin.")
    if not deadline and not any("Son teklif tarihi" in w for w in warnings):
        warnings.append("Son teklif tarihi metinde belirtilmedi, lütfen seçin.")
    items = []
    unparsed_notes = 0
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = []
        warnings.append("Ürün listesi AI yanıtından okunamadı; lütfen elle ekleyin.")
    for raw in raw_items[:100]:
        if not isinstance(raw, dict):
            warnings.append("Bir ürün satırı okunamadı ve atlandı.")
            continue
        name = _ai_clean_str(raw.get("product_name"), 200)
        if not name:
            warnings.append("Ürün adı bulunamayan satır atlandı.")
            continue
        qty_raw = raw.get("quantity")
        qty = None
        if qty_raw is not None and str(qty_raw).strip() != "":
            try:
                qd = to_decimal(qty_raw)
                if qd <= 0 or qd > MAX_AMOUNT:
                    raise ValueError("Miktar aralık dışı")
                qty = format(qd.normalize(), "f")
            except ValueError:
                warnings.append(f"{name}: miktar okunamadı; lütfen kontrol edin.")
        else:
            warnings.append(f"{name}: miktar belirtilmedi; lütfen kontrol edin.")
        unit = _ai_clean_str(raw.get("unit"), 32)
        unparsed_note = _ai_clean_str(raw.get("unparsed_note"), 240)
        if unparsed_note:
            unparsed_notes += 1
        items.append({
            "product_name": name,
            "quantity": qty,
            "unit": unit,
            "confidence": _ai_confidence(raw.get("confidence")),
            "source_excerpt": _ai_clean_str(raw.get("source_excerpt"), 240),
            "unparsed_note": unparsed_note,
        })
    if unparsed_notes:
        warnings.append("Bazı ifadeleri tam anlayamadım; satır altındaki notları kontrol edin.")
    if len(raw_items) > 100:
        warnings.append("AI yanıtındaki fazla ürün satırları kırpıldı; lütfen listeyi kontrol edin.")
    return {"title_suggestion": title, "category_suggestion": category,
            "deadline_suggestion_iso": deadline, "items": items, "warnings": warnings}


def _ai_normalize_quote(data: dict, rfq_items: list) -> dict:
    warnings = []
    raw_warnings = data.get("warnings")
    if isinstance(raw_warnings, list):
        for w in raw_warnings:
            s = _ai_clean_str(w, 300)
            if s and s not in warnings:
                warnings.append(s)
    allowed = {it.id: it for it in rfq_items}
    seen = set()
    out_items = []
    unparsed_notes = 0
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        raw_items = []
        warnings.append("Fiyat listesi AI yanıtından okunamadı; lütfen elle girin.")
    for raw in raw_items[:200]:
        if not isinstance(raw, dict):
            warnings.append("Bir fiyat satırı okunamadı ve atlandı.")
            continue
        rid = _ai_int_or_none(raw.get("rfq_item_id"))
        if rid is None or rid not in allowed:
            warnings.append("Bu talebe ait olmayan bir kalem AI çıktısından elendi.")
            continue
        if rid in seen:
            warnings.append("Mükerrer kalem satırı çıkarıldı.")
            continue
        seen.add(rid)
        price_raw = raw.get("unit_price")
        price = None
        unavailable_raw = raw.get("is_unavailable")
        unavailable = bool(unavailable_raw) if isinstance(unavailable_raw, bool) else (
            str(unavailable_raw or "").strip().lower() in ("true", "1", "evet", "yes"))
        if unavailable:
            price = None
        elif price_raw is not None and str(price_raw).strip() != "":
            try:
                pd = to_decimal(price_raw)
                if pd <= 0 or pd > MAX_AMOUNT:
                    raise ValueError("Fiyat aralık dışı")
                price = f"{pd.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
            except ValueError:
                warnings.append(f"{allowed[rid].product_name}: birim fiyat okunamadı; lütfen kontrol edin.")
        else:
            warnings.append(f"{allowed[rid].product_name}: birim fiyat bulunamadı; lütfen girin.")
        unparsed_note = _ai_clean_str(raw.get("unparsed_note"), 240)
        if unparsed_note:
            unparsed_notes += 1
        out_items.append({
            "rfq_item_id": rid, "unit_price": price,
            "is_unavailable": unavailable,
            "confidence": _ai_confidence(raw.get("confidence")),
            "matched_excerpt": _ai_clean_str(raw.get("matched_excerpt"), 240),
            "unparsed_note": unparsed_note,
        })
    if unparsed_notes:
        warnings.append("Bazı ifadeleri tam anlayamadım; satır altındaki notları kontrol edin.")
    def _terms(value):
        v = _ai_int_or_none(value)
        if v is None:
            return None, value is None
        if 0 <= v <= 365:
            return v, True
        return None, False
    pay, pay_ok = _terms(data.get("payment_terms_days"))
    deliv, deliv_ok = _terms(data.get("delivery_days"))
    if not pay_ok:
        warnings.append("Ödeme vadesi 0-365 gün aralığında değil; boş bırakıldı.")
    if not deliv_ok:
        warnings.append("Teslim süresi 0-365 gün aralığında değil; boş bırakıldı.")
    raw_ptype = data.get("payment_type")
    pay_type = (str(raw_ptype).strip().lower()
                if raw_ptype is not None else None)
    if pay_type not in PAYMENT_TYPES:
        if raw_ptype is not None and str(raw_ptype).strip():
            warnings.append("Ödeme tipi anlaşılamadı; boş bırakıldı.")
        pay_type = None
    pay_schedule = None
    raw_schedule = data.get("payment_schedule")
    if isinstance(raw_schedule, list):
        clean_rows = []
        for raw_row in raw_schedule[:60]:
            if not isinstance(raw_row, dict):
                warnings.append("Bir taksit satırı okunamadı ve atlandı.")
                continue
            days_value = _ai_int_or_none(raw_row.get("days"))
            if days_value is None or days_value < 0 or days_value > 365:
                warnings.append("Bir taksit günü anlaşılamadı ve atlandı.")
                continue
            amount_value = None
            pct_value = None
            raw_amount = raw_row.get("amount_try")
            if raw_amount is not None and str(raw_amount).strip() != "":
                try:
                    ad = to_decimal(raw_amount)
                    if ad <= 0 or ad > MAX_AMOUNT:
                        raise ValueError("Taksit tutarı aralık dışı")
                    amount_value = f"{ad.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
                except ValueError:
                    warnings.append("Bir taksit tutarı okunamadı; lütfen kontrol edin.")
            raw_pct = raw_row.get("percent")
            if raw_pct is not None and str(raw_pct).strip() != "":
                try:
                    pd = to_decimal(str(raw_pct).replace("%", "").strip())
                    if pd <= 0 or pd > 100:
                        raise ValueError("Taksit yüzdesi aralık dışı")
                    pct_value = f"{pd.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
                except ValueError:
                    warnings.append("Bir taksit yüzdesi okunamadı; lütfen kontrol edin.")
            if amount_value and pct_value:
                warnings.append("Bir taksit satırında hem tutar hem yüzde vardı; yalnızca gün korundu.")
                amount_value = None
                pct_value = None
            clean_rows.append({"days": days_value, "amount_try": amount_value,
                               "percent": pct_value})
        if clean_rows:
            pay_schedule = clean_rows
    elif raw_schedule is not None:
        warnings.append("Parçalı ödeme planı okunamadı; lütfen kontrol edin.")
    if pay_type == "installment":
        if not pay_schedule or len(pay_schedule) < 2:
            warnings.append("Parçalı ödeme günleri tam okunamadı; lütfen kontrol edin.")
            pay_type = "single_term" if pay is not None else None
            pay_schedule = None
        else:
            pay = max(row["days"] for row in pay_schedule)
    elif pay_type == "cash":
        pay = 0
        pay_schedule = None
    elif pay_type == "single_term":
        pay_schedule = None
    else:
        if pay_schedule and len(pay_schedule) >= 2:
            pay_type = "installment"
            pay = max(row["days"] for row in pay_schedule)
        elif pay is not None:
            pay_type = "cash" if pay == 0 else "single_term"
            pay_schedule = None
        else:
            pay_schedule = None
    ship_raw = data.get("shipping_included")
    ship = ship_raw if isinstance(ship_raw, bool) else None
    if ship_raw is not None and not isinstance(ship_raw, bool):
        warnings.append("Nakliye dahil bilgisi anlaşılamadı; boş bırakıldı.")
    unmatched = []
    if isinstance(data.get("unmatched_lines"), list):
        for line in data["unmatched_lines"][:100]:
            s = _ai_clean_str(line, 240)
            if s:
                unmatched.append(s)
    if not any("kontrol" in w.lower() for w in warnings):
        warnings.append("Lütfen tüm fiyatları göndermeden önce kontrol edin.")
    if not out_items and allowed and not any("eşleştirilemedi" in w.lower() for w in warnings):
        warnings.append("Hiçbir fiyat kalemle eşleştirilemedi; lütfen elle girin.")
    return {"items": out_items, "payment_terms_days": pay,
            "payment_type": pay_type, "payment_schedule": pay_schedule,
            "delivery_days": deliv,
            "shipping_included": ship, "notes_suggestion": _ai_clean_str(data.get("notes_suggestion"), 2000),
            "unmatched_lines": unmatched, "warnings": warnings}


def _ai_quota_exceeded(monthly_count, daily_count, monthly_limit, daily_limit):
    return monthly_count >= monthly_limit or daily_count >= daily_limit


@app.post("/api/ai/draft-rfq", response_model=AiRfqDraftOut)
def ai_draft_rfq(raw_text: Optional[str] = Form(None), image: Optional[UploadFile] = File(None),
                 audio: Optional[UploadFile] = File(None),
                 sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    if not _ai_runtime_enabled():
        raise HTTPException(status_code=503, detail="Yapay zekâ şu anda kullanılamıyor. Lütfen sonra tekrar deneyin.")
    parsed = _ai_parse_form_input(raw_text, image, audio)
    try:
        provider = make_provider(AI_PROVIDER, AI_API_KEY, AI_MODEL, AI_TIMEOUT_SECONDS)
    except Exception:
        raise HTTPException(status_code=503, detail="Yapay zekâ şu anda kullanılamıyor. Lütfen sonra tekrar deneyin.")
    now = utcnow()
    month_start, day_start = _ai_period_starts(now)
    monthly = _ai_count(db, month_start)
    daily = _ai_count(db, day_start, scope="rfq_draft", sme_id=sme.id)
    if _ai_quota_exceeded(monthly, daily, AI_MONTHLY_CALL_LIMIT, AI_DAILY_LIMIT_PER_SME):
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"],
                "quota_exceeded", 0, sme_id=sme.id)
        raise HTTPException(status_code=429, detail="Bugünkü yapay zekâ hakkınız doldu. Lütfen daha sonra tekrar deneyin.")
    started = time.monotonic()
    try:
        data = provider.extract_rfq_draft(
            parsed["text"], parsed["image_bytes"], parsed["mime"], CATEGORY_OPTIONS,
            audio_bytes=parsed["audio_bytes"], audio_mime=parsed["audio_mime"])
    except AIProviderTimeout:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "error", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâ biraz uzun sürdü; lütfen biraz sonra tekrar deneyin.")
    except AIInvalidJSON:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "error", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    except AIInvalidOutput:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "invalid_output", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    except AIExtractorError:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "error", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâya şu anda ulaşamadık. Lütfen biraz sonra tekrar deneyin.")
    except Exception:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "error", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâya şu anda ulaşamadık. Lütfen biraz sonra tekrar deneyin.")
    latency = int((time.monotonic() - started) * 1000)
    if not isinstance(data, dict):
        _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "invalid_output", latency, sme_id=sme.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    relative_deadline = resolve_relative_deadline(parsed["text"])
    if relative_deadline:
        # Göreli tarih AI'dan değil, Europe/Istanbul bugününe göre burada hesaplanır.
        data["deadline_suggestion_iso"] = datetime(
            relative_deadline.year, relative_deadline.month, relative_deadline.day,
            23, 59, tzinfo=EUROPE_ISTANBUL).isoformat()
    norm = _ai_normalize_rfq(data)
    usage = getattr(provider, "last_usage", None) or {}
    remaining = max(0, AI_DAILY_LIMIT_PER_SME - (daily + 1))
    _ai_log(db, "rfq_draft", provider.name, provider.model, parsed["input_type"], "ok", latency,
            sme_id=sme.id, input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))
    return AiRfqDraftOut(remaining_daily_quota=remaining, **norm)


@app.post("/api/public/magic/{token}/ai-draft-quote", response_model=AiQuoteDraftOut)
def ai_draft_quote(token: str, raw_text: Optional[str] = Form(None), image: Optional[UploadFile] = File(None),
                   audio: Optional[UploadFile] = File(None),
                   db: Session = Depends(get_db)):
    if not _ai_runtime_enabled():
        raise HTTPException(status_code=503, detail="Yapay zekâ şu anda kullanılamıyor. Lütfen sonra tekrar deneyin.")
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.expires_at < utcnow():
        raise HTTPException(status_code=403, detail="Bu bağlantının süresi dolmuş.")
    if link.supplier is not None and link.supplier.is_active is False:
        raise HTTPException(status_code=403, detail="Bu tedarikçi hesabı geçici olarak pasife alındı.")
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    if rfq.status != "open" or (rfq.deadline and rfq.deadline < utcnow()):
        raise HTTPException(status_code=409, detail="Bu talep kapandığı için AI taslağı oluşturulamaz.")
    parsed = _ai_parse_form_input(raw_text, image, audio)
    try:
        provider = make_provider(AI_PROVIDER, AI_API_KEY, AI_MODEL, AI_TIMEOUT_SECONDS)
    except Exception:
        raise HTTPException(status_code=503, detail="Yapay zekâ şu anda kullanılamıyor. Lütfen sonra tekrar deneyin.")
    now = utcnow()
    month_start, day_start = _ai_period_starts(now)
    monthly = _ai_count(db, month_start)
    daily = _ai_count(db, day_start, scope="quote_draft", magic_link_id=link.id)
    if _ai_quota_exceeded(monthly, daily, AI_MONTHLY_CALL_LIMIT, AI_DAILY_LIMIT_PER_MAGIC_LINK):
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"],
                "quota_exceeded", 0, sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=429, detail="Bugünkü yapay zekâ hakkınız doldu. Lütfen daha sonra tekrar deneyin.")
    rfq_items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    safe_items = [{"id": it.id, "product_name": it.product_name, "quantity": it.quantity, "unit": it.unit}
                  for it in rfq_items]
    started = time.monotonic()
    try:
        data = provider.extract_quote_draft(
            parsed["text"], parsed["image_bytes"], parsed["mime"], safe_items,
            audio_bytes=parsed["audio_bytes"], audio_mime=parsed["audio_mime"])
    except AIProviderTimeout:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "error", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâ biraz uzun sürdü; lütfen biraz sonra tekrar deneyin.")
    except AIInvalidJSON:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "error", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    except AIInvalidOutput:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "invalid_output", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    except AIExtractorError:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "error", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâya şu anda ulaşamadık. Lütfen biraz sonra tekrar deneyin.")
    except Exception:
        latency = int((time.monotonic() - started) * 1000)
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "error", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâya şu anda ulaşamadık. Lütfen biraz sonra tekrar deneyin.")
    latency = int((time.monotonic() - started) * 1000)
    if not isinstance(data, dict):
        _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "invalid_output", latency,
                sme_id=rfq.sme_id, magic_link_id=link.id)
        raise HTTPException(status_code=502, detail="Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.")
    norm = _ai_normalize_quote(data, rfq_items)
    usage = getattr(provider, "last_usage", None) or {}
    remaining = max(0, AI_DAILY_LIMIT_PER_MAGIC_LINK - (daily + 1))
    _ai_log(db, "quote_draft", provider.name, provider.model, parsed["input_type"], "ok", latency,
            sme_id=rfq.sme_id, magic_link_id=link.id,
            input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))
    return AiQuoteDraftOut(remaining_daily_quota=remaining, **norm)


@app.get("/hesapla", response_class=HTMLResponse)
def hesapla_page():
    logger.info("calc_event event=hesapla_view")
    return HESAPLA_HTML


class CalcEventIn(BaseModel):
    event: str


@app.post("/api/public/calc-event")
def public_calc_event(data: CalcEventIn):
    """PII'siz hafif ölçüm: yalnızca whitelist'teki anonim olay adı loglanır."""
    if data.event not in ("hesapla_view", "hesapla_submit", "hesapla_cta_click"):
        raise HTTPException(status_code=400, detail="Geçersiz olay")
    logger.info("calc_event event=%s", data.event)
    return {"ok": True}


# ---------- v0.23.0-R1+ : Aşama 2 (salt okunur, sıfır migration) ----------
V023_EXCLUSION_LABELS = {
    "rejected": "Reddedildi",
    "expired": "Süresi Doldu",
    "incomplete": "Eksik Kalemli",
    "duplicate_item": "Mükerrer Ürün Satırı",
    "invalid_value": "Geçersiz Fiyat/Miktar",
    "invalid_terms": "Geçersiz Vade",
    "shipping_excluded": "Nakliye Hariç — Sıralamaya Dahil Edilmedi",
    "buyer_pickup": "Alıcı teslim alır",
    "shipping_unknown": "Nakliye bilgisi eksik",
    "unavailable": "Ürün Yok",
}


def _v023_require_rfq(db: Session, rfq_id: int, sme: Sme) -> Rfq:
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    return rfq


def _v023_eval_quote(db: Session, quote: Quote, rfq_item_ids: set,
                     items_by_id: dict, rejected_ids: set, rate: Decimal) -> dict:
    qis = db.query(QuoteItem).filter(QuoteItem.quote_id == quote.id).all()
    priced_ids = []
    unavailable_ids = []
    for qi in qis:
        if bool(getattr(qi, "is_unavailable", False)):
            unavailable_ids.append(qi.rfq_item_id)
        else:
            priced_ids.append(qi.rfq_item_id)
    priced_set = set(priced_ids)
    unavailable_set = set(unavailable_ids)
    duplicate_item = len(qis) != len({qi.rfq_item_id for qi in qis})
    missing_item_ids = sorted(rfq_item_ids - (priced_set | unavailable_set))
    extra_item_ids = sorted((priced_set | unavailable_set) - rfq_item_ids)
    is_complete = priced_set == rfq_item_ids
    has_unavailable = bool(unavailable_set)
    rejected = quote.id in rejected_ids
    expired = bool(quote.valid_until and quote.valid_until < utcnow())
    reasons = []
    if rejected:
        reasons.append("rejected")
    if expired:
        reasons.append("expired")
    if not is_complete:
        reasons.append("incomplete")
    if duplicate_item:
        reasons.append("duplicate_item")
    if has_unavailable:
        reasons.append("unavailable")

    values_valid = True
    total = Decimal("0")
    for qi in qis:
        if bool(getattr(qi, "is_unavailable", False)):
            continue
        item = items_by_id.get(qi.rfq_item_id)
        try:
            price = to_decimal(qi.unit_price)
            if item is None:
                raise ValueError("Ürün satırı bulunamadı")
            quantity = to_decimal(item.quantity)
            if price <= 0 or quantity <= 0:
                raise ValueError("Fiyat veya miktar sıfır/negatif")
        except ValueError:
            values_valid = False
            break
        total += price * quantity
    if total > MAX_AMOUNT:
        values_valid = False
    if not values_valid:
        reasons.append("invalid_value")

    ptype = str(getattr(quote, "payment_type", None) or "single_term").strip().lower()
    terms = quote.payment_terms_days
    payment_schedule = None
    if ptype == "cash":
        terms = 0
        terms_valid = True
    elif ptype == "installment":
        terms_valid = True
        try:
            payment_schedule = _v0262_parse_schedule_json(
                getattr(quote, "payment_schedule_json", None))
        except ValueError:
            payment_schedule = None
        if not payment_schedule:
            terms_valid = False
    elif ptype == "single_term":
        terms_valid = (isinstance(terms, int) and not isinstance(terms, bool)
                       and 0 <= terms <= 365)
    else:
        terms_valid = False
    if not terms_valid:
        reasons.append("invalid_terms")
    raw_shipping_type = getattr(quote, "shipping_type", None)
    if raw_shipping_type in ("included", "excluded_priced", "buyer_pickup"):
        shipping_type = raw_shipping_type
    else:
        shipping_type = "unknown"
    shipping_cost = Decimal("0.00")
    shipping_cost_valid = True
    try:
        shipping_cost = to_decimal(
            getattr(quote, "shipping_cost_try", None) or "0").quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
        if shipping_cost < 0 or shipping_cost > MAX_AMOUNT:
            raise ValueError("Nakliye tutarı aralık dışı")
    except ValueError:
        shipping_cost = Decimal("0.00")
        shipping_cost_valid = False
    shipping_eligible = shipping_type in ("included", "excluded_priced") and shipping_cost_valid
    if shipping_type == "excluded_priced" and shipping_cost <= 0:
        shipping_eligible = False
        shipping_cost_valid = False
    if shipping_type == "buyer_pickup":
        reasons.append("shipping_excluded")
        reasons.append("buyer_pickup")
    elif shipping_type == "unknown":
        reasons.append("shipping_unknown")
    elif not shipping_eligible:
        reasons.append("shipping_unknown")
    shipping_excluded = not shipping_eligible

    nominal_try = effective_cost_try = cash_advantage_try = None
    payment_schedule_out = None
    payment_equal_split = False
    if values_valid and is_complete and not duplicate_item and terms_valid:
        try:
            calc = calculate_effective_cost_for_payment(
                total, terms, rate, payment_type=ptype,
                payment_schedule=payment_schedule)
            base_nominal = to_decimal(calc["nominal_try"])
            base_effective = to_decimal(calc["effective_cost_try"])
            if shipping_type == "excluded_priced" and shipping_eligible:
                nominal_val = base_nominal + shipping_cost
                effective_val = base_effective + shipping_cost
                advantage_val = nominal_val - effective_val
            else:
                nominal_val = base_nominal
                effective_val = base_effective
                advantage_val = to_decimal(calc["cash_advantage_try"])
            nominal_try = f"{nominal_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
            effective_cost_try = f"{effective_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
            cash_advantage_try = f"{advantage_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
            if ptype == "installment":
                payment_schedule_out = calc.get("payment_schedule")
                payment_equal_split = bool(calc.get("payment_schedule_equal_split")) or \
                    payment_schedule_is_equal_split(total, payment_schedule_out)
                terms = calc.get("payment_terms_days", terms)
        except ValueError:
            terms_valid = False
            if "invalid_terms" not in reasons:
                reasons.append("invalid_terms")

    eligible = (not rejected and not expired and is_complete and not duplicate_item
                and values_valid and terms_valid and not shipping_excluded)
    supplier_name = quote.supplier.name if quote.supplier else "Tedarikçi"
    unavailable_names = [items_by_id[i].product_name for i in sorted(unavailable_set)
                         if i in items_by_id]
    unavailable_label = None
    if has_unavailable:
        if unavailable_names:
            unavailable_label = f"{len(unavailable_names)} ürün eksik: " + ", ".join(unavailable_names)
        else:
            unavailable_label = "Ürün eksik"
    exclusion_parts = []
    for r in reasons:
        if r in ("shipping_excluded", "buyer_pickup", "shipping_unknown"):
            continue
        if r == "incomplete" and has_unavailable and not missing_item_ids:
            continue
        if r == "unavailable":
            exclusion_parts.append(unavailable_label or "Ürün eksik")
            continue
        exclusion_parts.append(V023_EXCLUSION_LABELS.get(r, r))
    if shipping_type == "buyer_pickup":
        exclusion_parts.append("Alıcı teslim alır — nakliye alıcıya ait, karşılaştırmaya dahil edilmedi")
    elif shipping_type == "unknown" or not shipping_eligible:
        exclusion_parts.append("Nakliye bilgisi eksik")
    exclusion_label = " · ".join(exclusion_parts)
    if shipping_type == "included":
        shipping_label = "Nakliye dahil"
    elif shipping_type == "excluded_priced":
        shipping_label = ("Nakliye hariç + " + _v023_fmt_money(shipping_cost)
                          + " TL · Nakliye peşin sayıldı") if shipping_eligible else "Nakliye bilgisi eksik"
    elif shipping_type == "buyer_pickup":
        shipping_label = "Alıcı teslim alır"
    else:
        shipping_label = "Nakliye bilgisi eksik"
    return {
        "quote_id": quote.id,
        "supplier_id": quote.supplier_id,
        "supplier_name": supplier_name,
        "entered_by_sme": bool(getattr(quote, "entered_by_sme", False)),
        "entry_channel": getattr(quote, "entry_channel", "magic_link") or "magic_link",
        "entry_note": getattr(quote, "entry_note", "") or "",
        "entry_label": _manual_entry_label(quote),
        "payment_terms_days": terms,
        "payment_type": ptype,
        "payment_schedule": payment_schedule_out,
        "payment_schedule_equal_split": payment_equal_split,
        "payment_label": _v0262_payment_label(ptype, terms, payment_schedule_out),
        "delivery_days": quote.delivery_days,
        "shipping_included": bool(quote.shipping_included),
        "shipping_type": shipping_type,
        "shipping_cost_try": (f"{shipping_cost:.2f}" if getattr(
            quote, "shipping_cost_try", None) is not None else None),
        "shipping_label": shipping_label,
        "shipping_prepaid": bool(shipping_type == "excluded_priced" and shipping_eligible),
        "shipping_note": "Nakliye peşin sayıldı" if (
            shipping_type == "excluded_priced" and shipping_eligible) else "",
        "nominal_try": nominal_try,
        "effective_cost_try": effective_cost_try,
        "cash_advantage_try": cash_advantage_try,
        "is_complete": is_complete,
        "has_unavailable": has_unavailable,
        "unavailable_item_ids": sorted(unavailable_set),
        "unavailable_items": unavailable_names,
        "missing_item_ids": missing_item_ids,
        "extra_item_ids": extra_item_ids,
        "duplicate_item": duplicate_item,
        "expired": expired,
        "rejected": rejected,
        "invalid_terms": not terms_valid,
        "shipping_excluded": shipping_excluded,
        "eligible": eligible,
        "exclusion_reasons": reasons,
        "exclusion_label": exclusion_label,
    }


def _v023_evaluate_rfq_quotes(db: Session, rfq: Rfq, rate: Decimal) -> list:
    items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    items_by_id = {it.id: it for it in items}
    rfq_item_ids = set(items_by_id.keys())
    rejected_ids = {row[0] for row in db.query(QuoteRejection.quote_id).filter(
        QuoteRejection.rfq_id == rfq.id).all()}
    quotes = db.query(Quote).filter(Quote.rfq_id == rfq.id).order_by(Quote.id.asc()).all()
    return [_v023_eval_quote(db, q, rfq_item_ids, items_by_id, rejected_ids, rate)
            for q in quotes]


def _v023_quote_short(e: dict) -> dict:
    return {
        "quote_id": e["quote_id"],
        "supplier_id": e["supplier_id"],
        "supplier_name": e["supplier_name"],
        "entered_by_sme": bool(e.get("entered_by_sme", False)),
        "entry_channel": e.get("entry_channel", "magic_link"),
        "entry_note": e.get("entry_note", ""),
        "entry_label": e.get("entry_label", ""),
        "payment_terms_days": e["payment_terms_days"],
        "payment_type": e.get("payment_type", "single_term"),
        "payment_schedule": e.get("payment_schedule"),
        "payment_schedule_equal_split": bool(e.get("payment_schedule_equal_split")),
        "payment_label": e.get("payment_label", ""),
        "delivery_days": e["delivery_days"],
        "shipping_included": e["shipping_included"],
        "shipping_type": e.get("shipping_type", "unknown"),
        "shipping_cost_try": e.get("shipping_cost_try"),
        "shipping_label": e.get("shipping_label", ""),
        "shipping_note": e.get("shipping_note", ""),
        "shipping_prepaid": bool(e.get("shipping_prepaid")),
        "has_unavailable": bool(e.get("has_unavailable")),
        "unavailable_items": e.get("unavailable_items", []),
        "nominal_try": e["nominal_try"],
        "effective_cost_try": e["effective_cost_try"],
        "cash_advantage_try": e["cash_advantage_try"],
    }


def _v023_terms_text(days) -> str:
    if days == 0:
        return "Peşin"
    return f"{days} gün vade"


def _v0260_negotiation_hint(entry: dict, best: Optional[dict], rank: int, rate: Decimal):
    """Uygun teklif için deterministik, kısa ve tedarikçi adı içermeyen pazarlık cümlesi."""
    try:
        terms = entry.get("payment_terms_days")
        effective = to_decimal(entry.get("effective_cost_try"))
        nominal = to_decimal(entry.get("nominal_try"))
    except (ValueError, TypeError):
        return None
    if effective <= 0 or nominal <= 0:
        return None

    # Durum A: 1. sıra, vadeli (>=30 gün)
    if rank == 1 and isinstance(terms, int) and terms >= 30:
        raw = effective * Decimal("0.99")
        target = (raw / Decimal("100")).to_integral_value(rounding=ROUND_DOWN) * Decimal("100")
        if effective - target < Decimal("100"):
            target = effective - Decimal("100")
        if target <= 0:
            return None
        target = target.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        extra = effective - target
        if extra <= 0:
            return None
        return {
            "type": "cash_offer",
            "target_cash_try": f"{target:.2f}",
            "extra_saving_try": f"{extra:.2f}",
            "text": (
                f"Elinizde nakit varsa bu tedarikçiye {_v023_fmt_money(target)} TL peşin önerin; "
                f"mevcut vadeli teklifinden {_v023_fmt_money(extra)} TL daha avantajlı olur."
            ),
        }

    # Durum B: 1. sıra, peşin (0 gün)
    if rank == 1 and isinstance(terms, int) and terms == 0:
        r = rate / Decimal("100")
        raw = nominal * (Decimal("1") + r * Decimal("1.25"))
        target_60d = (raw / Decimal("100")).to_integral_value(
            rounding=ROUND_HALF_UP) * Decimal("100")
        if target_60d <= 0:
            return None
        try:
            calc = calculate_effective_cost(target_60d, 60, rate)
        except ValueError:
            return None
        target_60d_cash = to_decimal(calc["effective_cost_try"])
        if target_60d_cash >= nominal:
            return None
        advantage = nominal - target_60d_cash
        target_60d = target_60d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return {
            "type": "term_offer",
            "target_60d_try": f"{target_60d:.2f}",
            "target_60d_cash_try": f"{target_60d_cash:.2f}",
            "advantage_try": f"{advantage:.2f}",
            "text": (
                f"60 gün vade isterseniz {_v023_fmt_money(target_60d)} TL'ye kadar çıkabilirsiniz; "
                f"bugünkü parayla {_v023_fmt_money(target_60d_cash)} TL'ye gelir "
                f"({_v023_fmt_money(advantage)} TL avantaj)."
            ),
        }

    # Durum C: 2. veya sonraki sıra; en iyi teklifin adı/tutarı metne girmez.
    if rank > 1 and best is not None:
        try:
            best_effective = to_decimal(best.get("effective_cost_try"))
        except (ValueError, TypeError):
            return None
        if best_effective <= 0:
            return None
        diff = effective - best_effective
        if diff <= 0:
            return None
        pct = (diff / effective * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP)
        pct_text = f"{pct:.1f}".replace(".", ",")
        return {
            "type": "discount_or_term",
            "diff_try": f"{diff:.2f}",
            "discount_pct": f"{pct:.1f}",
            "text": (
                f"Bu tedarikçiyle çalışmak isterseniz yaklaşık %{pct_text} indirim "
                f"({_v023_fmt_money(diff)} TL) veya ek vade isterseniz en avantajlı teklifle başa başa gelir."
            ),
        }
    return None


@app.get("/api/rfqs/{rfq_id}/cash-comparison")
def cash_comparison(rfq_id: int, monthly_cost_pct: str = "4.00",
                    silent: int = 0,
                    sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rate = _v023_rate(monthly_cost_pct)
    rfq = _v023_require_rfq(db, rfq_id, sme)
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    award_quote_id = award.quote_id if award else None
    evals = _v023_evaluate_rfq_quotes(db, rfq, rate)
    eligible = [e for e in evals if e["eligible"]]
    eligible.sort(key=lambda e: (to_decimal(e["effective_cost_try"]),
                                 to_decimal(e["nominal_try"]), e["quote_id"]))
    ranked = []
    best_eligible = eligible[0] if eligible else None
    for idx, e in enumerate(eligible, start=1):
        row = _v023_quote_short(e)
        row["rank"] = idx
        row["is_awarded"] = (e["quote_id"] == award_quote_id)
        row["negotiation_hint"] = _v0260_negotiation_hint(e, best_eligible, idx, rate)
        ranked.append(row)
    excluded = []
    for e in sorted([x for x in evals if not x["eligible"]], key=lambda x: x["quote_id"]):
        row = {
            "quote_id": e["quote_id"],
            "supplier_id": e["supplier_id"],
            "supplier_name": e["supplier_name"],
            "entered_by_sme": bool(e.get("entered_by_sme", False)),
            "entry_channel": e.get("entry_channel", "magic_link"),
            "entry_label": e.get("entry_label", ""),
            "payment_terms_days": e["payment_terms_days"],
            "payment_type": e.get("payment_type", "single_term"),
            "payment_schedule": e.get("payment_schedule"),
            "payment_label": e.get("payment_label", ""),
            "delivery_days": e["delivery_days"],
            "shipping_included": e["shipping_included"],
            "shipping_type": e.get("shipping_type", "unknown"),
            "shipping_cost_try": e.get("shipping_cost_try"),
            "shipping_label": e.get("shipping_label", ""),
            "shipping_note": e.get("shipping_note", ""),
            "has_unavailable": bool(e.get("has_unavailable")),
            "unavailable_items": e.get("unavailable_items", []),
            "is_complete": e["is_complete"],
            "missing_item_ids": e["missing_item_ids"],
            "expired": e["expired"],
            "rejected": e["rejected"],
            "nominal_try": e["nominal_try"],
            "effective_cost_try": e["effective_cost_try"],
            "exclusion_reasons": e["exclusion_reasons"],
            "exclusion_label": e["exclusion_label"],
            "is_awarded": (e["quote_id"] == award_quote_id),
            "negotiation_hint": None,
        }
        excluded.append(row)
    if not silent:
        quote_count = db.query(Quote).filter(Quote.rfq_id == rfq.id).count()
        record_product_event(db, "cash_view_opened", {"quote_count": quote_count})
    return {
        "rfq_id": rfq.id,
        "monthly_cost_pct": _v023_rate_str(rate),
        "basis": "TRY_EXCL_VAT",
        "eligible_count": len(eligible),
        "ranked_quotes": ranked,
        "excluded_quotes": excluded,
    }


SAVINGS_PERIOD_LABELS = {"month": "bu ay", "3m": "son 3 ayda", "all": "toplamda"}


def _v0260_savings_share_text(label: str, award_count: int, term: Decimal,
                              vs_runner_up: Decimal, net: Decimal) -> str:
    """WhatsApp'a kopyalanabilir, şişirme yapmayan 3 satırlık dönem özeti."""
    def signed(value: Decimal) -> str:
        if value > 0:
            return "+" + _v023_fmt_money(value)
        if value < 0:
            return "-" + _v023_fmt_money(-value)
        return "+0,00"

    lines = ["TeklifOfisi — " + label]
    if award_count == 0:
        lines.append("Henüz onaylanmış alım yok.")
    else:
        label_net = "Net kazanç" if net > 0 else "Net fark"
        lines.append(
            f"{award_count} alım onayladınız · {label_net}: {_v023_fmt_money(net)} TL"
        )
    lines.append(
        f"Vade avantajı: +{_v023_fmt_money(term)} TL · "
        f"Alternatife göre net fark: {signed(vs_runner_up)} TL"
    )
    return "\n".join(lines)


def _v0260_savings_summary(db: Session, sme: Sme, rate: Decimal, period: str) -> dict:
    now = utcnow()
    if period == "month":
        cutoff = _istanbul_month_start_utc_naive()
    elif period == "3m":
        cutoff = now - timedelta(days=90)
    else:
        cutoff = None

    awards = db.query(Award).join(Rfq, Award.rfq_id == Rfq.id).filter(
        Rfq.sme_id == sme.id).all()
    if cutoff is not None:
        awards = [a for a in awards
                  if a.awarded_at is not None and a.awarded_at >= cutoff]

    rfq_ids = {a.rfq_id for a in awards}
    rfqs = db.query(Rfq).filter(Rfq.id.in_(rfq_ids)).all() if rfq_ids else []
    rfq_by_id = {r.id: r for r in rfqs}
    term_total = Decimal("0")
    vs_total = Decimal("0")
    net_total = Decimal("0")
    comparable_count = 0
    excluded_count = 0

    for award in awards:
        rfq = rfq_by_id.get(award.rfq_id)
        if not rfq:
            excluded_count += 1
            continue
        evals = _v023_evaluate_rfq_quotes(db, rfq, rate)
        awarded = next((e for e in evals if e["quote_id"] == award.quote_id), None)
        if not awarded or not awarded["eligible"]:
            excluded_count += 1
            continue
        comparable_count += 1
        nominal = to_decimal(awarded["nominal_try"])
        effective = to_decimal(awarded["effective_cost_try"])
        term_advantage = max(Decimal("0"), nominal - effective)
        term_total += term_advantage
        alternatives = [e for e in evals
                        if e["eligible"] and e["quote_id"] != awarded["quote_id"]]
        if alternatives:
            nearest = min(alternatives, key=lambda e: (
                to_decimal(e["effective_cost_try"]), e["quote_id"]))
            vs_contribution = to_decimal(nearest["effective_cost_try"]) - effective
            vs_total += vs_contribution
            # Çift sayımı engelle: 2+ uygun teklifte vade farkı
            # vs_runner_up'ın içinde zaten vardır; net'e tekrar eklenmez.
            net_total += vs_contribution
        else:
            # Tek uygun teklifte karşılaştırılacak alternatif yoktur;
            # net katkı vade avantajıdır.
            net_total += term_advantage

    term_q = term_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    vs_q = vs_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    net_q = net_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    label = SAVINGS_PERIOD_LABELS[period]
    share_text = _v0260_savings_share_text(
        label, len(awards), term_q, vs_q, net_q)
    return {
        "period": period,
        "period_label": label,
        "period_start": _iso_z(cutoff),
        "period_end": _iso_z(now),
        "monthly_cost_pct": _v023_rate_str(rate),
        "basis": "TRY_EXCL_VAT",
        "award_count": len(awards),
        "comparable_award_count": comparable_count,
        "excluded_non_comparable_count": excluded_count,
        "term_advantage_try": f"{term_q:.2f}",
        "vs_runner_up_try": f"{vs_q:.2f}",
        "net_advantage_try": f"{net_q:.2f}",
        "headline_total_try": f"{net_q:.2f}",
        "share_text": share_text,
        "whatsapp_share_url": "https://wa.me/?text=" + urllib.parse.quote(share_text),
    }


@app.get("/api/kobi/savings-summary")
def kobi_savings_summary(period: str = "month", monthly_cost_pct: str = "4.00",
                         sme: Sme = Depends(get_current_sme),
                         db: Session = Depends(get_db)):
    """Onaylı alımlardan dönem bazlı, şeffaf ve şişirilmemiş kazanç özeti."""
    if period not in SAVINGS_PERIOD_LABELS:
        raise HTTPException(status_code=422,
                            detail="Dönem month, 3m veya all olmalıdır")
    rate = _v023_rate(monthly_cost_pct)
    return _v0260_savings_summary(db, sme, rate, period)


@app.get("/api/rfqs/{rfq_id}/patron-summary")
def patron_summary(rfq_id: int, monthly_cost_pct: str = "4.00",
                   sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rate = _v023_rate(monthly_cost_pct)
    rfq = _v023_require_rfq(db, rfq_id, sme)
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    award_quote_id = award.quote_id if award else None
    evals = _v023_evaluate_rfq_quotes(db, rfq, rate)
    eligible = [e for e in evals if e["eligible"]]
    mode = "post_award" if award else "pre_award"
    awarded = next((e for e in evals if e["quote_id"] == award_quote_id), None) if award else None
    comparable = bool(mode == "post_award" and awarded and awarded["eligible"])
    best = min(eligible, key=lambda e: (to_decimal(e["effective_cost_try"]), e["quote_id"])) if eligible else None
    max_nominal = max(eligible, key=lambda e: (to_decimal(e["nominal_try"]), -e["quote_id"])) if eligible else None
    max_effective = max(eligible, key=lambda e: (to_decimal(e["effective_cost_try"]), -e["quote_id"])) if eligible else None
    warning_text = None
    if not eligible:
        warning_text = "Karşılaştırmaya uygun (tam, güncel ve nakliye dahil) teklif bulunamadı."
    elif mode == "post_award" and not comparable:
        if awarded is None:
            warning_text = "Kazanan teklif kaydı bulunamadığı için vade düzeltmeli nakit kıyası yapılamadı."
        else:
            detail = awarded["exclusion_label"] or "uygun değil"
            warning_text = ("Kazanan teklif eksik kalemli/nakliye hariç olduğu için "
                            f"vade düzeltmeli nakit kıyası yapılamadı ({detail}).")
    nominal_savings = None
    cash_savings = None
    selected_differs = None
    if comparable:
        nominal_savings = max(Decimal("0"), to_decimal(max_nominal["nominal_try"]) - to_decimal(awarded["nominal_try"]))
        cash_savings = max(Decimal("0"), to_decimal(max_effective["effective_cost_try"]) - to_decimal(awarded["effective_cost_try"]))
        nominal_savings = f"{nominal_savings.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
        cash_savings = f"{cash_savings.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
        selected_differs = bool(best and awarded["quote_id"] != best["quote_id"])
    summary_text = None
    rate_tr = _v023_rate_tr(rate)
    if eligible:
        date_txt = _istanbul_text(utcnow(), "%d.%m.%Y")
        lines = [
            f"{rfq.title} Satın Alma Özeti",
            f"Tarih: {date_txt} · Aylık %{rate_tr} finansman maliyeti varsayımıyla (KDV hariç TL).",
            f"{len(eligible)} uygun teklif incelendi.",
            (f"En düşük nakit maliyeti: {best['supplier_name']}"
             + (f" ({best['entry_label']})" if best.get("entered_by_sme") and best.get("entry_label") else "")
             + f" — {_v023_fmt_money(best['effective_cost_try'])} TL ({best.get('payment_label') or _v023_terms_text(best['payment_terms_days'])})."),
        ]
        if mode == "post_award" and comparable:
            lines.append(
                f"Seçilen: {awarded['supplier_name']}"
                + (f" ({awarded['entry_label']})" if awarded.get("entered_by_sme") and awarded.get("entry_label") else "")
                + f" — {_v023_fmt_money(awarded['nominal_try'])} TL ({awarded.get('payment_label') or _v023_terms_text(awarded['payment_terms_days'])}).")
            lines.append(f"Nominal avantaj (en yüksek nominal teklife göre): {_v023_fmt_money(nominal_savings)} TL.")
            lines.append(f"Nakit avantaj (en yüksek efektif maliyetli teklife göre): {_v023_fmt_money(cash_savings)} TL.")
        elif mode == "post_award":
            lines.append(f"Seçilen teklif vade düzeltmeli kıyas dışı: {warning_text}")
        else:
            lines.append("Kazanan henüz seçilmedi.")
        summary_text = "\n".join(lines)
    share_url = None
    if summary_text:
        share_url = "https://wa.me/?text=" + urllib.parse.quote(summary_text + "\n" + _base_url() + "/kobi")
    return {
        "rfq_id": rfq.id,
        "mode": mode,
        "comparable": comparable,
        "monthly_cost_pct": _v023_rate_str(rate),
        "basis": "TRY_EXCL_VAT",
        "evaluated_quote_count": len(eligible),
        "best_cash_quote": _v023_quote_short(best) if best else None,
        "max_nominal_quote": _v023_quote_short(max_nominal) if max_nominal else None,
        "max_effective_quote": _v023_quote_short(max_effective) if max_effective else None,
        "awarded_quote": _v023_quote_short(awarded) if awarded else None,
        "selected_differs_from_cheapest": selected_differs,
        "nominal_savings_vs_highest_try": nominal_savings,
        "cash_savings_vs_highest_try": cash_savings,
        "warning_text": warning_text,
        "summary_text": summary_text,
        "whatsapp_share_url": share_url,
    }


def _v023_whatsapp_phone(phone) -> Optional[str]:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("05"):
        digits = "90" + digits[1:]
    elif len(digits) == 10 and digits.startswith("5"):
        digits = "90" + digits
    elif len(digits) == 12 and digits.startswith("905"):
        pass
    else:
        return None
    return digits


@app.get("/api/rfqs/{rfq_id}/quotes/{quote_id}/loss-feedback")
def loss_feedback(rfq_id: int, quote_id: int, monthly_cost_pct: str = "4.00",
                  sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rate = _v023_rate(monthly_cost_pct)
    rfq = _v023_require_rfq(db, rfq_id, sme)
    award = db.query(Award).filter(Award.rfq_id == rfq.id).first()
    if not award:
        raise HTTPException(status_code=400, detail="Bu talep için henüz kazanan seçilmedi")
    evals = _v023_evaluate_rfq_quotes(db, rfq, rate)
    loser = next((e for e in evals if e["quote_id"] == quote_id), None)
    if not loser:
        raise HTTPException(status_code=404, detail="Teklif bulunamadı")
    if quote_id == award.quote_id:
        raise HTTPException(status_code=400, detail="Kazanan teklif için kayıp geri bildirimi üretilemez")
    if loser["rejected"]:
        raise HTTPException(status_code=400, detail="Reddedilen teklif için kayıp geri bildirimi üretilemez")
    winner = next((e for e in evals if e["quote_id"] == award.quote_id), None)
    if not winner:
        raise HTTPException(status_code=400, detail="Kazanan teklif kaydı bulunamadı")
    rate_tr = _v023_rate_tr(rate)
    supplier_name = loser["supplier_name"]
    title = rfq.title
    reason_code = "neutral_other"
    pct_delta_band = None
    both_eligible = bool(winner["eligible"] and loser["eligible"])
    generic = (f"Merhaba {supplier_name}, {title} talebimize teklifiniz için teşekkür ederiz. "
               "Bu alımda başka bir teklif tercih edildi. Bir sonraki talebimizde tekrar çalışmak isteriz.")
    message = generic
    if both_eligible:
        win_eff = to_decimal(winner["effective_cost_try"])
        lose_eff = to_decimal(loser["effective_cost_try"])
        if win_eff > 0 and lose_eff > win_eff:
            delta_pct = ((lose_eff - win_eff) / win_eff) * Decimal("100")
            if to_decimal(loser["nominal_try"]) <= to_decimal(winner["nominal_try"]):
                reason_code = "term_disadvantage"
                message = (f"Merhaba {supplier_name}, {title} talebimize teklifiniz için teşekkür ederiz. "
                           f"Toplam teklifiniz rekabetçiydi ancak vade koşulları (aylık %{rate_tr} finansman maliyeti varsayımıyla) "
                           "nedeniyle bu alımda başka bir teklif tercih edildi. Bir sonraki talebimizde tekrar çalışmak isteriz.")
            else:
                reason_code = "price_high"
                if delta_pct <= Decimal("3"):
                    pct_delta_band = "%1–%3"
                elif delta_pct <= Decimal("5"):
                    pct_delta_band = "%3–%5"
                elif delta_pct <= Decimal("10"):
                    pct_delta_band = "%5–%10"
                else:
                    pct_delta_band = "%10 üzeri"
                message = (f"Merhaba {supplier_name}, {title} talebimize teklifiniz için teşekkür ederiz. "
                           f"Bu alımda toplam teklifiniz (aylık %{rate_tr} finansman maliyeti varsayımıyla) "
                           f"tercih edilen koşula göre yaklaşık {pct_delta_band} yüksek kaldığı için değerlendiremedik. "
                           "Bir sonraki talebimizde tekrar görüşmek isteriz.")
        elif win_eff > 0:
            message = (f"Merhaba {supplier_name}, {title} talebimize teklifiniz için teşekkür ederiz. "
                       "Bu alımda teslimat ve diğer değerlendirme kriterleri doğrultusunda başka bir teklif tercih edildi. "
                       "Bir sonraki talebimizde tekrar çalışmak isteriz.")
    q = db.query(Quote).filter(Quote.id == quote_id, Quote.rfq_id == rfq.id).first()
    supplier = q.supplier if q else None
    phone = _v023_whatsapp_phone(supplier.phone if supplier else None)
    wa_url = ("https://wa.me/" + phone + "?text=" + urllib.parse.quote(message)) if phone else None
    return {
        "reason_code": reason_code,
        "pct_delta_band": pct_delta_band,
        "message_text": message,
        "whatsapp_share_url": wa_url,
    }


@app.get("/", response_class=HTMLResponse)
def landing():
    return LANDING_HTML

@app.get("/kobi", response_class=HTMLResponse)
def index():
    return _render_forgot_support_ui(_INDEX_HTML_BASE, "<!--TM_SME_FORGOT_SUPPORT-->",
                                     "forgot-fields", "forgot-support")

@app.get("/sifre-sifirla", response_class=HTMLResponse)
def reset_password_page():
    return RESET_HTML

@app.get("/teklif/{token}", response_class=HTMLResponse)
def supplier_form(token: str, db: Session = Depends(get_db)):
    buyer_name = ""
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if link is not None and link.rfq is not None and link.rfq.sme is not None:
        buyer_name = link.rfq.sme.company_name or ""
    og_tags = _supplier_og_tags(buyer_name)
    if "<!--TM_OG_TAGS-->" in SUPPLIER_HTML:
        return SUPPLIER_HTML.replace("<!--TM_OG_TAGS-->", og_tags, 1)
    return SUPPLIER_HTML.replace("</head>", og_tags + "\n</head>", 1)

@app.get("/tedarikci", response_class=HTMLResponse)
def supplier_portal():
    return _render_forgot_support_ui(_SUPPLIER_PORTAL_HTML_BASE,
                                     "<!--TM_SUP_FORGOT_SUPPORT-->",
                                     "sup-forgot-fields", "sup-forgot-support")

@app.get("/yonetim", response_class=HTMLResponse)
def admin_panel():
    return ADMIN_HTML

@app.get("/kvkk", response_class=HTMLResponse)
def kvkk():
    return KVKK_HTML

@app.get("/gizlilik", response_class=HTMLResponse)
def privacy():
    return PRIVACY_HTML

@app.get("/kullanim-sartlari", response_class=HTMLResponse)
def terms():
    return TERMS_HTML

@app.get("/manifest.json")
def manifest():
    return MANIFEST

@app.get("/cevrimdisi", response_class=HTMLResponse)
def offline_page():
    return OFFLINE_HTML

@app.get("/app.js")
def app_script():
    return Response(content=APP_JS, media_type="application/javascript")

@app.get("/ui.js")
def ui_script():
    return Response(content=UI_JS, media_type="application/javascript")

@app.get("/sw.js")
def service_worker():
    return Response(content=SW_JS, media_type="application/javascript")

@app.get("/icon-192.png")
def icon_192():
    return Response(content=base64.b64decode(ICON_192_B64), media_type="image/png")

@app.get("/icon-512.png")
def icon_512():
    return Response(content=base64.b64decode(ICON_512_B64), media_type="image/png")

def _og_image_response(filename):
    asset_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
    try:
        with open(asset_path, "rb") as image_file:
            data = image_file.read()
    except OSError:
        raise HTTPException(status_code=404, detail="Görsel bulunamadı")
    return Response(content=data, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/og-teklifofisi.png")
def og_preview_image():
    return _og_image_response(OG_IMAGE_FILENAME)


@app.get("/og-teklifmotoru.png")
def og_legacy_preview_image():
    # Geriye uyumluluk: eski marka görseli eski adresten yayınlanmaya devam eder.
    return _og_image_response("og-teklifmotoru.png")


# ---------- v0.24.0 : tasarım sistemi ve KOBİ arayüz katmanı ----------
for _tm_name in (
    "LANDING_HTML", "SUPPLIER_HTML", "SUPPLIER_PORTAL_HTML", "HESAPLA_HTML",
    "ADMIN_HTML", "KVKK_HTML", "PRIVACY_HTML", "TERMS_HTML", "RESET_HTML",
    "OFFLINE_HTML",
):
    globals()[_tm_name] = apply_theme(globals()[_tm_name])
LANDING_HTML = apply_public_polish(LANDING_HTML)
HESAPLA_HTML = apply_public_polish(HESAPLA_HTML)
SUPPLIER_HTML = apply_supplier_v2(SUPPLIER_HTML)
SUPPLIER_PORTAL_HTML = apply_public_polish(SUPPLIER_PORTAL_HTML)
INDEX_HTML = apply_kobi_ui(INDEX_HTML)
INDEX_HTML = apply_kobi_ai(INDEX_HTML)
INDEX_HTML = apply_kobi_v2(INDEX_HTML)
SUPPLIER_HTML = apply_supplier_ai(SUPPLIER_HTML)

# v0.26.4 — bütün sayfalar aynı Europe/Istanbul saat yardımcısını kullanır.
for _tm_name in (
    "LANDING_HTML", "INDEX_HTML", "SUPPLIER_HTML", "SUPPLIER_PORTAL_HTML",
    "HESAPLA_HTML", "ADMIN_HTML", "KVKK_HTML", "PRIVACY_HTML", "TERMS_HTML",
    "RESET_HTML", "OFFLINE_HTML",
):
    globals()[_tm_name] = apply_time_ui(globals()[_tm_name])

# v0.26.5 — e-posta kapalıyken şifremi unuttum ekranı destek bilgisini gösterir.
_INDEX_HTML_BASE = INDEX_HTML
_SUPPLIER_PORTAL_HTML_BASE = SUPPLIER_PORTAL_HTML
INDEX_HTML = _render_forgot_support_ui(_INDEX_HTML_BASE, "<!--TM_SME_FORGOT_SUPPORT-->",
                                       "forgot-fields", "forgot-support")
SUPPLIER_PORTAL_HTML = _render_forgot_support_ui(
    _SUPPLIER_PORTAL_HTML_BASE, "<!--TM_SUP_FORGOT_SUPPORT-->",
    "sup-forgot-fields", "sup-forgot-support")

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
