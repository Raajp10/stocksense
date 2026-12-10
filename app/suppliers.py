"""Suppliers pages (owner only): list first, separate Add / Edit pages, a detail page, logo, archive and restore."""
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, current_app, send_from_directory
from flask_login import login_required, current_user
from .services.access import permission_required
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError, OperationalError
from .extensions import db
from .models import Supplier, Product, PurchaseOrder
from .routes import owner_required, find, fail, sid
from .services.common import DomainError, lock_store
from .services.inventory import quantity
from .services.media import save_image, remove_image
from .services.orders import stage
from .services.suppliers import read_form, similar, save, log, archive_effect, DEFAULT_LEAD, DEFAULT_SAFETY

suppliers = Blueprint("suppliers", __name__)


@suppliers.get("/suppliers")
@permission_required("suppliers")
def list_suppliers():
    """List first: search, Active/Archived filter, one row per supplier with Open and a ⋯ menu."""
    status = "archived" if request.args.get("status") == "archived" else "active"
    term = request.args.get("q", "").strip()[:100]
    query = select(Supplier).where(Supplier.store_id == sid(), Supplier.archived.is_(status == "archived"))
    items = db.session.scalars(query.order_by(func.lower(Supplier.name))).all()
    if term:  # contact details are encrypted at rest, so they are matched after decrypting (a store has few suppliers)
        needle = term.lower()
        items = [x for x in items if any(needle in (v or "").lower() for v in (x.name, x.contact, x.email, x.phone))]
    counts = dict(db.session.execute(select(Supplier.archived, func.count()).where(Supplier.store_id == sid())
                                     .group_by(Supplier.archived)).all())
    products = dict(db.session.execute(select(Product.supplier_id, func.count()).where(
        Product.store_id == sid(), Product.archived.is_(False)).group_by(Product.supplier_id)).all())
    return render_template("suppliers.html", items=items, status=status, term=term, products=products,
                           active_count=counts.get(False, 0), archived_count=counts.get(True, 0))


def _form_page(supplier, values=None, errors=None, duplicates=None, status=200):
    """Render the supplier editor with validation feedback."""
    return render_template("supplier_form.html", supplier=supplier, values=values or {}, errors=errors or {},
                           duplicates=duplicates or [], default_lead=DEFAULT_LEAD, default_safety=DEFAULT_SAFETY), status


def _submit(supplier):
    """Shared Add/Edit POST: validate, warn about a likely duplicate name, save, log, handle the logo."""
    values, errors = read_form(request.form)
    if errors:
        return _form_page(supplier, values, errors, status=422)
    duplicates = similar(sid(), values["name"], exclude=supplier.id if supplier else None)
    if supplier and duplicates and supplier.name.strip().lower() == values["name"].strip().lower():
        duplicates = []  # editing other fields of an existing name is not a new duplicate
    if duplicates and request.form.get("confirm_duplicate") != "yes":
        return _form_page(supplier, values, duplicates=duplicates, status=409)
    key, original = None, supplier
    try:
        lock_store(current_user, True)
        if supplier:
            supplier = find(Supplier, supplier.id)
        upload = request.files.get("logo")
        if upload and upload.filename:
            key = save_image(upload)
        supplier, changed = save(current_user, supplier, values)
        old = None
        if key:
            old, supplier.logo_key = supplier.logo_key, key
            log(supplier, current_user, "Logo replaced" if old else "Logo added")
        elif request.form.get("remove_logo") == "yes" and supplier.logo_key:
            old, supplier.logo_key = supplier.logo_key, None
            log(supplier, current_user, "Logo removed")
        db.session.commit()
        remove_image(old)
        if request.endpoint == "suppliers.new":
            flash(f"Added {supplier.name}.", "success")
        else:
            flash(f"Saved changes to {supplier.name}." if changed or key or old else "No changes to save.", "success")
        return redirect(url_for("suppliers.detail", ident=supplier.id))
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
        if key:
            remove_image(key)
        return _form_page(find(Supplier, original.id) if original else None, values, status=422)


@suppliers.route("/suppliers/new", methods=["GET", "POST"])
@owner_required
def new():
    """Add supplier: empty form; only the name is required."""
    if request.method == "POST":
        return _submit(None)
    return _form_page(None)


@suppliers.route("/suppliers/<int:ident>/edit", methods=["GET", "POST"])
@owner_required
def edit(ident):
    """Edit <name>: the saved values, Save changes, Cancel back to the list."""
    supplier = find(Supplier, ident)
    if request.method == "POST":
        return _submit(supplier)
    return _form_page(supplier)


@suppliers.get("/suppliers/<int:ident>")
@permission_required("suppliers")
def detail(ident):
    """Contacts, lead time, products supplied, open and recent orders, and the activity log."""
    supplier = find(Supplier, ident)
    products = db.session.scalars(select(Product).where(Product.store_id == sid(), Product.supplier_id == ident,
                                                        Product.archived.is_(False)).order_by(Product.name)).all()
    orders = db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.store_id == sid(), PurchaseOrder.supplier_id == ident)
                                .order_by(PurchaseOrder.id.desc())).all()
    open_orders = [o for o in orders if o.status in ("draft", "approved")]
    recent = [o for o in orders if o.status not in ("draft", "approved")][:10]
    activity = []
    for entry in reversed(supplier.activity or []):
        try:
            when = datetime.fromisoformat(entry.get("at", ""))
        except ValueError:
            when = None
        activity.append(dict(entry, when=when))
    return render_template("supplier_detail.html", supplier=supplier, products=products, stock={p.id: quantity(sid(), p.id) for p in products},
                           open_orders=open_orders, recent=recent, stages={o.id: stage(o) for o in orders},
                           totals={o.id: sum(i.quantity * i.cost_cents for i in o.items) for o in orders}, activity=activity,
                           tel="".join(c for c in supplier.phone if c.isdigit() or c == "+"))


@suppliers.get("/suppliers/<int:ident>/logo")
@login_required
def logo(ident):
    """Serve the supplier's logo (signed-in users of this store; purchase orders show it too)."""
    supplier = find(Supplier, ident)
    if not supplier.logo_key:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_DIR"], supplier.logo_key, max_age=0)


@suppliers.route("/suppliers/<int:ident>/archive", methods=["GET", "POST"])
@owner_required
def archive(ident):
    """Explain what archiving does first; archive only when nothing active depends on the supplier."""
    supplier = find(Supplier, ident)
    if supplier.archived:
        return redirect(url_for("suppliers.detail", ident=ident))
    effect = archive_effect(sid(), ident)
    if request.method == "POST":
        try:
            lock_store(current_user, True)
            supplier = find(Supplier, ident)
            effect = archive_effect(sid(), ident)
            if effect["problems"]:
                raise DomainError(" ".join(effect["problems"]))
            supplier.archived = True
            log(supplier, current_user, "Archived")
            db.session.commit()
            flash(f"Archived {supplier.name}. Past purchase orders are kept; restore it any time.", "success")
            return redirect(url_for("suppliers.list_suppliers"))
        except (DomainError, IntegrityError, OperationalError) as exc:
            fail(exc)
            supplier = find(Supplier, ident)
    return render_template("supplier_archive.html", supplier=supplier, effect=effect, stages={o.id: stage(o) for o in effect["expected"]})


@suppliers.post("/suppliers/<int:ident>/restore")
@owner_required
def restore(ident):
    """Bring an archived supplier back for new products and orders."""
    try:
        lock_store(current_user, True)
        supplier = find(Supplier, ident)
        if supplier.archived:
            supplier.archived = False
            log(supplier, current_user, "Restored")
        db.session.commit()
        flash(f"Restored {supplier.name}. It can be chosen for products and orders again.", "success")
    except (DomainError, IntegrityError, OperationalError) as exc:
        fail(exc)
    return redirect(url_for("suppliers.detail", ident=ident))
