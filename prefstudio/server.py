"""HTTP layer: routing, cookies, request limits and security headers."""
import json
import re
import secrets
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import auth, export, service
from .db import Database, log
from .errors import Problem

STATIC = Path(__file__).parent / "static"
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/icon.svg": ("icon.svg", "image/svg+xml"),
         "/style.css": ("style.css", "text/css")}
COOKIE = "prefstudio_session"
SMALL, LARGE = 200_000, 40_000_000
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Download:
    def __init__(self, body, name):
        self.body, self.name = body, name


class App:
    def __init__(self, path, public_url=None, any_host=False):
        self.db = Database(path)
        self.public = urlsplit(public_url) if public_url else None
        self.any_host = any_host
        self.limiter = auth.Limiter()
        self.wide_limiter = auth.Limiter(limit=100)
        self.setup_code = None
        with self.db.read() as db:
            if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                self.setup_code = secrets.token_urlsafe(9)

    @property
    def secure(self):
        return bool(self.public and self.public.scheme == "https")

    def host_allowed(self, host):
        """Refuse unknown host names, which stops DNS-rebinding pages from reaching a local server."""
        if self.any_host:
            return True
        if self.public and host.lower() == self.public.netloc.lower():
            return True
        return re.fullmatch(r"(localhost|127\.0\.0\.1|\[::1\])(:\d+)?", host.lower()) is not None


ROUTES = []


def route(method, pattern, public=False, limit=SMALL):
    def register(function):
        ROUTES.append((method, re.compile(pattern), function, public, limit))
        return function
    return register


# Public handlers get (request); the others get (request, user, *ids).

@route("GET", r"/healthz", public=True)
def health(rq):
    return {"ok": True}


@route("GET", r"/api/me", public=True)
def me(rq):
    user = rq.user()
    return {"setup": rq.app.setup_code is not None, "user": user and person(user)}


def person(u):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"]}


@route("POST", r"/api/setup", public=True)
def setup(rq):
    app, data = rq.app, rq.data
    rq.guard("setup")
    if not app.setup_code or not secrets.compare_digest(str(data.get("code", "")).encode(), app.setup_code.encode()):
        app.limiter.fail("setup")
        raise Problem("That setup code is not right. It is printed where the server was started.", 403)
    email, name = auth.clean_email(data.get("email")), auth.clean_name(data.get("name"))
    hashed = auth.hash_password(data.get("password"))
    with app.db.write() as db:
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise Problem("Setup is already complete. Sign in instead.", 409)
        user_id = auth.create_user(db, email, name, "admin", hashed)
        log(db, user_id, None, "set_up")
        rq.sign_in(db, user_id)
    app.setup_code = None
    return {"ok": True}


@route("POST", r"/api/login", public=True)
def login(rq):
    email = str(rq.data.get("email", "")).strip().lower()[:254]
    ip = rq.client_address[0]
    keys = (f"{ip}|{email}",)
    rq.app.wide_limiter.check(f"email|{email}", f"ip|{ip}")
    rq.app.limiter.check(*keys)
    password = rq.data.get("password")
    user = auth.verify_login(rq.app.db, email, password if isinstance(password, str) and len(password) <= 200 else "")
    if not user:
        rq.app.limiter.fail(*keys)
        rq.app.wide_limiter.fail(f"email|{email}", f"ip|{ip}")
        raise Problem("The email or password is not right.", 401)
    rq.app.limiter.clear(*keys)
    with rq.app.db.write() as db:
        rq.sign_in(db, user["id"])
        log(db, user["id"], None, "signed_in")
    return {"ok": True}


@route("POST", r"/api/logout", public=True)
def logout(rq):
    token = rq.token()
    if token:
        with rq.app.db.write() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (auth.token_hash(token),))
    rq.set_cookie("", 0)
    return {"ok": True}


@route("POST", r"/api/link", public=True)
def look_at_link(rq):
    rq.guard("link|" + rq.client_address[0], fail=False)
    with rq.app.db.read() as db:
        row = auth.find_invite(db, rq.data.get("token"))
        return {"kind": row["kind"], "email": row["email"]}


@route("POST", r"/api/link/use", public=True)
def use_link(rq):
    token = rq.data.get("token")
    with rq.app.db.read() as db:
        kind = auth.find_invite(db, token)["kind"]
    name = auth.clean_name(rq.data.get("name")) if kind == "join" else None
    hashed = auth.hash_password(rq.data.get("password"))
    with rq.app.db.write() as db:
        row = auth.find_invite(db, token)  # Check again under the lock: a link works once.
        db.execute("DELETE FROM invites WHERE token_hash=?", (row["token_hash"],))
        if kind == "join":
            user_id = auth.create_user(db, row["email"], name, row["role"], hashed)
            for project_id in json.loads(row["project_ids"]):
                if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                    service.add_member(db, {"id": user_id}, project_id, user_id)
            log(db, user_id, None, "joined")
        else:
            user = db.execute("SELECT * FROM users WHERE email=? AND active=1", (row["email"],)).fetchone()
            if not user:
                raise Problem("This account is turned off.", 403)
            user_id = user["id"]
            db.execute("UPDATE users SET password=? WHERE id=?", (hashed, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            log(db, user_id, None, "reset_password")
        rq.sign_in(db, user_id)
    return {"ok": True}


@route("POST", r"/api/password")
def change_password(rq, user):
    key = f"password|{user['id']}"
    rq.app.limiter.check(key)
    if not auth.check_password(str(rq.data.get("current", ""))[:200], user["password"]):
        rq.app.limiter.fail(key)
        raise Problem("Your current password is not right.", 403)
    hashed = auth.hash_password(rq.data.get("new"))
    with rq.app.db.write() as db:
        db.execute("UPDATE users SET password=? WHERE id=?", (hashed, user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        rq.sign_in(db, user["id"])
        log(db, user["id"], None, "changed_password")
    return {"ok": True}


# People

@route("GET", r"/api/people")
def people(rq, user):
    service.need_role(user, "admin")
    with rq.app.db.read() as db:
        return {"people": [{**person(u), "active": bool(u["active"])} for u in
                           db.execute("SELECT * FROM users ORDER BY active DESC,name")],
                "invites": [dict(r) for r in db.execute(
                    "SELECT email,role,expires_at FROM invites WHERE kind='join' AND expires_at>? ORDER BY created_at",
                    (service.now(),))]}


@route("POST", r"/api/invites")
def invite(rq, user):
    service.need_role(user, "admin")
    email, role = auth.clean_email(rq.data.get("email")), rq.data.get("role")
    projects = rq.data.get("project_ids", [])
    if role not in auth.ROLES:
        raise Problem("Choose a role.")
    if not isinstance(projects, list) or any(type(p) is not int for p in projects):
        raise Problem("Choose projects from the list.")
    with rq.app.db.write() as db:
        if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise Problem("That person already has an account.", 409)
        for project_id in projects:
            service.get_project(db, user, project_id)
        return {"token": auth.create_invite(db, user["id"], "join", email, role, projects)}


@route("POST", r"/api/people/(\d+)")
def change_person(rq, user, user_id):
    with rq.app.db.write() as db:
        service.update_user(db, user, user_id, rq.data.get("role"), rq.data.get("active"))
    return {"ok": True}


@route("POST", r"/api/people/(\d+)/reset")
def reset_link(rq, user, user_id):
    service.need_role(user, "admin")
    with rq.app.db.write() as db:
        target = db.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if not target:
            raise Problem("Person not found.", 404)
        return {"token": auth.create_invite(db, user["id"], "reset", target["email"])}


# Projects

@route("GET", r"/api/projects")
def projects(rq, user):
    with rq.app.db.read() as db:
        return {"projects": service.list_projects(db, user), "rubric": service.DEFAULT_RUBRIC}


@route("POST", r"/api/projects")
def new_project(rq, user):
    with rq.app.db.write() as db:
        return {"id": service.create_project(db, user, rq.data)}


@route("GET", r"/api/projects/(\d+)")
def project(rq, user, pid):
    with rq.app.db.read() as db:
        return service.project_view(db, user, pid)


@route("POST", r"/api/projects/(\d+)")
def change_project(rq, user, pid):
    with rq.app.db.write() as db:
        service.update_project(db, user, pid, rq.data)
    return {"ok": True}


@route("POST", r"/api/projects/(\d+)/delete")
def remove_project(rq, user, pid):
    with rq.app.db.write() as db:
        service.delete_project(db, user, pid, rq.data.get("name"))
    return {"ok": True}


@route("GET", r"/api/projects/(\d+)/team")
def team(rq, user, pid):
    service.need_role(user, "admin")
    with rq.app.db.read() as db:
        service.get_project(db, user, pid)
        return {"people": [{**person(u), "member": bool(u["alias"]), "alias": u["alias"]} for u in db.execute(
            """SELECT u.*,m.alias FROM users u LEFT JOIN members m ON m.user_id=u.id AND m.project_id=?
               WHERE u.active=1 ORDER BY m.alias IS NULL,u.name""", (pid,))]}


@route("POST", r"/api/projects/(\d+)/team")
def change_team(rq, user, pid):
    if type(rq.data.get("user_id")) is not int:
        raise Problem("Choose a person.")
    with rq.app.db.write() as db:
        service.set_member(db, user, pid, rq.data["user_id"], bool(rq.data.get("member")))
    return {"ok": True}


@route("POST", r"/api/projects/(\d+)/preview", limit=LARGE)
def preview(rq, user, pid):
    with rq.app.db.read() as db:
        return service.import_items(db, user, pid, rq.data, commit=False)


@route("POST", r"/api/projects/(\d+)/import", limit=LARGE)
def do_import(rq, user, pid):
    with rq.app.db.write() as db:
        return service.import_items(db, user, pid, rq.data, commit=True)


@route("GET", r"/api/sample")
def sample(rq, user):
    return {"filename": "sample.jsonl", "text": (STATIC / "sample.jsonl").read_text(encoding="utf-8")}


@route("POST", r"/api/projects/(\d+)/next")
def next_item(rq, user, pid):
    with rq.app.db.write() as db:
        return service.next_item(db, user, pid)


@route("GET", r"/api/projects/(\d+)/mine")
def mine(rq, user, pid):
    with rq.app.db.read() as db:
        return {"reviews": service.my_labels(db, user, pid)}


@route("GET", r"/api/projects/(\d+)/items/(\d+)/mine")
def mine_one(rq, user, pid, item):
    with rq.app.db.read() as db:
        return service.my_label(db, user, pid, item)


@route("POST", r"/api/projects/(\d+)/items/(\d+)/review")
def review(rq, user, pid, item):
    with rq.app.db.write() as db:
        service.save_label(db, user, pid, item, rq.data)
    return {"ok": True}


@route("GET", r"/api/projects/(\d+)/settle/(disputed|agreed|settled)")
def settle_list(rq, user, pid, view):
    with rq.app.db.read() as db:
        return service.settle_queue(db, user, pid, view)


@route("GET", r"/api/projects/(\d+)/settle/(disputed|agreed|settled)/(\d+)")
def settle_one(rq, user, pid, view, item):
    with rq.app.db.read() as db:
        return service.settle_queue(db, user, pid, view, item)


@route("POST", r"/api/projects/(\d+)/items/(\d+)/settle")
def settle(rq, user, pid, item):
    with rq.app.db.write() as db:
        service.decide(db, user, pid, item, rq.data)
    return {"ok": True}


@route("GET", r"/api/projects/(\d+)/quality")
def quality(rq, user, pid):
    with rq.app.db.read() as db:
        return service.quality(db, user, pid)


@route("GET", r"/api/projects/(\d+)/activity")
def activity(rq, user, pid):
    with rq.app.db.read() as db:
        return {"activity": service.activity(db, user, pid)}


@route("POST", r"/api/projects/(\d+)/export")
def do_export(rq, user, pid):
    with rq.app.db.write() as db:
        return Download(export.build(db, user, pid, rq.data), f"project-{pid}-{rq.data.get('format')}.zip")


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "prefstudio"
        sys_version = ""
        timeout = 60

        def log_message(self, *args):
            pass

        def token(self):
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE:
                    return value
            return None

        def user(self):
            with app.db.read() as db:
                return auth.session_user(db, self.token())

        def guard(self, key, fail=True):
            app.limiter.check(key) if fail else app.wide_limiter.check(key)
            if not fail:
                app.wide_limiter.fail(key)

        def set_cookie(self, value, age):
            self.cookie = (f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
                           + ("; Secure" if app.secure else ""))

        def sign_in(self, db, user_id):
            self.set_cookie(auth.start_session(db, user_id), int(auth.SESSION.total_seconds()))

        def reply(self, status, body, kind="application/json", name=None):
            self.send_response(status)
            self.send_header("Content-Type", kind + ("" if name else "; charset=utf-8"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            if app.secure:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            if name:
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            if self.cookie:
                self.send_header("Set-Cookie", self.cookie)
            self.end_headers()
            self.wfile.write(body)

        def read_json(self, limit):
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise Problem("Send JSON.", 415)
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != self.headers.get("Host", "").lower():
                raise Problem("This request came from another site.", 403)
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise Problem("Content-Length is required.", 411)
            if not 0 < size <= limit:
                raise Problem("That is too large to send. Split the file and try again.", 413)
            try:
                data = json.loads(self.rfile.read(size).decode("utf-8"))
            except (ValueError, RecursionError):
                raise Problem("The request is not valid JSON.")
            if not isinstance(data, dict):
                raise Problem("The request must be a JSON object.")
            return data

        def handle_request(self, method):
            self.app, self.data, self.cookie = app, {}, None
            try:
                if not app.host_allowed(self.headers.get("Host", "")):
                    raise Problem("Unknown host name. Start the server with --public-url set to this address.", 421)
                path = urlsplit(self.path).path
                if method == "GET" and path in FILES:
                    name, kind = FILES[path]
                    return self.reply(200, (STATIC / name).read_bytes(), kind)
                for verb, pattern, function, public, limit in ROUTES:
                    match = pattern.fullmatch(path)
                    if verb != method or not match:
                        continue
                    ids = [int(g) if g.isdigit() else g for g in match.groups()]
                    if any(isinstance(i, int) and i >= 2 ** 63 for i in ids):
                        break
                    user = None if public else self.user()  # Check who it is before reading a large body.
                    if not public and not user:
                        raise Problem("Sign in to continue.", 401)
                    if method == "POST":
                        self.data = self.read_json(limit)
                    result = function(self) if public else function(self, user, *ids)
                    if isinstance(result, Download):
                        return self.reply(200, result.body, "application/zip", result.name)
                    return self.reply(200, json.dumps(result, ensure_ascii=False).encode())
                raise Problem("Not found.", 404)
            except Problem as error:
                self.reply(error.status, json.dumps({"error": str(error)}).encode())
            except UnicodeEncodeError:
                self.reply(400, b'{"error":"The text has broken Unicode characters."}')
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception:
                traceback.print_exc(file=sys.stderr)
                self.reply(500, b'{"error":"Something failed on the server. The details are in its log."}')

        def do_GET(self):
            self.handle_request("GET")

        def do_POST(self):
            self.handle_request("POST")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def make_server(app, host="127.0.0.1", port=8010):
    return Server((host, port), handler(app))
