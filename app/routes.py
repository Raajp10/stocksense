"""HTTP adapters: authorize, validate forms, call domain services, render results."""
from functools import wraps
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from pathlib import Path
import csv
import re
from datetime import date
from uuid import uuid4
from flask import (make_response, Blueprint, render_template, request, redirect, url_for, flash, abort,
                   send_file, send_from_directory, current_app, jsonify)
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from sqlalchemy import select, or_, func
from sqlalchemy.exc import IntegrityError, OperationalError
import qrcode
from .extensions import db
from .models import (User, Store, Product, Supplier, Location, StockBalance, StockMovement,
    ShelfRule, PurchaseOrder, PurchaseOrderItem, StockCountRequest, Sale, DocumentImport, CountSession, CountSessionLine)
from .services.common import DomainError, scoped, lock_store, whole, units, plural_unit
from .services.inventory import execute, quantity, submit_count
from .services.reorder import recommendations, matches as reorder_matches, FILTERS as REORDER_FILTERS
from .services.orders import create_drafts, change_order, stage as order_stage
from .services.scan import resolve
from .services.media import save_image, remove_image
from .services.reporting import report

auth = Blueprint("auth", __name__)
catalog = Blueprint("catalog", __name__)
inventory = Blueprint("inventory", __name__)
orders = Blueprint("orders", __name__)
dashboard = Blueprint("dashboard", __name__)
exports = Blueprint("exports", __name__)


def owner_required(fn):
    """Decorator: user must be signed in AND an owner, else 403 Forbidden."""
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        """Inner wrapper that performs the owner check before calling the view."""
        if current_user.role != "owner":
            abort(403)
        return fn(*args, **kwargs)
    return wrapped


def sid():
    """Store id of the signed-in user (every query is filtered by it)."""
    return current_user.store_id


def find(model, ident, active=False):
    """Load a record of the user's store or return 404."""
    try:
        return scoped(model, ident, sid(), active)
    except DomainError:
        abort(404)


def rows(model, active=True):
    """All records of a model for this store (non-archived by default)."""
    query = select(model).where(model.store_id == sid())
    if active and hasattr(model, "archived"):
        query = query.where(model.archived.is_(False))
    return db.session.scalars(query.order_by(model.id)).all()


def stock_map():
    """{(product_id, location_id): units} for the whole store in a single query."""
    return {(p, l): q for p, l, q in db.session.execute(select(StockBalance.product_id, StockBalance.location_id,
        StockBalance.quantity).where(StockBalance.store_id == sid(), StockBalance.quantity != 0))}


def text_field(name, maxlen=100, required=True):
    """Read and validate a required/optional text field from the submitted form."""
    value = request.form.get(name, "").strip()
    if (required and not value) or len(value) > maxlen:
        raise DomainError(f"{name.replace('_', ' ').title()} must be {'1' if required else '0'}–{maxlen} characters.")
    return value


def cents(name):
    """Read a money field like '3.50' from the form and return cents."""
    try:
        value = Decimal(request.form.get(name, ""))
        if not value.is_finite() or value < 0 or value > Decimal("10000000") or value != value.quantize(Decimal("0.01")):
            raise InvalidOperation
        return int(value*100)
    except (InvalidOperation, ValueError):
        raise DomainError("Enter a nonnegative price with at most two decimal places.")


def fail(exc):
    """Roll back, then flash a friendly error message (DomainError or database constraint)."""
    db.session.rollback()
    if isinstance(exc, IntegrityError):
        flash("That SKU, code, email or record already exists, or a related record is invalid.", "danger")
    elif isinstance(exc, OperationalError):
        flash("The database is busy. Retry the same confirmation safely.", "danger")
    else:
        flash(str(exc), "danger")


@auth.route("/login", methods=["GET", "POST"])
def login_view():
    """GET: sign-in page. POST: check email + hashed password, then go to the dashboard."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = db.session.scalar(select(User).where(User.email == email))
        # Always perform a password hash check, including for unknown users.
        dummy = current_app.config.setdefault("DUMMY_PASSWORD_HASH", generate_password_hash("unusable-login-password"))
        valid = check_password_hash(user.password_hash if user else dummy, request.form.get("password", ""))
        if user and user.active and valid:
            login_user(user)
            return redirect(url_for("dashboard.index"))
        flash("Email or password is incorrect.", "danger")
    return render_template("login.html")


@auth.post("/logout")
@login_required
def logout():
    """Sign out and return to the login page."""
    logout_user()
    return redirect(url_for("auth.login_view"))


@dashboard.get("/")
@login_required
def index():
    """Dashboard (Overview): KPIs, sales chart, fastest/slowest sellers, recent activity."""
    try:
        data = report(sid(), request.args.get("start"), request.args.get("end"))
    except DomainError as exc:
        fail(exc)
        return redirect(url_for("dashboard.index"))
    return render_template("dashboard.html", data=data)


@catalog.get("/products")
@login_required
def products():
    """Product library with search, category/status/location filters, sorting and card/table view."""
    query = select(Product).where(Product.store_id == sid())
    if request.args.get("archived") != "1":
        query = query.where(Product.archived.is_(False))
    term = request.args.get("q", "").strip()[:100]
    unfiltered = query  # kept for the typo-tolerant fallback below
    if term:
        query = query.where(or_(Product.name.ilike(f"%{term}%"), Product.sku.ilike(f"%{term}%"), Product.category.ilike(f"%{term}%"), Product.barcode == term))
    loc = None
    if request.args.get("location"):
        loc = find(Location, whole(request.args["location"], 1))
        unfiltered = unfiltered.join(StockBalance, StockBalance.product_id == Product.id).where(
            StockBalance.location_id == loc.id, StockBalance.quantity > 0)
        query = query.join(StockBalance, StockBalance.product_id == Product.id).where(
            StockBalance.location_id == loc.id, StockBalance.quantity > 0)
    category=request.args.get('category','').strip()[:60]
    if category:
        query=query.where(Product.category==category)
    items = db.session.scalars(query.order_by(Product.name)).all()
    close_matches = False
    if term and not items:
        # Nothing contains the exact text: allow one typo per word ("mlik" -> "milk", "suger" -> "sugar").
        if category:
            unfiltered = unfiltered.where(Product.category == category)
        items = [p for p in db.session.scalars(unfiltered.order_by(Product.name)).all() if fuzzy_match(term, p)]
        close_matches = bool(items)
    quantities={p.id:quantity(sid(),p.id) for p in items}
    here = stock_map() if loc else {}
    status=request.args.get('status','')
    if status=='low': items=[p for p in items if quantities[p.id]<=p.reorder_level]
    elif status=='empty': items=[p for p in items if quantities[p.id]==0]
    elif status=='in_stock': items=[p for p in items if quantities[p.id]>p.reorder_level]
    sort=request.args.get('sort','name')
    if sort=='stock': items.sort(key=lambda p:(quantities[p.id],p.name.casefold()))
    elif sort=='recent': items.sort(key=lambda p:p.created_at,reverse=True)
    elif sort=='category': items.sort(key=lambda p:(p.category.casefold(),p.name.casefold()))
    categories=db.session.execute(select(Product.category,func.count(Product.id)).where(
        Product.store_id==sid(),Product.archived.is_(False)).group_by(Product.category).order_by(Product.category)).all()
    return render_template("products.html", products=items, quantities=quantities, locations=rows(Location),
        location=loc, here={p.id: here.get((p.id, loc.id), 0) for p in items} if loc else {},
        term=term, close_matches=close_matches,
        categories=categories,view='table' if request.args.get('view')=='table' else 'cards',
        low_count=sum(quantities[p.id]<=p.reorder_level for p in items),
        suppliers={s.id:s for s in rows(Supplier,False)})


def one_typo(a, b):
    """True if a and b differ by at most one edit (insert, delete, change, or swap of two neighbours)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def fuzzy_match(term, product):
    """Every typed word (3+ letters) is within one typo of the start of some word in the name/SKU/category."""
    words = re.findall(r"[a-z0-9]+", " ".join([product.name, product.sku, product.category]).lower())
    typed = [w for w in re.findall(r"[a-z0-9]+", term.lower()) if len(w) >= 3]
    return bool(typed) and all(any(one_typo(t, w[:len(t)]) or one_typo(t, w) for w in words) for t in typed)


@catalog.route("/products/new", methods=["GET", "POST"])
@catalog.route("/products/<int:ident>/edit", methods=["GET", "POST"])
@owner_required
def product_edit(ident=None):
    """Owner: create a new product (with opening stock) or edit an existing one."""
    product = find(Product, ident, True) if ident else None
    if request.method == "POST":
        try:
            lock_store(current_user, True)
            # "+ New ..." choices: the select sends NEW and the matching *_new text box holds the value.
            category = text_field("category_new" if request.form.get("category") == NEW else "category", 60)
            unit = text_field("unit_new" if request.form.get("unit") == NEW else "unit", 30)
            if request.form.get("supplier_id") == NEW:
                supplier_id = new_supplier_from_form()
            else:
                supplier_id = whole(request.form.get("supplier_id"), 1)
                scoped(Supplier, supplier_id, sid(), True)
            values = dict(name=text_field("name",120), sku=text_field("sku",60),
                description=text_field("description",1000,False), category=category,
                unit=unit, cost_cents=cents("cost"), price_cents=cents("price"),
                reorder_level=whole(request.form.get("reorder_level")), supplier_id=supplier_id,
                storage=request.form.get("storage") if request.form.get("storage") in ("ambient", "chilled", "frozen") else None,
                pack_size=_optional_whole("pack_size", 1, 10_000), min_order_qty=_optional_whole("min_order_qty", 1, 100_000),
                shelf_life_days=_optional_whole("shelf_life_days", 1, 3_650))
            photo = request.files.get("photo")
            if photo and photo.filename:
                photo_key = save_image(photo)  # validated + resized; removed again below if saving fails
                values["image_key"] = photo_key
            import re
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", values["sku"]):
                raise DomainError("SKU may contain letters, numbers, dots, underscores and hyphens.")
            from .services.scan import clean_barcode
            values["barcode"] = clean_barcode(request.form.get("barcode"))
            # One barcode = one product in a store (archived products included, so restoring is safe).
            owner_of_code = values["barcode"] and db.session.scalar(select(Product).where(Product.store_id == sid(),
                Product.barcode == values["barcode"], Product.id != (product.id if product else -1)))
            if owner_of_code:
                raise DomainError(f"Another product already uses this barcode: {owner_of_code.name} ({owner_of_code.sku})"
                                  + (" — it is archived; restore it or clear its barcode first." if owner_of_code.archived else "."))
            if not product:
                opening = whole(request.form.get("opening_quantity", "0"))
                location_id = whole(request.form.get("location_id"), 1) if opening else None
                if opening:
                    scoped(Location, location_id, sid(), True)
                product = Product(store_id=sid(), **values)
                db.session.add(product)
                db.session.flush()
                if opening:
                    # Catalog and opening operation share a transaction: execute commits both.
                    execute(current_user, "opening", {"product_id":product.id,"quantity":opening,"location_id":location_id}, request.form.get("token"))
                else:
                    db.session.commit()
            else:
                old_photo = product.image_key if "image_key" in values else None
                for key,value in values.items():
                    setattr(product, key, value)
                db.session.commit()
                remove_image(old_photo)
            flash("Product saved.", "success")
            return redirect(url_for("catalog.product_detail", ident=product.id))
        except (DomainError, IntegrityError, OperationalError) as exc:
            fail(exc)
            if "photo_key" in locals(): remove_image(photo_key)
            product = find(Product, ident, True) if ident else None
    units = sorted({*COMMON_UNITS, *(p.unit for p in rows(Product, False))}, key=str.casefold)
    return render_template("product_form.html", product=product, suppliers=rows(Supplier), locations=rows(Location),
        categories=sorted({p.category for p in rows(Product, False)}, key=str.casefold), units=units, NEW=NEW,
        token=request.form.get("token") or uuid4().hex)


NEW = "__new__"
COMMON_UNITS = ("unit", "each", "pack", "box", "case", "carton", "bottle", "can", "jar", "bag", "dozen",
                "kg", "g", "lb", "oz", "L", "mL", "gallon")


def new_supplier_from_form():
    """Create the supplier typed into the product form's "+ New supplier" box (or reuse one with that name)."""
    name = text_field("supplier_new", 100)
    existing = db.session.scalar(select(Supplier).where(Supplier.store_id == sid(), func.lower(Supplier.name) == name.lower()))
    if existing:
        if existing.archived:
            raise DomainError(f"Supplier {existing.name} is archived. Restore it under Suppliers first.")
        return existing.id
    supplier = Supplier(store_id=sid(), name=name, email=text_field("supplier_new_email", 150, False),
                        phone=text_field("supplier_new_phone", 60, False))
    db.session.add(supplier); db.session.flush()
    return supplier.id


@catalog.get("/products/barcode-lookup")
@owner_required
def barcode_lookup():
    """Scanned code -> JSON details to prefill the product form.

    1. A StockSense QR label or a barcode/SKU already in this store -> that product (avoid duplicates).
    2. Otherwise a retail barcode is looked up in the free Open Food Facts database (BARCODE_LOOKUP=off disables).
    """
    from .services.scan import gtin_valid, barcode_variants
    code = request.args.get("code", "").strip()[:200]
    if not code:
        return {"found": False, "message": "No code scanned."}, 400
    try:
        product = resolve(sid(), code)
    except DomainError:
        product = None
    if product:
        return {"found": True, "source": "store", "product_id": product.id, "url": url_for("catalog.product_detail", ident=product.id),
                "name": product.name, "message": f"Already in your store: {product.name} ({product.sku})."}
    if code.startswith("stocksense:"):
        return {"found": False, "message": "That StockSense label belongs to a product that isn't in this store."}
    digits = code if code.isdigit() else ""
    if not digits or not gtin_valid(digits.zfill(13) if len(digits) == 12 else digits):
        return {"found": False, "barcode": code, "message": "Code saved. No product details are available for it; fill them in below."}
    from .services.product_lookup import lookup
    details = lookup(digits)
    if not details:
        return {"found": False, "barcode": digits, "message": "Barcode saved. No public product details found; fill them in below."}
    return {"found": True, "source": "openfoodfacts", "barcode": digits, **details,
            "message": f"Found \u201c{details['name']}\u201d in Open Food Facts. Check the details before saving."}


@catalog.get("/products/<int:ident>")
@login_required
def product_detail(ident):
    """Product page: stock per location, history of movements, QR label link."""
    product = find(Product, ident)
    balances = [(l, quantity(sid(), product.id, l.id)) for l in rows(Location,False)]
    history = db.session.execute(select(StockMovement, Location.code, User.name).join(
        Location, Location.id == StockMovement.location_id).join(User, User.id == StockMovement.actor_id).where(
        StockMovement.store_id == sid(), StockMovement.product_id == ident).order_by(StockMovement.id.desc()).limit(100)).all()
    has_history = bool(history) or bool(db.session.scalar(select(PurchaseOrderItem.id).where(PurchaseOrderItem.product_id == ident).limit(1)))
    from .services.stocktakes import last_checks
    return render_template("product_detail.html", product=product, balances=balances, total=quantity(sid(),ident), history=history,
                           has_history=has_history, remove_token=uuid4().hex, checks=last_checks(sid(), product_id=ident),
                           people={u.id: u.name for u in rows(User, False)})


@catalog.post("/products/<int:ident>/photo")
@owner_required
def product_photo(ident):
    """Owner: upload or remove a product photo."""
    product = find(Product, ident, True)
    key = None
    try:
        upload = request.files.get("photo")
        if not upload or not upload.filename:
            raise DomainError("Choose a product photo.")
        key = save_image(upload)
        lock_store(current_user, True)
        product = find(Product, ident, True)
        old = product.image_key
        product.image_key = key
        db.session.commit()
        remove_image(old)
        flash("Photo saved.", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
        if key:
            remove_image(key)
    return redirect(url_for("catalog.product_detail",ident=ident))


@catalog.get("/products/<int:ident>/photo")
@login_required
def photo(ident):
    """Serve a product's stored photo."""
    product = find(Product, ident)
    if not product.image_key:
        return send_from_directory(current_app.static_folder, "placeholder.svg")
    return send_from_directory(current_app.config["UPLOAD_DIR"], product.image_key, max_age=0)


@catalog.get("/products/<int:ident>/qr.png")
@login_required
def qr(ident):
    """Generate the product's QR code as a PNG image."""
    p = find(Product,ident)
    buffer = BytesIO()
    qrcode.make(p.qr_payload).save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer,mimetype="image/png")


@catalog.get("/products/<int:ident>/label")
@login_required
def label(ident):
    """Printable shelf label with the QR code; options: show price, show barcode number, copies (1-12)."""
    product=find(Product,ident)
    chosen=request.args.get("options")=="1"  # unticked boxes are not sent, so "options" marks a submitted choice
    show_price=(request.args.get("price")=="1") if chosen else product.price_cents>0
    show_code=(request.args.get("code")=="1") if chosen else bool(product.barcode)
    raw=request.args.get("copies","1")
    copies=min(int(raw),12) if raw.isascii() and raw.isdigit() and int(raw)>0 else 1
    return render_template("label.html",product=product,show_price=show_price and product.price_cents>0,
        show_code=show_code,copies=copies)


@catalog.post("/<entity>/<int:ident>/archive")
@owner_required
def archive(entity,ident):
    """Owner: archive a product/supplier/location (hidden but history kept), only when it is safe."""
    model = {"products":Product,"suppliers":Supplier,"locations":Location}.get(entity)
    if not model:
        abort(404)
    try:
        lock_store(current_user,True)
        obj = find(model,ident,True)
        if model in (Location,Product):
            reference=CountSessionLine.location_id if model==Location else CountSessionLine.product_id
            if db.session.scalar(select(CountSessionLine.id).join(CountSession,CountSession.id==CountSessionLine.session_id).where(
                CountSession.store_id==sid(),CountSession.status.in_(['counting','submitted']),reference==ident).limit(1)):
                raise DomainError('Resolve active stock review sheets before archiving this record.')
        if model == Location:
            from .services.locations import archive_problem
            problem = archive_problem(sid(), ident)
            if problem:
                raise DomainError(f"Can't archive this location yet. {problem}")
        elif model == Product:
            if db.session.scalar(select(StockCountRequest.id).where(StockCountRequest.store_id==sid(),StockCountRequest.product_id==ident,StockCountRequest.status=='pending').limit(1)):
                raise DomainError('Resolve pending physical counts before archiving this product.')
            if quantity(sid(),ident):
                raise DomainError("Record an approved stock count to resolve remaining units before archiving.")
            if db.session.scalar(select(PurchaseOrderItem.id).join(PurchaseOrder, PurchaseOrder.id==PurchaseOrderItem.order_id).where(PurchaseOrder.store_id==sid(),PurchaseOrder.status.in_(["draft","approved"]),PurchaseOrderItem.product_id==ident).limit(1)):
                raise DomainError("Resolve open orders before archiving this product.")
        elif db.session.scalar(select(Product.id).where(Product.store_id==sid(),Product.supplier_id==ident,Product.archived.is_(False)).limit(1)):
            raise DomainError("Reassign or archive active products before archiving this supplier.")
        obj.archived=True
        db.session.commit()
        flash("Record archived; history retained.","success")
    except (DomainError,IntegrityError,OperationalError) as exc:
        fail(exc)
    return redirect(url_for("catalog.products") if model==Product else url_for("catalog.manage",entity=entity))


@catalog.post("/products/<int:ident>/remove")
@owner_required
def remove_product(ident):
    """Owner: remove a product.

    Never used (no stock history, sales, orders, counts or shelf rules) -> deleted for good.
    Used before -> any stock left is written off (recorded in the ledger) and the product is archived,
    so past sales and reports stay correct. Open orders, pending counts and active reviews must be resolved first.
    """
    product = find(Product, ident, True)
    try:
        if request.form.get("confirm") != "yes":
            raise DomainError("Tick the box to confirm you want to remove this product.")
        lock_store(current_user, True)
        blockers = [
            ("an open purchase order", select(PurchaseOrderItem.id).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id).where(
                PurchaseOrder.store_id == sid(), PurchaseOrder.status.in_(["draft", "approved"]), PurchaseOrderItem.product_id == ident)),
            ("a pending stock count", select(StockCountRequest.id).where(StockCountRequest.store_id == sid(),
                StockCountRequest.product_id == ident, StockCountRequest.status == "pending")),
            ("an active stock review", select(CountSessionLine.id).join(CountSession, CountSession.id == CountSessionLine.session_id).where(
                CountSession.store_id == sid(), CountSession.status.in_(["counting", "submitted"]), CountSessionLine.product_id == ident)),
        ]
        for what, query in blockers:
            if db.session.scalar(query.limit(1)):
                raise DomainError(f"This product is on {what}. Finish or cancel that first, then remove it.")
        used = any(db.session.scalar(q.limit(1)) for q in (
            select(StockMovement.id).where(StockMovement.store_id == sid(), StockMovement.product_id == ident),
            select(PurchaseOrderItem.id).where(PurchaseOrderItem.product_id == ident),
            select(StockCountRequest.id).where(StockCountRequest.store_id == sid(), StockCountRequest.product_id == ident),
            select(CountSessionLine.id).where(CountSessionLine.product_id == ident)))
        if not used:
            db.session.execute(ShelfRule.__table__.delete().where(ShelfRule.store_id == sid(), ShelfRule.product_id == ident))
            name, photo = product.name, product.image_key
            db.session.delete(product); db.session.commit(); remove_image(photo)
            flash(f"{name} deleted.", "success")
            return redirect(url_for("catalog.products"))
        db.session.execute(ShelfRule.__table__.delete().where(ShelfRule.store_id == sid(), ShelfRule.product_id == ident))
        result = execute(current_user, "write_off", {"product_id": ident,
            "reason": text_field("reason", 200, False) or "Product removed"}, request.form.get("token"))
        left = result.get("written_off", 0)
        flash(f"{product.name} removed" + (f"; {units(left, product.unit)} written off" if left else "")
              + ". Its sales history is kept (find it with “Include archived”).", "success")
        return redirect(url_for("catalog.products"))
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return redirect(url_for("catalog.product_detail", ident=ident))


@catalog.route("/categories", methods=["GET", "POST"])
@owner_required
def categories():
    """Owner: rename a category, or remove it by moving its products into another category."""
    if request.method == "POST":
        try:
            lock_store(current_user, True)
            old = text_field("old", 60)
            new = text_field("new", 60)
            if old == new:
                raise DomainError("Choose a different name or category.")
            items = db.session.scalars(select(Product).where(Product.store_id == sid(), Product.category == old)).all()
            if not items:
                raise DomainError("That category has no products.")
            for p in items:
                p.category = new
            db.session.commit()
            action = "moved to" if request.form.get("action") == "remove" else "renamed to"
            flash(f"{old}: {len(items)} {'product' if len(items) == 1 else 'products'} {action} {new}.", "success")
            return redirect(url_for("catalog.categories"))
        except (DomainError, IntegrityError, OperationalError) as exc:
            fail(exc)
    counts = db.session.execute(select(Product.category, func.count(Product.id)).where(Product.store_id == sid())
        .group_by(Product.category).order_by(func.lower(Product.category))).all()
    return render_template("categories.html", categories=counts)


@catalog.post('/<entity>/<int:ident>/restore')
@owner_required
def restore(entity,ident):
    """Owner: bring an archived record back."""
    model={'products':Product,'suppliers':Supplier,'locations':Location}.get(entity)
    if not model: abort(404)
    try:
        lock_store(current_user,True)
        obj=find(model,ident)
        if model==Product and obj.supplier.archived:
            raise DomainError('Restore this product’s supplier first, then restore the product.')
        obj.archived=False
        db.session.commit()
        flash('Record restored. Existing stock history and QR labels are retained.','success')
    except (DomainError,IntegrityError,OperationalError) as exc: fail(exc)
    return redirect(url_for('catalog.product_detail',ident=ident) if model==Product else url_for('catalog.manage',entity=entity))


@catalog.route("/manage/<entity>",methods=["GET","POST"])
@catalog.route("/manage/<entity>/<int:ident>",methods=["GET","POST"])
@owner_required
def manage(entity,ident=None):
    """Owner settings pages for suppliers, locations and staff accounts (list, create, edit)."""
    model={"suppliers":Supplier,"locations":Location,"staff":User}.get(entity)
    if not model:
        abort(404)
    obj=find(model,ident) if ident else None
    if request.method=="POST":
        try:
            lock_store(current_user,True)
            if entity=="suppliers":
                values=dict(name=text_field("name"),contact=text_field("contact",250,False),email=text_field("email",150,False),phone=text_field("phone",60,False),address=text_field("address",500,False),lead_time_days=whole(request.form.get("lead_time_days"),0,365),safety_days=whole(request.form.get("safety_days"),0,365))
            elif entity=="locations":
                kind=request.form.get("kind")
                if kind not in ("shelf","backroom","general"):
                    raise DomainError("Select a valid location type.")
                from .services.locations import PLACE_TYPES
                keep=obj.place_type if obj and obj.place_type in PLACE_TYPES and PLACE_TYPES[obj.place_type][1]==kind else None
                values=dict(name=text_field("name"),code=text_field("code",40),kind=kind,place_type=keep,
                    **{k:text_field(k,40 if k!="area" else 60,False) for k in ("area","aisle","shelf","bin")})
            else:
                email=text_field("email",150).lower()
                if "@" not in email:
                    raise DomainError("Enter a valid email.")
                values=dict(name=text_field("name"),email=email,role="staff",active=request.form.get("active")=="1")
                if obj and obj.role=="owner":
                    raise DomainError("Owner accounts cannot be edited through staff settings.")
                password=request.form.get("password","")
                if password or not obj:
                    if len(password)<10 or len(password)>128:
                        raise DomainError("Use a password of 10–128 characters.")
                    values["password_hash"]=generate_password_hash(password)
            if obj:
                for k,v in values.items():
                    setattr(obj,k,v)
            else:
                obj=model(store_id=sid(),**values)
                db.session.add(obj)
            db.session.commit()
            flash("Saved successfully.","success")
            return redirect(url_for("catalog.manage",entity=entity))
        except (DomainError,IntegrityError,OperationalError) as exc:
            fail(exc)
    return render_template("manage.html",entity=entity,obj=obj,items=rows(model,False))


@inventory.get("/locations")
@login_required
def locations():
    """Stock locations: pick places, search, see products with photos, quantities and space; act on stock."""
    from .services import locations as svc
    if request.args.get("show") == "archived":
        groups, _, _ = svc.page_data(sid(), archived=True)
        for g in groups:
            g["delete_problem"] = svc.delete_problem(sid(), g["location"].id)
        return render_template("locations_archived.html", loc_groups=groups)
    groups, stock, space = svc.page_data(sid())
    ids = {g["location"].id for g in groups}
    picked = [int(v) for v in request.args.getlist("loc") if v.isdigit() and int(v) in ids]
    if request.args.get("loc") is None:
        picked = sorted(ids)  # first visit: every location selected
    term = request.args.get("q", "").strip()[:100]
    data = {"products": {}, "locations": {}, "stock": {}, "space": {}, "plans": {}, "kinds": {}, "status": {}}
    for g in groups:
        loc = g["location"]
        data["locations"][loc.id] = f"{loc.name} · {loc.code}" if loc.code not in loc.name else loc.name
        data["kinds"][loc.id] = loc.kind
        data["status"][loc.id] = loc.status
        data.setdefault("meta", {})[loc.id] = {"name": loc.name, "code": loc.code, "type": svc.place_type(loc),
            "description": loc.description, "directions": loc.directions, "parent": loc.parent_id or "",
            "status": loc.status, "photo": bool(loc.image_key)}
        for item in g["items"]:
            p = item["product"]
            data["products"][p.id] = {"name": p.name, "one": p.unit, "many": plural_unit(p.unit, 2)}
            data["plans"][f"{p.id}:{loc.id}"] = {"min": item["minimum"], "target": item["target"], "slots": item["slots"]}
    for p in rows(Product):
        data["products"].setdefault(p.id, {"name": p.name, "one": p.unit, "many": plural_unit(p.unit, 2)})
    for p in rows(Product):  # storage warnings for the dialogs' previews
        for g in groups:
            problem = svc.storage_problem(p, g["location"])
            if problem:
                data.setdefault("unsuitable", {})[f"{p.id}:{g['location'].id}"] = problem
    data["stock"] = {f"{p}:{l}": q for (p, l), q in stock.items()}
    data["space"] = {f"{p}:{l}": c for (p, l), c in space.items()}
    archived = db.session.scalar(select(func.count()).select_from(Location).where(Location.store_id == sid(),
                                                                                  Location.archived.is_(True)))
    from .services.stocktakes import location_checks
    return render_template("locations.html", loc_groups=groups, picked=picked, term=term, data=data, review_checks=location_checks(sid()),
                           all_products=rows(Product), token=uuid4().hex, place_types=svc.PLACE_TYPES,
                           statuses=svc.STATUSES, archived_count=archived)


def _back_to_locations(reveal=None):
    """Return to the Stock locations page with the same selection and search. The page restores the scroll
    position itself; `reveal` (a new or restored place) is added to the selection and scrolled to."""
    picked = [v for v in request.form.getlist("loc") if v.isdigit()]
    if reveal and str(reveal) not in picked:
        picked.append(str(reveal))
    url = url_for("inventory.locations", loc=picked or "none", q=request.form.get("q", "")[:100] or None)
    return redirect(url + (f"#loc-{reveal}" if reveal else ""))


def _expected(name, product_id, location_id):
    """Refuse when stock changed since the dialog was opened (someone else moved or sold it meanwhile)."""
    raw = request.form.get(name, "")
    if raw.strip().lstrip("-").isdigit():
        now = quantity(sid(), product_id, location_id)
        if int(raw) != now:
            loc = scoped(Location, location_id, sid())
            raise DomainError(f"Stock at {loc.code} changed while you were working: it is now {now}, not {raw}. "
                              "Nothing was saved. Check the new number and try again.")


@inventory.post("/locations/stock")
@login_required
def locations_stock():
    """Add (receive), move, refill or count stock from the Stock locations page."""
    from .services.locations import check_room
    action = request.form.get("action")
    kind = {"add": "receipt", "move": "transfer", "refill": "transfer"}.get(action)
    try:
        if action not in ("add", "move", "refill", "count"):
            raise DomainError("Choose Add, Move, Refill or Count.")
        product = find(Product, whole(request.form.get("product_id"), 1), True)
        if action == "count":
            place = scoped(Location, whole(request.form.get("location_id"), 1), sid(), True)
            counted = whole(request.form.get("counted"), 0, 1_000_000)
            _expected("expected_from", product.id, place.id)
            before = quantity(sid(), product.id, place.id)
            reason = text_field("reason", 250, False)
            if counted != before and not reason:
                raise DomainError(f"The count ({counted}) differs from StockSense ({before}). "
                                  "Add a short reason, such as “found behind other boxes” or “damaged, thrown away”.")
            if counted == before:
                flash(f"Count matches: {units(counted, product.unit)} of {product.name} at {place.code}. Nothing changed.", "success")
                return _back_to_locations()
            count = submit_count(current_user, product.id, place.id, counted, reason)
            if current_user.role == "owner":
                execute(current_user, "adjustment", {"count_id": count.id}, uuid4().hex)
                flash(f"Count saved: {place.code} now has {units(counted, product.unit)} of {product.name} "
                      f"(was {before}).", "success")
            else:
                flash(f"Count sent to the owner: {units(counted, product.unit)} of {product.name} at {place.code} "
                      f"(system says {before}). Stock changes once it's approved.", "success")
            return _back_to_locations()
        qty = whole(request.form.get("quantity"), 1)
        dest = scoped(Location, whole(request.form.get("destination_id"), 1), sid(), True)
        override = text_field("override_reason", 200, False) if request.form.get("allow_over") == "yes" else ""
        if kind == "receipt":
            reason = text_field("reason", 200, False)
            if not reason:
                raise DomainError("Enter the supplier invoice or delivery number for new stock.")
            _expected("expected_to", product.id, dest.id)
            extra = check_room(sid(), product, dest.id, qty, override, current_user.role == "owner")
            payload = {"product_id": product.id, "quantity": qty, "location_id": dest.id, "reason": reason + extra}
        else:
            source = scoped(Location, whole(request.form.get("location_id"), 1), sid(), True)
            if source.id == dest.id:
                raise DomainError("Choose two different places to move stock between.")
            _expected("expected_from", product.id, source.id)
            _expected("expected_to", product.id, dest.id)
            have = quantity(sid(), product.id, source.id)
            if qty > have:
                raise DomainError(f"Only {units(have, product.unit)} at {source.code}, so you can't move {qty}.")
            extra = check_room(sid(), product, dest.id, qty, override, current_user.role == "owner")
            word = "Refilled" if action == "refill" else "Moved"
            payload = {"product_id": product.id, "quantity": qty, "location_id": source.id,
                       "destination_id": dest.id, "reason": f"{word} on Stock locations page{extra}"}
        result = execute(current_user, kind, payload, request.form.get("token"))
        from .services.locations import storage_problem
        warning = storage_problem(product, dest)
        if warning and not result.get("duplicate"):
            flash(f"Check where {product.name} is kept: {warning}", "warning")
        if result.get("duplicate"):
            flash("Already saved; stock was not changed again.", "info")
        elif kind == "receipt":
            flash(f"Added {units(qty, product.unit)} of {product.name} to {dest.code}. "
                  f"{dest.code} now has {units(quantity(sid(), product.id, dest.id), product.unit)}.", "success")
        else:
            flash(f"{'Refilled' if action == 'refill' else 'Moved'} {units(qty, product.unit)} of {product.name} "
                  f"from {source.code} to {dest.code}. "
                  f"{source.code}: {quantity(sid(), product.id, source.id)} · {dest.code}: {quantity(sid(), product.id, dest.id)}. "
                  f"Store total unchanged ({units(quantity(sid(), product.id), product.unit)}).", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return _back_to_locations()


def _optional_whole(name, low=0, high=100_000):
    value = request.form.get(name, "").strip()
    return whole(value, low, high) if value else None


@inventory.post("/locations/capacity")
@owner_required
def locations_capacity():
    """Owner: set or clear a location's product slots and a product's space there."""
    from .services.locations import set_capacity
    def optional(name):
        value = request.form.get(name, "").strip()
        return whole(value, 1, 100_000) if value else 0
    try:
        loc = set_capacity(sid(), whole(request.form.get("location_id"), 1),
            slots=optional("slots") if "slots" in request.form else None,
            product_id=whole(request.form.get("product_id"), 1) if request.form.get("product_id") else None,
            space=optional("space") if "space" in request.form else None)
        flash(f"Capacity saved for {loc.code}.", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return _back_to_locations()


@inventory.post("/locations/plan")
@owner_required
def locations_plan():
    """Owner: assign a product to a place with minimum/target levels, slot need and space; or unassign it."""
    from .services.locations import set_plan
    try:
        remove = request.form.get("remove") == "yes"
        space = _optional_whole("space", 1)
        loc, product = set_plan(sid(), whole(request.form.get("location_id"), 1), whole(request.form.get("product_id"), 1),
            minimum=None if remove else _optional_whole("minimum"), target=None if remove else _optional_whole("target", 1),
            slots=1 if remove else (_optional_whole("slots", 1, 50) or 1),
            space=None if remove else (space or 0), remove=remove)
        flash(f"{product.name} {'unassigned from' if remove else 'saved at'} {loc.code}.", "success")
        from .services.locations import storage_problem
        if not remove and storage_problem(product, loc):
            flash(f"Check where {product.name} is kept: {storage_problem(product, loc)}", "warning")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return _back_to_locations()


@inventory.post("/locations/save")
@owner_required
def locations_save():
    """Owner: add a new location or edit one (name, code, type, description, directions, parent, status, photo)."""
    from .services.locations import save_location
    ident = request.form.get("location_id", "").strip()
    key = None
    anchor = None
    try:
        lock_store(current_user, True)
        loc = find(Location, whole(ident, 1), True) if ident else None
        values = dict(name=text_field("name", 100), code=text_field("code", 40), place_type=request.form.get("place_type", ""),
                      description=text_field("description", 500, False), directions=text_field("directions", 500, False),
                      parent_id=_optional_whole("parent_id", 1, 10**9), status=request.form.get("status", "active"))
        loc = save_location(sid(), loc, values)
        upload = request.files.get("photo")
        old = None
        if upload and upload.filename:
            key = save_image(upload)
            old, loc.image_key = loc.image_key, key
        elif request.form.get("remove_photo") == "yes":
            old, loc.image_key = loc.image_key, None
        db.session.commit()
        remove_image(old)
        anchor = loc.id
        flash(f"{'Saved' if ident else 'Added'} {loc.name} ({loc.code}).", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        fail(exc)
        if key:
            remove_image(key)
    return _back_to_locations(anchor)


@inventory.get("/locations/<int:ident>/photo")
@login_required
def location_photo(ident):
    """Serve a location's photo (helps staff find the right place)."""
    loc = find(Location, ident)
    if not loc.image_key:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_DIR"], loc.image_key, max_age=0)


@inventory.post("/locations/<int:ident>/<change>")
@owner_required
def locations_change(ident, change):
    """Owner: archive, restore or permanently delete (unused only) a location.
    Also serves the archive/restore buttons on Settings → Store locations, which go back there."""
    from .services.locations import archive_problem, delete_location
    if change not in ("archive", "restore", "delete"):
        abort(404)
    if "/manage/locations" in (request.referrer or "") and change != "delete":
        locations_change_inner(ident, change, archive_problem, delete_location)  # flashes the result
        return redirect(url_for("catalog.manage", entity="locations"))
    return locations_change_inner(ident, change, archive_problem, delete_location)


def locations_change_inner(ident, change, archive_problem, delete_location):
    """Archive / restore / delete one location and pick where to go next."""
    try:
        lock_store(current_user, True)
        loc = find(Location, ident)
        if change == "archive":
            problem = archive_problem(sid(), ident)
            if problem:
                raise DomainError(f"Can't archive {loc.code} yet. {problem}")
            loc.archived = True
            db.session.commit()
            flash(f"Archived {loc.code}. Its history is kept; find it under Archived to restore it.", "success")
        elif change == "restore":
            if loc.parent_id and db.session.get(Location, loc.parent_id).archived:
                loc.parent_id = None  # its parent is archived: bring it back at the top level
            loc.archived = False
            db.session.commit()
            flash(f"Restored {loc.code}.", "success")
            return _back_to_locations(ident)
        else:
            code, image = delete_location(sid(), ident)
            db.session.commit()
            remove_image(image)
            flash(f"Deleted {code} for good.", "success")
            return redirect(url_for("inventory.locations", show="archived"))
    except (DomainError, IntegrityError, OperationalError) as exc:
        db.session.rollback()
        fail(exc)
        if change != "archive":
            return redirect(url_for("inventory.locations", show="archived"))
    return _back_to_locations()


@inventory.get("/locations/<int:ident>/history")
@login_required
def location_history(ident):
    """Everything that happened at one location, newest first; the owner can undo a move."""
    from .services.locations import history, type_label
    loc = find(Location, ident)
    return render_template("location_history.html", loc=loc, rows=history(sid(), ident), type_label=type_label(loc),
                           token=uuid4().hex, zone=db.session.get(Store, sid()).timezone)


@inventory.post("/locations/undo/<int:operation_id>")
@owner_required
def location_undo(operation_id):
    """Owner: put a move back (a new reverse move is recorded; nothing is erased)."""
    from .services.locations import undo_payload
    back = whole(request.form.get("location_id"), 1) if request.form.get("location_id", "").isdigit() else None
    try:
        product, payload = undo_payload(sid(), operation_id)
        result = execute(current_user, "transfer", payload, request.form.get("token"))
        if result.get("duplicate"):
            flash("Already undone.", "info")
        else:
            flash(f"Move undone: {units(payload['quantity'], product.unit)} of {product.name} returned.", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return redirect(url_for("inventory.location_history", ident=back) if back else url_for("inventory.locations"))


@inventory.get("/locations/<int:ident>/qr.png")
@login_required
def location_qr(ident):
    """QR code for a location label: scanning it in Scan & record opens this place on Stock locations."""
    loc = find(Location, ident)
    buffer = BytesIO()
    qrcode.make(f"stocksense:v1:location:{loc.id}").save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png")


@inventory.get("/locations/<int:ident>/label")
@login_required
def location_label(ident):
    """Printable QR label for a shelf, fridge or bin."""
    from .services.locations import type_label
    loc = find(Location, ident)
    try:
        copies = min(max(int(request.args.get("copies", 1)), 1), 12)
    except ValueError:
        copies = 1
    return render_template("location_label.html", loc=loc, copies=copies, type_label=type_label(loc))


@inventory.route("/scan",methods=["GET","POST"])
@login_required
def scan():
    """Scan & record: camera QR or typed SKU -> finds the product -> continues to the chosen action."""
    mode=request.values.get("mode","lookup")
    if mode not in ("lookup","sale","receipt","transfer","waste"):
        abort(400)
    if request.method=="POST":
        try:
            scanned=request.form.get("code","").strip()
            place=re.fullmatch(r"stocksense:v1:location:(\d{1,9})",scanned)
            if place:  # a location label: open that place on Stock locations
                loc=scoped(Location,int(place.group(1)),sid(),True)
                return redirect(url_for("inventory.locations",loc=loc.id)+f"#loc-{loc.id}")
            p=resolve(sid(),scanned)
            if request.values.get("order_id"):
                order=find(PurchaseOrder,whole(request.values["order_id"],1))
                if p.id not in {i.product_id for i in order.items}:
                    raise DomainError("Product is not a line on this order.")
                flash(f"Matched {p.name}. Confirm every line on the complete order to receive stock.","success")
                return redirect(url_for("orders.order_detail",ident=order.id))
            if mode=="lookup":
                return redirect(url_for("catalog.product_detail",ident=p.id))
            return redirect(url_for("inventory.action",kind=mode,product_id=p.id))
        except DomainError as exc:
            fail(exc)
    order_id=request.values.get("order_id")
    if order_id:
        find(PurchaseOrder,whole(order_id,1))
    return render_template("scan.html",mode=mode,order_id=order_id)


@inventory.route("/inventory/<kind>",methods=["GET","POST"])
@login_required
def action(kind):
    """Record a sale, receipt (delivery) or transfer for one product; shows a confirmation with before/after stock."""
    if kind not in ("sale","receipt","transfer","waste"):
        abort(404)
    product_id=request.values.get("product_id")
    product=find(Product,whole(product_id,1),True) if product_id else None
    if request.method=="POST":
        try:
            if not product:
                raise DomainError("Choose a product.")
            payload={"product_id":product.id,"quantity":whole(request.form.get("quantity"),1),
                "location_id":whole(request.form.get("location_id"),1),"reason":text_field("reason",250,False)}
            if kind=="transfer":
                payload["destination_id"]=whole(request.form.get("destination_id"),1)
            if kind=="waste" and request.form.get("confirm")!="yes":
                # "Expired — 3 past best-before" style reason: category first, optional note after.
                category=request.form.get("waste_reason","")
                if category not in ("Expired","Damaged","Spoiled","Other"):
                    raise DomainError("Choose why the stock is being thrown away.")
                payload["reason"]=(category+(" — "+payload["reason"] if payload["reason"] else ""))[:250]
            loc=scoped(Location,payload["location_id"],sid(),True)
            if kind=="receipt" and not payload["reason"]:
                raise DomainError("Enter a supplier/delivery reference.")
            before=quantity(sid(),product.id,loc.id)
            if kind in ("sale","transfer","waste") and payload["quantity"]>before and request.form.get("confirm")!="yes":
                raise DomainError("Insufficient stock at the selected location.")
            if kind=="transfer":
                dest=scoped(Location,payload["destination_id"],sid(),True)
                if dest.id==loc.id:
                    raise DomainError("Choose different source and destination locations.")
            if request.form.get("confirm")=="yes":
                result=execute(current_user,kind,payload,request.form.get("token"))
                flash(("Already recorded; stock was not changed again." if result["duplicate"] else "Inventory saved.")+f" Current product total: {units(quantity(sid(),product.id),product.unit)}.","success")
                return redirect(url_for("catalog.product_detail",ident=product.id))
            changes=[(loc,before,before+(-payload["quantity"] if kind in ("sale","transfer","waste") else payload["quantity"]))]
            if kind=="transfer":
                qty=quantity(sid(),product.id,dest.id)
                changes.append((dest,qty,qty+payload["quantity"]))
            return render_template("confirm.html",kind=kind,product=product,payload=payload,
                changes=changes,token=request.form.get("token"),total=quantity(sid(),product.id))
        except (DomainError,IntegrityError,OperationalError) as exc:
            fail(exc)
    locs=rows(Location)
    balances={l.id:quantity(sid(),product.id,l.id) for l in locs} if product else {}
    return render_template("action.html",kind=kind,product=product,products=rows(Product),locations=locs,
        balances=balances,suggested_location=suggest_location(kind,locs,balances),token=request.form.get("token") or uuid4().hex)


def suggest_location(kind,locs,balances):
    """Preselect the likely location so a sale is scan -> quantity -> confirm.

    Sales come from the shelf holding the most units; transfers from the fullest backroom;
    receipts go to the first backroom. Returns "" (no preselection) when nothing fits."""
    preferred={"sale":"shelf","waste":"shelf","transfer":"backroom","receipt":"backroom"}[kind]
    if kind=="receipt":
        return next((str(l.id) for l in locs if l.kind==preferred),"")
    stocked=[l for l in locs if balances.get(l.id,0)>0]
    best=max(stocked,key=lambda l:(l.kind==preferred,balances[l.id]),default=None)
    return str(best.id) if best else ""


REFILL_FILTERS = ("q", "dest", "source", "status")


def _refill_filters(values):
    """Search and filters for the Refill shelves page, read from the URL or a submitted form."""
    def num(name):
        v = values.get(name, "")
        return int(v) if v.isdigit() else None
    status = values.get("status", "open")
    return dict(q=values.get("q", "").strip()[:100], dest=num("dest"), source=num("source"),
                status=status if status in ("open", "needs", "partial", "blocked", "all") else "open")


def _back_to_refills(**extra):
    """Back to Refill shelves with the same search and filters (and optionally a review to reopen)."""
    f = _refill_filters(request.form)
    args = {k: v for k, v in f.items() if v and not (k == "status" and v == "open")}
    args.update({k: v for k, v in extra.items() if v})
    return redirect(url_for("inventory.refills", **args))


@inventory.route("/refills", methods=["GET", "POST"])
@login_required
def refills():
    """Refill shelves: what to move, from where, and how much. Owners manage the rules in a drawer."""
    from .services import refills as svc
    if request.method == "POST":
        if current_user.role != "owner":
            abort(403)
        try:
            lock_store(current_user, True)
            rule_id = request.form.get("rule_id", "")
            values = dict(product_id=whole(request.form.get("product_id"), 1), shelf_id=whole(request.form.get("shelf_id"), 1),
                          source_id=whole(request.form.get("source_id"), 1), target=whole(request.form.get("target"), 0, 100_000),
                          refill_at=whole(request.form.get("refill_at"), 0, 100_000))
            rule, created, merged = svc.save_rule(sid(), values, int(rule_id) if rule_id.isdigit() else None)
            product, dest, source = (db.session.get(Product, rule.product_id), db.session.get(Location, rule.shelf_id),
                                     db.session.get(Location, rule.source_id))
            note = " (that product and shelf already had a rule, so it was updated)" if merged else ""
            flash(f"Rule saved{note}: {svc.rule_sentence(rule, product, dest, source)} No stock was moved.", "success")
        except (DomainError, IntegrityError, OperationalError) as exc:
            fail(exc)
            return _back_to_refills(rules="open")
        return _back_to_refills(rules="open")
    f = _refill_filters(request.args)
    every = svc.suggestions(sid(), include_paused=True)
    active = [r for r in every if not r["rule"].paused]
    shown = [r for r in active if svc.matches(r, f["q"], f["dest"], f["source"], f["status"])]
    counts = {k: sum(1 for r in active if r["status"] == k) for k in ("needs", "partial", "blocked", "met")}
    locs = rows(Location)
    history_all = request.args.get("history") == "all"
    data = {"review": request.args.get("review", ""), "openRules": request.args.get("rules") == "open", "rows": {}, "rules": {}}
    for r in every:
        p = r["product"]
        data["rules"][r["rule"].id] = {"product": p.id, "shelf": r["destination"].id, "source": r["preferred"].id,
                                       "target": r["target"], "refillAt": r["refill_at"]}
        data["rows"][r["rule"].id] = {
            "name": p.name, "one": p.unit, "many": plural_unit(p.unit, 2), "photo": url_for("catalog.photo", ident=p.id),
            "dest": r["destination"].code, "current": r["current"], "target": r["target"], "capacity": r["capacity"],
            "suggested": r["suggested"], "source": r["source"].id, "short": r["short_reason"],
            "sources": [{"id": l.id, "code": l.code, "qty": q} for l, q in r["sources"]]}
    return render_template("refills.html", data=data, refills=shown, rules=every, counts=counts, filters=f,
        filtered=bool(f["q"] or f["dest"] or f["source"] or f["status"] != "open"),
        destinations=svc.destinations(sid()), locations=locs, products=rows(Product),
        recent=svc.recent(sid(), 100 if history_all else 5), history_all=history_all,
        sentence=svc.rule_sentence, token=uuid4().hex, zone=db.session.get(Store, sid()).timezone)


@inventory.post("/refills/move")
@login_required
def refill_move():
    """Confirm a refill after physically moving the stock: rechecks stock and space, saves both sides together."""
    from .services.locations import room_problem
    rule_id = request.form.get("rule_id", "")
    try:
        rule = find(ShelfRule, whole(rule_id, 1))
        product = find(Product, rule.product_id, True)
        source = scoped(Location, whole(request.form.get("source_id"), 1), sid(), True)
        dest = scoped(Location, rule.shelf_id, sid(), True)
        qty = whole(request.form.get("quantity"), 1, 1_000_000)
        if source.id == dest.id:
            raise DomainError("Choose a source other than the shelf itself.")
        if dest.status == "unavailable":
            raise DomainError(f"{dest.code} is marked unavailable, so nothing can be moved there.")
        if source.status == "unavailable":
            raise DomainError(f"{source.code} is marked unavailable. Make it active on Stock locations first.")
        _expected("expected_from", product.id, source.id)
        _expected("expected_to", product.id, dest.id)
        have = quantity(sid(), product.id, source.id)
        if qty > have:
            raise DomainError(f"Only {units(have, product.unit)} at {source.code} now, so {qty} can't be moved.")
        problem = room_problem(sid(), product, dest.id, qty)
        if problem:
            raise DomainError(problem + " Lower the quantity.")
        result = execute(current_user, "transfer", {"product_id": product.id, "quantity": qty, "location_id": source.id,
            "destination_id": dest.id, "reason": f"Shelf refill (rule #{rule.id})"}, request.form.get("token"))
        if result.get("duplicate"):
            flash("Already saved; stock was not moved twice.", "info")
        else:
            now_dest, now_src = quantity(sid(), product.id, dest.id), quantity(sid(), product.id, source.id)
            left = max(rule.target - now_dest, 0)
            flash(f"Stock moved (transfer #{result['operation_id']}): {units(qty, product.unit)} of {product.name} "
                  f"{source.code} → {dest.code}. {dest.code}: {now_dest} · {source.code}: {now_src}. "
                  + (f"Still {units(left, product.unit)} below target. " if left else "Target reached. ")
                  + f"Store total unchanged ({units(quantity(sid(), product.id), product.unit)}).", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
        return _back_to_refills(review=rule_id if rule_id.isdigit() else None)
    return _back_to_refills()


@inventory.post("/refills/<int:ident>/pause")
@owner_required
def pause_rule(ident):
    """Owner: pause or resume a rule's suggestions. Never moves stock."""
    lock_store(current_user, True)
    rule = find(ShelfRule, ident)
    rule.paused = not rule.paused
    db.session.commit()
    flash("Suggestions paused for this rule. Stock was not changed." if rule.paused
          else "Suggestions resumed for this rule.", "success")
    return _back_to_refills(rules="open")


@inventory.post("/refills/<int:ident>/delete")
@owner_required
def delete_rule(ident):
    """Owner: delete a refill rule. Stock and transfer history are kept."""
    lock_store(current_user, True)
    db.session.delete(find(ShelfRule, ident))
    db.session.commit()
    flash("Refill rule deleted. Stock and past transfers are unchanged.", "success")
    return _back_to_refills(rules="open")


@inventory.route("/counts",methods=["GET","POST"])
@login_required
def counts():
    """Single physical counts: staff submit, owner sees pending ones (default view redirects to stock reviews)."""
    if request.method=="GET" and request.args.get("individual")!="1":
        from .reviews import list_reviews
        return list_reviews()
    if request.method=="POST":
        try:
            submit_count(current_user,whole(request.form.get("product_id"),1),whole(request.form.get("location_id"),1),request.form.get("counted_quantity"),text_field("reason",250))
            flash("Count submitted for owner approval.","success")
            return redirect(url_for("inventory.counts"))
        except (DomainError,IntegrityError,OperationalError) as exc:
            fail(exc)
    return render_template("counts.html",counts=rows(StockCountRequest,False),products=rows(Product),locations=rows(Location),
        product_map={p.id:p for p in rows(Product,False)},location_map={l.id:l for l in rows(Location,False)},token=uuid4().hex)


@inventory.post("/counts/<int:ident>/<decision>")
@owner_required
def count_decision(ident,decision):
    """Owner: approve (adjust stock) or reject a single count request."""
    find(StockCountRequest,ident)
    try:
        if decision=="approve":
            execute(current_user,"adjustment",{"count_id":ident},request.form.get("token"))
        elif decision=="reject":
            lock_store(current_user,True)
            count=find(StockCountRequest,ident)
            if count.status!="pending":
                raise DomainError("Count is no longer pending.")
            count.status,count.approver_id="rejected",current_user.id
            db.session.commit()
        else:
            abort(404)
        flash("Count reviewed.","success")
    except (DomainError,IntegrityError,OperationalError) as exc:
        fail(exc)
    return redirect(url_for("inventory.counts"))


def _reorder_scope():
    """Filters shared by the reorder page and its CSV: view, search text and supplier."""
    view=request.args.get("view","needs")
    view=view if view in REORDER_FILTERS else "needs"
    term=request.args.get("q","").strip()[:80]
    supplier=request.args.get("supplier",type=int)
    return view,term,supplier


@orders.route("/reorder",methods=["GET","POST"])
@login_required
def reorder():
    """Reorder assistant: what to order, why, and the estimated cost. Opens on what needs ordering, most urgent first."""
    if request.method=="POST":
        if current_user.role!="owner":
            abort(403)
        return redirect(url_for("orders.reorder_review",product_ids=request.form.getlist("product_ids")))
    view,term,supplier=_reorder_scope()
    every=recommendations(sid())
    shown=[r for r in every if reorder_matches(r,view,term,supplier)]
    counts={k:sum(reorder_matches(r,k) for r in every) for k in REORDER_FILTERS}
    return render_template("reorder.html",rows=shown,counts=counts,view=view,term=term,supplier=supplier,
        filters=REORDER_FILTERS,suppliers=sorted({r["supplier"].id:r["supplier"] for r in every}.values(),key=lambda s:s.name),
        data={str(r["product"].id):dict(supplier=r["supplier"].id,cost=r["cost"],qty=r["order_qty"]) for r in shown})


def _receiving_places(product,places):
    """Places a product can be received at (active, available, suitable storage), and the one it's stored at now."""
    from .services.locations import storage_problem,place_type
    suitable=[l for l in places if not storage_problem(product,l)]
    stored=[l for l in suitable if place_type(l)=="backroom" and quantity(sid(),product.id,l.id)>0]
    return suitable,(stored[0].id if len(stored)==1 else None)


@orders.route("/reorder/review",methods=["GET","POST"])
@owner_required
def reorder_review():
    """Owner: review selected suggestions per supplier, adjust quantities and receiving places, then create drafts."""
    from .services.orders import duplicates
    source=request.form if request.method=="POST" else request.args
    ids=[]
    for v in source.getlist("product_ids"):
        if str(v).isdigit() and int(v) not in ids:
            ids.append(int(v))
    every={r["product"].id:r for r in recommendations(sid())}
    if request.method=="POST":
        lines={pid:{"quantity":(request.form.get(f"qty_{pid}") or "0").strip(),"destination_id":request.form.get(f"dest_{pid}","")} for pid in ids}
        try:
            created=create_drafts(current_user,lines=lines)
            flash(f"Created {len(created)} supplier draft{'s' if len(created)!=1 else ''}. Drafts don’t change stock and nothing has been sent to the supplier.","success")
            return redirect(url_for("orders.order_detail",ident=created[0]) if len(created)==1 else url_for("orders.order_list"))
        except (DomainError,IntegrityError,OperationalError) as exc:
            fail(exc)
    selected=[every[i] for i in ids if i in every]
    if not selected:
        flash("Select at least one product to review.","danger")
        return redirect(url_for("orders.reorder"))
    places=[l for l in rows(Location) if l.status!="unavailable"]
    groups={}
    for r in selected:
        suitable,stored=_receiving_places(r["product"],places)
        groups.setdefault(r["supplier"].id,dict(supplier=r["supplier"],rows=[]))["rows"].append(dict(r=r,places=suitable,stored=stored))
    for g in groups.values():
        known=[x["r"]["cost"] for x in g["rows"] if x["r"]["cost"] is not None]
        g.update(cost=sum(known),unknown=len(g["rows"])-len(known))
    return render_template("reorder_review.html",groups=sorted(groups.values(),key=lambda g:g["supplier"].name),
        duplicates=duplicates(sid(),ids),ids=ids)


@orders.get("/orders")
@login_required
def order_list():
    """List all purchase orders."""
    orders_=list(reversed(rows(PurchaseOrder,False)))
    return render_template("orders.html",orders=orders_,suppliers={s.id:s for s in rows(Supplier,False)},stages={o.id:order_stage(o) for o in orders_})


def _delivery_date(text):
    """Optional YYYY-MM-DD from a date input."""
    text=(text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise DomainError("Enter the delivery date as YYYY-MM-DD.") from None


@orders.route("/orders/<int:ident>",methods=["GET","POST"])
@login_required
def order_detail(ident):
    """One purchase order: edit/approve/mark sent/cancel (owner) or receive all or part of the delivery (owner or staff)."""
    order=find(PurchaseOrder,ident)
    if request.method=="POST":
        action=request.form.get("action")
        try:
            if action=="receive":
                if request.form.get("confirm")!="yes":
                    raise DomainError("Confirm you checked the delivery before receiving it.")
                lines={str(i.id):(request.form.get(f"recv_{i.id}") or "0").strip() for i in order.items}
                result=execute(current_user,"order_receipt",{"order_id":ident,"lines":lines},request.form.get("token"))
                if result.get("duplicate"):
                    flash("Already received; no duplicate stock added.","success")
                elif result["complete"]:
                    flash(f"Received {result['received']} units. Order complete.","success")
                else:
                    flash(f"Received {result['received']} units. {result['remaining']} still expected: receive them later or cancel the rest.","success")
            else:
                if current_user.role!="owner":
                    abort(403)
                edits={str(i.id):{"quantity":request.form.get(f"qty_{i.id}",i.quantity),"destination_id":request.form.get(f"dest_{i.id}",i.destination_id)} for i in order.items}
                change_order(current_user,ident,action,edits if action in ("edit","approve") else None,request.form.get("override_reason",""),
                             _delivery_date(request.form.get("expected_on")) if action in ("sent","expected") else None)
                flash({"approve":"Order approved. It has not been sent: send it to the supplier yourself (PDF, CSV or email), then mark it as sent.",
                       "sent":"Marked as sent to the supplier.","expected":"Delivery date saved.",
                       "cancel":"Order cancelled." if order.status=="cancelled" else "Remaining quantity cancelled; received stock stays."}.get(action,"Order updated."),"success")
            return redirect(url_for("orders.order_detail",ident=ident))
        except (DomainError,IntegrityError,OperationalError) as exc:
            fail(exc)
    current={r["product"].id:r for r in recommendations(sid())}
    from .services.purchase_order import email_link
    from .services.orders import duplicates
    locs=[l for l in rows(Location) if l.status!="unavailable"]
    return render_template("order_detail.html",order=order,stage=order_stage(order),supplier=find(Supplier,order.supplier_id),order_email=email_link(order),
        products={p.id:p for p in rows(Product,False)},locations=locs,places={i.id:_receiving_places(find(Product,i.product_id),locs)[0] for i in order.items},
        location_map={l.id:l for l in rows(Location,False)},
        source_document=db.session.scalar(select(DocumentImport).where(DocumentImport.store_id==sid(),DocumentImport.order_id==ident)),recommendations=current,
        current_balances={i.id:quantity(sid(),i.product_id,i.destination_id) for i in order.items},token=request.form.get("token") or uuid4().hex,
        other_drafts={pid:[d for d in ids if d!=order.id] for pid,ids in duplicates(sid(),[i.product_id for i in order.items]).items()} if order.status=="draft" else {})


@orders.post("/orders/<int:ident>/check-line")
@login_required
def check_line(ident):
    """Check one line of an order during receiving."""
    order=find(PurchaseOrder,ident)
    try:
        p=resolve(sid(),request.form.get("code",""))
        if p.id not in {i.product_id for i in order.items}:
            raise DomainError("Product is not a line on this order.")
        flash(f"Matched {p.name}. Check quantity and destination, then confirm the complete order below.","success")
    except DomainError as exc:
        fail(exc)
    return redirect(url_for("orders.order_detail",ident=ident))


def csv_safe(value):
    """Prefix values that start with = + - @ so spreadsheets don't run them as formulas (CSV injection)."""
    text=str(value)
    if text.lstrip().startswith(("=","+","-","@")) or text.startswith(("\t","\r","\n")):
        return "'"+text
    return text


def csv_response(name,columns,data,notes=()):
    """Build a downloadable CSV file response. `notes` are short lines written above the header (scope, caveats)."""
    output=StringIO(newline="")
    writer=csv.writer(output)
    for note in notes:
        writer.writerow([csv_safe(note)])
    if notes:
        writer.writerow([])
    writer.writerow(columns)
    for row in data:
        writer.writerow([csv_safe(v) if isinstance(v,str) else v for v in row])
    return current_app.response_class(output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":f'attachment; filename="stocksense-{name}.csv"'})


@exports.get("/exports/<kind>.csv")
@owner_required
def export(kind):
    """Owner CSV exports: inventory, sales or reorder list."""
    if kind=="inventory":
        data=[];stock=stock_map();locs=rows(Location,False)
        for p in rows(Product,False):
            has_stock=False
            for l in locs:
                q=stock.get((p.id,l.id),0)
                if q:
                    has_stock=True
                    data.append([p.sku,p.name,p.unit,l.code,q,p.cost_cents,p.price_cents,q*p.cost_cents])
            if not has_stock:
                data.append([p.sku,p.name,p.unit,"",0,p.cost_cents,p.price_cents,0])
        return csv_response(kind,["SKU","Product","Unit","Location","Quantity","Unit cost cents","Price cents","Stock value cents"],data)
    if kind=="reorder":
        view,term,supplier=_reorder_scope()
        every=recommendations(sid())
        chosen=[r for r in every if reorder_matches(r,view,term,supplier)]
        scope=REORDER_FILTERS[view]+(f", search “{term}”" if term else "")+(f", supplier {find(Supplier,supplier).name}" if supplier else "")
        return csv_response(f"reorder-{view.replace('_','-')}",["SKU","Product","Supplier","Status","Available stock","Excluded stock","Average daily sales",
            "Sales days counted","Estimated stock cover days","Lead time days","Planning horizon days","Forecast","Reorder level (minimum target)","Target",
            "Incoming (approved, outstanding)","Formula suggestion","Pack size","Supplier minimum","Order quantity","Unit cost","Estimated cost","Reason","Warnings"],
            [[r["product"].sku,r["product"].name,r["supplier"].name,r["status_label"],r["available"],r["excluded"],round(r["average"],2),r["days"],
              round(r["cover"],1) if r["cover"] is not None else "No recent demand",r["lead"],r["horizon"],r["forecast"],r["threshold"],r["target"],r["incoming"],
              r["suggested"],r["product"].pack_size or "",r["product"].min_order_qty or "",r["order_qty"],
              f"{r['product'].cost_cents/100:.2f}" if r["product"].cost_cents else "Cost unavailable",
              f"{r['cost']/100:.2f}" if r["cost"] is not None else ("Cost unavailable" if r["order_qty"] else ""),r["reason"]," | ".join(r["flags"])] for r in chosen],
            notes=[f"StockSense reorder suggestions. Scope: {scope} ({len(chosen)} of {len(every)} active products).",
                   "Suggestions only: nothing has been ordered. Costs are estimates from saved unit costs and exclude tax and shipping."])
    if kind=="sales":
        try:
            data=report(sid(),request.args.get("start"),request.args.get("end"))
        except DomainError:
            abort(400)
        return csv_response(kind,["Start date","End date","Business timezone","Sale ID","UTC timestamp","SKU","Product","Source location ID","Units","Price snapshot cents","Revenue cents"],
            [[data["start"],data["end"],data["timezone"],s.id,s.effective_at.isoformat(),data["products"][s.product_id].sku,data["products"][s.product_id].name,s.location_id,s.quantity,s.price_cents,s.quantity*s.price_cents] for s in data["sales"]])
    abort(404)


@exports.get("/orders/<int:ident>/export.csv")
@owner_required
def order_export(ident):
    """Owner: download one purchase order as CSV. Drafts are labelled; unknown costs are flagged, not shown as $0."""
    order=find(PurchaseOrder,ident)
    supplier=find(Supplier,order.supplier_id)
    stage=order_stage(order)
    notes=[f"Purchase order #{ident:04d} for {supplier.name}. Status: {stage}."]
    if order.status=="draft":
        notes.append("DRAFT: not approved and not sent to the supplier.")
    elif order.status=="approved" and not order.sent_at:
        notes.append("Approved inside StockSense; not yet marked as sent to the supplier.")
    notes.append("Totals exclude tax and shipping. Lines without a saved unit cost say “Cost unavailable”.")
    def money_or(cents):
        return f"{cents/100:.2f}" if cents else "Cost unavailable"
    return csv_response(f"order-{ident}",["Order","Status","Supplier","SKU","Product","Destination","Quantity ordered","Received","Cancelled","Outstanding","Unit cost","Line total"],
        [[ident,stage,supplier.name,find(Product,i.product_id).sku,find(Product,i.product_id).name,find(Location,i.destination_id).code,i.quantity,
          i.received_quantity or 0,i.cancelled_quantity or 0,i.outstanding,money_or(i.cost_cents),money_or(i.quantity*i.cost_cents)] for i in order.items],notes=notes)


@exports.get("/orders/<int:ident>/purchase-order.pdf")
@owner_required
def order_pdf(ident):
    """Owner: download one purchase order as a printable PDF to send to the supplier."""
    from .services.purchase_order import pdf
    order=find(PurchaseOrder,ident)
    response=make_response(pdf(order))
    response.headers["Content-Type"]="application/pdf"
    response.headers["Content-Disposition"]=f"attachment; filename=purchase-order-{ident}.pdf"
    return response
