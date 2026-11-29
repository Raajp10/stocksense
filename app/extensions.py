"""Shared Flask extension objects, created once and attached in create_app().

db = SQLAlchemy ORM, login = Flask-Login sessions, csrf = form tokens,
migrate = Alembic database migrations (flask db upgrade).
"""
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from flask_migrate import Migrate

db = SQLAlchemy()
login = LoginManager()
csrf = CSRFProtect()
migrate = Migrate()
