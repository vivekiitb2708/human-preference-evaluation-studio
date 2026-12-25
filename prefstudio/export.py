"""Training files with a record of where every label came from."""
import hashlib
import html
import io
import json
import zipfile
from collections import defaultdict

from . import __version__, service
from .db import log, now
from .errors import Problem

FORMATS = {
    "preference": "One row per pair: prompt, chosen, rejected. For DPO and reward models.",
    "unpaired": "Two rows per pair: prompt, completion, label true or false. For KTO.",
    "ratings": "One row per answer with its average score on each criterion.",
}


def _messages(value, role):
    return value if isinstance(value, list) else [{"role": role, "content": value}]


def _shape(value, role, style):
    if style == "chat":
        return _messages(value, role)
    if isinstance(value, list):
        raise Problem("This project has chat transcripts. Choose the chat style.")
    return value


def in_test(prompt, share):
    """Split by prompt, so the same prompt never lands in both files. Stable between exports."""
    text = json.dumps(prompt, sort_keys=True, ensure_ascii=False)
    return int(hashlib.sha256(b"split:" + text.encode()).hexdigest()[:12], 16) / 16 ** 12 < share


def build(db, user, project_id, options):
    service.need_role(user, "admin")
    project = service.get_project(db, user, project_id)
    kind, style, share = options.get("format"), options.get("style", "chat"), options.get("test_share", 0)
    if kind not in FORMATS or style not in ("chat", "text"):
        raise Problem("Choose an export format and style.")
    if type(share) not in (int, float) or not 0 <= share <= 0.5:
        raise Problem("The test share must be from 0 to 50%.")
    only_agreed = bool(options.get("only_unanimous"))
    labels = defaultdict(list)
    for r in db.execute("""SELECT l.*,m.alias FROM labels l JOIN items i ON i.id=l.item_id
            JOIN members m ON m.user_id=l.user_id AND m.project_id=i.project_id
            WHERE i.project_id=? ORDER BY m.alias""", (project_id,)):
        labels[r["item_id"]].append(r)
    decisions = {r["item_id"]: r for r in db.execute(
        "SELECT d.* FROM decisions d JOIN items i ON i.id=d.item_id WHERE i.project_id=?", (project_id,))}
    train, test, record = [], [], []
    left_out = {"unfinished": 0, "disputed": 0, "excluded": 0, "tie": 0, "not_unanimous": 0}
    for item in db.execute("SELECT * FROM items WHERE project_id=? ORDER BY id", (project_id,)):
        votes = [r["choice"] for r in labels[item["id"]] if r["choice"] != "skip"]
        reason = None
        if item["status"] == "open":
            reason = "unfinished"
        elif item["status"] == "disputed":
            reason = "disputed"
        elif item["final"] == "exclude":
            reason = "excluded"
        elif only_agreed and (len(set(votes)) != 1 or votes[0] != item["final"]):
            reason = "not_unanimous"
        elif item["final"] == "tie" and kind != "ratings":
            reason = "tie"
        prompt, a, b = (json.loads(item[k]) for k in ("prompt", "a", "b"))
        split = None
        if reason:
            left_out[reason] += 1
        else:
            split = "test" if in_test(prompt, share) else "train"
            (test if split == "test" else train).extend(
                _rows(kind, style, prompt, a, b, item["final"], labels[item["id"]]))
        decision = decisions.get(item["id"])
        record.append({
            "id": item["ref"], "split": split, "left_out": reason, "final": item["final"],
            "how": {"agreed": "reviewers", "settled": "lead"}.get(item["status"]),
            "existing_label": item["reference"],
            "reviews": [{"reviewer": r["alias"], "choice": r["choice"], "shown_first": "B" if r["swapped"] else "A",
                         "scores_a": json.loads(r["scores"])["A"], "scores_b": json.loads(r["scores"])["B"],
                         "reason": r["reason"], "guidelines_version": r["guidelines_version"],
                         "revision": r["revision"], "at": r["updated_at"]} for r in labels[item["id"]]],
            "decision": decision and {"final": decision["final"], "note": decision["note"],
                                      "lead_also_reviewed": bool(decision["own_label"]), "at": decision["decided_at"]},
            "source_columns": json.loads(item["meta"])})
    if not train and not test:
        raise Problem("No pairs are ready to export yet. Finish some reviews or settle some disagreements first.", 409)
    quality = service.quality(db, user, project_id)
    lines = lambda rows: "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    files = {"train.jsonl": lines(train), "test.jsonl": lines(test), "record.jsonl": lines(record),
             "guidelines.md": project["guidelines"] or "No guidelines were written.\n"}
    if not test:
        del files["test.jsonl"]
    made = now()
    summary = {"project": project["name"], "made_at": made, "tool": f"prefstudio {__version__}", "format": kind,
               "style": style, "test_share": share, "only_unanimous": only_agreed,
               "rows": {"train": len(train), "test": len(test)}, "left_out": left_out,
               "reviews_per_item": project["reviews_per_item"], "rule": project["rule"],
               "guidelines_version": project["guidelines_version"], "rubric": json.loads(project["rubric"]),
               "agreement": quality["agreement"]}
    files["report.html"] = report(summary, quality)
    files["README.md"] = card(summary, quality)
    summary["sha256"] = {n: hashlib.sha256(t.encode()).hexdigest() for n, t in sorted(files.items())}
    files["manifest.json"] = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, text.encode())
    log(db, user["id"], project_id, "exported", format=kind, train=len(train), test=len(test),
        train_sha256=summary["sha256"]["train.jsonl"])
    return out.getvalue()


def _rows(kind, style, prompt, a, b, final, labels):
    p, a, b = _shape(prompt, "user", style), _shape(a, "assistant", style), _shape(b, "assistant", style)
    if kind == "ratings":
        rows = []
        for side, answer in (("A", a), ("B", b)):
            scores = [s for s in (json.loads(r["scores"])[side] for r in labels) if s]
            if scores:
                rows.append({"prompt": p, "completion": answer, "reviews": len(scores),
                             "scores": {k: round(sum(s[k] for s in scores) / len(scores), 3) for k in scores[0]}})
        return rows
    chosen, rejected = (a, b) if final == "A" else (b, a)
    if kind == "preference":
        return [{"prompt": p, "chosen": chosen, "rejected": rejected}]
    return [{"prompt": p, "completion": chosen, "label": True},
            {"prompt": p, "completion": rejected, "label": False}]


def percent(x):
    return "not available" if x is None else f"{100 * x:.1f}%"


def _agreement_text(a):
    if a["alpha"] is None:
        return "Not available: too few pairs were reviewed by two people, or only one label was used."
    text = f"Krippendorff's alpha {a['alpha']:.2f}"
    if a["interval"]:
        text += f" (95% interval {a['interval'][0]:.2f} to {a['interval'][1]:.2f})"
    return text + f"; reviewers matched on {percent(a['raw'])} of {a['pairs']} comparisons over {a['items']} pairs."


NOTES = [
    "Agreement shows that reviewers were consistent. It does not show that they were right.",
    "Alpha allows for matches that happen by chance: 1 is perfect and 0 is no better than chance.",
    "Reviewers appear under random aliases. Their reasons are free text, so check record.jsonl for "
    "personal details before sharing it.",
    "Whether you may train on this data depends on the rights to the prompts and answers. This tool cannot check that.",
]


def _facts(s, q):
    out = [("Rows", f"{s['rows']['train']} train, {s['rows']['test']} test"),
           ("Reviews needed per pair", str(s["reviews_per_item"])),
           ("Counts as agreed when", "all reviewers match" if s["rule"] == "unanimous" else "more than half match"),
           ("Agreement", _agreement_text(s["agreement"])),
           ("Settled by a lead", str(q["counts"]["settled"])),
           ("Left out", ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in s["left_out"].items() if v) or "none")]
    if q["longer"]["of"]:
        out.append(("Longer answer won", f"{percent(q['longer']['wins'] / q['longer']['of'])} of {q['longer']['of']} decided pairs"))
    if q["existing"]["checked"]:
        out.append(("Existing labels changed", f"{q['existing']['changed']} of {q['existing']['checked']} checked"))
    return out


def card(s, q):
    esc = lambda t: str(t).replace("\n", " ")
    criteria = "\n".join(f"- {c['name']} ({c['weight']}%): {c['help']}" for c in s["rubric"])
    facts = "\n".join(f"- **{k}:** {esc(v)}" for k, v in _facts(s, q))
    return f"""# {esc(s['project'])}

{FORMATS[s['format']]}

{facts}

## Files

- `train.jsonl`{' and `test.jsonl`' if s['rows']['test'] else ''}: training rows. A prompt never appears in both files.
- `record.jsonl`: every review and decision behind each pair, including pairs left out.
- `report.html`: the quality report. `guidelines.md`: the current reviewer instructions (version {s['guidelines_version']}).
- `manifest.json`: settings and a SHA-256 checksum for each file.

## Scoring criteria

{criteria}

## Read this before using the data

{chr(10).join('- ' + n for n in NOTES)}
"""


def report(s, q):
    e = html.escape
    rows = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in _facts(s, q))
    people = "".join(
        f"<tr><td>{e(r['alias'])}</td><td>{r['reviews']}</td><td>{r['skips']}</td><td>{percent(r['agree'])}</td>"
        f"<td>{r['overruled']} of {r['judged']}</td><td>{e('; '.join(r['flags']) or 'None')}</td></tr>"
        for r in q["reviewers"])
    models = "".join(
        f"<tr><td>{e(m['one'])}</td><td>{m['one_wins']}</td><td>{e(m['two'])}</td><td>{m['two_wins']}</td><td>{m['ties']}</td>"
        f"<td>{percent(m['interval'][0]) + ' to ' + percent(m['interval'][1]) if m['interval'] else 'not available'}</td></tr>"
        for m in q["models"])
    models = models and f"""<h2>Model comparison</h2><table><tr><th>Model</th><th>Wins</th><th>Model</th><th>Wins</th>
<th>Ties</th><th>First model's win rate, 95% interval, ties left out</th></tr>{models}</table>"""
    notes = "".join(f"<li>{e(n)}</li>" for n in NOTES)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{e(s['project'])}: quality report</title><style>
body{{font:16px/1.5 "Gill Sans Nova","Seravek",Ubuntu,Calibri,sans-serif;color:#1c2140;max-width:860px;margin:40px auto;padding:0 20px}}
h1{{font-size:32px;line-height:1.15;margin:0 0 4px}}h2{{margin:36px 0 8px;font-size:20px}}table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;vertical-align:top;padding:8px 12px 8px 0;border-bottom:1px solid #cfd4e2}}th{{font-weight:600}}
li{{margin:6px 0}}@media print{{body{{margin:0}}}}</style>
<h1>{e(s['project'])}</h1><p>Quality report, made {e(s['made_at'][:10])}</p><table>{rows}</table>
<h2>Reviewers</h2><table><tr><th>Alias</th><th>Reviews</th><th>Skips</th><th>Matched others</th><th>Overruled</th><th>To check</th></tr>{people}</table>
{models}<h2>How to read this</h2><ul>{notes}</ul></html>
"""
