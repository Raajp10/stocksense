"""Turns a scanned QR payload or a typed SKU into a product of the signed-in store."""
import re
from sqlalchemy import select, or_
from ..extensions import db
from ..models import Product
from .common import DomainError


def barcode_value(value):
    """Validate a manufacturer barcode. Numeric EAN-8/UPC-A/EAN-13/GTIN-14 must pass the check digit."""
    value = re.sub(r"\s+", "", str(value or ""))
    if not value:
        return None
    if value.isdigit() and len(value) in (8, 12, 13, 14):
        digits = [int(d) for d in value]
        body, check = digits[:-1], digits[-1]
        total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
        if (10 - total % 10) % 10 != check:
            raise DomainError("That barcode's check digit is wrong. Re-scan or retype it.")
        return value
    if re.fullmatch(r"[A-Za-z0-9 ._/+-]{4,48}", value):
        return value
    raise DomainError("Barcodes may be 4–48 letters/digits (EAN-13, UPC-A, EAN-8 or Code 128).")


def resolve(store_id, value):
    """Find the active product for a QR payload ('stocksense:v1:product:<token>'), a SKU or a manufacturer barcode."""
    value = value.strip()
    if value.startswith("stocksense:"):
        if not re.fullmatch(r"stocksense:v1:product:[a-f0-9]{32}", value):
            raise DomainError("Product not found.")
        condition = Product.qr_token == value.rsplit(":", 1)[1]
    elif re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", value):
        condition = (Product.sku == value) | (Product.barcode == value)
    else:
        raise DomainError("Product not found.")
    product = db.session.scalar(select(Product).where(Product.store_id == store_id,
                            Product.archived.is_(False), condition))
    if not product:
        raise DomainError("Product not found.")
    return product
