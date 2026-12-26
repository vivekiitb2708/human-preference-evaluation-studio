"""Passwords, sessions, invitations and sign-in limits. Standard library only."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from datetime import timedelta

from .db import log, now
from .errors import Problem

ROLES = ("admin", "lead", "reviewer")
SESSION = timedelta(hours=12)
N, R, P = 2 ** 15, 8, 1
_hash_slots = threading.Semaphore(4)  # Each hash uses 32 MB; bound the total.


def _scrypt(password, salt, n=N, r=R, p=P):
    with _hash_slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p,
                              maxmem=128 * n * r * 2, dklen=32)


def hash_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 200:
        raise Problem("Use a password of 12 to 200 characters.")
    if len(set(password)) < 5:
        raise Problem("Use a less repetitive password.")
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt)
    return f"scrypt${N}${R}${P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def check_password(password, stored):
    _, n, r, p, salt, digest = stored.split("$")
    actual = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(digest))


_DUMMY = "scrypt$%d$%d$%d$%s$%s" % (N, R, P, base64.b64encode(b"0" * 16).decode(),
                                   base64.b64encode(b"0" * 32).decode())


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def clean_email(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    if len(value) > 254 or not re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+", value):
        raise Problem("Enter a valid email address.")
    return value


def clean_name(value):
    value = " ".join(value.split()) if isinstance(value, str) else ""
    if not 1 <= len(value) <= 80:
        raise Problem("Enter a name of 1 to 80 characters.")
    return value


class Limiter:
    """Failed sign-ins in a sliding window, held in memory."""

    def __init__(self, limit=8, window=900):
        self.limit, self.window = limit, window
        self.failures, self.lock = {}, threading.Lock()

    def check(self, *keys):
        cutoff = time.monotonic() - self.window
        with self.lock:
            for key, times in list(self.failures.items()):
                recent = [t for t in times if t > cutoff]
                if recent:
                    self.failures[key] = recent
                else:
                    del self.failures[key]
            if any(len(self.failures.get(k, ())) >= self.limit for k in keys):
                raise Problem("Too many failed attempts. Try again in 15 minutes.", 429)

    def fail(self, *keys):
        with self.lock:
            for key in keys:
                self.failures.setdefault(key, []).append(time.monotonic())

    def clear(self, *keys):
        with self.lock:
            for key in keys:
                self.failures.pop(key, None)


def create_user(db, email, name, role, password_hash):
    if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        raise Problem("That email address already has an account.", 409)
    return db.execute("INSERT INTO users(email,name,role,password,created_at) VALUES(?,?,?,?,?)",
                      (email, name, role, password_hash, now())).lastrowid


def start_session(db, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at<?", (now(),))
    db.execute("INSERT INTO sessions VALUES(?,?,?)", (token_hash(token), user_id, now(SESSION)))
    return token


def session_user(db, token):
    if not token:
        return None
    return db.execute("""SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
        WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
                      (token_hash(token), now())).fetchone()


def verify_login(database, email, password):
    with database.read() as db:
        user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    # Hash even for an unknown address, so timing does not reveal who has an account.
    good = check_password(password if isinstance(password, str) else "",
                          user["password"] if user else _DUMMY)
    return user if user and good and user["active"] else None


def create_invite(db, actor_id, kind, email, role=None, project_ids=()):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM invites WHERE expires_at<? OR (email=? AND kind=?)", (now(), email, kind))
    life = timedelta(days=7) if kind == "join" else timedelta(hours=24)
    db.execute("INSERT INTO invites VALUES(?,?,?,?,?,?,?)",
               (token_hash(token), kind, email, role, json.dumps(list(project_ids)), now(life), now()))
    log(db, actor_id, None, "invited" if kind == "join" else "made_reset_link", email=email, role=role)
    return token


def find_invite(db, token):
    row = db.execute("SELECT * FROM invites WHERE token_hash=? AND expires_at>?",
                     (token_hash(token if isinstance(token, str) else ""), now())).fetchone()
    if not row:
        raise Problem("This link has expired or was already used. Ask your admin for a new one.", 404)
    return row
