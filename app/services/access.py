"""What each staff member may see and do, set by the owner on Settings → Staff permissions.

Owners can do everything. Every staff member can always find products, scan, record sales and stock used,
receive and move stock, refill shelves and count stock. Beyond that, the owner turns on only what each person needs.
Money a person may not see is shown as "Hidden" everywhere (pages, Ask StockSense, CSV downloads).
"""
from functools import wraps
from flask import abort, redirect, request, url_for
from flask_login import current_user

# key: (label, what it allows, on for new staff)
PERMISSIONS = {
    "see_prices": ("Selling prices", "See selling prices on products, labels, scans and sales (needed to charge customers).", True),
    "see_money": ("Costs, revenue and totals", "See unit costs, revenue, profit, order and stock values. When off these show as “Hidden”.", False),
    "sales": ("Sales history", "Open Sales history and download its CSV. Amounts follow the two money settings above.", False),
    "import_sales": ("Import till reports", "Upload the till's sales export and record it.", False),
    "refunds": ("Record refunds", "Give money back for a recorded sale and put returned items back in stock.", False),
    "purchasing": ("Reorder assistant and purchase orders", "See what to reorder and work on purchase orders (approving stays with owners).", True),
    "receive": ("Receive deliveries", "Upload bills and receive deliveries into stock.", True),
    "suppliers": ("Supplier contacts", "See suppliers' email, phone, address and notes.", False),
    "ask": ("Ask StockSense", "Ask questions about the store. Answers leave out anything this person can't see.", False),
}
DEFAULTS = frozenset(k for k, (_, _, on) in PERMISSIONS.items() if on)
OWNER_ONLY = ("Approve purchase orders and stock-count corrections, change products, prices, suppliers, "
              "locations and team accounts, and see store settings.")


def granted(user):
    """The set of permission keys this person has."""
    if not user or not getattr(user, "is_authenticated", False):
        return frozenset()
    if user.role == "owner":
        return frozenset(PERMISSIONS)
    saved = user.permissions
    return frozenset(k for k in saved if k in PERMISSIONS) if isinstance(saved, list) else DEFAULTS


def can(user, key):
    """Check whether the actor may perform this protected action."""
    if key not in PERMISSIONS:
        raise KeyError(key)
    return key in granted(user)


def clean(values):
    """Permission keys from a submitted form (unknown keys ignored), in a stable order."""
    return [k for k in PERMISSIONS if k in set(values)]


def permission_required(key):
    """Route decorator: signed in, and an owner or a staff member with `key`. Others get a 403 page saying who to ask."""
    def decorator(view):
        """Wrap a route with the requested permission check."""
        @wraps(view)
        def wrapped(*args, **kwargs):
            """Reject a request when its actor lacks the required permission."""
            if not current_user.is_authenticated:
                return redirect(url_for("auth.login_view", next=request.full_path))
            if not can(current_user, key):
                abort(403, description=f"Your account doesn't include “{PERMISSIONS[key][0]}”. Ask the store owner to turn it on in Staff permissions.")
            return view(*args, **kwargs)
        return wrapped
    return decorator


def hide_money(user):
    """Suppress cost and revenue values for users without access."""
    return not can(user, "see_money")
