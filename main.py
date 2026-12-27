import os, secrets, hashlib, base64, hmac, json, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from typing import Optional, List

import jwt
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from sqlalchemy import (create_engine, Column, Integer, String, Float,
                        DateTime, ForeignKey, Text, Boolean, func)
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me-in-prod")
ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = 60 * 24 * 7
MAGIC_LINK_DAYS = 7
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./teklifmotoru.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# Otomatik e-posta: RESEND_API_KEY tanımlıysa Resend üzerinden gönderilir.
# Anahtar yoksa sistem içi bildirimler çalışmaya devam eder, e-posta gönderilmez.
APP_BASE_URL = os.getenv("APP_BASE_URL", "https://teklifmotoru-production-a6a28ded.up.railway.app").rstrip("/")
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
EMAIL_FROM = os.getenv("EMAIL_FROM", "TeklifMotoru <onboarding@resend.dev>")

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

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
    sme = relationship("Sme", back_populates="suppliers")

class Rfq(Base):
    __tablename__ = "rfq"
    id = Column(Integer, primary_key=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text)
    category = Column(String, default="sebze_meyve")
    deadline = Column(DateTime)
    status = Column(String, default="open")
    weight_price = Column(Float, default=50.0)
    weight_payment = Column(Float, default=20.0)
    weight_delivery = Column(Float, default=20.0)
    weight_shipping = Column(Float, default=10.0)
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
    rfq = relationship("Rfq", back_populates="magic_links")
    supplier = relationship("Supplier")

class Quote(Base):
    __tablename__ = "quote"
    id = Column(Integer, primary_key=True)
    rfq_id = Column(Integer, ForeignKey("rfq.id"), nullable=False)
    supplier_id = Column(Integer, ForeignKey("supplier.id"), nullable=False)
    delivery_days = Column(Integer, nullable=False)
    payment_terms_days = Column(Integer, nullable=False)
    shipping_included = Column(Boolean, default=False)
    notes = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    rfq = relationship("Rfq", back_populates="quotes")
    supplier = relationship("Supplier")
    items = relationship("QuoteItem", back_populates="quote", cascade="all, delete-orphan")

class QuoteItem(Base):
    __tablename__ = "quote_item"
    id = Column(Integer, primary_key=True)
    quote_id = Column(Integer, ForeignKey("quote.id"), nullable=False)
    rfq_item_id = Column(Integer, ForeignKey("rfq_item.id"), nullable=False)
    unit_price = Column(Float, nullable=False)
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

Base.metadata.create_all(bind=engine)

# Mevcut (eski) veritabanlarına eksik sütunları ekle.
for _sql in (
    "ALTER TABLE supplier ADD COLUMN password_hash VARCHAR",
    "ALTER TABLE supplier ADD COLUMN categories VARCHAR",
    "ALTER TABLE supplier ADD COLUMN city VARCHAR",
    "ALTER TABLE supplier ADD COLUMN about TEXT",
    "ALTER TABLE supplier ALTER COLUMN sme_id DROP NOT NULL",
    "ALTER TABLE rfq ADD COLUMN category VARCHAR DEFAULT 'sebze_meyve'",
):
    with engine.connect() as _conn:
        try:
            _conn.exec_driver_sql(_sql)
            _conn.commit()
        except Exception:
            pass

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
    weight_price: float = 50.0
    weight_payment: float = 20.0
    weight_delivery: float = 20.0
    weight_shipping: float = 10.0
    items: List[RfqItemCreate]

class QuoteItemInput(BaseModel):
    rfq_item_id: int
    unit_price: float

class QuoteInput(BaseModel):
    delivery_days: int
    payment_terms_days: int
    shipping_included: bool = False
    notes: Optional[str] = None
    items: List[QuoteItemInput]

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
    text = (f"TeklifMotoru {account} hesabınız için şifre sıfırlama talebi aldık.\n\n"
            f"Yeni şifre belirlemek için: {link}\n\n"
            "Bu bağlantı 30 dakika geçerlidir ve bir kez kullanılabilir. "
            "Talebi siz yapmadıysanız bu e-postayı yok sayabilirsiniz.")
    return send_email(email, "TeklifMotoru şifre sıfırlama", text)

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
    if int(payload.get("sv", 0)) != _session_version(db, "supplier", str(email)):
        raise HTTPException(status_code=401, detail="Oturum geçersiz. Lütfen tekrar giriş yapın.")
    return email

def get_current_admin(creds: HTTPAuthorizationCredentials = Depends(bearer),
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
        "created_at": rfq.created_at.isoformat() if rfq.created_at else None,
        "status": rfq.status,
        "weights": {"price": rfq.weight_price, "payment": rfq.weight_payment,
                    "delivery": rfq.weight_delivery, "shipping": rfq.weight_shipping},
        "items": [{"id": i.id, "product_name": i.product_name,
                   "quantity": i.quantity, "unit": i.unit} for i in items],
        "magic_links": [{"token": l.token, "supplier_id": l.supplier_id,
                         "supplier_name": l.supplier.name, "used": l.used,
                         "expires_at": l.expires_at.isoformat()} for l in links],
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


def notifications_payload(db: Session, audience: str, user_key, limit: int = 30) -> dict:
    cap = max(1, min(int(limit or 30), 100))
    base = db.query(Notification).filter(Notification.audience == audience,
                                         Notification.user_key == str(user_key))
    rows = base.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(cap).all()
    unread = base.filter(Notification.read == False).count()
    return {"notifications": [notification_dict(n) for n in rows],
            "unread": unread, "email_enabled": bool(RESEND_API_KEY)}


def absolute_url(path: str) -> str:
    if not path:
        return APP_BASE_URL + "/"
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return APP_BASE_URL + path


def send_email(to_email: Optional[str], subject: str, text: str) -> bool:
    """Resend API ile e-posta gönderir. Anahtar yoksa veya gönderim başarısızsa False döner."""
    if not to_email or not RESEND_API_KEY:
        return False
    safe_subject = (subject or "TeklifMotoru").replace("\r", " ").replace("\n", " ")[:200]
    payload = {"from": EMAIL_FROM, "to": [to_email], "subject": safe_subject, "text": text}
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + RESEND_API_KEY,
                 "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:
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
    return link


def send_notification_email(to_email: Optional[str], title: str, body: str, link: str = "") -> bool:
    if not to_email or not RESEND_API_KEY:
        return False
    text = body + "\n\n" + absolute_url(link) + "\n\nTeklifMotoru"
    return send_email(to_email, title, text)


# ---------- APP ----------
APP_VERSION = "0.16.0"
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", APP_BASE_URL).split(",") if o.strip()]
app = FastAPI(title="TeklifMotoru API", version=APP_VERSION,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type"])

SECURITY_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
                "worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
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
            "email_enabled": bool(RESEND_API_KEY)}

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
    _login_succeeded("sme", email)
    return {"token": create_token(sme.id, db),
            "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name}}

@app.post("/api/auth/logout")
def logout_sme(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    _bump_session_version(db, "sme", str(sme.id))
    db.commit()
    return {"ok": True}


# ---------- ŞİFRE SIFIRLAMA ----------
@app.post("/api/auth/forgot-password")
def forgot_password_sme(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    email = str(data.email)
    if RESEND_API_KEY:
        sme = db.query(Sme).filter(Sme.email == email).first()
        if sme:
            _send_password_reset(db, "sme", email)
    return {"ok": True, "email_enabled": bool(RESEND_API_KEY)}


@app.post("/api/supplier/forgot-password")
def forgot_password_supplier(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    email = str(data.email)
    if RESEND_API_KEY:
        exists = db.query(Supplier.id).filter(Supplier.email == email).first()
        if exists:
            _send_password_reset(db, "supplier", email)
    return {"ok": True, "email_enabled": bool(RESEND_API_KEY)}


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


def _admin_audit(db: Session, admin: "AdminUser", action: str, target: str = "", detail: str = ""):
    db.add(AdminAuditLog(admin_email=admin.email, action=action, target=target or "", detail=detail or ""))


def _admin_dict(admin: "AdminUser") -> dict:
    return {"id": admin.id, "email": admin.email,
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
def admin_login(data: AdminLoginInput, db: Session = Depends(get_db)):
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
    _ADMIN_LOGIN_FAILS.pop(email, None)
    admin.last_login_at = utcnow()
    _admin_audit(db, admin, "admin_login", target=email)
    db.commit()
    return {"token": create_admin_token(admin.id, int(admin.token_version or 1)), "admin": _admin_dict(admin)}


@app.get("/api/admin/me")
def admin_me(admin: AdminUser = Depends(get_current_admin)):
    return {"admin": _admin_dict(admin)}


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
    recent_smes = db.query(Sme).order_by(Sme.created_at.desc(), Sme.id.desc()).limit(5).all()
    recent_rfqs = db.query(Rfq).order_by(Rfq.created_at.desc(), Rfq.id.desc()).limit(5).all()
    recent_ids = [r.sme_id for r in recent_rfqs]
    sme_map = {s.id: s for s in db.query(Sme).filter(Sme.id.in_(recent_ids)).all()} if recent_ids else {}
    return {
        "smes": db.query(Sme).count(),
        "supplier_accounts": account_count,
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
              "supplier_count": int(sup_counts.get(s.id, 0))} for s in rows]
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
                                      "sme_ids": set(), "directory": False, "created_at": None})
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
                      "directory": g["directory"],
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

# ---------- SUPPLIERS (KOBİ tarafı) ----------
@app.get("/api/suppliers")
def list_suppliers(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    own = db.query(Supplier).filter(Supplier.sme_id == sme.id).order_by(Supplier.name.asc()).all()
    own_emails = {(s.email or "").strip().lower() for s in own if s.email}
    directory = db.query(Supplier).filter(Supplier.sme_id.is_(None)).order_by(Supplier.name.asc()).limit(300).all()
    out = [supplier_dict(s) for s in own]
    out += [supplier_dict(s) for s in directory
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

# ---------- RFQ (KOBİ tarafı) ----------
@app.post("/api/rfqs")
def create_rfq(data: RfqCreate, sme: Sme = Depends(get_current_sme),
               db: Session = Depends(get_db)):
    category = data.category if data.category in CATEGORY_LABELS else "diger"
    if not data.items:
        raise HTTPException(status_code=400, detail="En az bir ürün ekleyin")
    rfq = Rfq(sme_id=sme.id, title=data.title, description=data.description,
              deadline=data.deadline, category=category,
              weight_price=data.weight_price, weight_payment=data.weight_payment,
              weight_delivery=data.weight_delivery, weight_shipping=data.weight_shipping)
    db.add(rfq); db.flush()
    for it in data.items:
        db.add(RfqItem(rfq_id=rfq.id, product_name=it.product_name,
                       quantity=it.quantity, unit=it.unit))
    db.commit(); db.refresh(rfq)
    return rfq_dict(rfq, db)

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

@app.post("/api/rfqs/{rfq_id}/magic-links")
def create_magic_links(rfq_id: int, data: MagicLinkRequest,
                       sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    created = []
    for sid in data.supplier_ids:
        sup = db.query(Supplier).filter(Supplier.id == sid).first()
        if not sup:
            continue
        # Yalnızca kendi tedarikçileri veya dizindeki bağımsız tedarikçiler davet edilebilir.
        if sup.sme_id not in (sme.id, None):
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
            deadline_txt = rfq.deadline.strftime("%d.%m.%Y %H:%M") if rfq.deadline else "Belirtilmedi"
            body = (f"{sme.company_name} sizi '{rfq.title}' talebine davet etti. "
                    f"Kategori: {CATEGORY_LABELS.get(rfq.category, rfq.category)}. "
                    f"Son teklif tarihi: {deadline_txt}.")
            add_notification(db, "supplier", sup.email, f"Yeni teklif talebi: {rfq.title}", body,
                             f"/teklif/{token}")
        created.append({"supplier_id": sup.id, "supplier_name": sup.name,
                        "supplier_email": sup.email, "supplier_phone": sup.phone,
                        "token": token, "url": f"/teklif/{token}",
                        "email_sent": False})
    db.commit()
    for item in created:
        if item["supplier_email"]:
            body = (f"{sme.company_name} sizi '{rfq.title}' talebine davet etti. "
                    f"Kategori: {CATEGORY_LABELS.get(rfq.category, rfq.category)}. "
                    f"Teklif vermek için bağlantıya tıklayın.")
            item["email_sent"] = send_notification_email(
                item["supplier_email"], f"Yeni teklif talebi: {rfq.title}", body, item["url"])
    return {"links": created, "email_enabled": bool(RESEND_API_KEY)}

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
                    "shipping_included": q.shipping_included, "notes": q.notes,
                    "total": round(total, 2),
                    "items": [{"rfq_item_id": qi.rfq_item_id, "unit_price": qi.unit_price} for qi in qis],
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
                      "shipping_included": q.shipping_included})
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
    if link.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    existing = db.query(Quote).filter(Quote.rfq_id == rfq.id,
                                       Quote.supplier_id == link.supplier_id).first()
    existing_payload = None
    rejection = None
    if existing:
        qitems = db.query(QuoteItem).filter(QuoteItem.quote_id == existing.id).all()
        rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == existing.id).first()
        existing_payload = {
            "delivery_days": existing.delivery_days,
            "payment_terms_days": existing.payment_terms_days,
            "shipping_included": existing.shipping_included,
            "notes": existing.notes or "",
            "items": [{"rfq_item_id": qi.rfq_item_id, "unit_price": qi.unit_price} for qi in qitems],
        }
    can_edit = rfq.status == "open" and (rfq.deadline is None or rfq.deadline > utcnow())
    return {"rfq": {"id": rfq.id, "title": rfq.title, "description": rfq.description,
                    "category": rfq.category,
                    "category_label": CATEGORY_LABELS.get(rfq.category, rfq.category),
                    "deadline": rfq.deadline.isoformat() if rfq.deadline else None,
                    "items": [{"id": i.id, "product_name": i.product_name,
                               "quantity": i.quantity, "unit": i.unit} for i in items]},
            "supplier": {"id": link.supplier.id, "name": link.supplier.name},
            "used": link.used, "can_edit": can_edit, "existing_quote": existing_payload,
            "rejected": bool(rejection),
            "rejection_reason": (rejection.reason or "") if rejection else ""}

@app.post("/api/public/magic/{token}/quote")
def submit_quote(token: str, data: QuoteInput, db: Session = Depends(get_db)):
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    rfq = db.query(Rfq).filter(Rfq.id == link.rfq_id).first()
    if rfq.status != "open":
        raise HTTPException(status_code=409, detail="Bu talep kapandığı için teklif güncellenemez.")
    if rfq.deadline and rfq.deadline < utcnow():
        raise HTTPException(status_code=409, detail="Teklif süresi dolduğu için teklif verilemez veya güncellenemez.")
    validated = []
    for it in data.items:
        rfq_item = db.query(RfqItem).filter(RfqItem.id == it.rfq_item_id,
                                             RfqItem.rfq_id == link.rfq_id).first()
        if not rfq_item:
            raise HTTPException(status_code=400, detail="Geçersiz ürün satırı")
        validated.append(it)
    rfq_items = {i.id: i for i in db.query(RfqItem).filter(RfqItem.rfq_id == link.rfq_id).all()}
    total = round(sum(it.unit_price * rfq_items[it.rfq_item_id].quantity for it in validated), 2)
    existing = db.query(Quote).filter(Quote.rfq_id == link.rfq_id,
                                       Quote.supplier_id == link.supplier_id).first()
    if existing:
        had_rejection = db.query(QuoteRejection).filter(QuoteRejection.quote_id == existing.id).first() is not None
        existing.delivery_days = data.delivery_days
        existing.payment_terms_days = data.payment_terms_days
        existing.shipping_included = data.shipping_included
        existing.notes = data.notes
        db.query(QuoteItem).filter(QuoteItem.quote_id == existing.id).delete()
        for it in validated:
            db.add(QuoteItem(quote_id=existing.id, rfq_item_id=it.rfq_item_id, unit_price=it.unit_price))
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
        target_link = f"/kobi#rfq-{rfq.id}-offers"
        add_notification(db, "sme", rfq.sme_id, title, body, target_link)
        db.commit()
        send_notification_email(rfq.sme.email, title, body, target_link)
        return {"ok": True, "quote_id": existing.id, "updated": True}
    q = Quote(rfq_id=link.rfq_id, supplier_id=link.supplier_id,
              delivery_days=data.delivery_days, payment_terms_days=data.payment_terms_days,
              shipping_included=data.shipping_included, notes=data.notes)
    db.add(q); db.flush()
    for it in validated:
        db.add(QuoteItem(quote_id=q.id, rfq_item_id=it.rfq_item_id, unit_price=it.unit_price))
    link.used = True
    title = "Yeni teklif alındı"
    body = (f"{link.supplier.name}, '{rfq.title}' talebine teklif verdi. "
            f"Toplam: {total:.2f} TL, teslim: {data.delivery_days} gün, "
            f"vade: {data.payment_terms_days} gün.")
    target_link = f"/kobi#rfq-{rfq.id}-offers"
    add_notification(db, "sme", rfq.sme_id, title, body, target_link)
    db.commit()
    send_notification_email(rfq.sme.email, title, body, target_link)
    return {"ok": True, "quote_id": q.id, "updated": False}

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
    _login_succeeded("supplier", email)
    return {"token": create_supplier_token(email, db), "email": email, "name": sups[0].name}

@app.post("/api/supplier/logout")
def logout_supplier(email: str = Depends(get_current_supplier_email), db: Session = Depends(get_db)):
    _bump_session_version(db, "supplier", email)
    db.commit()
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
            "total": round(total, 2),
            "delivery_days": q.delivery_days,
            "payment_terms_days": q.payment_terms_days,
            "status": "won" if is_winner else ("lost" if rfq.status == "awarded" else ("rejected" if rejection else "pending")),
            "rejection_reason": (rejection.reason or "") if rejection else "",
        })

    display_name = next((s.name for s in sups if s.sme_id is None), sups[0].name)
    stats = rating_stats_for_email(db, email)
    return {"name": display_name, "incoming": incoming, "my_quotes": my_quotes,
            "categories": cats, "all_categories": CATEGORY_OPTIONS,
            "unread_messages": sum(i["unread_messages"] for i in incoming),
            "rating_avg": stats["rating_avg"], "rating_count": stats["rating_count"]}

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
                     "Mesajı görüntülemek ve yanıtlamak için TeklifMotoru panelini açın.")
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
    query = db.query(Supplier).filter(Supplier.sme_id.is_(None))
    if category and category in CATEGORY_LABELS:
        query = query.filter(Supplier.categories.like("%" + category + "%"))
    rows = query.order_by(Supplier.name.asc()).limit(200).all()
    needle = (q or "").strip().lower()
    if needle:
        filtered = []
        for s in rows:
            haystack = " ".join([s.name or "", s.city or "", s.about or "", s.categories or ""]).lower()
            if needle in haystack:
                filtered.append(s)
        rows = filtered
    out = []
    for s in rows:
        item = supplier_dict(s)
        item.update(rating_stats_for_email(db, s.email))
        out.append(item)
    return out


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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<meta name="description" content="TeklifMotoru: KOBİ'ler için tedarikçi teklif yönetimi ve karşılaştırma paneli."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>TeklifMotoru — KOBİ'ler için akıllı teklif yönetimi</title>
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

</style>
</head>
<body class="landing">
<header class="topbar">
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifMotoru</span></a>
  <div class="userbar">
    <a href="/kobi">KOBİ Girişi</a>
    <a href="/tedarikci">Tedarikçi Girişi</a>
  </div>
</header>

<main class="landing-main">
  <section class="hero">
    <div class="hero-badge">KOBİ'ler için akıllı satın alma</div>
    <h1>Tedarikçi teklifleri artık <span>WhatsApp'ta kaybolmasın.</span></h1>
    <p>Tek bir talebe tüm tedarikçilerden fiyat, vade ve teslim süresi toplayın; gerçek toplam maliyeti karşılaştırın, dakikalar içinde doğru kararı verin.</p>
    <div class="hero-actions">
      <a class="cta primary" href="/kobi">KOBİ Paneline Gir →</a>
      <a class="cta secondary" href="/tedarikci">Tedarikçi Girişi / Kayıt</a>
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
    <h2>Neden TeklifMotoru?</h2>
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
    <p>Chrome veya Safari'de sayfayı aç, menüden <strong>“Uygulamayı yükle”</strong> ya da <strong>“Ana ekrana ekle”</strong> seçeneğini kullan. TeklifMotoru tam ekran açılır, her an elinin altında olur.</p>
  </section>

  <footer class="landing-footer">
    <span>© 2026 TeklifMotoru</span>
    <span>KOBİ'ler için akıllı teklif yönetimi.</span>
    <span><a href="/kvkk">KVKK</a> · <a href="/gizlilik">Gizlilik</a> · <a href="/kullanim-sartlari">Kullanım Şartları</a></span>
  </footer>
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<meta name="description" content="KOBİ'ler için tedarikçi teklif yönetimi ve karşılaştırma paneli."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>TeklifMotoru — KOBİ Paneli</title>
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
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifMotoru</span></a>
  <div id="userbar" class="userbar"></div>
</header>
<main>
<section id="auth-view" class="card">
<h2>KOBİ Girişi</h2><p class="muted" style="text-align:center;margin-top:-8px;">Teklif taleplerinizi yönetin, tedarikçilerden teklif toplayın.</p>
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
<button type="button" id="show-forgot" style="background:#e2e8f0;color:#334155;box-shadow:none;width:100%;margin:8px 0 0;">Şifremi unuttum</button>
<form id="forgot-form" hidden>
<label>E-posta <input type="email" id="forgot_email" required/></label>
<p class="muted" style="margin-top:-4px;">Kayıtlı e-posta adresinize 30 dakika geçerli bir sıfırlama bağlantısı gönderilir.</p>
<button type="submit">Sıfırlama Bağlantısı Gönder</button>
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
<div id="notif-panel" class="card" hidden style="padding:16px 18px;">
<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
<strong>Bildirimler</strong>
<button type="button" style="background:#e2e8f0;color:#334155;box-shadow:none;" onclick="markAllRead()">Tümünü Okundu Say</button>
</div>
<div id="notif-list"></div>
</div>
<div id="rfqs-view">
<div class="card">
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
<label>Son Teklif Tarihi <input type="datetime-local" id="rfq_deadline"/></label>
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
<div class="card"><h2>RFQ Listesi</h2>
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
<footer style="text-align:center;color:#64748b;font-size:12px;margin-top:24px;padding:12px;"><a href="/kvkk">KVKK</a> · <a href="/gizlilik">Gizlilik</a> · <a href="/kullanim-sartlari">Kullanım Şartları</a></footer>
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
document.getElementById("forgot-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("forgot_email").value;const msg=document.getElementById("forgot-msg");try{const data=await api("/auth/forgot-password",{method:"POST",body:JSON.stringify({email})});msg.textContent=data.email_enabled?"Eğer bu e-posta kayıtlıysa 30 dakika geçerli sıfırlama bağlantısı gönderildi. Gelen kutunuzu ve spam klasörünü kontrol edin.":"Otomatik e-posta şu an kapalı. Şifre sıfırlama için TeklifMotoru yöneticisiyle iletişime geçin.";}catch(err){msg.textContent=err.message;}};
document.getElementById("password").addEventListener("input",function(){TMUI.renderPasswordRules(document.getElementById("kobi-pw-rules"),this.value);});
TMUI.renderPasswordRules(document.getElementById("kobi-pw-rules"),"");
async function logout(){try{if(token)await api("/auth/logout",{method:"POST"});}catch(e){}token=null;localStorage.clear();document.getElementById("auth-view").hidden=false;document.getElementById("app-view").hidden=true;document.getElementById("userbar").innerHTML="";const em=document.getElementById("email");if(em)em.value="";const pw=document.getElementById("password");if(pw)pw.value="";const af=document.getElementById("auth-form");if(af)af.hidden=false;const ff=document.getElementById("forgot-form");if(ff)ff.hidden=true;const sf=document.getElementById("show-forgot");if(sf)sf.hidden=false;const tabs=document.querySelector("#auth-view .tabs");if(tabs)tabs.hidden=false;}
function showApp(){document.getElementById("auth-view").hidden=true;document.getElementById("app-view").hidden=false;const sme=JSON.parse(localStorage.getItem("sme")||"{}");document.getElementById("userbar").innerHTML=`<span class="chip">KOBİ Paneli</span><span class="company">${escHtml(sme.company_name||"")}</span><button class="notif-bell" aria-label="Bildirimler" onclick="toggleNotifications()">🔔 <span id="notif-count"></span></button><button onclick="logout()">Çıkış</button>`;loadRfqs();loadSuppliers();loadNotifications();if(location.hash&&location.hash.startsWith("#rfq-"))setTimeout(()=>openKobiDeepLink("/kobi"+location.hash).catch(()=>{}),200)}
document.querySelectorAll(".tab[data-view]").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab[data-view]").forEach(b=>b.classList.remove("active"));btn.classList.add("active");const v=btn.dataset.view;document.getElementById("rfqs-view").hidden=v!=="rfqs";document.getElementById("suppliers-view").hidden=v!=="suppliers";document.getElementById("directory-view").hidden=v!=="directory";if(v==="directory")loadDirectory()}});
function addItemRow(){const wrap=document.getElementById("items");const row=h("div",{class:"item-row"},h("input",{placeholder:"Ürün adı",class:"i-name"}),h("input",{type:"number",placeholder:"Miktar",class:"i-qty",step:"0.01"}),h("input",{placeholder:"Birim",class:"i-unit",value:"adet"}),h("button",{type:"button",onclick:()=>row.remove()},"×"));wrap.appendChild(row)}
document.getElementById("add-item").onclick=addItemRow;addItemRow();
document.getElementById("rfq_category").innerHTML = CATEGORIES.map(c => `<option value="${c.key}">${c.label}</option>`).join("");
document.getElementById("sup_categories").innerHTML = CATEGORIES.map(c => `<label class="checkbox" style="margin:0;"><input type="checkbox" class="sup-cat" value="${c.key}"/> ${c.label}</label>`).join("");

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
document.getElementById("rfq_template").addEventListener("change", function () {
  const t = RFQ_TEMPLATES[this.value];
  if (!t) return;
  document.getElementById("rfq_title").value = t.title;
  document.getElementById("rfq_desc").value = t.desc;
  document.getElementById("rfq_category").value = t.category;
  document.getElementById("items").innerHTML = "";
  t.items.forEach(it => {
    addItemRow();
    const rows = document.querySelectorAll(".item-row");
    const r = rows[rows.length - 1];
    r.querySelector(".i-name").value = it[0];
    r.querySelector(".i-qty").value = it[1];
    r.querySelector(".i-unit").value = it[2];
  });
  this.value = "";
});
document.getElementById("rfq-form").onsubmit=async(e)=>{e.preventDefault();const items=[...document.querySelectorAll(".item-row")].map(r=>({product_name:r.querySelector(".i-name").value,quantity:parseFloat(r.querySelector(".i-qty").value),unit:r.querySelector(".i-unit").value||"adet"})).filter(i=>i.product_name&&i.quantity>0);if(!items.length){alert("En az bir ürün adı ve geçerli miktar girin.");return}const submitBtn=e.target.querySelector('button[type=submit]');TMUI.busy(submitBtn,true);const body={title:document.getElementById("rfq_title").value,description:document.getElementById("rfq_desc").value||null,category:document.getElementById("rfq_category").value,deadline:document.getElementById("rfq_deadline").value?new Date(document.getElementById("rfq_deadline").value).toISOString():null,weight_price:parseFloat(document.getElementById("w_price").value),weight_payment:parseFloat(document.getElementById("w_payment").value),weight_delivery:parseFloat(document.getElementById("w_delivery").value),weight_shipping:parseFloat(document.getElementById("w_shipping").value),items};try{await api("/rfqs",{method:"POST",body:JSON.stringify(body)});e.target.reset();document.getElementById("items").innerHTML="";addItemRow();loadRfqs();TMUI.busy(submitBtn,false)}catch(err){alert(err.message);TMUI.busy(submitBtn,false)}};
function renderRfqList(){
  const list=document.getElementById("rfq-list");
  const search=(document.getElementById("rfq-search")?.value||"").toLowerCase().trim();
  const status=document.getElementById("rfq-status-filter")?.value||"";
  const category=document.getElementById("rfq-category-filter")?.value||"";
  const days=document.getElementById("rfq-date-filter")?.value||"";
  const filtered=allRfqs.filter(r=>{
    if(search && !((r.title||"")+" "+(r.description||"")).toLowerCase().includes(search)) return false;
    if(status && r.status!==status) return false;
    if(category && r.category!==category) return false;
    if(days){ const t=new Date(r.created_at||"").getTime(); if(!Number.isFinite(t) || Date.now()-t > Number(days)*86400000) return false; }
    return true;
  });
  list.innerHTML="";
  if(!allRfqs.length){list.appendChild(h("p",{},"Henüz talep yok."));return;}
  if(!filtered.length){list.appendChild(h("p",{class:"muted"},"Filtrelere uygun talep bulunamadı."));return;}
  filtered.forEach(r=>{
    const row=h("div",{class:"row"});
    const left=h("div",{});
    left.appendChild(h("strong",{},r.title));
    const active=r.active_quote_count!==undefined?r.active_quote_count:r.quote_count;
    const statusText=r.status==="awarded"?"Kazanan seçildi":"Açık";
    left.appendChild(h("div",{class:"muted"},`${r.category_label||""} · ${r.items.length} kalem · ${active} aktif teklif · ${statusText}`));
    if(r.unread_messages) left.appendChild(h("span",{class:"badge pending",style:"margin-top:4px;"},`${r.unread_messages} yeni mesaj`));
    if(r.rejected_quote_count) left.appendChild(h("span",{class:"badge lost",style:"margin-left:6px;margin-top:4px;"},`${r.rejected_quote_count} reddedildi`));
    row.appendChild(left);
    row.appendChild(h("button",{type:"button",onclick:()=>openRfq(r.id)},"Detay"));
    list.appendChild(row);
  });
}
async function loadRfqs(){
  try{ allRfqs=await api("/rfqs"); renderOnboarding(allRfqs); renderRfqList(); }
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
async function openRfq(id) {
  messageUnreadOnly = false;
  currentRfq = await api(`/rfqs/${id}`);
  const detail = document.getElementById("rfq-detail");
  detail.hidden = false;
  detail.innerHTML = "";

  detail.appendChild(h("h2", {}, currentRfq.title));
  detail.appendChild(h("p", { class: "muted" }, "Kategori: " + (currentRfq.category_label || currentRfq.category || "Diğer") + (currentRfq.description ? " — " + currentRfq.description : "")));

  const itemsList = h("ul", {});
  currentRfq.items.forEach(i => itemsList.appendChild(h("li", {}, `${i.product_name} — ${i.quantity} ${i.unit}`)));
  detail.appendChild(itemsList);

  const activeOffers = currentRfq.active_quote_count !== undefined ? currentRfq.active_quote_count : currentRfq.quote_count;
  const summaryBar = h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 8px;" });
  summaryBar.appendChild(h("span", { class: "badge quoted" }, "Aktif teklif: " + activeOffers));
  if (currentRfq.unread_messages) summaryBar.appendChild(h("span", { class: "badge pending" }, currentRfq.unread_messages + " yeni mesaj"));
  if (currentRfq.award) summaryBar.appendChild(h("span", { class: "badge won" }, "Kazanan: " + currentRfq.award.supplier_name));
  detail.appendChild(summaryBar);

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

  const duplicateBtn = h("button", { type: "button", style: "background:#0f766e;box-shadow:none;" }, "Bu Talebi Tekrarla");
  duplicateBtn.addEventListener("click", async () => {
    if (!(await uiConfirm("Bu talebin ürünleri ve ağırlıklarıyla yeni bir açık talep oluşturulsun mu?", {title: "Talebi kopyala", confirmText: "Kopyala"}))) return;
    try {
      const copy = await api(`/rfqs/${id}/duplicate`, { method: "POST" });
      alert("Yeni talep oluşturuldu: " + copy.title);
      await openRfq(copy.id);
    } catch (err) { alert(err.message); }
  });
  const reportBtn = h("button", { type: "button", style: "background:#7c3aed;box-shadow:none;" }, "📄 PDF / Yazdır");
  reportBtn.addEventListener("click", () => openComparisonReport(id));
  const csvBtn = h("button", { type: "button", style: "background:#0f766e;box-shadow:none;" }, "⬇️ Excel (CSV)");
  csvBtn.addEventListener("click", async () => {
    try { await exportRfqCsv(id); }
    catch (err) { alert(err.message); }
  });
  reportPanel.appendChild(h("h3", {}, "Rapor ve İşlemler"));
  reportPanel.appendChild(h("p", { class: "muted" }, "Teklifleri PDF/Excel olarak indirin, bu talebi kopyalayın veya yönetin."));
  reportPanel.appendChild(reportBtn);
  reportPanel.appendChild(csvBtn);
  reportPanel.appendChild(duplicateBtn);

  suppliersPanel.appendChild(h("h3", {}, "Tedarikçi Seç ve Link Üret"));
  suppliersPanel.appendChild(h("p", { class: "muted" }, "Talep için uygun kategorideki tedarikçileri seçip özel teklif linki oluşturun."));
  const allSups = await api("/suppliers");
  const sups = allSups.filter(s => (s.categories || "").split(",").includes(currentRfq.category));
  const supBox = h("div", { style: "border:1px solid #cbd5e1;padding:10px;border-radius:10px;margin-bottom:10px;background:#f8fafc;" });
  const checks = [];
  if (!sups.length) {
    supBox.appendChild(h("p", { class: "muted", style: "margin:0;" }, "Bu kategoride uygun tedarikçi yok. 'Tedarikçiler' sekmesinden bu kategoriyi seçerek tedarikçi ekleyin."));
  }
  sups.forEach(s => {
    const cb = h("input", { type: "checkbox", value: s.id, style: "width:auto;margin-right:8px;" });
    const lbl = h("label", { class: "checkbox", style: "margin:6px 0;" }, cb, s.name + (s.directory ? " (Dizin)" : "") + (s.email ? " (" + s.email + ")" : ""));
    supBox.appendChild(lbl);
    checks.push(cb);
  });
  suppliersPanel.appendChild(supBox);

  const linksArea = h("div", { style: "margin-top:10px;" });
  let convList = null, msgThread = null;
  const generateBtn = h("button", {}, "Linkleri Üret");
  generateBtn.addEventListener("click", async () => {
    const ids = checks.filter(c => c.checked).map(c => parseInt(c.value));
    if (!ids.length) { alert("En az bir tedarikçi seçin"); return; }
    const res = await api(`/rfqs/${id}/magic-links`, { method: "POST", body: JSON.stringify({ supplier_ids: ids }) });
    linksArea.innerHTML = "";
    linksArea.appendChild(h("h4", {}, "Oluşturulan Linkler:"));
    res.links.forEach(l => {
      const fullUrl = location.origin + l.url;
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
      if (phone) {
        actions.push(h("a", { href: "https://wa.me/" + phone + "?text=" + encodeURIComponent(msg), target: "_blank", rel: "noopener", style: "display:inline-block;background:#16a34a;color:#fff;padding:9px 13px;border-radius:9px;text-decoration:none;font-size:13px;font-weight:600;margin:0 4px;" }, "WhatsApp"));
      }
      if (l.supplier_email) {
        actions.push(h("a", { href: "mailto:" + l.supplier_email + "?subject=" + encodeURIComponent("Teklif isteği: " + currentRfq.title) + "&body=" + encodeURIComponent(msg), style: "display:inline-block;background:#0f172a;color:#fff;padding:9px 13px;border-radius:9px;text-decoration:none;font-size:13px;font-weight:600;margin:0 4px;" }, "E-posta"));
      }
      const row = h("div", { style: "margin-bottom:10px;padding:10px;background:#f8fafc;border-radius:10px;border:1px solid #e2e8f0;" },
        h("div", { style: "font-weight:bold;font-size:13px;margin-bottom:6px;" }, l.supplier_name + (l.supplier_phone ? " · " + l.supplier_phone : "")),
        inp, ...actions);
      linksArea.appendChild(row);
    });
    if (convList) loadRfqConversations(id, convList, msgThread);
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
    scoreRes.scores.forEach((s, idx) => {
      const q = quoteById[s.quote_id] || {};
      const isWinner = !!(currentRfq.award && currentRfq.award.quote_id === s.quote_id);
      const card = h("div", { style: `border:1px solid ${isWinner ? "#10b981" : s.recommended ? "#60a5fa" : "#e2e8f0"};border-radius:14px;padding:14px;margin-bottom:12px;background:${isWinner ? "#f0fdf4" : s.recommended ? "#eff6ff" : "#ffffff"};` });
      card.dataset.final = s.final_score;
      card.dataset.total = s.total;
      card.dataset.delivery = s.delivery_days;
      card.dataset.payment = s.payment_terms_days;
      card.dataset.shipping = s.shipping_included ? "1" : "0";
      card.dataset.scorePrice = s.score_price;
      card.dataset.scorePayment = s.score_payment;
      card.dataset.scoreDelivery = s.score_delivery;
      card.dataset.scoreShipping = s.score_shipping;
      const head = h("div", { style: "display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;" });
      const titleBox = h("div", {});
      titleBox.appendChild(h("div", { style: "font-size:17px;font-weight:800;" }, `Sistem sırası #${idx + 1} · ${s.supplier_name}`));
      const badgeLine = h("div", { style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;" });
      badgeLine.appendChild(h("span", { class: "badge quoted" }, `Final: ${s.final_score} / 100`));
      if (s.recommended) badgeLine.appendChild(h("span", { class: "badge won" }, "⭐ Sistem önerisi"));
      if (isWinner) badgeLine.appendChild(h("span", { class: "badge won" }, "🏆 Onaylandı"));
      titleBox.appendChild(badgeLine);
      head.appendChild(titleBox);
      head.appendChild(h("div", { style: "font-size:21px;font-weight:800;color:#1d4ed8;white-space:nowrap;" }, s.total.toLocaleString("tr-TR") + " TL"));
      card.appendChild(head);
      const metaGrid = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin:12px 0;" });
      const dateText = q.created_at ? new Date(q.created_at).toLocaleString("tr-TR") : "-";
      [["Teslim", s.delivery_days + " gün"], ["Ödeme vadesi", s.payment_terms_days + " gün"], ["Nakliye", s.shipping_included ? "Fiyata dahil" : "Fiyata dahil değil"], ["Teklif tarihi", dateText]].forEach(([label, value]) => {
        const cell = h("div", { style: "background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:7px 9px;" });
        cell.appendChild(h("div", { class: "muted", style: "font-size:11px;" }, label));
        cell.appendChild(h("strong", { style: "font-size:13px;" }, value));
        metaGrid.appendChild(cell);
      });
      card.appendChild(metaGrid);
      const scoresBox = h("div", { style: "display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;font-size:12px;margin-bottom:10px;" });
      [["Fiyat", s.score_price, "#2563eb"], ["Vade", s.score_payment, "#7c3aed"], ["Teslim hızı", s.score_delivery, "#0d9488"], ["Nakliye", s.score_shipping, "#f59e0b"]].forEach(([label, value, color]) => {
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
      const cards = Array.from(cardsWrap.children);
      cards.sort((a, b) => {
        const av = parseFloat(a.dataset[key] || "0"), bv = parseFloat(b.dataset[key] || "0");
        return dir === "asc" ? av - bv : bv - av;
      });
      cards.forEach(c => cardsWrap.appendChild(c));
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
    if(count) count.textContent=data.unread?"("+data.unread+")":"";
    list.innerHTML="";
    if(!data.notifications.length) list.appendChild(h("p",{class:"muted"},"Henüz bildiriminiz yok."));
    data.notifications.forEach(n=>{
      const row=h("div",{class:"row"});
      const left=h("div",{});
      left.appendChild(h("strong",{},(n.read?"":"● ")+n.title));
      left.appendChild(h("div",{class:"muted"},n.body));
      const when=n.created_at?new Date(n.created_at).toLocaleString("tr-TR"):"";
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
      row.appendChild(left);
      list.appendChild(row);
    });
  }catch(err){list.innerHTML=`<p class="err">${escHtml(err.message)}</p>`}
}

async function loadRfqConversations(rfqId, listEl, threadEl) {
  listEl.innerHTML = "";
  try {
    const allConvs = await api(`/rfqs/${rfqId}/conversations`);
    const convs = messageUnreadOnly ? allConvs.filter(c => c.unread > 0) : allConvs;
    if (!convs.length) {
      listEl.appendChild(h("p", { class: "muted" }, allConvs.length ? "Okunmamış sohbet yok." : "Henüz davet edilmiş tedarikçi yok. Link ürettiğinizde burada sohbet başlatabilirsiniz."));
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
      if (c.last_message_at) left.appendChild(h("div", { class: "muted", style: "font-size:11px;" }, new Date(c.last_message_at).toLocaleString("tr-TR")));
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
      thread.appendChild(h("div", { class: "muted", style: `font-size:11px;text-align:${mine ? "right" : "left"};` }, (mine ? "Siz" : supplierName) + " · " + new Date(m.created_at).toLocaleString("tr-TR")));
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
  const d = new Date(value);
  return isNaN(d.getTime()) ? String(value) : d.toLocaleString("tr-TR");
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
      const created = new Date().toLocaleString("tr-TR");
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
    <div class="brand">TeklifMotoru</div>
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
<div class="footer">Bu rapor TeklifMotoru üzerindeki son teklif revizyonlarına göre otomatik oluşturulmuştur. Tüm tutarlar KDV hariçtir. Puanlama; fiyat, ödeme vadesi, teslim süresi ve nakliye dahilliğinin belirtilen ağırlıklarına göre hesaplanır. Nihai satın alma kararı KOBİ'ye aittir.</div>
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
    ["TeklifMotoru Teklif Karşılaştırma Raporu"],
    ["Talep", rfq.title],
    ["KOBİ", sme.company_name || ""],
    ["Kategori", rfq.category_label || rfq.category || ""],
    ["Rapor tarihi", new Date().toLocaleString("tr-TR")],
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<meta name="description" content="Tedarikçi teklif formu: üye olmadan fiyat teklifi gönderin."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>Teklif Ver — TeklifMotoru</title>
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
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifMotoru</span></a>
  <div class="userbar"><a href="/tedarikci">Tedarikçi Paneli</a></div>
</header>
<main>
<div class="card" id="loading">Yükleniyor…</div>
<div class="card" id="error" hidden></div>
<div class="card" id="form-view" hidden>
<h2 id="title"></h2>
<p id="desc"></p>
<p id="deadline" class="muted"></p>
<div id="rejected-banner" hidden style="background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;border-radius:10px;padding:12px;margin:12px 0;">
<strong>KOBİ bu teklifi reddetti.</strong>
<div id="rejection-reason" style="margin-top:4px;"></div>
<div style="margin-top:4px;">Talebi gözden geçirip aşağıdaki formdan teklifinizi revize edebilirsiniz.</div>
</div>
<hr/>
<form id="quote-form">
<h3>Kalem Fiyatları (KDV Hariç, Birim Fiyat)</h3>
<div id="item-rows"></div>
<label>Teslim Süresi (gün) <input type="number" id="delivery_days" value="3" required/></label>
<label>Ödeme Vadesi (gün) <input type="number" id="payment_terms_days" value="0" required/></label>
<label class="checkbox"><input type="checkbox" id="shipping_included"/> Nakliye fiyata dahil</label>
<label>Not <textarea id="notes"></textarea></label>
<button type="submit">Teklifi Gönder</button>
</form>
</div>
<div class="card" id="success" hidden>
<h2>✅ Teklifiniz alındı</h2>
<p>KOBİ sizinle iletişime geçecektir. <a href="/tedarikci">Tedarikçi Paneline git</a></p>
</div>
<div class="card" id="messages-view" hidden>
<h2>Sorular ve Mesajlar</h2>
<p class="muted">Bu konuşma TeklifMotoru içinde kalır. KOBİ'ye sorularınızı buradan yazın; fiyat, vade veya teslim süresi değişikliklerini lütfen yukarıdaki teklif formundan güncelleyin.</p>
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
(async()=>{
  try{
    const info=await api(`/public/magic/${token}`);
    document.getElementById("loading").hidden=true;
    if(!info.can_edit){
      const err=document.getElementById("error");
      err.hidden=false;
      if(info.rejected){
        err.innerHTML="<h2>Teklifiniz reddedildi</h2><p>Talep kapandığı veya süresi dolduğu için teklifiniz artık revize edilemiyor.</p>";
      } else {
        err.innerHTML="<h2>Bu teklif artık güncellenemiyor</h2><p>"+(info.used?"Talep kapandı veya süresi doldu.":"Bu link kullanılamıyor.")+"</p>";
      }
      return;
    }
    const existing=info.existing_quote;
    document.getElementById("form-view").hidden=false;
    document.getElementById("title").textContent=info.rfq.title;
    document.getElementById("desc").textContent=(info.rfq.category_label?"Kategori: "+info.rfq.category_label+(info.rfq.description?" — ":""):"")+(info.rfq.description||"");
    if(info.rfq.deadline){const dt=new Date(info.rfq.deadline);document.getElementById("deadline").textContent="Son teklif tarihi: "+dt.toLocaleString("tr-TR")}
    if(existing){
      document.getElementById("delivery_days").value=existing.delivery_days;
      document.getElementById("payment_terms_days").value=existing.payment_terms_days;
      document.getElementById("shipping_included").checked=existing.shipping_included;
      document.getElementById("notes").value=existing.notes||"";
      const submitBtn=document.querySelector("#quote-form button[type=submit]");
      if(submitBtn) submitBtn.textContent=info.rejected?"Teklifi Revize Et":"Teklifi Güncelle";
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
    info.rfq.items.forEach(it=>{
      const row=document.createElement("div");
      row.className="item-row";
      row.dataset.itemId=it.id;
      const price=priceByItem[it.id]!==undefined?priceByItem[it.id]:"";
      const label=document.createElement("span");
      label.textContent=it.product_name+" — "+it.quantity+" "+it.unit;
      const priceInput=document.createElement("input");
      priceInput.type="number"; priceInput.step="0.01"; priceInput.placeholder="Birim fiyat (TL)";
      priceInput.className="price-input"; priceInput.required=true; priceInput.value=price===""?"":String(price);
      row.appendChild(label); row.appendChild(priceInput);
      rowsWrap.appendChild(row);
    });
    document.getElementById("quote-form").onsubmit=async(e)=>{
      e.preventDefault();
      const items=[...document.querySelectorAll("#item-rows .item-row")].map(r=>({rfq_item_id:parseInt(r.dataset.itemId),unit_price:parseFloat(r.querySelector(".price-input").value)}));
      const body={delivery_days:parseInt(document.getElementById("delivery_days").value),payment_terms_days:parseInt(document.getElementById("payment_terms_days").value),shipping_included:document.getElementById("shipping_included").checked,notes:document.getElementById("notes").value||null,items};
      try{
        const res=await api(`/public/magic/${token}/quote`,{method:"POST",body:JSON.stringify(body)});
        document.getElementById("form-view").hidden=true;
        const success=document.getElementById("success");
        success.hidden=false;
        const h2=success.querySelector("h2");
        if(h2) h2.textContent=res.updated?"✅ Teklifiniz güncellendi":"✅ Teklifiniz alındı";
      }catch(err){alert(err.message)}
    };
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
        meta.textContent=(mine?"Siz":"KOBİ")+" · "+new Date(m.created_at).toLocaleString("tr-TR");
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<meta name="description" content="Tedarikçi paneli: gelen teklif taleplerini ve verdiğiniz teklifleri takip edin."/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>Tedarikçi Paneli — TeklifMotoru</title>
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
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifMotoru</span></a>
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
<label>E-posta <input type="email" id="sup_forgot_email" required/></label>
<p class="muted" style="margin-top:-4px;">Kayıtlı e-posta adresinize 30 dakika geçerli bir sıfırlama bağlantısı gönderilir.</p>
<button type="submit">Sıfırlama Bağlantısı Gönder</button>
<button type="button" id="sup-hide-forgot" style="background:#e2e8f0;color:#334155;box-shadow:none;">Geri</button>
<p id="sup-forgot-msg" class="muted"></p>
</form>
</section>
<section id="panel-view" hidden>
<div class="card" data-sup-section="profile">
<h2>Performans Puanınız <span id="supplier-rating-badge" class="badge" style="vertical-align:middle;"></span></h2>
<div id="supplier-rating">Yükleniyor...</div>
</div>
<div class="card" data-sup-section="notifications">
<h2>Bildirimler <span id="sup-notif-count" class="badge" style="vertical-align:middle;"></span></h2>
<div id="portal-notif-list"></div>
</div>
<div class="card" data-sup-section="profile">
<h2>İlgilendiğim Kategoriler</h2>
<p class="muted">Sadece seçtiğiniz kategorilerdeki teklif talepleri size gösterilir.</p>
<div id="portal-categories" style="display:grid;grid-template-columns:1fr 1fr;gap:6px 12px;margin-bottom:10px;"></div>
<button type="button" id="save-categories">Kategorileri Kaydet</button>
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
document.getElementById("sup-forgot-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("sup_forgot_email").value;const msg=document.getElementById("sup-forgot-msg");try{const data=await api("/supplier/forgot-password",{method:"POST",body:JSON.stringify({email})});msg.textContent=data.email_enabled?"Eğer bu e-posta kayıtlıysa 30 dakika geçerli sıfırlama bağlantısı gönderildi. Gelen kutunuzu ve spam klasörünü kontrol edin.":"Otomatik e-posta şu an kapalı. Şifre sıfırlama için TeklifMotoru yöneticisiyle iletişime geçin.";}catch(err){msg.textContent=err.message;}};
async function logout(){try{if(token)await api("/supplier/logout",{method:"POST"});}catch(e){}token=null;localStorage.removeItem("sup_token");localStorage.removeItem("sup_name");location.reload()}
function setSupTab(name){document.querySelectorAll("#sup-tabbar button").forEach(b=>b.classList.toggle("active",b.dataset.supTab===name));document.querySelectorAll("#panel-view [data-sup-section]").forEach(c=>c.classList.toggle("sup-active",c.dataset.supSection===name));}
document.querySelectorAll("#sup-tabbar button").forEach(b=>b.addEventListener("click",()=>setSupTab(b.dataset.supTab)));
async function loadPanel() {
  document.getElementById("auth-view").hidden = true;
  document.getElementById("panel-view").hidden = false;
  if(!document.querySelector("#panel-view .sup-active")) setSupTab("incoming");
  document.getElementById("userbar").innerHTML = `<span>${escHtml(localStorage.getItem("sup_name") || "")}</span> <button onclick="logout()">Çıkış</button>`;
  loadSupplierNotifications();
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
    let html = '<table><thead><tr><th>Talep</th><th>KOBİ</th><th>Toplam</th><th>Vade</th><th>Teslim</th><th>Durum</th></tr></thead><tbody>';
    data.my_quotes.forEach(q => {
      const st = { pending: "Değerlendiriliyor", won: "Kazandınız 🎉", lost: "Kazanılmadı", rejected: "Reddedildi – revize edebilirsiniz" }[q.status];
      const badgeClass = q.status === "rejected" ? "expired" : q.status;
      const reason = q.status === "rejected" && q.rejection_reason ? `<div class="muted">Neden: ${esc(q.rejection_reason)}</div>` : "";
      html += `<tr><td>${esc(q.rfq_title)}</td><td>${esc(q.sme_name)}</td><td>${q.total.toLocaleString("tr-TR")} TL</td><td>${q.payment_terms_days} gün</td><td>${q.delivery_days} gün</td><td><span class="badge ${badgeClass}">${st}</span>${reason}</td></tr>`;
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
      const dt=document.createElement("div"); dt.className="muted"; dt.textContent=n.created_at?new Date(n.created_at).toLocaleString("tr-TR"):""; left.appendChild(dt);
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>KVKK Aydınlatma Metni — TeklifMotoru</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifMotoru</a></header>
<div class="wrap"><div class="card">
<h1>KVKK Aydınlatma Metni</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>Bu aydınlatma metni, 6698 sayılı Kişisel Verilerin Korunması Kanunu kapsamında TeklifMotoru hizmetini kullanan işletmelerin ve tedarikçilerin verilerinin nasıl işlendiğini açıklamak amacıyla hazırlanmıştır.</p>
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>Gizlilik Politikası — TeklifMotoru</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifMotoru</a></header>
<div class="wrap"><div class="card">
<h1>Gizlilik Politikası</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>TeklifMotoru, KOBİ'lerin tedarikçilerden teklif toplamasını ve karşılaştırmasını sağlayan bir web uygulamasıdır.</p>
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
<meta name="apple-mobile-web-app-title" content="TeklifMotoru"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>Kullanım Şartları — TeklifMotoru</title>
<style>*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:#f4f7fb;color:#0f172a;line-height:1.65}header{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff;padding:14px 24px}header a{color:#fff;font-weight:800;font-size:20px;text-decoration:none}.wrap{max-width:860px;margin:0 auto;padding:28px 18px 60px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.08)}h1{font-size:26px;margin:0 0 8px}h2{font-size:17px;margin:22px 0 8px}p,li{color:#334155;font-size:14px}.muted{color:#64748b;font-size:13px}a{color:#2563eb;text-decoration:none}</style>
</head>
<body>
<header><a href="/">TeklifMotoru</a></header>
<div class="wrap"><div class="card">
<h1>Kullanım Şartları</h1>
<p class="muted">Son güncelleme: 27 Aralık 2026 · Taslak metin</p>

<p>TeklifMotoru'nu kullanarak aşağıdaki şartları kabul etmiş olursunuz.</p>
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

ICON_192_B64 = "iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAYAAABS3GwHAAAFvUlEQVR4nO3du24kRRQG4NmVJbKNIGUiVuIV4GkQZMQLzwDEZCCeBl4ByY5wCpEzR4scrLCQNdOX6qpz6nxfCt5pd/9/neq5+XQCAAAAAJjaq1Min3399/vRx8Ayd79+kiJbYQ9S2OdzF7AUoQ5I6Ou4C1KGEAch+HXdDS7C0AcXfEYXYciDCj5RitD1wQSfaEV4fepE+ImYl8NbJvhEngaHTgDhJ3qODiuA8JMhT4cUQPjJkqvmBRB+jtQ6X00LIPz00DJnzQog/PTUKm9NCiD8jNAid7sLIPyMtDd/uwog/ESwJ4fd3goBEW0ugNWfSLbmcVMBhJ+ItuTSFojSVhfA6k9ka/NpAlDaqgJY/clgTU5NAEpbXACrP5kszasJQGmLCmD1J6MluTUBKE0BKO1qAWx/yOxafk0ASlMASlMASlMASrtYADfAzOBSjk0ASlMASlMASlMASlMASlMASlMASlMASlMASrs5FXH7y8ejDyGdt9/8c5rd1AUQ+nbn7+2kZZiyAIJ/3Dl9O1kRprsHEH7nt2wBhN95LlsA4Xe+yxZA+J33sgUQfuf/sAI8/vnbrn8cIriU49QTwOofw23iFxlTFwD2UgBKS1uAzGN3RrdJr8fVArgRJrNr+U07AaAFBaC0RQWwDSKjJbk1AShtcQFMATJZmlcTYEJvfv5h9CGksaoApkCe8FcuweOK97CZABP5f+grl+CwApgCuTyVoFIRHle+g/km7y/3buCRxHMt5E///eHb77tdn48+/+qUwc3WX/ToX9CkWW7pCt+jBJeuX8TMbJ4AR5RA6Ndbu73pWYKeE2JrdkJsgQR/m617+w8/9zCoCM+v+eit0uuRwX36eeHfpsWN7ZsAN8ctMrDn53c/DbrlwQU/hoeBE6BVJvaWp8nrAEsPQvDbaLFyRwr/1oy02D00eyHs2sHY6rQRYdvSQ688NX0l+KWDsurHC3/U1X9pdloups3fCvH84Kz67VQLf69MHfI0qODHlDH8R2fKm+ESmPmmdzQFCE74j6UAgVV5xmckBQiq8k1vTwoQkPD3owCTbk2s/MsoQLDP3Lrp7UsBAn3mNsNkmY0C7Axnq9Da94+hAI0+b7uH8I+jAA0/b7uF8I+lAI0/bzuCZ3y2U4CBK7pnfMZTgEF7es/4xKAAA57Vse+PQwE676eFPxYFOLAER21z3PS2owAdS+CmNx4F6FQC4Y9JAa6w3ZibAiQpQYRjmJECJAig8B9HAYIHUfiPpQCBAyn8x1MASlOAoCuz1b8PBQgYUOHvRwGCBVX4+1KAQIEV/v4UIEhwhX8MBWhEgHNSgAAlUJ5xFKCxtWEW/rEU4ABLQv30/wj/eApwkEsBF/w4DvkbYfxH2GMzAShNAShNAShNASgtbQHOX/40+hCY4HqkLQC0oACUlroAWcfubM6Jr0PqAsCpegEyrz4zOCc//+kLMMNFyOo8wXmfogCzXIxMzpOc72kKMNNFie480XmeqgCzXZyIzpOd35uZL9Jfv78bfSjTOE8W/KkL8NJFU4Z9529WUxeg2sVkvenuAWANBaA0BaA0BaA0BaA0BaA0BaA0BaA0BaA0BaC0iwW4/+O7V/0OBY5xKccmAKUpAKUpAKUpAKVdLYAbYTK7ll8TgNIUgNIWFcA2iIyW5NYEoLTFBTAFyGRpXk0ASltVAFOADNbk1ASgtNUFMAWIbG0+TQBK21QAU4CItuRy8wRQAiLZmkdbIErbVQBTgAj25HD3BFACRtqbvyZbICVghBa5a3YPoAT01CpvTW+ClYAeWuas+bNASsCRWufrkKdBlYAsuTrsdQAlIEOeDn0hTAmInqNu3/356Rc/vu/1WMzhvsN303Z7K4RpQMS8DPn2Z9OAKAvl0K8/VwRG7xBCfP+/ItR1P/hvUIQowAeKUMd9kD++EuIgXqIM87kPEvrnwh3QJUqRx33AsAMAAABwKupfRipcnEfmArAAAAAASUVORK5CYII="

ICON_512_B64 = "iVBORw0KGgoAAAANSUhEUgAAAgAAAAIACAYAAAD0eNT6AAAR1ElEQVR4nO3dvY486VnG4TFaicwRTiFqJE4BjgaZzLHhGAyxMyyOBk4BCUd0aiJnHS0aL8POf3Y++qOq3ud57usKLeTtqZqu+9dvj5enJwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAJjpZ6tfAMc4/fIP37vWwLV+/7tf2Ifh3OAhDDxwJIHQnwBoyNgDFYmCXgRAAwYf6EgQ1CYACjL4wESCoBYBUITRB5KIgfUEwEJGH0AMrCIADmb0AT7mZOA4AuAghh/gekJgfwJgR0Yf4HFiYB8CYAeGH2B7QmBbAmBDhh9gf0JgGwJgA4Yf4HhC4DEC4AGGH2A9IXAfAXAHww9QjxC4zZ/d+H8fz/gD1OT5fBsnAFfyiwXQh9OArwmALxh+gL6EwMd8BfAJ4w/Qm+f4x5wAvMMvDMA8TgO+5QTgDeMPMJPn+7cEwCt+OQBm85z/ka8A/EIARPr9734RvYHxJwBqECDT6Zd/+P4pWHQApN98gHSn4B2IPP5IvuEAvC/tK4G4EwDjD8B70vYhKgDSbi4AtzkF7URMACTdVADudwrZi4gASLmZAGzjFLAb4wMg4SYCsL3T8P0YHQDTbx4A+zoN3pGxATD5pgFwnNPQPRkZAFNvFgBrnAbuyrgAmHiTAFjvNGxfRgXAtJsDQC2nQTszJgAm3RQA6joN2ZsRATDlZgDQw2nA7rQPgAk3AYB+Ts33p3UAdL/4APR2arxDbQOg80UHYI5T0z1qGQBdLzYAM50a7lLLAAAAwgKgY2UBMF+3fWoVAN0uLgBZTo12qk0AdLqoAOQ6NdmrNgEAAIQFQJeaAoAuu1U+ADpcRADotl+lA6D6xQOArjtWOgAAgLAAqFxNANB9z0oGQNWLBQBTdq1kAAAAYQFQsZIAYNq+lQsAACAsAKrVEQBM3bkyAVDpogDA9L0rEwAAQFgAVKkhAEjZvRIBAACEBUCFCgKAtP1bHgAAQFgArK4fAEjdQScAABBoWQD49A8AT8v20AkAAARaEgA+/QPA2l10AgAAgQQAAAQ6PAAc/wPA+n10AgAAgQ4NAJ/+AaDGTjoBAIBAAgAAAh0WAI7/AaDOXjoBAIBAAgAAAh0SAI7/AaDWbjoBAIBAAgAAAu0eAI7/AaDefjoBAIBAAgAAAgkAAAi0awD4/h8Aau6oEwAACCQAACCQAACAQLsFgO//AaDunjoBAIBAAgAAAgkAAAgkAAAg0C4B4A8AAaD2rjoBAIBAAgAAAgkAAAgkAAAgkAAAgEACAAACCQAACLR5APh3AADA9rbeVycAABBIAABAIAEAAIEEAAAEEgAAEEgAAEAgAQAAgQQAAAQSAAAQSAAAQCABAACBBAAABBIAABBIAABAIAEAAIEEAAAEEgAAEEgAAEAgAQAAgQQAAAT6bvULIMt//etfrH4JUNpf/8P/rH4JhBAA7Mrgw2PvGUHAXgQAmzP6sM/7SQywJQHAJow+7E8MsCUBwEMMP6x97zkV4F4CgLsYfqhBCHAv/zNAbmb8oR7vS27lBICrecBAbU4DuIUTAK5i/KEP71euIQD4kocJ9ON9y1d8BcCHPECgN18J8BknALzL+MMc3s8cEgCX//y3rf8rOZiHBczjfd3fZeN9dQLANzwkYC7vb14TAAAQSADw/3w6gPm8z3khAPgTDwXI4f3OMwGAhwEEEgEIAAAIJADC+RQAubz/s+0SAP5dAD148wOeAz3ssatOAAAgkAAIpfoBz4NsAgAAAgmAQD79A54L7BYA/hAQAOruqRMAAAgkAMI4/gc8H3gmAAAg0K4B4O8AAKDmjjoBCOL4H/Cc4IUAAIBAAgAAAu0eAP4OAADq7acTgBC+/wc8L3hNAABAoEMCwNcAAFBrN50AAEAgAQAAgQ4LAF8DAECdvXQCAACBBAAABDo0AHwNAAA1dtIJAAAEOjwAnAIAwPp9dAIAAIEEAAAEWhIAvgYAgLW76AQAAAItCwCnAMDefv7b37jIlHdZ8On/mRMAYPT4iwAoGABOAYA9vB19EUBVl0Wf/p85AQBG+Wjsn/9zIQCFAsApAHAkEUAVl4Wf/ksEAMDR4y4CoEgArK4goL9bR10EkL57JQIA4BH3jrkIIFmZAKhQQ0A/j464Pw4kde/KBECliwL0sOUneKcBpO1cqQAAWEkEkKRcAFSqIyBvrEUAKftWLgAAVo+0CCDBd09FK+nP/+bvV7+MYWX564NeCTyNGOeXf84ff/VPT4m+eqZ4Rvf+9F82AJ6JgM+vDSRa8cn8+Z+ZGgG3PodEQa9ndtkAoP4vDxxp5bG8CLjO22eVIKitdACkngIYfKj3nbwIuJ0geCr9PC8dAEkRUPmXBPhB+t8FbPmc81xfr3wATI4Aow89Pv2/5TTgcdNj4NLgQ12LAJikwy8FVFFx/F+IgO1Mj4Gq2vx7ALoP5/Pr7/4zwJEqj3+n19jNhGflpcnrb3UC0O2rgC6/BFBNp2F1ErCPrqcCl0bP/TYnAJ0u7oSChVU6jf8L/x8F99XlmXpp8BpbB0BlXX5JgX10jJdOPGO31TIAqo2sX0rYxoQBnfAzVFfxmXsp9nrGBkCVi13xlxC6mjKc/h0Bec/gS4HXEBUAKy96lV86mML40/WZfGm8Ba0DYMXF73yzoSLjz1bsQVgAHHXTfeqH7U0Zf+o46ll9GfBhcEQA7HkzDD/wFd/717Pns/syYPxHBcAeN2XKTYaKpnz6N/612YWQANjqZvvUD/sy/hxpq2f6ZdiHwnEB8OhNmnaDoRrjzyq2ISAA7r3Rxh/2ZfxZzTYEBMAtN9qRP+xvyvjT3y3P/MvgU+HRAXDNzZt8c6GKSePvj/7muITvw/gA+OwmTr+5wLaM/zyX4H2ICIC3N9ORPxxnyqd/4z/X5c1XAgnj/+y7pyApNxWqMP50cgnbiJgTAOBYxh9qEwDA5ow/1CcAgE1NGX+YTgAAvMMf/TGdAAA2M+XTv/EngQAANmH8oRcBADzM+EM/AgB4iPGHngQA8JQ+/pBIAABP6ePvj/5IJACAaMafVAIAiP30b/xJJgCAmxh/mEEAwAOmjGHaz+uTPwgAeHgMp4ziV1J+TkjhBAA2GMPp4zjp5/PpH34gAGCjMZw0klMZf/iRAIAbfDXyEyNgys9k/OFbAgA2HsIpgznpZzH+8FMCAIKGMPFnNv7wPgEAX4zgPUPYfTy7v/4Xxh8+JgBgpxHsOqJdXzdwGwEAO45gtzHt9no/49M/fE4AwM4jOGlUuzD+8DUBAAeMdYcI6PAar2H84ToCAA4awMoDW/m13cL4w/UEABw4gBWHtuJruofxh9sIAOIdPYCVBrfSawGOJQCItmoAKwxvhdewFZ/+4XYCgFiTBjCZ8Yf7CAAiVRj/la+hws+/BeMP9xMAxKk0fiteS6Wf/xHGHx4jAIhx77/Xf29HvqaKP/89jD88TgAQofrwHfH6ql+Daxl/2IYAYLwuw7fn6+xyDYDjCABG6zZ8e7zebtfgMz79w3YEAGN1Hb6ur3tvxh+2JQAYqfuIpv6/I/6I8YftCQDGmTJ6j/4cU66D8Yd9CADGMRjGH/iaAGCkKRFwz6f4KZ/8gX0JAMZKjIBJ4z/l/kFVAoDRpozIpGFPum9QmQBgvJQImBIJU+4XVCcAoJGPRt74A7cSAESY9Kny7dgbf+AeAoAYEyPA+AP3EgBEmRgBAPcQAMSZFAETuB+whgAgktGpwX2AdQQAsYyP6w/JBADRRIDrDqkEAPFEwLFcb6hBAIBRAgIJAOAwPv1DHQIA/o9x2pfrC7UIAHjFSO3DdYV6BAC8Yay25XpCTQIA3mG0tuE6Ql0CAD5gvB7j+kFtAgA+YcSAqQQAfEEE3M41g/oEAFzBoF3PtYIeBABcybC5RjCJAAA2IZCgFwEANzByrgtMIQDgRiIAmEAAwB1EgGsB3QkAuJMIcA2gMwEAD0iOgOSfHSYQAPCgxCFM/JlhGgEAG0gaxKSfFSYTALARwwh0IgBgQ9MjYPrPB0kEAHAV4w+zCADY2MShnPgzQToBADuYNJiTfhbgRwIAdjJhOCf8DMD7BADsqPOAdn7twNcEAOzMkAIVCQA4QLcI6PZ6gdsJADhIl1Ht8jqBxwgAOFD1ca3++oDtCAA4WNWRrfq6gH0IAMD4QyABAAv4tA2sJgAgPAKqvA7gWAIAgsd39T8fWEcAwGKrRtj4QzYBAAUcOcbP/yzjDwgAKOKIYTb8wAsBAMXsNdLGH3hNAEBBW4+18Qfe+u4n/wlQwsto//y3v3n4vwPgLQEAxb0e8WtiwOgD1xAA0IhxB7bibwAAIJAAAIBAAgAAAgkAAAgkAAAgkAAAgEACAAACCQAACCQAQvzV3/3L6pcANOF5kUEAAEAgAQAAgQQAAAQSAEF8rwd4TvBCAABAIAEAAIEEQBhfAwCeDzwTAAAQSAAAQCABEMjXAIDnAgIAAAIJgFBOAQDPg2wCAAACCYBgTgEAz4FcAiCcNz/k8v7PJgAAIJAAwKcACOTTPwKAP/EwgBze7zwTAHgoQBDjzwsBAACBBADf8OkA5vL+5jUBwE94SMA83te8JQB4l4cFzOH9zHu+e/c/hVcPjf/+91+7HtCQ4eczTgD4kocI9ON9y1cEAFfxMIE+vF+5hq8AuJqvBKA2w88tnABwMw8ZqMf7kls5AeAuTgOgBsPPvQQADxECsIbh51ECgM0fRv5ng7APo8+WBACbEwOwz/sJtiQAOPTh5XQAbnvPwF4EAIfycAOowf8MEAACCQAACCQAACCQAACAQAIAAAIJAAAIJAAAIJAAAIBAAgAAAgkAAAgkAAAgkAAAgEACAAACCQAACCQAACCQAACAQAIAAAIJAAAIJAAAIJAAAIBAAgAAAm0eAOf/+Mefbf3fCQDpzhvvqxMAAAgkAAAgkAAAgEACAAACCQAACCQAACCQAACAQLsEgH8XAADU3lUnAAAQSAAAQCABAACBBAAABNotAPwhIADU3VMnAAAQSAAAQCABAACBdg0AfwcAADV31AkAAAQSAAAQSAAAQKDdA8DfAQBAvf10AgAAgQQAAAQ6JAB8DQAAtXbTCQAABBIAABDosADwNQAA1NlLJwAAEEgAAECgQwPA1wAAUGMnnQAAQKDDA8ApAACs30cnAAAQSAAAQKAlAeBrAABYu4tOAAAg0LIAcAoAAE/L9tAJAAAEWhoATgEASHZe9On/mRMAAAi0PACcAgCQ6Lzw03+JAAAAQgNgdQUBQNrulQgAACA0ACrUEACk7F2ZAKh0UQBg+s6VCgAAIDQAKtURAEzdt3IBAACEBkC1SgKAabtWMgCqXiwAmLJnZQMAAAgNgKrVBADdd6x0AFS/eADQdb/KB0CHiwgA3XarRQAAAKEB0KGmAODcZK/aBECniwpApnOjnWoVAN0uLgA5zs32qV0AAAChAdCtsgCY7dxwl1oGQNeLDcA856Z71DYAOl90AGY4N96h1gHQ/eID0Ne5+f60D4AJNwGAXs4DdmdEAEy5GQDUdx6yN2MCYNJNAaCm86CdGRUA024OAHWch+3LuACYeJMAWOs8cFdGBsDUmwXA8c5D92RsAEy+aQAc4zx4R0YHwPSbB8B+zsP3Y3wAJNxEALZ1DtiNiABIuZkAPO4cshcxAZB0UwG4zzloJ6ICIO3mAnC9c9g+RP2wb/3l3/7z96tfAwBrncOGP/YE4LXUmw7AD5J3IDoA0m8+QLJz+PM/+od/y1cCAPOlD/+L+BOA1/xSAMzmOf8jAfCGXw6AmTzfv+UY5BO+EgDoz/C/zwnAJ/zSAPTmOf4xJwBXchoA0Ifh/5oAuJEQAKjL8F/PVwA38ssFUJPn822cADzAaQDAeob/PgJgA0IA4HiG/zECYENCAGB/hn8bAmAHQgBge4Z/WwJgR0IA4HGGfx8C4CBiAOB6Rn9/AuBgQgDgY4b/OAJgITEAYPRXEQBFiAEgiU/66wmAgsQAMJHRr0UANCAIgI4Mfm0CoCFBAFRk8HsRAEOIAuBIxr4/ARBCIAC3MPAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAwNMM/wszQix9T6p1uAAAAABJRU5ErkJggg=="

UI_JS = r"""(function () {
  if (window.TMUI) return;
  const css = `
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
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "tm-cancel";
      cancel.textContent = opts.cancelText || "Vazgeç";
      const ok = document.createElement("button");
      ok.type = "button";
      ok.className = "tm-ok" + (opts.danger ? " tm-danger" : "");
      ok.textContent = opts.confirmText || "Tamam";
      actions.appendChild(cancel);
      actions.appendChild(ok);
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
        if (e.key === "Escape") { e.preventDefault(); close(opts.input ? null : false); }
        else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ok.click(); }
      }
      cancel.addEventListener("click", () => close(opts.input ? null : false));
      ok.addEventListener("click", () => close(opts.input ? input.value : true));
      backdrop.addEventListener("mousedown", (e) => { if (e.target === backdrop) close(opts.input ? null : false); });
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
  window.TMUI = { toast, confirm: window.uiConfirm, prompt: window.uiPrompt, enhancePasswordInputs, renderPasswordRules, passwordRuleState };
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
<title>Şifre Sıfırla — TeklifMotoru</title>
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
  <a class="brand" href="/"><span class="brand-mark">T</span><span>TeklifMotoru</span></a>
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
<title>Yönetim Paneli — TeklifMotoru</title>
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
    <div class="brand-row"><div class="logo">TM</div><div><strong>TeklifMotoru</strong><span>Yönetim Paneli</span></div></div>
    <h1>Yönetici girişi</h1>
    <p class="muted">Bu alan yalnızca yetkili yöneticiler içindir.</p>
    <div id="login-error" class="error-box" hidden></div>
    <form id="login-form">
      <label>E-posta <input type="email" id="login-email" autocomplete="username" required/></label>
      <label>Şifre <input type="password" id="login-password" autocomplete="current-password" required/></label>
      <button type="submit" class="btn primary wide">Giriş Yap</button>
    </form>
    <a class="back-link" href="/">← Ana sayfaya dön</a>
  </div>
</section>

<div id="admin-app" hidden>
<header class="topbar">
  <a class="brand" href="/yonetim"><span class="brand-mark">TM</span> TeklifMotoru <span class="tag">Yönetim</span></a>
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
      <div class="panel-head"><div><h1>KOBİ'ler</h1><p class="muted">Kayıtlı KOBİ hesapları. Mevcut şifreler görüntülenemez; gerekirse güvenli geçici şifre oluşturulur.</p></div><button type="button" class="btn ghost small" id="refresh-smes">Yenile</button></div>
      <div class="toolbar"><input type="search" id="sme-search" placeholder="Firma veya e-posta ara"/><span id="sme-count" class="muted"></span></div>
      <div class="card table-card"><div class="table-wrap"><table><thead><tr><th>Firma</th><th>E-posta</th><th>Kayıt</th><th>Talep</th><th>Tedarikçi</th><th></th></tr></thead><tbody id="sme-rows"></tbody></table></div></div>
    </section>
    <section data-panel="suppliers" hidden>
      <div class="panel-head"><div><h1>Tedarikçiler</h1><p class="muted">Tedarikçi paneli hesabı olan e-postalar. Aynı e-posta birden fazla KOBİ listesinde yer alabilir.</p></div><button type="button" class="btn ghost small" id="refresh-suppliers">Yenile</button></div>
      <div class="toolbar"><input type="search" id="supplier-search" placeholder="Firma, e-posta, şehir veya kategori ara"/><span id="supplier-count" class="muted"></span></div>
      <div class="card table-card"><div class="table-wrap"><table><thead><tr><th>Firma</th><th>E-posta</th><th>Şehir</th><th>Kategoriler</th><th>KOBİ bağlantısı</th><th>Kayıt</th><th></th></tr></thead><tbody id="supplier-rows"></tbody></table></div></div>
    </section>
    <section data-panel="rfqs" hidden>
      <div class="panel-head"><div><h1>Talepler</h1><p class="muted">Tüm KOBİ'lerin oluşturduğu talepler. Teklif tutarları ve içerikleri burada gösterilmez.</p></div><button type="button" class="btn ghost small" id="refresh-rfqs">Yenile</button></div>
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

<script src="/ui.js"></script>
<script>
(function () {
  "use strict";
  var API = "/api";
  var adminToken = localStorage.getItem("admin_token") || "";
  var currentView = "overview";
  var currentAdmin = null;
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
    var d = parseUtc(iso);
    if (!d || isNaN(d.getTime())) return "—";
    return d.toLocaleString("tr-TR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  function actionLabel(a) {
    return ({
      admin_login: "Yönetici girişi",
      sme_password_reset: "KOBİ şifresi sıfırlandı",
      supplier_password_reset: "Tedarikçi şifresi sıfırlandı",
      admin_added: "Yönetici eklendi",
      admin_password_changed: "Yönetici şifresi değiştirildi",
      admin_logout: "Yönetici çıkışı"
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
    else if (view === "admins") loadAdmins();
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
    modalSecretNote.textContent = "Bu şifreyi güvenli bir kanaldan kullanıcıya iletin. Pencere kapatıldıktan sonra şifre tekrar görüntülenemez; gerekirse yeni bir sıfırlama yapabilirsiniz.";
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
    var email = document.getElementById("login-email").value.trim();
    var password = document.getElementById("login-password").value;
    loginError.hidden = true;
    TMUI.busy(btn, true, "Giriş yapılıyor...");
    try {
      var res = await fetch(API + "/admin/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email, password: password })
      });
      var data = null;
      try { data = await res.json(); } catch (err) {}
      if (!res.ok) throw new Error((data && typeof data.detail === "string") ? data.detail : "Giriş yapılamadı.");
      adminToken = data.token;
      localStorage.setItem("admin_token", adminToken);
      document.getElementById("login-password").value = "";
      showApp(data.admin);
    } catch (err) {
      loginError.textContent = err.message || "Giriş yapılamadı.";
      loginError.hidden = false;
    } finally {
      TMUI.busy(btn, false);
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
        { label: "KOBİ hesabı", value: s.smes, sub: s.new_smes_7d + " yeni (7 gün)" },
        { label: "Tedarikçi hesabı", value: s.supplier_accounts, sub: s.supplier_rows + " tedarikçi kaydı" },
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
        return '<tr>' +
          '<td class="strong">' + esc(x.company_name) + '</td>' +
          '<td>' + esc(x.email) + '</td>' +
          '<td class="nowrap">' + esc(fmtDate(x.created_at)) + '</td>' +
          '<td>' + esc(x.rfq_count) + '</td>' +
          '<td>' + esc(x.supplier_count) + '</td>' +
          '<td class="nowrap"><button type="button" class="btn small" data-reset-kind="sme" data-id="' + esc(x.id) + '" data-email="' + esc(x.email) + '" data-name="' + esc(x.company_name) + '">Şifre Sıfırla</button></td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="6"><div class="empty">' + (q ? "Aramaya uygun KOBİ bulunamadı." : "Henüz KOBİ yok.") + '</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="6"><div class="empty">' + esc(err.message) + '</div></td></tr>';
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
        return '<tr>' +
          '<td class="strong">' + esc(x.name) + '</td>' +
          '<td>' + esc(x.email) + '</td>' +
          '<td>' + esc(x.city || "—") + '</td>' +
          '<td>' + esc((x.categories || []).join(", ") || "—") + '</td>' +
          '<td>' + owner + '</td>' +
          '<td class="nowrap">' + esc(fmtDate(x.created_at)) + '</td>' +
          '<td class="nowrap"><button type="button" class="btn small" data-reset-kind="supplier" data-email="' + esc(x.email) + '" data-name="' + esc(x.name) + '">Şifre Sıfırla</button></td>' +
          '</tr>';
      }).join("") : '<tr><td colspan="7"><div class="empty">' + (q ? "Aramaya uygun tedarikçi hesabı bulunamadı." : "Henüz tedarikçi hesabı yok.") + '</div></td></tr>';
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="7"><div class="empty">' + esc(err.message) + '</div></td></tr>';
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
    ".tm-install-btn{position:fixed;right:18px;bottom:calc(18px + env(safe-area-inset-bottom));z-index:950;border:0;border-radius:999px;background:#0f172a;color:#fff;font:700 13.5px/1 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;padding:12px 16px;box-shadow:0 10px 28px rgba(15,23,42,.32);cursor:pointer;display:inline-flex;align-items:center;gap:8px;}",
    ".tm-install-btn:active{transform:scale(.98);}",
    ".tm-install-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.6);z-index:100002;display:flex;align-items:center;justify-content:center;padding:18px;}",
    ".tm-install-sheet{background:#fff;color:#0f172a;border-radius:18px;box-shadow:0 26px 70px rgba(15,23,42,.4);width:min(430px,100%);padding:24px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;}",
    ".tm-install-sheet h3{margin:0 0 8px;font-size:19px;}",
    ".tm-install-sheet p{margin:0 0 12px;color:#475569;font-size:14px;line-height:1.55;}",
    ".tm-install-sheet ol{margin:0 0 16px;padding-left:20px;color:#334155;font-size:14px;line-height:1.7;}",
    ".tm-install-sheet button{width:100%;border:0;border-radius:11px;background:#2563eb;color:#fff;font-weight:700;font-size:14px;padding:12px;cursor:pointer;}",
    "@media (max-width:640px){.tm-install-btn{right:12px;bottom:calc(16px + env(safe-area-inset-bottom));padding:11px 14px;font-size:13px;}body:has(#app-view:not([hidden])) .tm-install-btn,body:has(#panel-view:not([hidden])) .tm-install-btn{bottom:calc(88px + env(safe-area-inset-bottom));}}"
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
    sheet.innerHTML = "<h3>Telefonuna uygulama olarak ekle</h3><p>TeklifMotoru'nu ana ekranından tek dokunuşla aç; uygulama gibi tam ekran çalışır.</p><ol><li>" + steps.join("</li><li>") + "</li></ol><button type='button'>Anladım</button>";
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
    shown = true;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tm-install-btn";
    btn.textContent = "📲 Uygulamayı Yükle";
    btn.setAttribute("aria-label", "TeklifMotoru'nu uygulama olarak yükle");
    btn.addEventListener("click", async function () {
      if (deferredPrompt) {
        var ev = deferredPrompt;
        deferredPrompt = null;
        ev.prompt();
        try { await ev.userChoice; } catch (e) {}
        if (!isStandalone()) { btn.remove(); shown = false; }
      } else {
        showHelp();
      }
    });
    document.body.appendChild(btn);
  }

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferredPrompt = e;
    mountButton();
  });
  window.addEventListener("appinstalled", function () {
    deferredPrompt = null;
    var b = document.querySelector(".tm-install-btn");
    if (b) b.remove();
    shown = false;
  });
  if (isIOS() && !isStandalone()) {
    setTimeout(mountButton, 1200);
  }
})();"""

OFFLINE_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<meta name="theme-color" content="#1e3a8a"/>
<link rel="manifest" href="/manifest.json"/>
<link rel="apple-touch-icon" href="/icon-192.png"/>
<title>Çevrimdışı — TeklifMotoru</title>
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
  <div class="logo">T</div>
  <h1>Bağlantı yok</h1>
  <p>İnternet bağlantınız yok gibi görünüyor. Bağlantı geri geldiğinde tekrar deneyin.</p>
  <button type="button" onclick="location.reload()">Tekrar Dene</button>
  <div><a href="/">Ana sayfaya dön</a></div>
  <p class="muted">Daha önce açtığınız sayfalar çevrimdışı görüntülenebilir; veri göndermek için bağlantı gerekir.</p>
</div>
</body>
</html>"""

SW_JS = r"""const CACHE = 'teklifmotoru-v2';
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
});"""

MANIFEST = {
    'id': '/',
    'name': 'TeklifMotoru — KOBİ Teklif Yönetimi',
    'short_name': 'TeklifMotoru',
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

@app.get("/", response_class=HTMLResponse)
def landing():
    return LANDING_HTML

@app.get("/kobi", response_class=HTMLResponse)
def index():
    return INDEX_HTML

@app.get("/sifre-sifirla", response_class=HTMLResponse)
def reset_password_page():
    return RESET_HTML

@app.get("/teklif/{token}", response_class=HTMLResponse)
def supplier_form(token: str):
    return SUPPLIER_HTML

@app.get("/tedarikci", response_class=HTMLResponse)
def supplier_portal():
    return SUPPLIER_PORTAL_HTML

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

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
