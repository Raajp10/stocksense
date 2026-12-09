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
from sqlalchemy import CheckConstraint, UniqueConstraint, ForeignKeyConstraint, Index
from .extensions import db
from .crypto import Encrypted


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
    # Staff only: what the owner lets this person see and do beyond the basics (see services/access.py).
    # None = the store's standard staff access.
    permissions = db.Column(db.JSON, nullable=True)
    __table_args__ = (UniqueConstraint("store_id", "id"), CheckConstraint("role IN ('owner','staff')"))

    @property
    def is_active(self):
        """Flask-Login hook: disabled accounts cannot sign in."""
        return self.active


class Supplier(Scoped, db.Model):
    """A vendor. lead_time_days + safety_days = days of stock the reorder formula must cover."""
    name = db.Column(db.String(100), nullable=False)
    # Contact details are encrypted at rest (app/crypto.py); lengths are checked by the supplier form.
    contact = db.Column(Encrypted, nullable=False, default="")
    email = db.Column(Encrypted, nullable=False, default="", server_default="")
    phone = db.Column(Encrypted, nullable=False, default="", server_default="")
    address = db.Column(Encrypted, nullable=False, default="", server_default="")
    lead_time_days = db.Column(db.Integer, nullable=False, default=3)
    safety_days = db.Column(db.Integer, nullable=False, default=2)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    notes = db.Column(Encrypted, nullable=False, default="", server_default="")
    logo_key = db.Column(db.String(100))   # optional uploaded logo (JPEG in UPLOAD_DIR); initials are shown otherwise
    activity = db.Column(db.JSON, nullable=False, default=list, server_default="[]")  # who created/edited/archived it, and what changed
    __table_args__ = (UniqueConstraint("store_id", "id"), CheckConstraint("lead_time_days >= 0 AND safety_days >= 0"))

    @property
    def initials(self):
        """Up to two letters for the avatar shown when there is no logo ("Fresh Dairy Co" -> "FD")."""
        words = [w for w in "".join(c if c.isalnum() else " " for c in self.name or "").split() if w]
        return "".join(w[0] for w in words[:2]).upper() or "?"


class Product(Scoped, db.Model):
    """A catalog item: SKU, prices in cents, reorder threshold, photo key and a permanent QR token."""
    supplier_id = db.Column(db.Integer, nullable=False)
    sku = db.Column(db.String(60), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(1000), nullable=False, default="")
    image_key = db.Column(db.String(100))
    qr_token = db.Column(db.String(32), nullable=False, unique=True, default=token)
    barcode = db.Column(db.String(48))  # Manufacturer UPC/EAN/Code128 printed on the item.
    storage = db.Column(db.String(20), nullable=True)  # ambient | chilled | frozen; None = not set
    category = db.Column(db.String(60), nullable=False, default="General")
    unit = db.Column(db.String(30), nullable=False, default="unit")
    cost_cents = db.Column(db.Integer, nullable=False, default=0)
    price_cents = db.Column(db.Integer, nullable=False, default=0)
    # sold = sold to customers; used = used in the store (cups, beans, syrups): leaves stock, never revenue; both.
    usage = db.Column(db.String(10), nullable=False, default="sold", server_default="sold")
    reorder_level = db.Column(db.Integer, nullable=False, default=0)
    pack_size = db.Column(db.Integer, nullable=True)        # units per case the supplier sells; None = single units
    min_order_qty = db.Column(db.Integer, nullable=True)    # supplier minimum order, in units; None = no minimum
    shelf_life_days = db.Column(db.Integer, nullable=True)  # typical days before it expires; None = not tracked
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    supplier = db.relationship("Supplier", foreign_keys="[Product.store_id, Product.supplier_id]", viewonly=True)
    __table_args__ = (
        UniqueConstraint("store_id", "id"), UniqueConstraint("store_id", "sku"),
        Index("uq_product_store_barcode", "store_id", "barcode", unique=True),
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
    # Optional: how many product slots (facings/bins) this place has. None = capacity not set.
    capacity_slots = db.Column(db.Integer, nullable=True)
    # Details shown on the Stock locations page. place_type is the owner's word (fridge, freezer…);
    # `kind` stays the coarse shelf/backroom/general used by refills and sorting.
    place_type = db.Column(db.String(20), nullable=True)
    description = db.Column(db.String(500), nullable=False, default="", server_default="")
    directions = db.Column(db.String(500), nullable=False, default="", server_default="")
    parent_id = db.Column(db.Integer, nullable=True)  # checked in code: same store, no loops
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")  # active | unavailable
    count_every_days = db.Column(db.Integer, nullable=True)  # optional stock review schedule; None = no schedule
    image_key = db.Column(db.String(100), nullable=True)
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
    """A recorded sale, with the selling price copied at sale time so history never changes.

    Revenue of a sale = quantity × price_cents − discount_cents (before tax). Refunds are separate SaleRefund rows."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    price_cents = db.Column(db.Integer, nullable=False)
    actor_id = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False, unique=True)
    effective_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    discount_cents = db.Column(db.Integer, nullable=False, default=0, server_default="0")  # whole line; 0..quantity×price (checked in code)
    # manual (sales screen) | scan (Scan & update) | imported (till report) | unknown (recorded before sources were saved)
    source = db.Column(db.String(12), nullable=False, default="manual", server_default="manual")
    __table_args__ = (
        Index("uq_sale_store_id", "store_id", "id", unique=True),  # lets refunds reference (store, sale)
        CheckConstraint("quantity > 0 AND price_cents >= 0"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "actor_id"], ["user.store_id", "user.id"]),
        ForeignKeyConstraint(["store_id", "operation_id"], ["operation.store_id", "operation.id"]),
    )


class SaleRefund(Scoped, db.Model):
    """Money given back for (part of) one recorded sale. It lowers revenue on the day it was refunded.

    restocked: the items came back and were put on `location_id` (a ledger movement records it); otherwise
    stock is unchanged (e.g. the drink was poured away)."""
    sale_id = db.Column(db.Integer, nullable=False, index=True)
    product_id = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    restocked = db.Column(db.Boolean, nullable=False, default=False)
    location_id = db.Column(db.Integer)
    reason = db.Column(db.String(250), nullable=False)
    actor_id = db.Column(db.Integer, nullable=False)
    operation_id = db.Column(db.Integer, nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=now, index=True)
    __table_args__ = (
        CheckConstraint("quantity > 0 AND amount_cents >= 0"),
        ForeignKeyConstraint(["store_id", "sale_id"], ["sale.store_id", "sale.id"]),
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


class LocationSpace(Scoped, db.Model):
    """Owner setting: how many units of one product fit at one location, in the product's own unit
    (e.g. 12 carton spaces for Oat milk on Shelf A-02). Units of different products are never added together."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "location_id"), CheckConstraint("capacity > 0"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
    )


class LocationProduct(Scoped, db.Model):
    """Owner plan for one product at one place: it belongs here, the minimum to keep, the target to refill to,
    and how many of the place's product slots it takes (wide items can need more than one)."""
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    minimum = db.Column(db.Integer, nullable=True)
    target = db.Column(db.Integer, nullable=True)
    slots = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "location_id"), CheckConstraint("slots >= 1"),
        CheckConstraint("minimum IS NULL OR minimum >= 0"), CheckConstraint("target IS NULL OR target >= 1"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
    )


class ShelfRule(Scoped, db.Model):
    """Owner rule: keep `target` units on a shelf, refilled from a backroom source."""
    product_id = db.Column(db.Integer, nullable=False)
    shelf_id = db.Column(db.Integer, nullable=False)
    source_id = db.Column(db.Integer, nullable=False)
    target = db.Column(db.Integer, nullable=False)
    # Suggest a refill when the shelf has this many or fewer. None (older rules) = whenever below target.
    refill_at = db.Column(db.Integer, nullable=True)
    paused = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "shelf_id"), CheckConstraint("target >= 0 AND shelf_id != source_id"),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "shelf_id"], ["location.store_id", "location.id"]),
        ForeignKeyConstraint(["store_id", "source_id"], ["location.store_id", "location.id"]),
    )


class PurchaseOrder(Scoped, db.Model):
    """Supplier order. Lifecycle: draft -> approved (internal) -> [marked sent] -> received, partly or fully
    (or cancelled). While some lines are still outstanding the status stays 'approved'; see services/orders.py."""
    supplier_id = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="draft")
    created_by = db.Column(db.Integer, nullable=False)
    approved_by = db.Column(db.Integer)
    received_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    approved_at = db.Column(db.DateTime)
    approval_note = db.Column(db.String(250), nullable=False, default="", server_default="")
    received_at = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)      # owner marked it as sent to the supplier (StockSense never sends it)
    expected_on = db.Column(db.Date)      # delivery date the supplier confirmed; None = not confirmed
    details = db.Column(db.JSON, nullable=False, default=dict, server_default="{}")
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
    quantity = db.Column(db.Integer, nullable=False)  # ordered
    cost_cents = db.Column(db.Integer, nullable=False)
    suggested_quantity = db.Column(db.Integer)  # what the reorder assistant suggested when the draft was made
    received_quantity = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    cancelled_quantity = db.Column(db.Integer, nullable=False, default=0, server_default="0")  # remainder no longer expected

    @property
    def outstanding(self):
        """Ordered but neither received nor cancelled."""
        return max(0, self.quantity - (self.received_quantity or 0) - (self.cancelled_quantity or 0))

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
    source_text = db.Column(Encrypted, nullable=False)  # bill text can hold bank/contact details: encrypted at rest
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
    scope = db.Column(db.String(20), nullable=False, default="selected", server_default="selected")  # stocked | all | selected (older sheets)
    full_locations = db.Column(db.JSON)  # location ids whose every assigned/stocked product was on this sheet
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
        """Draft -> In progress -> Awaiting review -> Completed, plus Recount required and Cancelled.
        (Stored as counting / submitted / approved / rejected; the finer stages come from the rows.)"""
        if self.status == "rejected":
            return "Cancelled"
        if self.status == "approved":
            return "Completed"
        if self.status == "submitted":
            return "Awaiting review"
        if any(l.row_status == "recount" for l in self.lines):
            return "Recount required"
        return "In progress" if any(l.row_status in ("counted", "skipped") for l in self.lines) else "Draft"

    @property
    def progress(self):
        """(rows counted or skipped, all rows)."""
        return sum(l.row_status not in ("open", "recount") for l in self.lines), len(self.lines)


class CountSessionLine(Scoped, db.Model):
    """One row of a stock review: product+location, expected quantity and the counted quantity."""
    session_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, nullable=False)
    location_id = db.Column(db.Integer, nullable=False)
    expected_quantity = db.Column(db.Integer, nullable=False)
    observed_version = db.Column(db.Integer, nullable=False)
    counted_quantity = db.Column(db.Integer)
    note = db.Column(db.String(250), nullable=False, default="")
    # open | counted | skipped | recount  ->  adjusted | matched | unchanged (difference left as is) on completion
    row_status = db.Column(db.String(20), nullable=False, default="open", server_default="open")
    counted_at = db.Column(db.DateTime)            # when the count was saved (the row's count cutoff)
    counted_by = db.Column(db.Integer)
    baseline_movement_id = db.Column(db.Integer)   # last ledger row for this product/location when expected was taken
    count_version = db.Column(db.Integer)          # balance version when the count was saved
    count_movement_id = db.Column(db.Integer)      # last ledger row when the count was saved
    skip_reason = db.Column(db.String(250), nullable=False, default="", server_default="")
    correction_reason = db.Column(db.String(250), nullable=False, default="", server_default="")
    adjusted_delta = db.Column(db.Integer)         # correction applied to stock (None = none)
    adjustment_operation_id = db.Column(db.Integer)
    decided_by = db.Column(db.Integer)
    decided_at = db.Column(db.DateTime)
    __table_args__ = (
        UniqueConstraint("session_id", "product_id", "location_id"),
        CheckConstraint("expected_quantity >= 0 AND (counted_quantity IS NULL OR counted_quantity >= 0)"),
        ForeignKeyConstraint(["store_id", "session_id"], ["count_session.store_id", "count_session.id"]),
        ForeignKeyConstraint(["store_id", "product_id"], ["product.store_id", "product.id"]),
        ForeignKeyConstraint(["store_id", "location_id"], ["location.store_id", "location.id"]),
    )
