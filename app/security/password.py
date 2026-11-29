"""密码哈希：单用户单密码。

数据库里只存 argon2 哈希，不存明文。忘记密码用环境变量或 CLI 重置。
"""

import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()

MIN_LENGTH = 8


class WeakPassword(Exception):
    pass


def hash_password(raw):
    if len(raw or "") < MIN_LENGTH:
        raise WeakPassword("密码至少 %d 位" % MIN_LENGTH)
    return _hasher.hash(raw)


def verify_password(raw, hashed):
    if not raw or not hashed:
        return False
    try:
        _hasher.verify(hashed, raw)
        return True
    except (VerifyMismatchError, VerificationError, InvalidHash, TypeError):
        return False


def needs_rehash(hashed):
    try:
        return _hasher.check_needs_rehash(hashed)
    except (InvalidHash, TypeError):
        return False


def generate_password(length=12):
    """随机初始密码：去掉容易看错的 0/O/1/l/I。"""
    alphabet = "".join(
        c for c in (string.ascii_letters + string.digits) if c not in "0O1lI")
    return "".join(secrets.choice(alphabet) for _ in range(length))
