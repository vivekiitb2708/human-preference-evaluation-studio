"""Demo database. Every review here is simulated by a fixed random seed; none is a human judgment."""
import os
import random
import secrets
import sys

from . import auth, service
from .db import Database
from .server import STATIC

PEOPLE = [("admin@demo.example", "Asha (demo admin)", "admin"), ("lead@demo.example", "Mateo (demo lead)", "lead"),
          ("one@demo.example", "Lena (demo reviewer)", "reviewer"), ("two@demo.example", "Kofi (demo reviewer)", "reviewer"),
          ("three@demo.example", "Yuki (demo reviewer)", "reviewer")]
SKILL = {"one@demo.example": 0.92, "two@demo.example": 0.85, "three@demo.example": 0.68}


def build_demo(path):
    if os.path.exists(path):
        sys.exit(f"{path} already exists. Delete it or choose another file with --db.")
    database, password = Database(path), secrets.token_urlsafe(12)
    hashed, rng = auth.hash_password(password), random.Random(7)
    text = (STATIC / "sample.jsonl").read_text(encoding="utf-8")
    with database.write() as db:
        for email, name, role in PEOPLE:
            auth.create_user(db, email, name, role, hashed)
        users = {u["email"]: u for u in db.execute("SELECT * FROM users").fetchall()}
        admin = users["admin@demo.example"]
        pid = service.create_project(db, admin, {
            "name": "Support assistant (demo, simulated reviews)", "reviews_per_item": 2, "rule": "unanimous",
            "guidelines": "Choose the answer you would send to a customer today.\n\n"
                          "Being right matters most. A friendly answer with a wrong fact loses.\n"
                          "Do not reward length. If both would do the job equally well, choose a tie."})
        for user in users.values():
            if user["id"] != admin["id"]:
                service.add_member(db, admin, pid, user["id"])
        service.import_items(db, admin, pid, {"filename": "sample.jsonl", "text": text}, commit=True)
        reviewers = [users[e] for e in SKILL]
        for turn in range(28):
            user = reviewers[turn % 3]
            item = service.next_item(db, user, pid)["item"]
            if not item:
                continue
            row = db.execute("SELECT * FROM items WHERE id=?", (item["id"],)).fetchone()
            good = row["reference"]
            pick = good if rng.random() < SKILL[user["email"]] else rng.choice(["A", "B", "tie"])
            side = service.to_side(pick, service.is_swapped(service.get_project(db, user, pid), user["id"], item["id"]))
            keys = [c["key"] for c in service.DEFAULT_RUBRIC]
            high, low = {k: rng.choice([4, 5]) for k in keys}, {k: rng.choice([2, 3]) for k in keys}
            left, right = (high, high) if side == "tie" else (high, low) if side == "left" else (low, high)
            service.save_label(db, user, pid, item["id"], {
                "choice": side, "left": left, "right": right,
                "reason": "Simulated review for the demo, not a human judgment."})
    print("Demo data is ready. All reviews in it are simulated.")
    print("Accounts: " + ", ".join(e for e, _, _ in PEOPLE))
    print(f"Password for all of them: {password}")
