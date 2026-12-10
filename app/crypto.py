"""Encryption at rest for sensitive text columns (supplier contact details, uploaded bill text).

Values are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) before they reach the database and decrypted when
read, so a copied database file or backup does not reveal them without the key. Keys:

- DATA_ENCRYPTION_KEY in the environment: one or more Fernet keys separated by commas. The first encrypts new
  values; every key can decrypt (so a key can be rotated: put the new key first, run `flask encrypt-data`).
- Locally, without that variable, a key is generated once in instance/data-encryption.key (mode 600).
  Back it up with the database: without the key the encrypted columns cannot be read.
- Production (APP_ENV=production) refuses to start without DATA_ENCRYPTION_KEY, because a generated file can be
  lost on redeploy.

Encrypted values start with "enc1:". Older plain values are still read, and `flask encrypt-data` (also run by the
migration) encrypts them. Encrypted columns cannot be searched in SQL, so callers filter them in Python.
"""
import os
from pathlib import Path
from cryptography.fernet import Fernet, MultiFernet, InvalidToken
from flask import current_app, has_app_context
from sqlalchemy.types import Text, TypeDecorator

PREFIX = "enc1:"


def load_keys(instance_path, production):
    """Fernet keys from DATA_ENCRYPTION_KEY, or a locally generated key file."""
    raw = os.getenv("DATA_ENCRYPTION_KEY", "").strip()
    if raw:
        keys = [k.strip() for k in raw.split(",") if k.strip()]
    elif production:
        raise RuntimeError("Production requires DATA_ENCRYPTION_KEY (generate one with: "
                           "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\")")
    else:
        path = Path(instance_path) / "data-encryption.key"
        if not path.exists():
            path.write_text(Fernet.generate_key().decode())
            path.chmod(0o600)
        keys = [path.read_text().strip()]
    for key in keys:
        Fernet(key)  # fail fast on a malformed key
    return keys


def _cipher():
    """Build the configured encryption cipher for protected data."""
    if not has_app_context():
        raise RuntimeError("Encrypted columns need the Flask app context (its DATA_ENCRYPTION_KEYS).")
    return MultiFernet([Fernet(k) for k in current_app.config["DATA_ENCRYPTION_KEYS"]])


def encrypt(value):
    """Encrypt a value before it is stored."""
    if value is None or value == "" or str(value).startswith(PREFIX):
        return value
    return PREFIX + _cipher().encrypt(str(value).encode()).decode()


def decrypt(value):
    """Decrypt a protected value after it is read."""
    if not value or not str(value).startswith(PREFIX):
        return value  # empty, or a value saved before encryption was turned on
    try:
        return _cipher().decrypt(value[len(PREFIX):].encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Encrypted data could not be read: DATA_ENCRYPTION_KEY does not match the key it was saved with.") from exc


def is_encrypted(value):
    """Identify values already stored in encrypted form."""
    return bool(value) and str(value).startswith(PREFIX)


class Encrypted(TypeDecorator):
    """A text column stored encrypted. Empty strings stay empty (nothing to hide, and NOT NULL defaults keep working)."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        """Encrypt a value while binding it to the database."""
        return encrypt(value)

    def process_result_value(self, value, dialect):
        """Decrypt a protected value returned by the database."""
        return decrypt(value)


# (table, columns) encrypted at rest; used by the migration and `flask encrypt-data`.
ENCRYPTED_COLUMNS = (("supplier", ("contact", "email", "phone", "address", "notes")),
                     ("document_import", ("source_text",)))


def encrypt_existing(connection):
    """Encrypt plain values left from before encryption, and re-encrypt with the newest key. Returns values changed."""
    from sqlalchemy import text
    cipher = _cipher()
    changed = 0
    for table, columns in ENCRYPTED_COLUMNS:
        for row in connection.execute(text(f"SELECT id, {', '.join(columns)} FROM {table}")).mappings():
            updates = {}
            for column in columns:
                value = row[column]
                if not value:
                    continue
                plain = cipher.decrypt(value[len(PREFIX):].encode()).decode() if is_encrypted(value) else value
                fresh = PREFIX + cipher.encrypt(plain.encode()).decode()
                updates[column] = fresh
            if updates:
                connection.execute(text(f"UPDATE {table} SET {', '.join(f'{c} = :{c}' for c in updates)} WHERE id = :id"),
                                   dict(updates, id=row["id"]))
                changed += len(updates)
    return changed
