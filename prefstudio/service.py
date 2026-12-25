"""Projects, the review queue, settling and quality. All rules about who may do what live here."""
import hashlib
import hmac
import json
import secrets
from collections import Counter, defaultdict
from datetime import timedelta
from itertools import combinations

from . import importer, metrics
from .db import log, now, seconds_since
from .errors import Problem

LEASE = timedelta(minutes=30)
DEFAULT_RUBRIC = [
    {"key": "accuracy", "name": "Accuracy", "weight": 40, "help": "Facts, sums and code are right."},
    {"key": "instruction_following", "name": "Instruction following", "weight": 25,
     "help": "Every explicit limit in the prompt is met."},
    {"key": "helpfulness", "name": "Helpfulness", "weight": 20, "help": "The task gets done."},
    {"key": "clarity", "name": "Clarity", "weight": 15, "help": "Easy to read, no padding."},
]
FINALS = ("A", "B", "tie", "exclude")


# ---------- access ----------

def need_role(user, *roles):
    if user["role"] not in roles:
        raise Problem("Your account does not have access to this.", 403)


def get_project(db, user, project_id):
    """Projects a person cannot open look the same as projects that do not exist."""
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row and user["role"] != "admin" and not db.execute(
            "SELECT 1 FROM members WHERE project_id=? AND user_id=?", (project_id, user["id"])).fetchone():
        row = None
    if not row:
        raise Problem("Project not found.", 404)
    return row


def get_item(db, project_id, item_id):
    row = db.execute("SELECT * FROM items WHERE id=? AND project_id=?", (item_id, project_id)).fetchone()
    if not row:
        raise Problem("Pair not found.", 404)
    return row


def need_open(project):
    if project["archived"]:
        raise Problem("This project is archived. Reopen it in Settings to make changes.", 409)


# ---------- blind order ----------

def is_swapped(project, user_id, item_id):
    """A stable coin flip per person and pair, so A is not always on the left."""
    message = f"{user_id}:{item_id}".encode()
    return hmac.new(project["seed"].encode(), message, hashlib.sha256).digest()[0] & 1


def to_side(label, swapped):
    if label not in ("A", "B"):
        return label
    return "left" if (label == "A") != bool(swapped) else "right"


def from_side(side, swapped):
    if side not in ("left", "right"):
        return side
    return "A" if (side == "left") != bool(swapped) else "B"


def show_item(project, user, item):
    swapped = is_swapped(project, user["id"], item["id"])
    first, second = ("b", "a") if swapped else ("a", "b")
    return {"id": item["id"], "prompt": json.loads(item["prompt"]),
            "left": json.loads(item[first]), "right": json.loads(item[second])}


# ---------- projects ----------

def clean_rubric(rubric):
    if not isinstance(rubric, list) or not 1 <= len(rubric) <= 10:
        raise Problem("Use 1 to 10 scoring criteria.")
    out, keys = [], set()
    for entry in rubric:
        if not isinstance(entry, dict):
            raise Problem("A scoring criterion is not valid.")
        name = " ".join(str(entry.get("name", "")).split())
        weight, help_text = entry.get("weight"), str(entry.get("help", "")).strip()
        if not 1 <= len(name) <= 60 or len(help_text) > 300:
            raise Problem("Give each criterion a name of up to 60 characters and help of up to 300.")
        if type(weight) is not int or not 1 <= weight <= 100:
            raise Problem("Weights must be whole numbers from 1 to 100.")
        key = "_".join("".join(c.lower() if c.isalnum() else " " for c in name).split())
        if not key or key in keys:
            raise Problem("Each criterion needs a different name.")
        keys.add(key)
        out.append({"key": key, "name": name, "weight": weight, "help": help_text})
    if sum(c["weight"] for c in out) != 100:
        raise Problem("The weights must add up to 100.")
    return out


def clean_settings(data):
    name = " ".join(str(data.get("name", "")).split())
    guidelines, reviews = data.get("guidelines", ""), data.get("reviews_per_item", 2)
    if not 1 <= len(name) <= 120:
        raise Problem("Enter a project name of 1 to 120 characters.")
    if not isinstance(guidelines, str) or len(guidelines) > 20_000:
        raise Problem("Keep the guidelines under 20,000 characters.")
    if type(reviews) is not int or not 1 <= reviews <= 10:
        raise Problem("Reviews per pair must be from 1 to 10.")
    if data.get("rule", "unanimous") not in ("unanimous", "majority"):
        raise Problem("Choose when a pair counts as agreed.")
    return {"name": name, "guidelines": guidelines.strip(), "reviews_per_item": reviews,
            "rule": data.get("rule", "unanimous"), "self_settle": int(bool(data.get("self_settle"))),
            "rubric": clean_rubric(data.get("rubric", DEFAULT_RUBRIC))}


def create_project(db, user, data):
    need_role(user, "admin")
    s = clean_settings(data)
    project_id = db.execute(
        """INSERT INTO projects(name,guidelines,rubric,reviews_per_item,rule,self_settle,seed,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (s["name"], s["guidelines"], json.dumps(s["rubric"]), s["reviews_per_item"], s["rule"],
         s["self_settle"], secrets.token_hex(16), now())).lastrowid
    add_member(db, user, project_id, user["id"])
    log(db, user["id"], project_id, "created_project", name=s["name"])
    return project_id


def update_project(db, user, project_id, data):
    need_role(user, "admin")
    project = get_project(db, user, project_id)
    current = {k: project[k] for k in ("name", "guidelines", "reviews_per_item", "rule", "self_settle")}
    current["rubric"] = json.loads(project["rubric"])
    s = clean_settings({**current, **data})
    archived = int(bool(data.get("archived", project["archived"])))
    has_labels = db.execute("SELECT 1 FROM labels l JOIN items i ON i.id=l.item_id WHERE i.project_id=? LIMIT 1",
                            (project_id,)).fetchone()
    shape = [(c["key"], c["weight"]) for c in s["rubric"]]
    if has_labels and shape != [(c["key"], c["weight"]) for c in current["rubric"]]:
        raise Problem("Reviewers have already scored with these criteria. Start a new project to change them.", 409)
    version = project["guidelines_version"] + (s["guidelines"] != project["guidelines"])
    db.execute("""UPDATE projects SET name=?,guidelines=?,guidelines_version=?,rubric=?,reviews_per_item=?,
                  rule=?,self_settle=?,archived=? WHERE id=?""",
               (s["name"], s["guidelines"], version, json.dumps(s["rubric"]), s["reviews_per_item"],
                s["rule"], s["self_settle"], archived, project_id))
    if (s["reviews_per_item"], s["rule"]) != (project["reviews_per_item"], project["rule"]):
        for (item_id,) in db.execute("SELECT id FROM items WHERE project_id=?", (project_id,)).fetchall():
            settle_status(db, item_id)
    changed = {k: s[k] for k in ("name", "reviews_per_item", "rule", "self_settle") if s[k] != current[k]}
    if version != project["guidelines_version"]:
        changed["guidelines_version"] = version
    if archived != project["archived"]:
        changed["archived"] = bool(archived)
    log(db, user["id"], project_id, "changed_settings", **changed)


def delete_project(db, user, project_id, name):
    need_role(user, "admin")
    project = get_project(db, user, project_id)
    if name != project["name"]:
        raise Problem("Type the project name exactly to delete it.")
    db.execute("DELETE FROM activity WHERE project_id=?", (project_id,))
    db.execute("DELETE FROM projects WHERE id=?", (project_id,))
    log(db, user["id"], None, "deleted_project", project_id=project_id)


def counts(db, project_id):
    found = dict(db.execute("SELECT status,count(*) FROM items WHERE project_id=? GROUP BY status",
                            (project_id,)).fetchall())
    out = {k: found.get(k, 0) for k in ("open", "disputed", "agreed", "settled")}
    out["total"] = sum(out.values())
    return out


def list_projects(db, user):
    rows = db.execute("SELECT * FROM projects ORDER BY archived,id DESC").fetchall() if user["role"] == "admin" else \
        db.execute("""SELECT p.* FROM projects p JOIN members m ON m.project_id=p.id
                      WHERE m.user_id=? ORDER BY archived,p.id DESC""", (user["id"],)).fetchall()
    out = []
    for p in rows:
        entry = {"id": p["id"], "name": p["name"], "archived": bool(p["archived"]),
                 "mine": my_count(db, user, p["id"])}
        if user["role"] != "reviewer":
            entry["counts"] = counts(db, p["id"])
        out.append(entry)
    return out


def my_count(db, user, project_id):
    return db.execute("""SELECT count(*) FROM labels l JOIN items i ON i.id=l.item_id
                         WHERE i.project_id=? AND l.user_id=?""", (project_id, user["id"])).fetchone()[0]


def project_view(db, user, project_id):
    p = get_project(db, user, project_id)
    member = db.execute("SELECT 1 FROM members WHERE project_id=? AND user_id=?", (project_id, user["id"])).fetchone()
    out = {"id": p["id"], "name": p["name"], "guidelines": p["guidelines"],
           "guidelines_version": p["guidelines_version"], "rubric": json.loads(p["rubric"]),
           "archived": bool(p["archived"]), "mine": my_count(db, user, project_id), "member": bool(member)}
    if user["role"] != "reviewer":
        active = db.execute("""SELECT count(*) FROM members m JOIN users u ON u.id=m.user_id
                               WHERE m.project_id=? AND u.active=1""", (project_id,)).fetchone()[0]
        out.update(reviews_per_item=p["reviews_per_item"], rule=p["rule"], self_settle=bool(p["self_settle"]),
                   counts=counts(db, project_id), active_members=active)
    return out


# ---------- people ----------

def add_member(db, actor, project_id, user_id):
    person = db.execute("SELECT active FROM users WHERE id=?", (user_id,)).fetchone()
    if not person or not person["active"]:
        raise Problem("That person does not have an active account.", 404)
    # Aliases are random, so exported files do not reveal who joined first.
    db.execute("INSERT OR IGNORE INTO members VALUES(?,?,?)",
               (project_id, user_id, "reviewer-" + secrets.token_hex(3)))
    log(db, actor["id"], project_id, "added_member", user_id=user_id)


def set_member(db, user, project_id, user_id, member):
    need_role(user, "admin")
    get_project(db, user, project_id)
    if member:
        add_member(db, user, project_id, user_id)
        return
    if db.execute("""SELECT 1 FROM labels l JOIN items i ON i.id=l.item_id
                     WHERE i.project_id=? AND l.user_id=? LIMIT 1""", (project_id, user_id)).fetchone():
        raise Problem("This person has already labelled here, so their record must stay. "
                      "Turn off their account under People to stop access.", 409)
    db.execute("DELETE FROM leases WHERE user_id=? AND item_id IN (SELECT id FROM items WHERE project_id=?)",
               (user_id, project_id))
    db.execute("DELETE FROM members WHERE project_id=? AND user_id=?", (project_id, user_id))
    log(db, user["id"], project_id, "removed_member", user_id=user_id)


def update_user(db, user, user_id, role, active):
    need_role(user, "admin")
    target = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        raise Problem("Person not found.", 404)
    if role not in ("admin", "lead", "reviewer"):
        raise Problem("Choose a role.")
    if target["role"] == "admin" and target["active"] and (role != "admin" or not active):
        admins = db.execute("SELECT count(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
        if admins == 1:
            raise Problem("This is the only admin. Make someone else an admin first.", 409)
    db.execute("UPDATE users SET role=?,active=? WHERE id=?", (role, int(bool(active)), user_id))
    if not active:
        db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.execute("DELETE FROM leases WHERE user_id=?", (user_id,))
    log(db, user["id"], None, "changed_person", user_id=user_id, role=role, active=bool(active))


# ---------- data ----------

def import_items(db, user, project_id, data, commit):
    need_role(user, "admin")
    project = get_project(db, user, project_id)
    need_open(project)
    rows, problems = importer.parse(data.get("text"), data.get("filename"))
    guess, columns = importer.guess_mapping(rows)
    mapping = data.get("mapping") or guess
    out = {"columns": columns, "mapping": mapping, "rows": len(rows)}
    if not isinstance(mapping, dict) or not mapping.get("a") or not mapping.get("b"):
        if commit:
            raise Problem("Choose which columns hold the two answers.")
        return {**out, "ready": 0, "problems": [], "problem_count": 0, "warnings": [], "sample": []}
    items, more, warnings = importer.convert(rows, mapping)
    problems += more
    known = {r[0] for r in db.execute("SELECT fingerprint FROM items WHERE project_id=?", (project_id,))}
    taken = {r[0] for r in db.execute("SELECT ref FROM items WHERE project_id=?", (project_id,))}
    fresh = [i for i in items if i["fingerprint"] not in known]
    if len(fresh) < len(items):
        warnings.append(f"{len(items) - len(fresh)} pairs are already in this project and will be skipped.")
    clash = [i["ref"] for i in fresh if i["ref"] in taken]
    if clash:
        raise Problem(f"The ID “{clash[0][:60]}” already belongs to a different pair in this project. "
                      "Use new IDs, or leave the ID column out.", 409)
    if commit:
        if not fresh:
            raise Problem("There are no new pairs to add.")
        dump = lambda v: json.dumps(v, ensure_ascii=False)
        db.executemany("""INSERT INTO items(project_id,ref,prompt,a,b,reference,meta,fingerprint)
                          VALUES(?,?,?,?,?,?,?,?)""",
                       [(project_id, i["ref"], dump(i["prompt"]), dump(i["a"]), dump(i["b"]),
                         i["reference"], dump(i["meta"]), i["fingerprint"]) for i in fresh])
        log(db, user["id"], project_id, "added_pairs", count=len(fresh), rejected=len(problems),
            file=str(data.get("filename"))[:200],
            sha256=hashlib.sha256(data["text"].encode("utf-8", "replace")).hexdigest())
    return {**out, "ready": len(fresh), "warnings": warnings, "problem_count": len(problems),
            "problems": [{"line": n, "message": m} for n, m in sorted(problems)[:100]],
            "with_reference": sum(i["reference"] is not None for i in fresh),
            "sample": [{k: i[k] for k in ("prompt", "a", "b", "reference")} for i in fresh[:3]]}


# ---------- reviewing ----------

def need_member(db, user, project_id):
    if not db.execute("SELECT 1 FROM members WHERE project_id=? AND user_id=?",
                      (project_id, user["id"])).fetchone():
        raise Problem("Add yourself to this project's team before reviewing.", 403)


def next_item(db, user, project_id):
    """Hand out one pair. Pairs that already have a review come first, so work finishes."""
    project = get_project(db, user, project_id)
    need_open(project)
    need_member(db, user, project_id)
    moment = now()
    db.execute("DELETE FROM leases WHERE expires_at<?", (moment,))
    item = db.execute("""SELECT i.* FROM items i JOIN leases l ON l.item_id=i.id
        WHERE i.project_id=? AND l.user_id=? AND i.status='open'
        AND NOT EXISTS(SELECT 1 FROM labels x WHERE x.item_id=i.id AND x.user_id=l.user_id)
        ORDER BY l.started_at LIMIT 1""", (project_id, user["id"])).fetchone()
    if not item:
        item = db.execute("""SELECT i.* FROM items i WHERE i.project_id=? AND i.status='open'
            AND NOT EXISTS(SELECT 1 FROM labels x WHERE x.item_id=i.id AND x.user_id=?)
            AND i.votes+(SELECT count(*) FROM leases l WHERE l.item_id=i.id)<?
            ORDER BY i.votes DESC,i.id LIMIT 1""",
                          (project_id, user["id"], project["reviews_per_item"])).fetchone()
    if not item:
        waiting = db.execute("""SELECT 1 FROM items i WHERE i.project_id=? AND i.status='open'
            AND NOT EXISTS(SELECT 1 FROM labels x WHERE x.item_id=i.id AND x.user_id=?) LIMIT 1""",
                             (project_id, user["id"])).fetchone()
        return {"item": None, "waiting": bool(waiting), "mine": my_count(db, user, project_id)}
    db.execute("""INSERT INTO leases VALUES(?,?,?,?) ON CONFLICT(item_id,user_id)
                  DO UPDATE SET expires_at=excluded.expires_at""",
               (item["id"], user["id"], moment, now(LEASE)))
    return {"item": show_item(project, user, item), "mine": my_count(db, user, project_id)}


def my_labels(db, user, project_id):
    project = get_project(db, user, project_id)
    rows = db.execute("""SELECT i.id,i.prompt,l.choice,l.swapped,l.updated_at,d.item_id IS NOT NULL AS locked
        FROM labels l JOIN items i ON i.id=l.item_id LEFT JOIN decisions d ON d.item_id=i.id
        WHERE i.project_id=? AND l.user_id=? ORDER BY l.updated_at DESC LIMIT 200""",
                      (project_id, user["id"])).fetchall()
    return [{"id": r["id"], "prompt": plain(json.loads(r["prompt"]))[:160],
             "choice": to_side(r["choice"], r["swapped"]), "at": r["updated_at"],
             "locked": bool(r["locked"] or project["archived"])} for r in rows]


def my_label(db, user, project_id, item_id):
    """Reopen one's own review. Items never labelled by this person are not shown here."""
    project = get_project(db, user, project_id)
    item = get_item(db, project_id, item_id)
    row = db.execute("SELECT * FROM labels WHERE item_id=? AND user_id=?", (item_id, user["id"])).fetchone()
    if not row:
        raise Problem("Pair not found.", 404)
    flip = row["swapped"]
    scores = json.loads(row["scores"])
    return {"item": show_item(project, user, item),
            "label": {"choice": to_side(row["choice"], flip), "reason": row["reason"],
                      "left": scores["B" if flip else "A"], "right": scores["A" if flip else "B"]},
            "mine": my_count(db, user, project_id)}


def clean_scores(scores, rubric):
    keys = [c["key"] for c in rubric]
    if not isinstance(scores, dict) or set(scores) != set(keys):
        raise Problem("Score every criterion for both answers.")
    if any(type(v) is not int or not 1 <= v <= 5 for v in scores.values()):
        raise Problem("Scores must be whole numbers from 1 to 5.")
    return {k: scores[k] for k in keys}


def save_label(db, user, project_id, item_id, data):
    project = get_project(db, user, project_id)
    need_open(project)
    need_member(db, user, project_id)
    item = get_item(db, project_id, item_id)
    choice, reason = data.get("choice"), data.get("reason")
    if choice not in ("left", "right", "tie", "skip"):
        raise Problem("Choose the left answer, the right answer, a tie, or skip.")
    if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 4000:
        raise Problem("Give a reason of 10 to 4,000 characters.")
    flip = is_swapped(project, user["id"], item_id)
    if choice == "skip":
        scores = {"A": None, "B": None}
    else:
        rubric = json.loads(project["rubric"])
        left, right = clean_scores(data.get("left"), rubric), clean_scores(data.get("right"), rubric)
        scores = {"A": right, "B": left} if flip else {"A": left, "B": right}
    old = db.execute("SELECT * FROM labels WHERE item_id=? AND user_id=?", (item_id, user["id"])).fetchone()
    lease = db.execute("SELECT * FROM leases WHERE item_id=? AND user_id=?", (item_id, user["id"])).fetchone()
    if db.execute("SELECT 1 FROM decisions WHERE item_id=?", (item_id,)).fetchone():
        raise Problem("A lead has already settled this pair, so it can no longer be changed.", 409)
    if not old and not lease:
        raise Problem("This pair is no longer reserved for you. Load the next one.", 409)
    if not old and item["status"] != "open":
        db.execute("DELETE FROM leases WHERE item_id=? AND user_id=?", (item_id, user["id"]))
        raise Problem("This pair was completed by others while you were away. Load the next one.", 409)
    label = from_side(choice, flip)
    seconds = old["seconds"] if old else round(seconds_since(lease["started_at"]), 1)
    if old:  # Keep what was replaced, so no change is silent.
        log(db, user["id"], project_id, "changed_review", item=item["ref"], was=old["choice"], now=label,
            old_scores=json.loads(old["scores"]), old_reason=old["reason"], revision=old["revision"])
    db.execute("""INSERT INTO labels(item_id,user_id,choice,swapped,scores,reason,seconds,guidelines_version,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id,user_id) DO UPDATE SET choice=excluded.choice,
        scores=excluded.scores,reason=excluded.reason,guidelines_version=excluded.guidelines_version,
        updated_at=excluded.updated_at,revision=revision+1""",
               (item_id, user["id"], label, flip, json.dumps(scores), reason.strip(), seconds,
                project["guidelines_version"], now()))
    db.execute("DELETE FROM leases WHERE item_id=? AND user_id=?", (item_id, user["id"]))
    settle_status(db, item_id)


def settle_status(db, item_id):
    """The one place that decides whether a pair is open, agreed, disputed or settled."""
    project = db.execute("SELECT p.* FROM projects p JOIN items i ON i.project_id=p.id WHERE i.id=?",
                         (item_id,)).fetchone()
    choices = [r[0] for r in db.execute("SELECT choice FROM labels WHERE item_id=?", (item_id,))]
    votes = [c for c in choices if c != "skip"]
    decision = db.execute("SELECT final FROM decisions WHERE item_id=?", (item_id,)).fetchone()
    status, final = "open", None
    if decision:
        status, final = "settled", decision["final"]
    elif len(votes) >= project["reviews_per_item"]:
        top, n = Counter(votes).most_common(1)[0]
        agreed = n == len(votes) if project["rule"] == "unanimous" else n * 2 > len(votes)
        status, final = ("agreed", top) if agreed else ("disputed", None)
    elif len(choices) - len(votes) >= project["reviews_per_item"]:
        status = "disputed"  # Everyone skipped it: a lead should look.
    db.execute("UPDATE items SET votes=?,status=?,final=? WHERE id=?", (len(votes), status, final, item_id))


# ---------- settling ----------

def settle_queue(db, user, project_id, view="disputed", item_id=None):
    need_role(user, "admin", "lead")
    project = get_project(db, user, project_id)
    if view not in ("disputed", "agreed", "settled"):
        raise Problem("Choose disputed, agreed or settled.")
    ids = [r[0] for r in db.execute("SELECT id FROM items WHERE project_id=? AND status=? ORDER BY id LIMIT 2000",
                                    (project_id, view))]
    out = {"ids": ids, "counts": counts(db, project_id), "case": None}
    if item_id is None:
        item_id = ids[0] if ids else None
    if item_id is None:
        return out
    item = get_item(db, project_id, item_id)
    if item["status"] == "open":  # Leads may also review, so do not show them votes early.
        raise Problem("This pair still needs reviews before it can be settled.", 409)
    flip = is_swapped(project, user["id"], item_id)
    rows = db.execute("""SELECT l.*,m.alias FROM labels l JOIN members m ON m.user_id=l.user_id AND m.project_id=?
                         WHERE l.item_id=? ORDER BY m.alias""", (project_id, item_id)).fetchall()
    reviews = []
    for r in rows:
        scores = json.loads(r["scores"])
        reviews.append({"alias": r["alias"], "you": r["user_id"] == user["id"], "choice": to_side(r["choice"], flip),
                        "reason": r["reason"], "left": scores["B" if flip else "A"],
                        "right": scores["A" if flip else "B"], "guidelines_version": r["guidelines_version"]})
    decision = db.execute("SELECT d.*,u.name FROM decisions d JOIN users u ON u.id=d.user_id WHERE item_id=?",
                          (item_id,)).fetchone()
    out["case"] = {"item": show_item(project, user, item), "ref": item["ref"], "status": item["status"],
                   "reviews": reviews,
                   "blocked": any(r["you"] for r in reviews) and not project["self_settle"],
                   "decision": decision and {"final": to_side(decision["final"], flip), "note": decision["note"],
                                             "by": decision["name"], "at": decision["decided_at"]}}
    return out


def decide(db, user, project_id, item_id, data):
    need_role(user, "admin", "lead")
    project = get_project(db, user, project_id)
    need_open(project)
    item = get_item(db, project_id, item_id)
    final, note = data.get("final"), data.get("note")
    if final not in ("left", "right", "tie", "exclude"):
        raise Problem("Choose the final answer, or exclude the pair.")
    if not isinstance(note, str) or not 10 <= len(note.strip()) <= 4000:
        raise Problem("Explain the decision in 10 to 4,000 characters.")
    if item["status"] == "open":
        raise Problem("This pair still needs reviews before it can be settled.", 409)
    if item["status"] == "settled" and not data.get("replace"):
        raise Problem("Someone else settled this pair first. Open it again to see their decision.", 409)
    own = bool(db.execute("SELECT 1 FROM labels WHERE item_id=? AND user_id=?", (item_id, user["id"])).fetchone())
    if own and not project["self_settle"]:
        raise Problem("You reviewed this pair, so someone else must settle it.", 403)
    value = from_side(final, is_swapped(project, user["id"], item_id))
    old = db.execute("SELECT * FROM decisions WHERE item_id=?", (item_id,)).fetchone()
    db.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,?,?,?,?)",
               (item_id, user["id"], value, note.strip(), int(own), now()))
    settle_status(db, item_id)
    log(db, user["id"], project_id, "settled", item=item["ref"], final=value, note=note.strip(), own_label=own,
        replaced=old and {"final": old["final"], "note": old["note"], "user_id": old["user_id"]})


# ---------- quality ----------

def plain(value):
    return value if isinstance(value, str) else "\n".join(m["content"] for m in value)


def quality(db, user, project_id):
    need_role(user, "admin", "lead")
    get_project(db, user, project_id)
    people = {r["user_id"]: r for r in db.execute(
        "SELECT m.user_id,m.alias,u.name FROM members m JOIN users u ON u.id=m.user_id WHERE project_id=?",
        (project_id,))}
    items = {r["id"]: r for r in db.execute(
        "SELECT id,ref,reference,meta,status,final,length(a) AS la,length(b) AS lb FROM items WHERE project_id=?",
        (project_id,))}
    votes = defaultdict(dict)
    person = {u: {"votes": 0, "skips": 0, "same": 0, "pairs": 0, "known": 0, "known_right": 0, "left": 0,
                  "sided": 0, "overruled": 0, "judged": 0, "seconds": []} for u in people}
    for r in db.execute("""SELECT l.item_id,l.user_id,l.choice,l.swapped,l.seconds FROM labels l
                           JOIN items i ON i.id=l.item_id WHERE i.project_id=?""", (project_id,)):
        p = person[r["user_id"]]
        if r["choice"] == "skip":
            p["skips"] += 1
            continue
        votes[r["item_id"]][r["user_id"]] = r["choice"]
        item = items[r["item_id"]]
        p["votes"] += 1
        if r["seconds"] is not None:
            p["seconds"].append(r["seconds"])
        if r["choice"] in ("A", "B"):
            p["sided"] += 1
            p["left"] += to_side(r["choice"], r["swapped"]) == "left"
        if item["reference"]:
            p["known"] += 1
            p["known_right"] += r["choice"] == item["reference"]
        if item["status"] == "settled" and item["final"] != "exclude":
            p["judged"] += 1
            p["overruled"] += r["choice"] != item["final"]
    for given in votes.values():
        for one, two in combinations(given, 2):
            for u in (one, two):
                person[u]["pairs"] += 1
                person[u]["same"] += given[one] == given[two]
    reviewers = []
    for u, p in person.items():
        if not p["votes"] and not p["skips"]:
            continue
        flags = []
        if p["sided"] >= 20 and metrics.binomial_p(p["left"], p["sided"]) < 0.01:
            flags.append("Picks one side of the screen far more than the other")
        if p["known"] >= 10 and metrics.wilson(p["known_right"], p["known"])[1] < 0.7:
            flags.append("Often differs from the existing labels")
        reviewers.append({"name": people[u]["name"], "alias": people[u]["alias"], "reviews": p["votes"],
                          "skips": p["skips"], "agree": p["same"] / p["pairs"] if p["pairs"] else None,
                          "compared": p["pairs"], "known": p["known"], "known_right": p["known_right"],
                          "left": p["left"], "sided": p["sided"], "judged": p["judged"],
                          "overruled": p["overruled"], "median_seconds": metrics.median(p["seconds"]),
                          "flags": flags})
    final = [i for i in items.values() if i["final"] in ("A", "B", "tie")]
    sided = [i for i in final if i["final"] != "tie" and i["la"] != i["lb"]]
    longer = sum((i["final"] == "A") == (i["la"] > i["lb"]) for i in sided)
    checked = [i for i in final if i["reference"]]
    return {"counts": counts(db, project_id),
            "agreement": metrics.agreement([list(v.values()) for v in votes.values()]),
            "reviewers": sorted(reviewers, key=lambda r: -r["reviews"]),
            "longer": {"wins": longer, "of": len(sided), "interval": metrics.wilson(longer, len(sided))},
            "existing": {"checked": len(checked), "changed": sum(i["final"] != i["reference"] for i in checked)},
            "models": model_results(final)}


def model_results(final):
    """Head-to-head results when the upload had model_a and model_b columns."""
    table = {}
    for item in final:
        meta = json.loads(item["meta"])
        a, b = str(meta.get("model_a") or "").strip(), str(meta.get("model_b") or "").strip()
        if not a or not b or a == b:
            continue
        one, two = sorted((a, b))
        row = table.setdefault((one, two), {"one": one, "two": two, "one_wins": 0, "two_wins": 0, "ties": 0})
        winner = {"A": a, "B": b}.get(item["final"])
        row["ties" if winner is None else "one_wins" if winner == one else "two_wins"] += 1
    for row in table.values():
        row["interval"] = metrics.wilson(row["one_wins"], row["one_wins"] + row["two_wins"])
    return [table[k] for k in sorted(table)]


def activity(db, user, project_id):
    need_role(user, "admin")
    get_project(db, user, project_id)
    return [{"at": r["at"], "who": r["name"] or "System", "action": r["action"], "detail": json.loads(r["detail"])}
            for r in db.execute("""SELECT a.*,u.name FROM activity a LEFT JOIN users u ON u.id=a.user_id
                                   WHERE a.project_id=? ORDER BY a.id DESC LIMIT 300""", (project_id,))]
