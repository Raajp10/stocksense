"""Turn a scanned or typed code into a product: StockSense QR label, SKU, or manufacturer barcode."""
import re
from sqlalchemy import select, or_, func
from ..extensions import db
from ..models import Product
from .common import DomainError

BARCODE = re.compile(r"[A-Za-z0-9._/+-]{4,48}")


def gtin_valid(digits):
    """GS1 check digit for EAN-8, UPC-A (12), EAN-13 and GTIN-14."""
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def barcode_variants(code):
    """UPC-A 012345678905 and its EAN-13 form 0012345678905 are the same item."""
    code = code.strip()
    variants = {code}
    if code.isdigit() and len(code) in (12, 13, 14) and gtin_valid(code):
        stripped = code.lstrip("0")
        for length in (12, 13, 14):
            if len(stripped) <= length:
                variants.add(stripped.zfill(length))
    return variants


def clean_barcode(value):
    """Validate a barcode typed or scanned into the product form. Empty -> None."""
    value = re.sub(r"\s+", "", str(value or ""))
    if not value:
        return None
    if not BARCODE.fullmatch(value):
        raise DomainError("Barcode: use 4–48 letters, digits, dots, slashes, underscores, plus signs or hyphens.")
    if value.isdigit() and len(value) in (8, 12, 13, 14) and not gtin_valid(value):
        raise DomainError("Barcode check digit is wrong. Re-scan or re-type the number under the bars.")
    return value


def barcode_value(value):
    """Compatibility name for the shared manufacturer barcode validator."""
    return clean_barcode(value)


def code_matches(store_id, value):
    """Return every exact code match; ambiguous codes must be selected explicitly."""
    value = value.strip()
    base = select(Product).where(Product.store_id == store_id, Product.archived.is_(False))
    if value.startswith("stocksense:"):
        if not re.fullmatch(r"stocksense:v1:product:[a-f0-9]{32}", value):
            return []
        return db.session.scalars(base.where(Product.qr_token == value.rsplit(":", 1)[1])).all()
    if not (re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", value) or BARCODE.fullmatch(value)):
        return []
    exact = db.session.scalars(base.where(or_(Product.sku == value, Product.barcode == value)).order_by(Product.name)).all()
    if exact:
        return exact
    matches = db.session.scalars(base.where(func.upper(Product.sku) == value.upper()).order_by(Product.name)).all()
    if matches:
        return matches
    return db.session.scalars(base.where(Product.barcode.in_(barcode_variants(value))).order_by(Product.name)).all()


def resolve(store_id, value):
    """Find the active product for a scanned/typed value in this store.

    Order: StockSense QR token -> SKU -> barcode (UPC/EAN forms). Clear messages for unknown or
    archived barcodes so staff know what to do.
    """
    value = value.strip()
    matches = code_matches(store_id, value)
    if len(matches) > 1:
        raise DomainError("More than one product matches this code. Search and select the correct product.")
    if matches:
        return matches[0]
    if BARCODE.fullmatch(value):
        archived = db.session.scalar(select(Product).where(Product.store_id == store_id, Product.archived.is_(True),
            or_(Product.sku == value, Product.barcode.in_(barcode_variants(value)))))
        if archived:
            raise DomainError(f"{archived.name} ({archived.sku}) is archived. Restore it from Products to use it again.")
        if value.isdigit() and len(value) >= 8:
            raise DomainError(f"Barcode {value} is not linked to a product yet. Open the product, choose Edit and "
                              "enter it in the Barcode field (or add it as a new product).")
    raise DomainError("Product not found.")
