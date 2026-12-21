"""A password-protected TT Payroll file. No database dump or executable content."""
import base64
import hashlib
import hmac
import json
import os
import zlib

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from odoo import _
from odoo.exceptions import UserError

MAGIC = b'TTPAY\x01'
LIMIT = 64 * 1024 * 1024


def _cipher(password, salt):
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def pack(payload, password, origin):
    if len(password or '') < 12:
        raise UserError(_('Choose a backup password of at least 12 characters.'))
    data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    if len(data) > LIMIT:
        raise UserError(_('This payroll exceeds the 64 MiB file-content limit.'))
    salt = os.urandom(16)
    compressed = zlib.compress(data)
    signature = hmac.digest(origin.encode(), compressed, hashlib.sha256)
    return MAGIC + salt + _cipher(password, salt).encrypt(signature + compressed)


def unpack(file, password, origin):
    if not password or len(file) > 2 * LIMIT or not file.startswith(MAGIC):
        raise UserError(_('Choose a TT Payroll .ttpay file and enter its backup password.'))
    offset = len(MAGIC)
    try:
        data = _cipher(password, file[offset:offset + 16]).decrypt(file[offset + 16:])
    except (InvalidToken, ValueError):
        raise UserError(_('The backup password is incorrect or the file is damaged.')) from None
    signature, compressed = data[:32], data[32:]
    if not hmac.compare_digest(signature, hmac.digest(origin.encode(), compressed, hashlib.sha256)):
        raise UserError(_('This backup belongs to another Odoo database. Open the original database or its migrated copy.'))
    reader = zlib.decompressobj()
    try:
        raw = reader.decompress(compressed, LIMIT + 1)
        if not reader.eof or reader.unused_data or len(raw) > LIMIT:
            raise ValueError()
        return json.loads(raw)
    except (ValueError, zlib.error):
        raise UserError(_('The payroll backup contents could not be read.')) from None
