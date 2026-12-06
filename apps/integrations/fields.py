"""
Encrypted model field for integration credentials.

Values are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) using
settings.FIELD_ENCRYPTION_KEY before they reach the database, and decrypted
transparently when loaded, so the rest of the code keeps reading and writing
plain strings.

Stored values carry a ``fernet:`` prefix. Anything without it is treated as
legacy plaintext and returned as-is, so rows written before encryption was
introduced keep working until they are next saved (migration 0015 re-saves
them all).
"""
import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

PREFIX = 'fernet:'


@lru_cache(maxsize=None)
def _fernet_for(key, secret_key, debug):
    if key:
        try:
            return Fernet(key.encode() if isinstance(key, str) else key)
        except (ValueError, TypeError) as exc:
            raise ImproperlyConfigured(
                'FIELD_ENCRYPTION_KEY is not a valid Fernet key (32 url-safe base64-encoded bytes).'
            ) from exc
    if not debug:
        raise ImproperlyConfigured(
            'FIELD_ENCRYPTION_KEY must be set when DEBUG is off; it encrypts stored integration credentials.'
        )
    # Development fallback only: derive a key from SECRET_KEY.
    derived = base64.urlsafe_b64encode(hashlib.sha256(f'field-encryption:{secret_key}'.encode()).digest())
    return Fernet(derived)


def get_fernet():
    return _fernet_for(
        getattr(settings, 'FIELD_ENCRYPTION_KEY', ''),
        settings.SECRET_KEY,
        settings.DEBUG,
    )


def encrypt_value(value):
    if value is None or value == '' or str(value).startswith(PREFIX):
        return value
    token = get_fernet().encrypt(str(value).encode('utf-8')).decode('ascii')
    return PREFIX + token


def decrypt_value(value):
    if not value or not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    try:
        return get_fernet().decrypt(value[len(PREFIX):].encode('ascii')).decode('utf-8')
    except InvalidToken as exc:
        raise ImproperlyConfigured(
            'Could not decrypt a stored integration credential. FIELD_ENCRYPTION_KEY '
            'has changed since it was saved; restore the old key or re-enter the credential.'
        ) from exc


class EncryptedTextField(models.TextField):
    """TextField whose contents are encrypted at rest. Not usable in lookups."""

    def from_db_value(self, value, expression, connection):
        return decrypt_value(value)

    def to_python(self, value):
        return decrypt_value(super().to_python(value))

    def get_prep_value(self, value):
        return encrypt_value(super().get_prep_value(value))
