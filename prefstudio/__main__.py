"""Commands: serve, demo, backup, reset-password."""
import argparse
import getpass
import ipaddress
import os
import sys
from urllib.parse import urlsplit

from . import __version__, auth
from .db import Database, log
from .errors import Problem
from .server import App, make_server


def is_local(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(prog="prefstudio", description="Self-hosted preference labelling.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the app")
    demo = sub.add_parser("demo", help="run the app with sample data and simulated reviews")
    for p in (serve, demo):
        p.add_argument("--db", default="prefstudio.sqlite3" if p is serve else "prefstudio-demo.sqlite3")
        p.add_argument("--port", type=int, default=8010)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--public-url", default=os.environ.get("PREFSTUDIO_PUBLIC_URL"),
                       help="address people use, such as https://labels.example.com")
    serve.add_argument("--insecure-lan", action="store_true",
                       help="allow plain HTTP on a private network; passwords are then readable on that network")
    backup = sub.add_parser("backup", help="copy the database safely while the app runs")
    backup.add_argument("--db", default="prefstudio.sqlite3")
    backup.add_argument("target")
    reset = sub.add_parser("reset-password", help="set a new password from the server's command line")
    reset.add_argument("--db", default="prefstudio.sqlite3")
    reset.add_argument("email")
    args = parser.parse_args(argv)

    if args.command in ("backup", "reset-password") and not os.path.exists(args.db):
        sys.exit(f"No database at {args.db}.")
    if args.command == "backup":
        if os.path.exists(args.target):
            sys.exit(f"{args.target} already exists. Choose a new file name.")
        Database(args.db).backup(args.target)
        print(f"Saved a copy to {args.target}")
        return
    if args.command == "reset-password":
        database = Database(args.db)
        try:
            hashed = auth.hash_password(getpass.getpass("New password: "))
        except Problem as error:
            sys.exit(str(error))
        with database.write() as db:
            user = db.execute("SELECT id FROM users WHERE email=?", (args.email.lower(),)).fetchone()
            if not user:
                sys.exit("No account has that email address.")
            db.execute("UPDATE users SET password=?,active=1 WHERE id=?", (hashed, user["id"]))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
            log(db, user["id"], None, "reset_password_on_server")
        print("Password changed. Every session for this account was signed out.")
        return

    host, public, lan = getattr(args, "host", "127.0.0.1"), getattr(args, "public_url", None), \
        getattr(args, "insecure_lan", False)
    if public and (urlsplit(public).scheme not in ("http", "https") or not urlsplit(public).netloc):
        sys.exit("--public-url must look like https://labels.example.com")
    if not is_local(host) and not lan and not (public and public.startswith("https://")):
        sys.exit("Other computers could reach this address, and passwords would travel unprotected.\n"
                 "Put it behind HTTPS and pass --public-url https://..., or pass --insecure-lan if you\n"
                 "accept that risk on a private network.")
    if args.command == "demo":
        from .demo import build_demo
        build_demo(args.db)
    app = App(args.db, public, any_host=lan)
    server = make_server(app, host, args.port)
    print(f"Open {public or f'http://127.0.0.1:{args.port}'} (Ctrl+C to stop)")
    if app.setup_code:
        print(f"Setup code for the first admin account: {app.setup_code}")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
