"""SQLite schema and connections. One short-lived connection per request."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE users(
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','lead','reviewer')),
  password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL);
CREATE TABLE invites(
  token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('join','reset')),
  email TEXT NOT NULL, role TEXT, project_ids TEXT NOT NULL DEFAULT '[]',
  expires_at TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE projects(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, guidelines TEXT NOT NULL DEFAULT '',
  guidelines_version INTEGER NOT NULL DEFAULT 1, rubric TEXT NOT NULL,
  reviews_per_item INTEGER NOT NULL, rule TEXT NOT NULL CHECK(rule IN ('unanimous','majority')),
  self_settle INTEGER NOT NULL DEFAULT 0, seed TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE members(
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  alias TEXT NOT NULL, PRIMARY KEY(project_id,user_id), UNIQUE(project_id,alias));
CREATE TABLE items(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  ref TEXT NOT NULL, prompt TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL,
  reference TEXT CHECK(reference IN ('A','B','tie')), meta TEXT NOT NULL DEFAULT '{}',
  fingerprint TEXT NOT NULL, votes INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','disputed','agreed','settled')),
  final TEXT CHECK(final IN ('A','B','tie','exclude')),
  UNIQUE(project_id,fingerprint), UNIQUE(project_id,ref));
CREATE INDEX items_queue ON items(project_id,status,votes DESC,id);
CREATE TABLE leases(
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  started_at TEXT NOT NULL, expires_at TEXT NOT NULL, PRIMARY KEY(item_id,user_id));
CREATE TABLE labels(
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id),
  choice TEXT NOT NULL CHECK(choice IN ('A','B','tie','skip')),
  swapped INTEGER NOT NULL, scores TEXT NOT NULL, reason TEXT NOT NULL,
  seconds REAL, guidelines_version INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL, PRIMARY KEY(item_id,user_id));
CREATE TABLE decisions(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), final TEXT NOT NULL, note TEXT NOT NULL,
  own_label INTEGER NOT NULL DEFAULT 0, decided_at TEXT NOT NULL);
CREATE TABLE activity(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, user_id INTEGER, project_id INTEGER,
  action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}');
CREATE INDEX activity_project ON activity(project_id,id DESC);
"""


def now(delta=None):
    """UTC timestamps in one fixed-width format, so string comparison is time comparison."""
    moment = datetime.now(timezone.utc) + (delta or timedelta())
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def seconds_since(stamp):
    then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - then).total_seconds())


class Database:
    def __init__(self, path):
        self.path = str(path)
        db = self._open()
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                    raise SystemExit("That database belongs to another program (or to the practice "
                                     "app). Choose a new file with --db.")
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise SystemExit(f"Database version {version} needs a different release of this app.")
            db.execute("COMMIT")
        finally:
            db.close()

    def _open(self):
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def read(self):
        db = self._open()
        try:
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self):
        """Take the write lock first, so check-then-act steps cannot race."""
        db = self._open()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def backup(self, target):
        source, copy = self._open(), sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
            source.close()


def log(db, user_id, project_id, action, /, **detail):
    db.execute("INSERT INTO activity(at,user_id,project_id,action,detail) VALUES(?,?,?,?,?)",
               (now(), user_id, project_id, action, json.dumps(detail, ensure_ascii=False)))
