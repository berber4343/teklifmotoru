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
