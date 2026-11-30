"""Database tables (SQLAlchemy models).

Store-scoped domain records. Quantities are whole units, money is integer cents.
Every table except Store carries store_id, and composite foreign keys
(store_id, id) make it impossible to link records from two different stores.

Stock truth: StockBalance holds the current quantity per product+location and
StockMovement is the append-only ledger. Both are always written together
(see services/inventory.py), so `flask reconcile` can prove they agree.
"""
from datetime import datetime, timezone
from uuid import uuid4
from flask_login import UserMixin
from sqlalchemy import CheckConstraint, UniqueConstraint, ForeignKeyConstraint
from .extensions import db


def now():
    """Current UTC time without tzinfo (how all timestamps are stored)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def token():
    """Random 32-hex-character id used for stable product QR codes."""
    return uuid4().hex


class Store(db.Model):
    """One business (café/shop). `revision` is bumped to lock the store during writes; `timezone` defines business days."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    timezone = db.Column(db.String(60), nullable=False, default="America/Chicago")
    revision = db.Column(db.Integer, nullable=False, default=0)


class Scoped:
    """Mixin: adds the primary key and the owning store_id to every store-scoped table."""
    id = db.Column(db.Integer, primary_key=True)
    store_id = db.Column(db.Integer, db.ForeignKey("store.id"), nullable=False, index=True)


class User(UserMixin, Scoped, db.Model):
    """A sign-in account. role is 'owner' (full control) or 'staff' (record sales/deliveries/counts only)."""
    email = db.Column(db.String(150), nullable=False, unique=True)
    name = db.Column(db.String(100), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("store_id", "id"), CheckConstraint("role IN ('owner','staff')"))

    @property
    def is_active(self):
        """Flask-Login hook: disabled accounts cannot sign in."""
        return self.active


class Supplier(Scoped, db.Model):
    """A vendor. lead_time_days + safety_days = days of stock the reorder formula must cover."""
    name = db.Column(db.String(100), nullable=False)
    contact = db.Column(db.String(250), nullable=False, default="")
    email = db.Column(db.String(150), nullable=False, default="", server_default="")
    phone = db.Column(db.String(60), nullable=False, default="", server_default="")
    address = db.Column(db.String(500), nullable=False, default="", server_default="")
    lead_time_days = db.Column(db.Integer, nullable=False, default=3)
    safety_days = db.Column(db.Integer, nullable=False, default=2)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (UniqueConstraint("store_id", "id"), CheckConstraint("lead_time_days >= 0 AND safety_days >= 0"))


class Product(Scoped, db.Model):
    """A catalog item: SKU, prices in cents, reorder threshold, photo key and a permanent QR token."""
    supplier_id = db.Column(db.Integer, nullable=False)
    sku = db.Column(db.String(60), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(1000), nullable=False, default="")
    image_key = db.Column(db.String(100))
    qr_token = db.Column(db.String(32), nullable=False, unique=True, default=token)
    barcode = db.Column(db.String(48))  # manufacturer EAN/UPC/Code 128 printed on the package (optional)
    usage_carry = db.Column(db.Integer, nullable=False, default=0, server_default="0")  # thousandths of a unit used by recipes but not yet taken off stock
    category = db.Column(db.String(60), nullable=False, default="General")
    unit = db.Column(db.String(30), nullable=False, default="unit")
    cost_cents = db.Column(db.Integer, nullable=False, default=0)
    price_cents = db.Column(db.Integer, nullable=False, default=0)
    reorder_level = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    supplier = db.relationship("Supplier", foreign_keys="[Product.store_id, Product.supplier_id]", viewonly=True)
    __table_args__ = (
        UniqueConstraint("store_id", "id"), UniqueConstraint("store_id", "sku"),
        db.Index("uq_product_store_barcode", "store_id", "barcode", unique=True),
        ForeignKeyConstraint(["store_id", "supplier_id"], ["supplier.store_id", "supplier.id"]),
        CheckConstraint("cost_cents >= 0 AND price_cents >= 0 AND reorder_level >= 0"),
    )

    @property
    def qr_payload(self):
        """Text encoded in the printed QR label, e.g. 'stocksense:v1:product:<token>'."""
        return f"stocksense:v1:product:{self.qr_token}"


class Location(Scoped, db.Model):
    """A physical place stock lives: shelf, backroom or general (with optional area/aisle/shelf/bin)."""
    code = db.Column(db.String(40), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    area = db.Column(db.String(60), nullable=False, default="")
    aisle = db.Column(db.String(40), nullable=False, default="")
    shelf = db.Column(db.String(40), nullable=False, default="")
    bin = db.Column(db.String(40), nullable=False, default="")
    kind = db.Column(db.String(20), nullable=False, default="general")
    archived = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (UniqueConstraint("store_id", "id"), UniqueConstraint("store_id", "code"),
                      CheckConstraint("kind IN ('shelf','backroom','general')"))


class StockBalance(Scoped, db.Model):
    """Current quantity of one product at one location. Never negative; `version` increases on every change."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    version = db.Column(db.Integer, nullable=False, default=0)
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "location_id"), CheckConstraint("quantity >= 0"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
    )


class Operation(Scoped, db.Model):
    """Durable idempotency receipt shared by manual and QR actions."""
    token = db.Column(db.String(64), nullable=False)
    fingerprint = db.Column(db.String(64), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    actor_id = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    result = db.Column(db.JSON, nullable=False, default=dict)
    __table_args__ = (UniqueConstraint("store_id", "token"), UniqueConstraint("store_id", "id"),
                      ForeignKeyConstraint(["store_id", "actor_id"], ["user.store_id", "user.id"]))


class Sale(Scoped, db.Model):
    """A recorded sale, with the selling price copied at sale time so history never changes."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    price_cents = db.Column(db.Integer, nullable=False)
    actor_id = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False, unique=True)
    effective_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    menu_sale_id = db.Column(db.Integer, nullable=True, index=True)  # set when this is an ingredient used by a sold menu item (price 0)
    __table_args__ = (
        CheckConstraint("quantity > 0 AND price_cents >= 0"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "actor_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "operation_id"], ["operation.store_id", "operation.id"]),
    )


class StockTransfer(Scoped, db.Model):
    """Units moved between two locations (total stock unchanged)."""
    product_id = db.Column(db.Integer, nullable=False)
    source_id = db.Column(db.Integer, nullable=False)
    destination_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False, unique=True)
    __table_args__ = (
        CheckConstraint("quantity > 0 AND source_id != destination_id"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "source_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "destination_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "operation_id"], ["operation.store_id", "operation.id"]),
    )


class StockMovement(Scoped, db.Model):
    """Ledger row: one +/- change to one balance, who did it, why, and which Operation caused it."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    delta = db.Column(db.Integer, nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    actor_id = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(250), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    __table_args__ = (
        UniqueConstraint("operation_id", "product_id", "location_id"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "actor_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "operation_id"], ["operation.store_id", "operation.id"]),
    )


class ShelfRule(Scoped, db.Model):
    """Owner rule: keep `target` units on a shelf, refilled from a backroom source."""
    product_id = db.Column(db.Integer, nullable=False)
    shelf_id = db.Column(db.Integer, nullable=False)
    source_id = db.Column(db.Integer, nullable=False)
    target = db.Column(db.Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "shelf_id"), CheckConstraint("target >= 0 AND shelf_id != source_id"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "shelf_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "source_id"], ["location.store_id", "location.id"]),
    )


class PurchaseOrder(Scoped, db.Model):
    """Supplier order. Lifecycle: draft -> approved -> received (or cancelled)."""
    supplier_id = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="draft")
    created_by = db.Column(db.Integer, nullable=False)
    approved_by = db.Column(db.Integer)
    received_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    approved_at = db.Column(db.DateTime)
    approval_note = db.Column(db.String(250), nullable=False, default="", server_default="")
    received_at = db.Column(db.DateTime)
    items = db.relationship("PurchaseOrderItem", backref="order", lazy="selectin")
    __table_args__ = (
        UniqueConstraint("store_id", "id"), CheckConstraint("status IN ('draft','approved','received','cancelled')"),
        ForeignKeyConstraint(["store_id", "supplier_id"], ["supplier.store_id", "supplier.id"]),
        ForeignKeyConstraint(["store_id", "created_by"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "approved_by"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "received_by"], ["user.store_id", "user.id"]),
    )


class PurchaseOrderItem(Scoped, db.Model):
    """One product line on a purchase order: quantity, unit cost and delivery location."""
    order_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, nullable=False)
    destination_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    cost_cents = db.Column(db.Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("order_id", "product_id"), CheckConstraint("quantity > 0 AND cost_cents >= 0"),
        ForeignKeyConstraint(["store_id", "order_id"], ["purchase_order.store_id", "purchase_order.id"]),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "destination_id"], ["location.store_id", "location.id"]),
    )


class StockCountRequest(Scoped, db.Model):
    """A single physical count waiting for owner approval; rejected if stock changed since it was counted."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    counted_quantity = db.Column(db.Integer, nullable=False)
    observed_version = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(250), nullable=False)
    requester_id = db.Column(db.Integer, nullable=False)
    approver_id = db.Column(db.Integer)
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    __table_args__ = (
        CheckConstraint("counted_quantity >= 0"), CheckConstraint("status IN ('pending','approved','rejected')"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "requester_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "approver_id"], ["user.store_id", "user.id"]),
    )


class DocumentImport(Scoped, db.Model):
    """An uploaded bill/receipt/email: extracted text, editable review data (JSON) and its final status."""
    source_name = db.Column(db.String(200), nullable=False)
    source_hash = db.Column(db.String(64), nullable=False)
    source_text = db.Column(db.Text, nullable=False)
    source_key = db.Column(db.String(100))
    data = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="draft")
    version = db.Column(db.Integer, nullable=False, default=0)
    created_by = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    finalized_at = db.Column(db.DateTime)
    supplier_id = db.Column(db.Integer)
    order_id = db.Column(db.Integer)
    dedupe_key = db.Column(db.String(200))
    __table_args__ = (
        UniqueConstraint("store_id", "source_hash"), UniqueConstraint("store_id", "dedupe_key"),
        CheckConstraint("status IN ('draft','reviewed','received','ordered')"),
        ForeignKeyConstraint(["store_id", "created_by"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "supplier_id"], ["supplier.store_id", "supplier.id"]),
        ForeignKeyConstraint(["store_id", "order_id"], ["purchase_order.store_id", "purchase_order.id"]),
    )


class CountSession(Scoped, db.Model):
    """A multi-product, multi-location stock review sheet (stocktake) with an audit event log."""
    title = db.Column(db.String(120), nullable=False)
    reason = db.Column(db.String(250), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="counting")
    blind = db.Column(db.Boolean, nullable=False, default=True)
    created_by = db.Column(db.Integer, nullable=False)
    assignee_id = db.Column(db.Integer)
    reviewed_by = db.Column(db.Integer)
    due_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    submitted_at = db.Column(db.DateTime)
    reviewed_at = db.Column(db.DateTime)
    events = db.Column(db.JSON, nullable=False, default=list)
    lines = db.relationship("CountSessionLine", lazy="selectin", backref="session")
    __table_args__ = (
        UniqueConstraint("store_id", "id"),
        CheckConstraint("status IN ('counting','submitted','approved','rejected')"),
        ForeignKeyConstraint(["store_id", "created_by"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "assignee_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "reviewed_by"], ["user.store_id", "user.id"]),
    )


    @property
    def display_status(self):
        """Status label for the UI; shows 'Cancelled' for a sheet cancelled before submission."""
        if self.status=='rejected' and self.events and self.events[-1].get('action')=='Cancelled before submission':
            return 'Cancelled'
        return self.status.title()


class CountSessionLine(Scoped, db.Model):
    """One row of a stock review: product+location, expected quantity and the counted quantity."""
    session_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    expected_quantity = db.Column(db.Integer, nullable=False)
    observed_version = db.Column(db.Integer, nullable=False)
    counted_quantity = db.Column(db.Integer)
    note = db.Column(db.String(250), nullable=False, default="")
    __table_args__ = (
        UniqueConstraint("session_id", "product_id", "location_id"),
        CheckConstraint("expected_quantity >= 0 AND (counted_quantity IS NULL OR counted_quantity >= 0)"),
        ForeignKeyConstraint(["store_id", "session_id"], ["count_session.store_id", "count_session.id"]),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
    )


class MenuItem(Scoped, db.Model):
    """Something the till sells (e.g. 'Oat latte'), made from catalog products via RecipeLine rows."""
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(60), nullable=False, default="Drinks")
    price_cents = db.Column(db.Integer, nullable=False, default=0)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    lines = db.relationship("RecipeLine", primaryjoin="and_(MenuItem.store_id==RecipeLine.store_id, MenuItem.id==RecipeLine.menu_item_id)",
                            foreign_keys="[RecipeLine.store_id, RecipeLine.menu_item_id]", cascade="all, delete-orphan", order_by="RecipeLine.id")
    __table_args__ = (UniqueConstraint("store_id", "id"), UniqueConstraint("store_id", "name"), CheckConstraint("price_cents >= 0"))

    @property
    def cost_cents(self):
        """What one serving costs to make at today's product costs (may be fractional cents)."""
        return sum(line.milli * line.product.cost_cents for line in self.lines) / 1000


class RecipeLine(Scoped, db.Model):
    """One ingredient of a menu item. `milli` = thousandths of the product's unit (250 = 0.25 carton)."""
    menu_item_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, nullable=False)
    milli = db.Column(db.Integer, nullable=False)
    product = db.relationship("Product", foreign_keys="[RecipeLine.store_id, RecipeLine.product_id]", viewonly=True)
    __table_args__ = (
        UniqueConstraint("menu_item_id", "product_id"), CheckConstraint("milli > 0"),
        ForeignKeyConstraint(["store_id", "menu_item_id"], ["menu_item.store_id", "menu_item.id"]),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
    )


class MenuSale(Scoped, db.Model):
    """Menu items sold (from a till import). Ingredients are taken off stock as price-0 Sale rows linked by menu_sale_id."""
    menu_item_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    price_cents = db.Column(db.Integer, nullable=False)
    cost_cents = db.Column(db.Integer, nullable=False)  # ingredient cost of the whole line, at the time of sale
    actor_id = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False, unique=True)
    effective_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    menu_item = db.relationship("MenuItem", foreign_keys="[MenuSale.store_id, MenuSale.menu_item_id]", viewonly=True)
    __table_args__ = (
        CheckConstraint("quantity > 0 AND price_cents >= 0 AND cost_cents >= 0"),
        ForeignKeyConstraint(["store_id", "menu_item_id"], ["menu_item.store_id", "menu_item.id"]),
        ForeignKeyConstraint(["store_id", "actor_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "operation_id"], ["operation.store_id", "operation.id"]),
    )


class PriceChange(Scoped, db.Model):
    """A supplier charged a different unit cost than the catalog had; the catalog cost was updated to the new one."""
    product_id = db.Column(db.Integer, nullable=False)
    supplier_id = db.Column(db.Integer, nullable=True)
    old_cents = db.Column(db.Integer, nullable=False)
    new_cents = db.Column(db.Integer, nullable=False)
    source = db.Column(db.String(200), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    product = db.relationship("Product", foreign_keys="[PriceChange.store_id, PriceChange.product_id]", viewonly=True)
    supplier = db.relationship("Supplier", foreign_keys="[PriceChange.store_id, PriceChange.supplier_id]", viewonly=True)
    __table_args__ = (
        CheckConstraint("old_cents >= 0 AND new_cents >= 0"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "supplier_id"], ["supplier.store_id", "supplier.id"]),
    )
