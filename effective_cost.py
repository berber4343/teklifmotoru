"""Vade düzeltmeli efektif maliyet hesabı (v0.23.0-R1+).

Tüm hesaplar Decimal ile yapılır. Veritabanındaki Float alanlar
Decimal(str(value)) üzerinden güvenli biçimde dönüştürülür; Decimal(float)
kullanılmaz.

Formül:
    factor = (1 + aylik_oran) ** (vade_gun / 30)
    efektif_maliyet = nominal_tutar / factor

Yuvarlama: ROUND_HALF_UP, 2 ondalık. Çıktılar 2 ondalıklı string'dir.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TWO_DP = Decimal("0.01")
MIN_RATE = Decimal("1.00")
MAX_RATE = Decimal("10.00")
MAX_AMOUNT = Decimal("1000000000")
PAYMENT_TYPES = ("cash", "single_term", "installment")
MAX_SCHEDULE_ROWS = 60


def to_decimal(value) -> Decimal:
    """None/bool/NaN/Infinity ve ayrıştırılamayan değerleri reddeder."""
    if value is None or isinstance(value, bool):
        raise ValueError("Geçersiz sayısal değer")
    text = str(value).strip()
    if len(text) > 80:
        raise ValueError("Sayısal değer çok uzun")
    try:
        d = Decimal(text)
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise ValueError("Sayısal değer ayrıştırılamadı") from exc
    if not d.is_finite():
        raise ValueError("Sonlu olmayan değer")
    return d


def calculate_effective_cost(
    nominal_try,
    payment_terms_days: int,
    monthly_cost_pct=Decimal("4.00"),
) -> dict:
    """Tek bir teklifin vade düzeltmeli bugünkü nakit karşılığını hesaplar.

    Girdiler KDV hariç TRY kabul edilir. Dönen tüm para alanları 2 ondalıklı
    string'dir (ör. "98002.96").
    """
    nominal = to_decimal(nominal_try)
    rate = to_decimal(monthly_cost_pct)
    if nominal < 0 or nominal > MAX_AMOUNT:
        raise ValueError("Tutar geçerli aralık dışında")
    if isinstance(payment_terms_days, bool) or not isinstance(payment_terms_days, int):
        raise ValueError("Vade tam sayı olmalıdır")
    if payment_terms_days < 0 or payment_terms_days > 365:
        raise ValueError("Vade 0-365 gün arasında olmalıdır")
    if rate < MIN_RATE or rate > MAX_RATE:
        raise ValueError("Aylık finansman oranı %1-%10 arasında olmalıdır")

    nominal_q = nominal.quantize(TWO_DP, rounding=ROUND_HALF_UP)
    if payment_terms_days == 0 or nominal_q == Decimal("0.00"):
        return {
            "nominal_try": f"{nominal_q:.2f}",
            "effective_cost_try": f"{nominal_q:.2f}",
            "cash_advantage_try": "0.00",
        }

    r = rate / Decimal("100")
    months = Decimal(payment_terms_days) / Decimal("30")
    factor = ((Decimal("1") + r).ln() * months).exp()
    effective_q = (nominal / factor).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    advantage_q = (nominal_q - effective_q).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    return {
        "nominal_try": f"{nominal_q:.2f}",
        "effective_cost_try": f"{effective_q:.2f}",
        "cash_advantage_try": f"{advantage_q:.2f}",
    }


def _schedule_days(raw) -> int:
    if isinstance(raw, bool) or raw is None:
        raise ValueError("Taksit günü tam sayı olmalıdır")
    if isinstance(raw, int):
        days = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        days = int(raw.strip())
    else:
        raise ValueError("Taksit günü tam sayı olmalıdır")
    if days < 0 or days > 365:
        raise ValueError("Taksit günü 0-365 gün arasında olmalıdır")
    return days


def _schedule_present(value) -> bool:
    return value is not None and not (
        isinstance(value, str) and not value.strip())


def normalize_payment_schedule(nominal_try, schedule) -> dict:
    """Serbest girişli ödeme planını {days, amount_try} listesine çevirir.

    Kabul edilen satırlar: {"days": 30}, {"days": 30, "amount_try": "..."} veya
    {"days": 30, "percent": "..."}. Sadece gün verilmişse toplam eşit bölünür;
    kuruş farkı son parçaya eklenir.
    """
    total = to_decimal(nominal_try)
    if total < 0 or total > MAX_AMOUNT:
        raise ValueError("Tutar geçerli aralık dışında")
    total_q = total.quantize(TWO_DP, rounding=ROUND_HALF_UP)
    if not isinstance(schedule, (list, tuple)) or not schedule:
        raise ValueError("Parçalı ödeme için en az bir taksit satırı girin")
    if len(schedule) > MAX_SCHEDULE_ROWS:
        raise ValueError("Parçalı ödemede en fazla 60 satır olabilir")

    rows = []
    for raw in schedule:
        if not isinstance(raw, dict):
            raise ValueError("Taksit satırı nesne olmalıdır")
        days = _schedule_days(raw.get("days"))
        amount_raw = raw.get("amount_try")
        pct_raw = raw.get("percent")
        has_amount = _schedule_present(amount_raw)
        has_pct = _schedule_present(pct_raw)
        if has_amount and has_pct:
            raise ValueError("Bir satırda hem tutar hem yüzde girilemez")
        rows.append({"days": days, "amount_raw": amount_raw, "pct_raw": pct_raw,
                     "has_amount": has_amount, "has_pct": has_pct})

    has_any_amount = any(r["has_amount"] for r in rows)
    has_any_pct = any(r["has_pct"] for r in rows)
    equal_split = not has_any_amount and not has_any_pct
    if has_any_amount and has_any_pct:
        raise ValueError("Tüm satırlarda tutar veya tüm satırlarda yüzde kullanılmalıdır")
    if has_any_amount and not all(r["has_amount"] for r in rows):
        raise ValueError("Tüm satırlarda tutar girin veya yalnızca gün yazın")
    if has_any_pct and not all(r["has_pct"] for r in rows):
        raise ValueError("Tüm satırlarda yüzde girin veya yalnızca gün yazın")

    out = []
    if equal_split:
        n = len(rows)
        # Kuruş farkı son parçaya; ilk n-1 parça aşağı yuvarlanır.
        base = ((total_q / Decimal(n)) // TWO_DP) * TWO_DP if n > 0 else Decimal("0")
        for idx, row in enumerate(rows):
            amount = base if idx < n - 1 else total_q - base * Decimal(n - 1)
            out.append({"days": row["days"], "amount_try": amount.quantize(TWO_DP)})
    elif has_any_amount:
        for row in rows:
            amount = to_decimal(row["amount_raw"])
            if amount <= 0 or amount > MAX_AMOUNT:
                raise ValueError("Taksit tutarı sıfırdan büyük olmalıdır")
            out.append({"days": row["days"],
                        "amount_try": amount.quantize(TWO_DP, rounding=ROUND_HALF_UP)})
        total_parts = sum((x["amount_try"] for x in out), Decimal("0.00"))
        if total_parts != total_q:
            raise ValueError("Parça tutarları toplamı teklif toplamına eşit değil")
    else:
        pct_total = Decimal("0")
        pct_rows = []
        for row in rows:
            pct = to_decimal(row["pct_raw"])
            if pct <= 0 or pct > 100:
                raise ValueError("Taksit yüzdesi 0-100 arasında olmalıdır")
            pct_total += pct
            pct_rows.append((row["days"], pct))
        if pct_total != Decimal("100"):
            raise ValueError("Parçalı ödeme yüzdeleri toplamı 100 olmalıdır")
        computed = []
        for days, pct in pct_rows:
            amount = (total_q * pct / Decimal("100")).quantize(
                TWO_DP, rounding=ROUND_HALF_UP)
            computed.append({"days": days, "amount_try": amount})
        residual = total_q - sum((x["amount_try"] for x in computed), Decimal("0.00"))
        if computed:
            computed[-1]["amount_try"] = (
                computed[-1]["amount_try"] + residual).quantize(TWO_DP)
        out = computed

    if any(x["amount_try"] < 0 for x in out):
        raise ValueError("Taksit tutarı negatif olamaz")
    out.sort(key=lambda x: x["days"])
    return {"schedule": [
        {"days": x["days"], "amount_try": f"{x['amount_try']:.2f}"} for x in out
    ], "equal_split": equal_split, "total_try": f"{total_q:.2f}"}


def calculate_effective_cost_for_payment(
    nominal_try,
    payment_terms_days,
    monthly_cost_pct=Decimal("4.00"),
    payment_type=None,
    payment_schedule=None,
) -> dict:
    """Ödeme tipine göre tek vade veya parçalı planın bugünkü nakit değeri."""
    ptype = str(payment_type or "single_term").strip().lower()
    if ptype not in PAYMENT_TYPES:
        raise ValueError("Geçersiz ödeme tipi")
    if ptype == "cash":
        return calculate_effective_cost(nominal_try, 0, monthly_cost_pct)
    if ptype == "single_term":
        return calculate_effective_cost(nominal_try, payment_terms_days, monthly_cost_pct)

    # Parçalı ödeme: her parça kendi gününe göre iskonto edilir.
    normalized = normalize_payment_schedule(nominal_try, payment_schedule)
    rows = normalized["schedule"]
    if len(rows) < 2:
        raise ValueError("Parçalı ödemede en az iki taksit olmalıdır")
    nominal = to_decimal(nominal_try)
    rate = to_decimal(monthly_cost_pct)
    if nominal < 0 or nominal > MAX_AMOUNT:
        raise ValueError("Tutar geçerli aralık dışında")
    if rate < MIN_RATE or rate > MAX_RATE:
        raise ValueError("Aylık finansman oranı %1-%10 arasında olmalıdır")
    nominal_q = nominal.quantize(TWO_DP, rounding=ROUND_HALF_UP)
    r = rate / Decimal("100")
    total = Decimal("0")
    for row in rows:
        amount = to_decimal(row["amount_try"])
        months = Decimal(row["days"]) / Decimal("30")
        factor = ((Decimal("1") + r).ln() * months).exp()
        total += amount / factor
    effective_q = total.quantize(TWO_DP, rounding=ROUND_HALF_UP)
    advantage_q = (nominal_q - effective_q).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    max_days = max(row["days"] for row in rows)
    return {
        "nominal_try": f"{nominal_q:.2f}",
        "effective_cost_try": f"{effective_q:.2f}",
        "cash_advantage_try": f"{advantage_q:.2f}",
        "payment_type": "installment",
        "payment_schedule": rows,
        "payment_schedule_equal_split": bool(
            normalized["equal_split"] or payment_schedule_is_equal_split(nominal, rows)),
        "payment_terms_days": max_days,
    }


def payment_schedule_is_equal_split(nominal_try, schedule) -> bool:
    """Plan, yalnızca gün verilerek eşit bölünmüş gibi görünüyor mu?"""
    try:
        total = to_decimal(nominal_try).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        rows = [r for r in (schedule or []) if isinstance(r, dict)]
        if len(rows) < 2:
            return False
        n = len(rows)
        base = ((total / Decimal(n)) // TWO_DP) * TWO_DP
        expected = sorted([base] * (n - 1) + [total - base * Decimal(n - 1)])
        actual = sorted(to_decimal(r.get("amount_try")) for r in rows)
        return actual == expected
    except (ValueError, TypeError):
        return False
