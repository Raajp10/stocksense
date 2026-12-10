"""One revenue definition for Sales history, Overview, CSV downloads and Ask StockSense.

    Net revenue = Σ (quantity × price saved on the sale − discount on that sale)   for sales made in the dates
                − Σ refunds                                                       given back in the dates

All amounts are before tax (StockSense does not record tax). A refund lowers revenue on the day the money was
given back, like a till's end-of-day report, so a past day's figures never change after the fact.
Stock used in the store (cups, beans, syrups) and waste are never revenue.
"""
from sqlalchemy import select, func
from ..extensions import db
from ..models import Sale, SaleRefund


def sale_amount(sale):
    """What one sale brought in, before tax and before any refund."""
    return sale.quantity * sale.price_cents - (sale.discount_cents or 0)


def refunded(sale_ids):
    """{sale id: (units refunded, cents refunded)} across all time, for limits and display."""
    if not sale_ids:
        return {}
    rows = db.session.execute(select(SaleRefund.sale_id, func.sum(SaleRefund.quantity), func.sum(SaleRefund.amount_cents))
                              .where(SaleRefund.sale_id.in_(list(sale_ids))).group_by(SaleRefund.sale_id)).all()
    return {sid: (int(q), int(c)) for sid, q, c in rows}


def by_product(store_id, lo, hi):
    """{product id: dict(units, gross, discounts, refunds, refunded_units, net)} for sales and refunds in [lo, hi)."""
    out = {}
    def row(pid):
        """Build one revenue report row from saved sales values."""
        return out.setdefault(pid, dict(units=0, gross=0, discounts=0, refunds=0, refunded_units=0, net=0))
    for pid, units, gross, discounts in db.session.execute(
            select(Sale.product_id, func.sum(Sale.quantity), func.sum(Sale.quantity * Sale.price_cents), func.sum(Sale.discount_cents))
            .where(Sale.store_id == store_id, Sale.effective_at >= lo, Sale.effective_at < hi).group_by(Sale.product_id)):
        r = row(pid)
        r.update(units=int(units), gross=int(gross), discounts=int(discounts or 0))
    for pid, units, cents in db.session.execute(
            select(SaleRefund.product_id, func.sum(SaleRefund.quantity), func.sum(SaleRefund.amount_cents))
            .where(SaleRefund.store_id == store_id, SaleRefund.created_at >= lo, SaleRefund.created_at < hi).group_by(SaleRefund.product_id)):
        r = row(pid)
        r.update(refunds=int(cents), refunded_units=int(units))
    for r in out.values():
        r["net"] = r["gross"] - r["discounts"] - r["refunds"]
    return out


def totals(store_id, lo, hi):
    """Store-wide gross, discounts, refunds and net revenue for [lo, hi)."""
    rows = by_product(store_id, lo, hi).values()
    keys = ("gross", "discounts", "refunds", "net")
    return {k: sum(r[k] for r in rows) for k in keys}
