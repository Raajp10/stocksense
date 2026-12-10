"""StockSense application factory.

create_app() builds the Flask app: reads settings from environment variables
(.env), connects the database, turns on login/CSRF/migrations, registers every
blueprint (page group) and adds security headers to every response.
Run with:  uv run flask --app app run --port 5050
"""
import os
import secrets
from pathlib import Path
import sqlite3
from flask import Flask, render_template
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from .extensions import db, login, csrf, migrate


@event.listens_for(Engine, "connect")
def sqlite_constraints(connection, _):
    """Turn on foreign keys and a 15 s lock wait for every SQLite connection (PostgreSQL ignores this)."""
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=15000")


def create_app(config=None):
    """Create and configure the Flask application.

    `config` lets tests override settings (e.g. a temporary database).
    Production (APP_ENV=production) refuses to start without a strong SECRET_KEY;
    locally a random key is generated once and saved in instance/session-secret.
    """
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    # Read settings from environment variables (.env). Production must set a strong SECRET_KEY.
    production = os.getenv("APP_ENV") == "production"
    secret = os.getenv("SECRET_KEY")
    if production and (not secret or len(secret) < 32 or secret.startswith("replace-")):
        raise RuntimeError("Production requires a random SECRET_KEY of at least 32 characters")
    if not secret:
        secret_path = Path(app.instance_path) / "session-secret"
        if not secret_path.exists():
            secret_path.write_text(secrets.token_hex(32))
            secret_path.chmod(0o600)
        secret = secret_path.read_text().strip()
    # Default: local SQLite file in instance/. Render/Heroku style postgres:// URLs are converted for psycopg.
    url = os.getenv("DATABASE_URL", "sqlite:///stocksense.db")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+psycopg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    app.config.update(SECRET_KEY=secret, SQLALCHEMY_DATABASE_URI=url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False, MAX_CONTENT_LENGTH=12*1024*1024,
        UPLOAD_DIR=os.getenv("UPLOAD_DIR", str(Path(app.instance_path)/"uploads")),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=production, WTF_CSRF_TIME_LIMIT=3600,
        ASK_PROVIDER=os.getenv('ASK_PROVIDER','builtin'),
        ASK_OLLAMA_MODEL=os.getenv('ASK_OLLAMA_MODEL','llama3.2:latest'),
        ASK_GEMINI_MODEL=os.getenv('ASK_GEMINI_MODEL','gemini-3.5-flash-lite'),
        GEMINI_API_KEY=os.getenv('GEMINI_API_KEY',''),ASK_TIMEOUT=30,
        ASK_GEMINI_ANSWER=os.getenv('ASK_GEMINI_ANSWER','on'),  # Gemini writes answers from retrieved store figures
        BILL_OCR_ENGINE=os.getenv('BILL_OCR_ENGINE','auto'),
        BILL_GEMINI=os.getenv('BILL_GEMINI','off'),BILL_GEMINI_MODEL=os.getenv('BILL_GEMINI_MODEL','gemini-3.5-flash-lite'))
    if config:
        app.config.update(config)
    if not app.config.get("DATA_ENCRYPTION_KEYS"):
        from .crypto import load_keys  # supplier contacts and bill text are encrypted at rest (see app/crypto.py)
        app.config["DATA_ENCRYPTION_KEYS"] = load_keys(app.instance_path, production)
    Path(app.config["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)
    # Attach extensions to this app.
    db.init_app(app)
    login.init_app(app)
    csrf.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    login.login_view = "auth.login_view"
    from .models import User

    @login.user_loader
    def load_user(uid):
        """Flask-Login callback: load the signed-in user from the session id; disabled users are logged out."""
        user = db.session.get(User, int(uid))
        return user if user and user.active else None

    # Register page groups (blueprints): each is a set of related URLs.
    from .routes import auth, catalog, inventory, orders, dashboard, exports
    for blueprint in (auth, catalog, inventory, orders, dashboard, exports):
        app.register_blueprint(blueprint)
    from .documents import imports
    from .reviews import reviews
    app.register_blueprint(imports)
    app.register_blueprint(reviews)
    from .assistant import assistant
    app.register_blueprint(assistant)
    from .catalog_import import catalog_import
    app.register_blueprint(catalog_import)
    from .sales_import import sales_import
    app.register_blueprint(sales_import)
    from .scan_update import scanner
    app.register_blueprint(scanner)
    from .suppliers import suppliers
    app.register_blueprint(suppliers)
    from .purchasing import purchasing
    app.register_blueprint(purchasing)
    from .team import team
    app.register_blueprint(team)
    from .permissions import access
    app.register_blueprint(access)
    from .cli import register_commands
    register_commands(app)

    @app.get("/health")
    def health():
        """GET /health - simple uptime check that also proves the database answers."""
        db.session.execute(text("SELECT 1"))
        return {"status": "ok", "application": "StockSense"}

    @app.context_processor
    def nav_counts():
        """Sidebar badge: products at or below their reorder level (one grouped query per page)."""
        from flask_login import current_user
        if not getattr(current_user, 'is_authenticated', False):
            return {}
        from sqlalchemy import select, func
        from .models import Product, StockBalance
        stock = select(StockBalance.product_id, func.sum(StockBalance.quantity).label('qty')).where(
            StockBalance.store_id == current_user.store_id).group_by(StockBalance.product_id).subquery()
        count = db.session.scalar(select(func.count()).select_from(Product).outerjoin(stock, stock.c.product_id == Product.id).where(
            Product.store_id == current_user.store_id, Product.archived.is_(False),
            func.coalesce(stock.c.qty, 0) <= Product.reorder_level))
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from .models import Store
        store = db.session.get(Store, current_user.store_id)
        today = datetime.now(ZoneInfo(store.timezone))
        return {'low_stock_count': count or 0, 'store_name': store.name,
                'today_label': today.strftime('%A, %B ') + str(today.day)}

    @app.template_filter("localtime")
    def localtime(value, zone="America/Chicago"):
        """Jinja filter: stored UTC time -> store-local 'Nov 29, 9:05 PM'."""
        from datetime import timezone as tz
        from zoneinfo import ZoneInfo
        local = value.replace(tzinfo=tz.utc).astimezone(ZoneInfo(zone))
        return local.strftime('%b %d, ') + local.strftime('%I:%M %p').lstrip('0')

    @app.template_filter("units")
    def units_filter(count, unit):
        """Jinja filter: {{ 97|units('carton') }} -> '97 cartons', {{ 1|units('box') }} -> '1 box'."""
        from .services.common import units
        return units(count, unit)

    @app.template_filter("plural_unit")
    def plural_unit_filter(unit, count):
        """Jinja filter: unit word only, agreeing with the count ({{ 'carton'|plural_unit(97) }} -> 'cartons')."""
        from .services.common import plural_unit
        return plural_unit(unit, count)

    def dollars(cents):
        """Format a cent amount for display in the template."""
        sign, cents = ("−", -cents) if cents < 0 else ("", cents)
        return f"{sign}${cents // 100:,}.{cents % 100:02d}"

    @app.template_filter("money")
    def money(cents):
        """Jinja filter: integer cents -> '$1,234.56' (money is stored as whole cents).

        Costs, revenue and totals: staff without "Costs, revenue and totals" see 'Hidden' (services/access.py)."""
        from flask_login import current_user
        from .services.access import can
        if getattr(current_user, "is_authenticated", False) and not can(current_user, "see_money"):
            return "Hidden"
        return dollars(cents)

    @app.template_filter("price")
    def price(cents):
        """Jinja filter for a selling price: shown to staff with "Selling prices", otherwise 'Hidden'."""
        from flask_login import current_user
        from .services.access import can
        if getattr(current_user, "is_authenticated", False) and not can(current_user, "see_prices"):
            return "Hidden"
        return dollars(cents)

    @app.context_processor
    def access_helpers():
        """`can('sales')` in templates: what the signed-in person may see (owners: everything)."""
        from flask_login import current_user
        from .services.access import can
        return {"can": lambda key: can(current_user, key)}

    from .services.common import DomainError

    @app.errorhandler(DomainError)
    def domain_error(error):
        """Show a friendly 400 page when a business rule (DomainError) is broken."""
        from werkzeug.exceptions import BadRequest
        return render_template("error.html", error=BadRequest(str(error))), 400

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def error_page(error):
        """Render the shared error page for 400/403/404/413 errors."""
        return render_template("error.html", error=error), error.code

    @app.after_request
    def headers(response):
        """Add browser security headers (CSP, no framing, camera only for this site) and disable HTML caching."""
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=()"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response
    return app
