import os, secrets, hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, List

import jwt
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from sqlalchemy import (create_engine, Column, Integer, String, Float,
                        DateTime, ForeignKey, Text, Boolean)
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me-in-prod")
ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = 60 * 24 * 7
MAGIC_LINK_DAYS = 7
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./teklifmotoru.db")

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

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
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    name = Column(String, nullable=False)
    email = Column(String)
    phone = Column(String)
    password_hash = Column(String, nullable=True)  # Tedarikçi paneli şifresi
    created_at = Column(DateTime, default=utcnow)
    sme = relationship("Sme", back_populates="suppliers")

class Rfq(Base):
    __tablename__ = "rfq"
    id = Column(Integer, primary_key=True)
    sme_id = Column(Integer, ForeignKey("sme.id"), nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text)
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

Base.metadata.create_all(bind=engine)

# Mevcut (eski) SQLite veritabanlarında password_hash sütunu yoksa ekle.
with engine.connect() as _conn:
    try:
        _conn.exec_driver_sql("ALTER TABLE supplier ADD COLUMN password_hash VARCHAR")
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

class RfqItemCreate(BaseModel):
    product_name: str
    quantity: float
    unit: str = "adet"

class RfqCreate(BaseModel):
    title: str
    description: Optional[str] = None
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

# ---------- HELPERS ----------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def hash_password(pw: str) -> str:
    return hashlib.sha256((pw + SECRET_KEY).encode()).hexdigest()

def create_token(sme_id: int) -> str:
    payload = {"sub": str(sme_id), "role": "sme", "exp": utcnow() + timedelta(minutes=ACCESS_TOKEN_MINUTES)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def create_supplier_token(email: str) -> str:
    payload = {"sub": email, "role": "supplier", "exp": utcnow() + timedelta(minutes=ACCESS_TOKEN_MINUTES)}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

bearer = HTTPBearer(auto_error=False)

def get_current_sme(creds: HTTPAuthorizationCredentials = Depends(bearer),
                    db: Session = Depends(get_db)) -> Sme:
    if not creds:
        raise HTTPException(status_code=401, detail="Token gerekli")
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        sme = db.query(Sme).filter(Sme.id == int(payload["sub"])).first()
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token süresi doldu")
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz token")
    if not sme:
        raise HTTPException(status_code=401, detail="Kullanıcı bulunamadı")
    return sme

def get_current_supplier_email(creds: HTTPAuthorizationCredentials = Depends(bearer)) -> str:
    if not creds:
        raise HTTPException(status_code=401, detail="Token gerekli")
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("role") != "supplier":
            raise HTTPException(status_code=401, detail="Tedarikçi token'ı gerekli")
        return payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token süresi doldu")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz token")

def rfq_dict(rfq: Rfq, db: Session) -> dict:
    items = db.query(RfqItem).filter(RfqItem.rfq_id == rfq.id).all()
    links = db.query(MagicLink).filter(MagicLink.rfq_id == rfq.id).all()
    quote_count = db.query(Quote).filter(Quote.rfq_id == rfq.id).count()
    return {
        "id": rfq.id, "title": rfq.title, "description": rfq.description,
        "deadline": rfq.deadline.isoformat() if rfq.deadline else None,
        "status": rfq.status,
        "weights": {"price": rfq.weight_price, "payment": rfq.weight_payment,
                    "delivery": rfq.weight_delivery, "shipping": rfq.weight_shipping},
        "items": [{"id": i.id, "product_name": i.product_name,
                   "quantity": i.quantity, "unit": i.unit} for i in items],
        "magic_links": [{"token": l.token, "supplier_id": l.supplier_id,
                         "supplier_name": l.supplier.name, "used": l.used,
                         "expires_at": l.expires_at.isoformat()} for l in links],
        "quote_count": quote_count,
    }

# ---------- APP ----------
APP_VERSION = "0.2.1"
app = FastAPI(title="TeklifMotoru API", version=APP_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
def health():
    return {"ok": True, "version": APP_VERSION}

# ---------- KOBİ AUTH ----------
@app.post("/api/auth/register")
def register(data: SmeRegister, db: Session = Depends(get_db)):
    if db.query(Sme).filter(Sme.email == data.email).first():
        raise HTTPException(status_code=400, detail="Bu e-posta zaten kayıtlı")
    sme = Sme(email=data.email, hashed_password=hash_password(data.password),
              company_name=data.company_name)
    db.add(sme); db.commit(); db.refresh(sme)
    return {"token": create_token(sme.id),
            "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name}}

@app.post("/api/auth/login")
def login(data: SmeLogin, db: Session = Depends(get_db)):
    sme = db.query(Sme).filter(Sme.email == data.email).first()
    if not sme or sme.hashed_password != hash_password(data.password):
        raise HTTPException(status_code=401, detail="Geçersiz kimlik bilgileri")
    return {"token": create_token(sme.id),
            "sme": {"id": sme.id, "email": sme.email, "company_name": sme.company_name}}

# ---------- SUPPLIERS (KOBİ tarafı) ----------
@app.get("/api/suppliers")
def list_suppliers(sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.sme_id == sme.id).all()
    return [{"id": s.id, "name": s.name, "email": s.email, "phone": s.phone} for s in sups]

@app.post("/api/suppliers")
def add_supplier(data: SupplierCreate, sme: Sme = Depends(get_current_sme),
                 db: Session = Depends(get_db)):
    s = Supplier(sme_id=sme.id, name=data.name, email=data.email, phone=data.phone)
    db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "name": s.name, "email": s.email, "phone": s.phone}

# ---------- RFQ (KOBİ tarafı) ----------
@app.post("/api/rfqs")
def create_rfq(data: RfqCreate, sme: Sme = Depends(get_current_sme),
               db: Session = Depends(get_db)):
    rfq = Rfq(sme_id=sme.id, title=data.title, description=data.description,
              deadline=data.deadline, weight_price=data.weight_price,
              weight_payment=data.weight_payment, weight_delivery=data.weight_delivery,
              weight_shipping=data.weight_shipping)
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
        sup = db.query(Supplier).filter(Supplier.id == sid, Supplier.sme_id == sme.id).first()
        if not sup:
            continue
        token = secrets.token_urlsafe(24)
        db.add(MagicLink(rfq_id=rfq.id, supplier_id=sup.id, token=token,
                         expires_at=utcnow() + timedelta(days=MAGIC_LINK_DAYS)))
        created.append({"supplier_id": sup.id, "supplier_name": sup.name,
                        "supplier_email": sup.email, "token": token, "url": f"/teklif/{token}"})
    db.commit()
    return {"links": created}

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
        out.append({"id": q.id, "supplier": {"id": q.supplier.id, "name": q.supplier.name},
                    "delivery_days": q.delivery_days, "payment_terms_days": q.payment_terms_days,
                    "shipping_included": q.shipping_included, "notes": q.notes,
                    "total": round(total, 2),
                    "items": [{"rfq_item_id": qi.rfq_item_id, "unit_price": qi.unit_price} for qi in qis],
                    "created_at": q.created_at.isoformat()})
    return {"quotes": out}

@app.get("/api/rfqs/{rfq_id}/score")
def score_rfq(rfq_id: int, sme: Sme = Depends(get_current_sme), db: Session = Depends(get_db)):
    rfq = db.query(Rfq).filter(Rfq.id == rfq_id, Rfq.sme_id == sme.id).first()
    if not rfq:
        raise HTTPException(status_code=404, detail="RFQ bulunamadı")
    quotes = db.query(Quote).filter(Quote.rfq_id == rfq_id).all()
    if not quotes:
        return {"scores": [], "message": "Henüz teklif yok"}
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
    db.add(Award(rfq_id=rfq_id, quote_id=q.id))
    rfq.status = "awarded"
    db.commit()
    return {"ok": True, "awarded_supplier": q.supplier.name, "quote_id": q.id}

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
    return {"rfq": {"id": rfq.id, "title": rfq.title, "description": rfq.description,
                    "deadline": rfq.deadline.isoformat() if rfq.deadline else None,
                    "items": [{"id": i.id, "product_name": i.product_name,
                               "quantity": i.quantity, "unit": i.unit} for i in items]},
            "supplier": {"id": link.supplier.id, "name": link.supplier.name},
            "used": link.used}

@app.post("/api/public/magic/{token}/quote")
def submit_quote(token: str, data: QuoteInput, db: Session = Depends(get_db)):
    link = db.query(MagicLink).filter(MagicLink.token == token).first()
    if not link:
        raise HTTPException(status_code=404, detail="Geçersiz link")
    if link.expires_at < utcnow():
        raise HTTPException(status_code=410, detail="Link süresi dolmuş")
    if link.used:
        raise HTTPException(status_code=400, detail="Bu link zaten kullanılmış")
    existing = db.query(Quote).filter(Quote.rfq_id == link.rfq_id,
                                       Quote.supplier_id == link.supplier_id).first()
    if existing:
        raise HTTPException(status_code=400, detail="Bu tedarikçi zaten teklif vermiş")
    q = Quote(rfq_id=link.rfq_id, supplier_id=link.supplier_id,
              delivery_days=data.delivery_days, payment_terms_days=data.payment_terms_days,
              shipping_included=data.shipping_included, notes=data.notes)
    db.add(q); db.flush()
    for it in data.items:
        rfq_item = db.query(RfqItem).filter(RfqItem.id == it.rfq_item_id,
                                             RfqItem.rfq_id == link.rfq_id).first()
        if not rfq_item:
            raise HTTPException(status_code=400, detail="Geçersiz ürün satırı")
        db.add(QuoteItem(quote_id=q.id, rfq_item_id=it.rfq_item_id, unit_price=it.unit_price))
    link.used = True
    db.commit()
    return {"ok": True, "quote_id": q.id}

# ---------- SUPPLIER PORTAL AUTH & PANEL ----------
@app.post("/api/supplier/register")
def supplier_register(data: SupplierAuth, db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.email == data.email).all()
    if not sups:
        raise HTTPException(status_code=404,
                            detail="Bu e-posta ile kayıtlı tedarikçi bulunamadı. Önce bir KOBİ sizi listesine eklemeli.")
    hp = hash_password(data.password)
    for s in sups:
        s.password_hash = hp
    db.commit()
    return {"token": create_supplier_token(data.email), "email": data.email, "name": sups[0].name}

@app.post("/api/supplier/login")
def supplier_login(data: SupplierAuth, db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.email == data.email).all()
    if not sups:
        raise HTTPException(status_code=401, detail="Bu e-posta ile tedarikçi kaydı yok")
    hp = hash_password(data.password)
    if not any(s.password_hash == hp for s in sups):
        raise HTTPException(status_code=401, detail="Şifre hatalı")
    return {"token": create_supplier_token(data.email), "email": data.email, "name": sups[0].name}

@app.get("/api/supplier/panel")
def supplier_panel(email: str = Depends(get_current_supplier_email),
                   db: Session = Depends(get_db)):
    sups = db.query(Supplier).filter(Supplier.email == email).all()
    sup_ids = [s.id for s in sups]
    if not sup_ids:
        return {"name": email, "incoming": [], "my_quotes": []}

    # Gelen talepler (MagicLink)
    links = db.query(MagicLink).filter(MagicLink.supplier_id.in_(sup_ids)).order_by(MagicLink.created_at.desc()).all()
    incoming = []
    for l in links:
        rfq = db.query(Rfq).filter(Rfq.id == l.rfq_id).first()
        sme = db.query(Sme).filter(Sme.id == rfq.sme_id).first()
        q = db.query(Quote).filter(Quote.rfq_id == rfq.id, Quote.supplier_id == l.supplier_id).first()
        incoming.append({
            "token": l.token,
            "rfq_id": rfq.id,
            "rfq_title": rfq.title,
            "sme_name": sme.company_name,
            "status": "quoted" if q else ("expired" if l.expires_at < utcnow() else "pending"),
            "created_at": l.created_at.isoformat(),
            "url": f"/teklif/{l.token}",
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
        my_quotes.append({
            "rfq_title": rfq.title,
            "sme_name": sme.company_name,
            "total": round(total, 2),
            "delivery_days": q.delivery_days,
            "payment_terms_days": q.payment_terms_days,
            "status": "won" if is_winner else ("lost" if rfq.status == "awarded" else "pending"),
        })

    return {"name": sups[0].name, "incoming": incoming, "my_quotes": my_quotes}

# ---------- HTML PAGES ----------
INDEX_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<title>TeklifMotoru — KOBİ Paneli</title>
<style>
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,sans-serif;background:#f5f7fa;color:#1a202c;margin:0;line-height:1.5}
header{background:#1e293b;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{margin:0;font-size:20px}
header a{color:#93c5fd;font-size:14px;margin-right:12px;text-decoration:none}
header button{background:#ef4444;color:#fff;border:none;padding:6px 14px;border-radius:6px;cursor:pointer}
main{max-width:1000px;margin:24px auto;padding:0 16px}
.card{background:#fff;padding:20px;border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:16px}
h2{margin-top:0;font-size:18px}
h3{font-size:15px;margin:16px 0 8px}
label{display:block;margin-bottom:10px;font-size:14px}
input,textarea,select{width:100%;padding:8px 10px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px;margin-top:4px}
textarea{min-height:60px;resize:vertical}
button{background:#2563eb;color:#fff;border:none;padding:8px 16px;border-radius:6px;cursor:pointer;font-size:14px;margin-right:8px}
button:hover{background:#1d4ed8}
.tabs{display:flex;gap:4px;margin-bottom:12px}
.tab{background:#e2e8f0;color:#475569;border:none;padding:8px 16px;border-radius:6px 6px 0 0;cursor:pointer;margin-right:0}
.tab.active{background:#2563eb;color:#fff}
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.item-row{display:grid;grid-template-columns:1fr 80px 80px auto;gap:6px;margin-bottom:6px;align-items:center}
.row{display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid #e2e8f0;gap:10px}
.muted{color:#64748b;font-size:13px}
.err{color:#dc2626}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:8px;border-bottom:1px solid #e2e8f0;text-align:left}
th{background:#f1f5f9}
</style>
</head>
<body>
<header>
  <h1>TeklifMotoru</h1>
  <div id="userbar"></div>
</header>
<main>
<section id="auth-view" class="card">
<h2>Giriş / Kayıt</h2>
<div class="tabs">
<button class="tab active" data-tab="login">Giriş</button>
<button class="tab" data-tab="register">Kayıt Ol</button>
</div>
<form id="auth-form">
<label>E-posta <input type="email" id="email" required/></label>
<label>Şifre <input type="password" id="password" required/></label>
<label id="company-row">Şirket Adı <input type="text" id="company_name"/></label>
<button type="submit">Devam Et</button>
</form>
</section>
<section id="app-view" hidden>
<nav class="tabs">
<button class="tab active" data-view="rfqs">RFQ'lar</button>
<button class="tab" data-view="suppliers">Tedarikçiler</button>
</nav>
<div id="rfqs-view">
<div class="card">
<h2>Yeni Talep (RFQ)</h2>
<form id="rfq-form">
<label>Başlık <input type="text" id="rfq_title" required/></label>
<label>Açıklama <textarea id="rfq_desc"></textarea></label>
<label>Son Teklif Tarihi <input type="datetime-local" id="rfq_deadline"/></label>
<div class="grid-2">
<label>Fiyat Ağırlığı <input type="number" id="w_price" value="50"/></label>
<label>Vade Ağırlığı <input type="number" id="w_payment" value="20"/></label>
<label>Teslim Hızı Ağırlığı <input type="number" id="w_delivery" value="20"/></label>
<label>Nakliye Ağırlığı <input type="number" id="w_shipping" value="10"/></label>
</div>
<h3>Ürünler</h3>
<div id="items"></div>
<button type="button" id="add-item">+ Ürün Ekle</button>
<button type="submit">Talep Oluştur</button>
</form>
</div>
<div class="card"><h2>RFQ Listesi</h2><div id="rfq-list"></div></div>
<div class="card" id="rfq-detail" hidden></div>
</div>
<div id="suppliers-view" hidden>
<div class="card">
<h2>Tedarikçi Ekle</h2>
<form id="supplier-form">
<label>Ad <input type="text" id="sup_name" required/></label>
<label>E-posta (paneli kullanabilmesi için gerekli) <input type="email" id="sup_email" required/></label>
<label>Telefon <input type="text" id="sup_phone"/></label>
<button type="submit">Ekle</button>
</form>
</div>
<div class="card"><h2>Tedarikçi Listesi</h2><div id="supplier-list"></div></div>
</div>
</section>
</main>
<script>
const API="/api";let token=localStorage.getItem("token");let currentView="login";let currentRfq=null;
function h(tag,attrs={},...children){const el=document.createElement(tag);for(const[k,v]of Object.entries(attrs)){if(k==="class")el.className=v;else if(k.startsWith("on"))el.addEventListener(k.slice(2),v);else el.setAttribute(k,v)}for(const c of children){if(typeof c==="string")el.appendChild(document.createTextNode(c));else if(c)el.appendChild(c)}return el}
async function api(path,opts={}){const headers={"Content-Type":"application/json",...(opts.headers||{})};if(token)headers["Authorization"]="Bearer "+token;const res=await fetch(API+path,{...opts,headers});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok)throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));return data}
document.querySelectorAll(".tab[data-tab]").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab[data-tab]").forEach(b=>b.classList.remove("active"));btn.classList.add("active");currentView=btn.dataset.tab;document.getElementById("company-row").style.display=currentView==="register"?"":"none"}});
document.getElementById("company-row").style.display="none";
document.getElementById("auth-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("email").value;const password=document.getElementById("password").value;try{let data;if(currentView==="register"){const company_name=document.getElementById("company_name").value;data=await api("/auth/register",{method:"POST",body:JSON.stringify({email,password,company_name})})}else{data=await api("/auth/login",{method:"POST",body:JSON.stringify({email,password})})}token=data.token;localStorage.setItem("token",token);localStorage.setItem("sme",JSON.stringify(data.sme));showApp()}catch(err){alert(err.message)}};
function logout(){token=null;localStorage.clear();document.getElementById("auth-view").hidden=false;document.getElementById("app-view").hidden=true;document.getElementById("userbar").innerHTML=""}
function showApp(){document.getElementById("auth-view").hidden=true;document.getElementById("app-view").hidden=false;const sme=JSON.parse(localStorage.getItem("sme")||"{}");document.getElementById("userbar").innerHTML=`<a href="/tedarikci">Tedarikçi Paneli</a> <span>${sme.company_name||""}</span> <button onclick="logout()">Çıkış</button>`;loadRfqs();loadSuppliers()}
document.querySelectorAll(".tab[data-view]").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab[data-view]").forEach(b=>b.classList.remove("active"));btn.classList.add("active");const v=btn.dataset.view;document.getElementById("rfqs-view").hidden=v!=="rfqs";document.getElementById("suppliers-view").hidden=v!=="suppliers"}});
function addItemRow(){const wrap=document.getElementById("items");const row=h("div",{class:"item-row"},h("input",{placeholder:"Ürün adı",class:"i-name"}),h("input",{type:"number",placeholder:"Miktar",class:"i-qty",step:"0.01"}),h("input",{placeholder:"Birim",class:"i-unit",value:"adet"}),h("button",{type:"button",onclick:()=>row.remove()},"×"));wrap.appendChild(row)}
document.getElementById("add-item").onclick=addItemRow;addItemRow();
document.getElementById("rfq-form").onsubmit=async(e)=>{e.preventDefault();const items=[...document.querySelectorAll(".item-row")].map(r=>({product_name:r.querySelector(".i-name").value,quantity:parseFloat(r.querySelector(".i-qty").value),unit:r.querySelector(".i-unit").value||"adet"})).filter(i=>i.product_name&&i.quantity>0);const body={title:document.getElementById("rfq_title").value,description:document.getElementById("rfq_desc").value||null,deadline:document.getElementById("rfq_deadline").value?new Date(document.getElementById("rfq_deadline").value).toISOString():null,weight_price:parseFloat(document.getElementById("w_price").value),weight_payment:parseFloat(document.getElementById("w_payment").value),weight_delivery:parseFloat(document.getElementById("w_delivery").value),weight_shipping:parseFloat(document.getElementById("w_shipping").value),items};try{await api("/rfqs",{method:"POST",body:JSON.stringify(body)});e.target.reset();document.getElementById("items").innerHTML="";addItemRow();loadRfqs()}catch(err){alert(err.message)}};
async function loadRfqs(){const list=document.getElementById("rfq-list");try{const rfqs=await api("/rfqs");if(!rfqs.length){list.innerHTML="<p>Henüz talep yok.</p>";return}list.innerHTML="";rfqs.forEach(r=>{const row=h("div",{class:"row"},h("strong",{},r.title),h("span",{},` — ${r.items.length} kalem · ${r.quote_count} teklif · ${r.status}`),h("button",{onclick:()=>openRfq(r.id)},"Detay"));list.appendChild(row)})}catch(err){list.innerHTML=`<p class="err">${err.message}</p>`}}
async function openRfq(id) {
  currentRfq = await api(`/rfqs/${id}`);
  const detail = document.getElementById("rfq-detail");
  detail.hidden = false;
  detail.innerHTML = "";

  detail.appendChild(h("h2", {}, currentRfq.title));
  detail.appendChild(h("p", {}, currentRfq.description || ""));

  const itemsList = h("ul", {});
  currentRfq.items.forEach(i => itemsList.appendChild(h("li", {}, `${i.product_name} — ${i.quantity} ${i.unit}`)));
  detail.appendChild(itemsList);

  detail.appendChild(h("h3", {}, "Sihirli Link Üret"));

  const sups = await api("/suppliers");
  const supBox = h("div", { style: "border:1px solid #cbd5e1;padding:10px;border-radius:6px;margin-bottom:10px;" });
  const checks = [];
  sups.forEach(s => {
    const cb = h("input", { type: "checkbox", value: s.id, style: "width:auto;margin-right:8px;" });
    const lbl = h("label", { style: "display:block;margin:6px 0;cursor:pointer;" }, cb, s.name + (s.email ? " (" + s.email + ")" : ""));
    supBox.appendChild(lbl);
    checks.push(cb);
  });
  detail.appendChild(supBox);

  const linksArea = h("div", { style: "margin-top:10px;" });
  const generateBtn = h("button", {}, "Linkleri Üret");
  generateBtn.addEventListener("click", async () => {
    const ids = checks.filter(c => c.checked).map(c => parseInt(c.value));
    if (!ids.length) { alert("En az bir tedarikçi seçin"); return; }
    const res = await api(`/rfqs/${id}/magic-links`, { method: "POST", body: JSON.stringify({ supplier_ids: ids }) });
    linksArea.innerHTML = "";
    linksArea.appendChild(h("h4", {}, "Oluşturulan Linkler:"));
    res.links.forEach(l => {
      const fullUrl = location.origin + l.url;
      const inp = h("input", { type: "text", value: fullUrl, readonly: "true", style: "width:70%;margin-right:6px;display:inline-block;" });
      const btn = h("button", { type: "button", style: "margin:0;" }, "Kopyala");
      btn.addEventListener("click", () => {
        inp.select();
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(fullUrl);
        else { try { document.execCommand("copy"); } catch (e) {} }
        btn.textContent = "Kopyalandı ✓";
      });
      const row = h("div", { style: "margin-bottom:8px;padding:6px;background:#f8fafc;border-radius:6px;" },
        h("div", { style: "font-weight:bold;font-size:13px;margin-bottom:4px;" }, l.supplier_name), inp, btn);
      linksArea.appendChild(row);
    });
  });
  detail.appendChild(generateBtn);
  detail.appendChild(linksArea);

  detail.appendChild(h("h3", {}, "Gelen Teklifler ve Puanlar"));
  const scoreRes = await api(`/rfqs/${id}/score`);
  if (!scoreRes.scores || !scoreRes.scores.length) {
    detail.appendChild(h("p", {}, "Henüz teklif yok."));
  } else {
    const table = h("table", {});
    const thead = h("thead", {});
    thead.innerHTML = "<tr><th>Tedarikçi</th><th>Toplam</th><th>Fiyat P.</th><th>Vade P.</th><th>Hız P.</th><th>Nakliye P.</th><th>Final</th><th></th></tr>";
    table.appendChild(thead);
    const tbody = h("tbody", {});
    scoreRes.scores.forEach(s => {
      const tr = h("tr", {});
      tr.appendChild(h("td", {}, s.supplier_name + (s.recommended ? " ⭐" : "")));
      tr.appendChild(h("td", {}, s.total.toLocaleString("tr-TR") + " TL"));
      tr.appendChild(h("td", {}, String(s.score_price)));
      tr.appendChild(h("td", {}, String(s.score_payment)));
      tr.appendChild(h("td", {}, String(s.score_delivery)));
      tr.appendChild(h("td", {}, String(s.score_shipping)));
      tr.appendChild(h("td", {}, String(s.final_score)));
      const actionTd = h("td", {});
      if (currentRfq.status !== "awarded") {
        const awardBtn = h("button", {}, "Seç");
        awardBtn.addEventListener("click", async () => {
          if (!confirm(`${s.supplier_name} seçilsin mi?`)) return;
          await api(`/rfqs/${id}/award`, { method: "POST", body: JSON.stringify({ quote_id: s.quote_id }) });
          alert("Seçildi");
          openRfq(id);
        });
        actionTd.appendChild(awardBtn);
      }
      tr.appendChild(actionTd);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    detail.appendChild(table);
  }
}
document.getElementById("supplier-form").onsubmit=async(e)=>{e.preventDefault();try{await api("/suppliers",{method:"POST",body:JSON.stringify({name:document.getElementById("sup_name").value,email:document.getElementById("sup_email").value||null,phone:document.getElementById("sup_phone").value||null})});e.target.reset();loadSuppliers()}catch(err){alert(err.message)}};
async function loadSuppliers(){const list=document.getElementById("supplier-list");try{const sups=await api("/suppliers");list.innerHTML=sups.length?sups.map(s=>`<div class="row"><strong>${s.name}</strong><span>${s.email||""} ${s.phone||""}</span></div>`).join(""):"<p>Henüz tedarikçi yok.</p>"}catch(err){list.innerHTML=`<p class="err">${err.message}</p>`}}
if(token){try{showApp()}catch{logout()}}
</script>
</body>
</html>"""

SUPPLIER_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<title>Teklif Ver — TeklifMotoru</title>
<style>
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,sans-serif;background:#f5f7fa;color:#1a202c;margin:0;line-height:1.5}
header{background:#1e293b;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{margin:0;font-size:20px}
header a{color:#93c5fd;font-size:14px;text-decoration:none}
main{max-width:700px;margin:24px auto;padding:0 16px}
.card{background:#fff;padding:20px;border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:16px}
h2{margin-top:0;font-size:18px}
h3{font-size:15px;margin:16px 0 8px}
label{display:block;margin-bottom:10px;font-size:14px}
input,textarea{width:100%;padding:8px 10px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px;margin-top:4px}
textarea{min-height:60px;resize:vertical}
button{background:#2563eb;color:#fff;border:none;padding:10px 18px;border-radius:6px;cursor:pointer;font-size:14px}
button:hover{background:#1d4ed8}
.item-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid #e2e8f0}
.item-row input{width:140px;margin:0}
.muted{color:#64748b;font-size:13px}
.checkbox{display:flex;align-items:center;gap:6px}
.checkbox input{width:auto;margin:0}
hr{border:none;border-top:1px solid #e2e8f0;margin:16px 0}
</style>
</head>
<body>
<header><h1>TeklifMotoru</h1><a href="/tedarikci">Tedarikçi Paneli</a></header>
<main>
<div class="card" id="loading">Yükleniyor…</div>
<div class="card" id="error" hidden></div>
<div class="card" id="form-view" hidden>
<h2 id="title"></h2>
<p id="desc"></p>
<p id="deadline" class="muted"></p>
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
</main>
<script>
const token=location.pathname.split("/").pop();
async function api(path,opts={}){const res=await fetch("/api"+path,{...opts,headers:{"Content-Type":"application/json",...(opts.headers||{})}});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok)throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));return data}
(async()=>{try{const info=await api(`/public/magic/${token}`);document.getElementById("loading").hidden=true;if(info.used){const err=document.getElementById("error");err.hidden=false;err.innerHTML="<h2>Bu link daha önce kullanılmış</h2>";return}document.getElementById("form-view").hidden=false;document.getElementById("title").textContent=info.rfq.title;document.getElementById("desc").textContent=info.rfq.description||"";if(info.rfq.deadline){const dt=new Date(info.rfq.deadline);document.getElementById("deadline").textContent="Son teklif tarihi: "+dt.toLocaleString("tr-TR")}const rowsWrap=document.getElementById("item-rows");info.rfq.items.forEach(it=>{const row=document.createElement("div");row.className="item-row";row.dataset.itemId=it.id;row.innerHTML=`<span>${it.product_name} — ${it.quantity} ${it.unit}</span> <input type="number" step="0.01" placeholder="Birim fiyat (TL)" class="price-input" required/>`;rowsWrap.appendChild(row)});document.getElementById("quote-form").onsubmit=async(e)=>{e.preventDefault();const items=[...document.querySelectorAll("#item-rows .item-row")].map(r=>({rfq_item_id:parseInt(r.dataset.itemId),unit_price:parseFloat(r.querySelector(".price-input").value)}));const body={delivery_days:parseInt(document.getElementById("delivery_days").value),payment_terms_days:parseInt(document.getElementById("payment_terms_days").value),shipping_included:document.getElementById("shipping_included").checked,notes:document.getElementById("notes").value||null,items};try{await api(`/public/magic/${token}/quote`,{method:"POST",body:JSON.stringify(body)});document.getElementById("form-view").hidden=true;document.getElementById("success").hidden=false}catch(err){alert(err.message)}}}catch(err){document.getElementById("loading").hidden=true;const errEl=document.getElementById("error");errEl.hidden=false;errEl.innerHTML=`<h2>Hata</h2><p>${err.message}</p>`}})();
</script>
</body>
</html>"""

SUPPLIER_PORTAL_HTML = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8"/>
<title>Tedarikçi Paneli — TeklifMotoru</title>
<style>
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,sans-serif;background:#f5f7fa;color:#1a202c;margin:0;line-height:1.5}
header{background:#1e293b;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{margin:0;font-size:20px}
header button{background:#ef4444;color:#fff;border:none;padding:6px 14px;border-radius:6px;cursor:pointer}
main{max-width:900px;margin:24px auto;padding:0 16px}
.card{background:#fff;padding:20px;border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:16px}
h2{margin-top:0;font-size:18px}
h3{font-size:15px;margin:16px 0 8px}
label{display:block;margin-bottom:10px;font-size:14px}
input{width:100%;padding:8px 10px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px;margin-top:4px}
button{background:#2563eb;color:#fff;border:none;padding:8px 16px;border-radius:6px;cursor:pointer;font-size:14px;margin-right:8px}
button:hover{background:#1d4ed8}
.tabs{display:flex;gap:4px;margin-bottom:12px}
.tab{background:#e2e8f0;color:#475569;border:none;padding:8px 16px;border-radius:6px 6px 0 0;cursor:pointer;margin-right:0}
.tab.active{background:#2563eb;color:#fff}
.row{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #e2e8f0;gap:10px}
.badge{padding:2px 8px;border-radius:99px;font-size:12px;font-weight:bold}
.badge.pending{background:#fef3c7;color:#92400e}
.badge.quoted{background:#dbeafe;color:#1e40af}
.badge.expired{background:#fee2e2;color:#991b1b}
.badge.won{background:#dcfce7;color:#166534}
.badge.lost{background:#f1f5f9;color:#475569}
a.btn{display:inline-block;background:#2563eb;color:#fff;text-decoration:none;padding:6px 12px;border-radius:6px;font-size:13px}
a.btn:hover{background:#1d4ed8}
table{width:100%;border-collapse:collapse;font-size:13px;margin-top:10px}
th,td{padding:8px;border-bottom:1px solid #e2e8f0;text-align:left}
th{background:#f1f5f9}
.muted{color:#64748b;font-size:13px}
</style>
</head>
<body>
<header><h1>Tedarikçi Paneli</h1><div id="userbar"></div></header>
<main>
<section id="auth-view" class="card">
<h2>Tedarikçi Girişi</h2>
<p class="muted">Bir KOBİ sizi listesine eklediyse, e-posta adresinizle şifre belirleyip giriş yapabilirsiniz.</p>
<div class="tabs">
<button class="tab active" data-tab="login">Giriş Yap</button>
<button class="tab" data-tab="register">İlk Kez Şifre Belirle</button>
</div>
<form id="auth-form">
<label>E-posta <input type="email" id="email" required/></label>
<label>Şifre <input type="password" id="password" required/></label>
<button type="submit">Devam Et</button>
</form>
</section>
<section id="panel-view" hidden>
<div class="card">
<h2>Size Gelen Teklif Talepleri</h2>
<div id="incoming-list"></div>
</div>
<div class="card">
<h2>Verdiğiniz Teklifler</h2>
<div id="quotes-list"></div>
</div>
</section>
</main>
<script>
const API="/api";let token=localStorage.getItem("sup_token");let mode="login";
document.querySelectorAll(".tab").forEach(btn=>{btn.onclick=()=>{document.querySelectorAll(".tab").forEach(b=>b.classList.remove("active"));btn.classList.add("active");mode=btn.dataset.tab}});
async function api(path,opts={}){const headers={"Content-Type":"application/json",...(opts.headers||{})};if(token)headers["Authorization"]="Bearer "+token;const res=await fetch(API+path,{...opts,headers});const text=await res.text();let data;try{data=JSON.parse(text)}catch{data={detail:text}}if(!res.ok)throw new Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg||JSON.stringify(x)).join("; "):(data.detail||"İstek başarısız"));return data}
document.getElementById("auth-form").onsubmit=async(e)=>{e.preventDefault();const email=document.getElementById("email").value;const password=document.getElementById("password").value;try{const path=mode==="register"?"/supplier/register":"/supplier/login";const data=await api(path,{method:"POST",body:JSON.stringify({email,password})});token=data.token;localStorage.setItem("sup_token",token);localStorage.setItem("sup_name",data.name);loadPanel()}catch(err){alert(err.message)}};
function logout(){token=null;localStorage.removeItem("sup_token");location.reload()}
async function loadPanel(){document.getElementById("auth-view").hidden=true;document.getElementById("panel-view").hidden=false;document.getElementById("userbar").innerHTML=`<span>${localStorage.getItem("sup_name")||""}</span> <button onclick="logout()">Çıkış</button>`;
const data=await api("/supplier/panel");
const inc=document.getElementById("incoming-list");
if(!data.incoming.length){inc.innerHTML='<p class="muted">Henüz size gönderilmiş talep yok.</p>'}else{inc.innerHTML="";data.incoming.forEach(i=>{const div=document.createElement("div");div.className="row";const badgeText={pending:"Bekliyor",quoted:"Teklif Verildi",expired:"Süresi Doldu"}[i.status];div.innerHTML=`<div><strong>${i.rfq_title}</strong><br><span class="muted">${i.sme_name}</span></div><div><span class="badge ${i.status}">${badgeText}</span> ${i.status==="pending"?`<a class="btn" href="${i.url}">Teklif Ver</a>`:""}</div>`;inc.appendChild(div)})}
const ql=document.getElementById("quotes-list");
if(!data.my_quotes.length){ql.innerHTML='<p class="muted">Henüz teklif vermediniz.</p>'}else{let html='<table><thead><tr><th>Talep</th><th>KOBİ</th><th>Toplam</th><th>Vade</th><th>Teslim</th><th>Durum</th></tr></thead><tbody>';data.my_quotes.forEach(q=>{const st={pending:"Değerlendiriliyor",won:"Kazandınız 🎉",lost:"Kazanılmadı"}[q.status];html+=`<tr><td>${q.rfq_title}</td><td>${q.sme_name}</td><td>${q.total.toLocaleString("tr-TR")} TL</td><td>${q.payment_terms_days} gün</td><td>${q.delivery_days} gün</td><td><span class="badge ${q.status}">${st}</span></td></tr>`});html+='</tbody></table>';ql.innerHTML=html}}
if(token){loadPanel().catch(()=>{localStorage.removeItem("sup_token");location.reload()})}
</script>
</body>
</html>"""

@app.get("/", response_class=HTMLResponse)
def index():
    return INDEX_HTML

@app.get("/teklif/{token}", response_class=HTMLResponse)
def supplier_form(token: str):
    return SUPPLIER_HTML

@app.get("/tedarikci", response_class=HTMLResponse)
def supplier_portal():
    return SUPPLIER_PORTAL_HTML

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
