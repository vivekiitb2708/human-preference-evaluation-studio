"""Team app: import, blinding, assignment, settling, metrics, export, access rules and HTTP."""
import hashlib
import http.client
import io
import json
import random
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from prefstudio import auth, export, importer, metrics, service
from prefstudio.db import Database
from prefstudio.errors import Problem
from prefstudio.server import App, make_server

KEYS = [c["key"] for c in service.DEFAULT_RUBRIC]
HIGH, LOW = {k: 5 for k in KEYS}, {k: 1 for k in KEYS}
REASON = "This one answers the question."


def rows(n):
    return "\n".join(json.dumps({"id": f"p{i}", "prompt": f"Question {i}?", "response_a": f"good {i}",
                                 "response_b": f"bad answer {i}", "label": "A", "secret_note": "hidden",
                                 "model_a": "new", "model_b": "old"}) for i in range(n))


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "t.sqlite3")
        with self.db.write() as db:
            for email, role in (("admin", "admin"), ("lead", "lead"), ("r1", "reviewer"), ("r2", "reviewer"), ("r3", "reviewer")):
                auth.create_user(db, email, email, role, "unused")
            self.users = {u["email"]: u for u in db.execute("SELECT * FROM users").fetchall()}

    def project(self, n=4, **settings):
        with self.db.write() as db:
            pid = service.create_project(db, self.users["admin"], {"name": "Test", **settings})
            for name in ("lead", "r1", "r2", "r3"):
                service.add_member(db, self.users["admin"], pid, self.users[name]["id"])
            if n:
                service.import_items(db, self.users["admin"], pid, {"filename": "x.jsonl", "text": rows(n)}, True)
        return pid

    def next(self, name, pid):
        with self.db.write() as db:
            return service.next_item(db, self.users[name], pid)["item"]

    def vote(self, name, pid, item, label, reason=REASON):
        """label is the stored A/B label; this turns it into the side this person sees."""
        with self.db.write() as db:
            project = service.get_project(db, self.users[name], pid)
            side = service.to_side(label, service.is_swapped(project, self.users[name]["id"], item))
            data = {"choice": side, "reason": reason}
            if side != "skip":
                data.update(left=HIGH if side == "left" else LOW, right=HIGH if side == "right" else LOW)
            service.save_label(db, self.users[name], pid, item, data)

    def decide(self, name, pid, item, label, **extra):
        with self.db.write() as db:
            project = service.get_project(db, self.users[name], pid)
            final = service.to_side(label, service.is_swapped(project, self.users[name]["id"], item))
            service.decide(db, self.users[name], pid, item, {"final": final, "note": "Checked against policy.", **extra})

    def status(self, item):
        with self.db.read() as db:
            return tuple(db.execute("SELECT status,final FROM items WHERE id=?", (item,)).fetchone())

    def export(self, pid, **options):
        with self.db.write() as db:
            blob = export.build(db, self.users["admin"], pid, {"format": "preference", **options})
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            return {n: z.read(n).decode() for n in z.namelist()}

    def assertProblem(self, status, function, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, str(caught.exception))


class ImportTests(unittest.TestCase):
    def convert(self, text, name, **change):
        found, problems = importer.parse(text, name)
        mapping, _ = importer.guess_mapping(found)
        items, more, warnings = importer.convert(found, {**mapping, **change})
        return items, problems + more, warnings

    def test_csv_quotes_newlines_and_bom(self):
        items, problems, _ = self.convert('\ufeffprompt,response_a,response_b\r\n"Say ""hi"", then\nstop",a,b\r\n', "X.CSV")
        self.assertEqual((items[0]["prompt"], problems), ('Say "hi", then\nstop', []))

    def test_bad_rows_are_reported_with_line_numbers(self):
        text = '{"prompt":"p","a":"x","b":"y"}\nnot json\n{"prompt":"p","a":"x","b":"x"}\n{"prompt":"","a":"x","b":"y"}\n5\n{"prompt":"p","a":"y","b":"x"}'
        items, problems, _ = self.convert(text, "x.jsonl")
        self.assertEqual(len(items), 1)
        self.assertEqual(sorted(n for n, _ in problems), [2, 3, 4, 5, 6])

    def test_uneven_csv_row_is_not_shifted(self):
        items, problems, _ = self.convert("prompt,a,b\np,x\np,x,y,z\np,x,y\n", "x.csv")
        self.assertEqual((len(items), len(problems)), (1, 2))

    def test_chosen_rejected_sets_hidden_reference(self):
        items, _, _ = self.convert('[{"prompt":"p","chosen":"x","rejected":"y"}]', "x.json")
        self.assertEqual((items[0]["a"], items[0]["reference"]), ("x", "A"))

    def test_shared_prompt_is_split_from_messages(self):
        q = {"role": "user", "content": "Hi"}
        row = {"chosen": [q, {"role": "assistant", "content": "Hello"}], "rejected": [q, {"role": "assistant", "content": "No"}]}
        items, _, _ = self.convert(json.dumps([row]), "x.json")
        self.assertEqual((items[0]["prompt"], items[0]["a"][0]["content"]), ([q], "Hello"))

    def test_shared_prompt_is_split_from_transcripts(self):
        head = "\n\nHuman: Hi\n\nAssistant: Hello\n\nHuman: More?\n\nAssistant:"
        items, _, _ = self.convert(json.dumps([{"chosen": head + " Yes.", "rejected": head + " No."}]), "x.json")
        self.assertEqual((items[0]["prompt"], items[0]["a"], items[0]["b"]), (head, " Yes.", " No."))

    def test_unshared_prompt_is_a_problem_not_a_guess(self):
        items, problems, _ = self.convert('[{"chosen":"x","rejected":"y"}]', "x.json")
        self.assertEqual((len(items), len(problems)), (0, 1))

    def test_mixed_naming_is_not_guessed(self):
        mapping, _ = importer.guess_mapping([(1, {"prompt": "p", "response_a": "x", "rejected": "y"})])
        self.assertIsNone(mapping["a"])

    def test_numeric_labels_are_ignored_with_a_warning(self):
        items, _, warnings = self.convert('[{"prompt":"p","a":"x","b":"y","label":1}]', "x.json")
        self.assertIsNone(items[0]["reference"])
        self.assertIn("left out", warnings[0])

    def test_rejects_unsupported_input(self):
        for text, name in (("", "x.csv"), ("x", "x.xlsx"), ("{", "x.json"), ('{"a":1}', "x.json"), ("a,a\n1,2\n", "x.csv"), ("[" * 100000, "x.json")):
            with self.subTest(name=name, text=text[:5]), self.assertRaises(Problem):
                importer.parse(text, name)

    def test_broken_unicode_and_tool_calls_are_problems(self):
        for row in ('{"prompt":"\\ud800","a":"x","b":"y"}', '{"prompt":"p","a":[{"role":"assistant","content":"x","tool_calls":[]}],"b":"y"}'):
            items, problems, _ = self.convert(row, "x.jsonl")
            self.assertEqual((len(items), len(problems)), (0, 1))


class ReviewTests(Case):
    def test_sides_round_trip_and_both_orders_occur(self):
        project = {"seed": "s"}
        flips = [service.is_swapped(project, 1, i) for i in range(1000)]
        self.assertTrue(430 < sum(flips) < 570)
        for flip in (0, 1):
            for label in ("A", "B", "tie", "skip"):
                self.assertEqual(service.from_side(service.to_side(label, flip), flip), label)

    def test_reviewer_payload_is_blind(self):
        pid = self.project(3)
        with self.db.write() as db:
            seen = json.dumps(service.next_item(db, self.users["r1"], pid)) + json.dumps(service.project_view(db, self.users["r1"], pid))
        for word in ("reference", "secret_note", "hidden", "model", '"new"', "swapped", '"p0"', "counts"):
            self.assertNotIn(word, seen)

    def test_left_text_matches_stored_label(self):
        pid = self.project(12, reviews_per_item=1)
        for _ in range(12):
            item = self.next("r1", pid)
            good_side = "left" if item["left"].startswith("good") else "right"
            with self.db.write() as db:
                service.save_label(db, self.users["r1"], pid, item["id"], {"choice": good_side, "reason": REASON,
                                   "left": HIGH if good_side == "left" else LOW, "right": HIGH if good_side == "right" else LOW})
            self.assertEqual(self.status(item["id"]), ("agreed", "A"))
        with self.db.read() as db:
            for (scores,) in db.execute("SELECT scores FROM labels"):
                self.assertEqual(json.loads(scores), {"A": HIGH, "B": LOW})

    def test_never_more_reviewers_than_needed(self):
        pid = self.project(1)
        self.assertTrue(self.next("r1", pid) and self.next("r2", pid))
        self.assertIsNone(self.next("r3", pid))

    def test_same_person_keeps_the_same_pair(self):
        pid = self.project(5)
        self.assertEqual(self.next("r1", pid)["id"], self.next("r1", pid)["id"])

    def test_expired_reservation_is_released(self):
        pid = self.project(1, reviews_per_item=1)
        self.next("r1", pid)
        with self.db.write() as db:
            db.execute("UPDATE leases SET expires_at='2000'")
        item = self.next("r2", pid)
        self.assertIsNotNone(item)
        self.assertProblem(409, self.vote, "r1", pid, item["id"], "A")

    def test_unreserved_pair_cannot_be_labelled(self):
        pid = self.project(1)
        self.assertProblem(409, self.vote, "r1", pid, 1, "A")

    def test_bad_reviews_are_refused(self):
        pid = self.project(1)
        item = self.next("r1", pid)["id"]
        good = {"choice": "left", "reason": REASON, "left": HIGH, "right": LOW}
        for change in ({"choice": "A"}, {"reason": "short"}, {"left": {}}, {"left": {**HIGH, "accuracy": True}}, {"right": {**LOW, "clarity": 6}}, {"right": None}):
            with self.subTest(change=change), self.db.write() as db:
                self.assertProblem(400, service.save_label, db, self.users["r1"], pid, item, {**good, **change})

    def test_change_keeps_history(self):
        pid = self.project(1)
        item = self.next("r1", pid)["id"]
        self.vote("r1", pid, item, "A")
        self.vote("r1", pid, item, "B", "I read the prompt again.")
        with self.db.read() as db:
            self.assertEqual(db.execute("SELECT choice,revision FROM labels").fetchone()[:], ("B", 2))
            old = json.loads(db.execute("SELECT detail FROM activity WHERE action='changed_review'").fetchone()[0])
        self.assertEqual((old["was"], old["old_reason"]), ("A", REASON))

    def test_parallel_reviewers_never_overfill(self):
        pid = self.project(30)

        def work(name):
            while item := self.next(name, pid):
                self.vote(name, pid, item["id"], "A")
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(work, ("r1", "r2", "r3")))
        # A reviewer can stop early while others hold the last pairs, so finish off once more.
        for name in ("r1", "r2", "r3"):
            work(name)
        with self.db.read() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT count(*) FROM labels GROUP BY item_id")}, {2})
            self.assertEqual(service.counts(db, pid)["agreed"], 30)


class SettleTests(Case):
    def disputed(self, **settings):
        pid = self.project(1, **settings)
        item = self.next("r1", pid)["id"]
        self.next("r2", pid)
        self.vote("r1", pid, item, "A")
        self.vote("r2", pid, item, "B")
        return pid, item

    def test_dispute_then_settle(self):
        pid, item = self.disputed()
        self.assertEqual(self.status(item), ("disputed", None))
        self.decide("lead", pid, item, "B")
        self.assertEqual(self.status(item), ("settled", "B"))
        self.assertProblem(409, self.vote, "r1", pid, item, "B")

    def test_two_leads_cannot_silently_overwrite(self):
        pid, item = self.disputed()
        self.decide("lead", pid, item, "A")
        self.assertProblem(409, self.decide, "admin", pid, item, "B")
        self.decide("admin", pid, item, "B", replace=True)
        self.assertEqual(self.status(item), ("settled", "B"))

    def test_majority_rule_and_change_of_rule(self):
        pid = self.project(1, reviews_per_item=3)
        for name in ("r1", "r2", "r3"):
            self.next(name, pid)
        for name, label in (("r1", "A"), ("r2", "A"), ("r3", "B")):
            self.vote(name, pid, 1, label)
        self.assertEqual(self.status(1), ("disputed", None))
        with self.db.write() as db:
            service.update_project(db, self.users["admin"], pid, {"rule": "majority"})
        self.assertEqual(self.status(1), ("agreed", "A"))

    def test_two_two_split_is_not_a_majority(self):
        self.assertEqual(self.status(self.disputed(rule="majority")[1])[0], "disputed")

    def test_skipped_by_everyone_reaches_a_lead(self):
        pid = self.project(1)
        for name in ("r1", "r2"):
            self.next(name, pid)
            self.vote(name, pid, 1, "skip")
        self.assertEqual(self.status(1)[0], "disputed")

    def test_lead_cannot_settle_own_review_unless_allowed(self):
        pid = self.project(1)
        self.next("lead", pid), self.next("r1", pid)
        self.vote("lead", pid, 1, "A"), self.vote("r1", pid, 1, "B")
        self.assertProblem(403, self.decide, "lead", pid, 1, "A")
        with self.db.write() as db:
            service.update_project(db, self.users["admin"], pid, {"self_settle": True})
        self.decide("lead", pid, 1, "A")
        self.assertTrue(json.loads(self.export(pid)["record.jsonl"])["decision"]["lead_also_reviewed"])

    def test_open_pair_hides_votes_from_leads(self):
        pid = self.project(1)
        self.next("r1", pid)
        self.vote("r1", pid, 1, "A")
        with self.db.read() as db:
            self.assertProblem(409, service.settle_queue, db, self.users["lead"], pid, "disputed", 1)
        self.assertProblem(409, self.decide, "lead", pid, 1, "A")

    def test_lead_sees_votes_in_their_own_order(self):
        pid, item = self.disputed()
        with self.db.read() as db:
            case = service.settle_queue(db, self.users["lead"], pid)["case"]
        good = "left" if case["item"]["left"].startswith("good") else "right"
        by_choice = {r["choice"]: r for r in case["reviews"]}
        self.assertEqual(by_choice[good][good], HIGH)
        self.assertEqual(set(by_choice), {"left", "right"})


class AccessTests(Case):
    def test_reviewer_cannot_do_lead_or_admin_work(self):
        pid = self.project(1)
        with self.db.write() as db:
            r = self.users["r1"]
            for call in (lambda: service.quality(db, r, pid), lambda: service.settle_queue(db, r, pid),
                         lambda: service.decide(db, r, pid, 1, {}), lambda: export.build(db, r, pid, {}),
                         lambda: service.import_items(db, r, pid, {}, True), lambda: service.activity(db, r, pid),
                         lambda: service.update_project(db, r, pid, {}), lambda: service.delete_project(db, r, pid, "Test"),
                         lambda: service.set_member(db, r, pid, 1, True), lambda: service.create_project(db, r, {}),
                         lambda: service.update_user(db, r, r["id"], "admin", True)):
                self.assertProblem(403, call)
            for call in (lambda: export.build(db, self.users["lead"], pid, {}), lambda: service.activity(db, self.users["lead"], pid)):
                self.assertProblem(403, call)

    def test_outsider_sees_nothing(self):
        with self.db.write() as db:
            pid = service.create_project(db, self.users["admin"], {"name": "Private"})
            for name in ("r1", "lead"):
                self.assertProblem(404, service.project_view, db, self.users[name], pid)
                self.assertProblem(404, service.next_item, db, self.users[name], pid)
                self.assertEqual(service.list_projects(db, self.users[name]), [])

    def test_item_from_another_project_is_not_reachable(self):
        one, two = self.project(1), self.project(1)
        with self.db.read() as db:
            other = db.execute("SELECT id FROM items WHERE project_id=?", (two,)).fetchone()[0]
            self.assertProblem(404, service.settle_queue, db, self.users["lead"], one, "disputed", other)
            self.assertProblem(404, service.my_label, db, self.users["r1"], one, other)

    def test_last_admin_is_protected(self):
        with self.db.write() as db:
            self.assertProblem(409, service.update_user, db, self.users["admin"], self.users["admin"]["id"], "reviewer", True)

    def test_archive_and_delete(self):
        pid = self.project(1)
        with self.db.write() as db:
            service.update_project(db, self.users["admin"], pid, {"archived": True})
            self.assertProblem(409, service.next_item, db, self.users["r1"], pid)
            self.assertProblem(400, service.delete_project, db, self.users["admin"], pid, "wrong")
            service.delete_project(db, self.users["admin"], pid, "Test")
            for table in ("items", "labels", "members", "projects"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_rubric_locks_after_first_review(self):
        pid = self.project(1)
        self.next("r1", pid)
        self.vote("r1", pid, 1, "A")
        with self.db.write() as db:
            self.assertProblem(409, service.update_project, db, self.users["admin"], pid, {"rubric": [{"name": "Only", "weight": 100}]})
            service.update_project(db, self.users["admin"], pid, {"guidelines": "New text"})
            self.assertEqual(service.project_view(db, self.users["admin"], pid)["guidelines_version"], 2)


class MetricTests(unittest.TestCase):
    @staticmethod
    def slow_alpha(units):
        """Textbook form: 1 - observed/expected disagreement, by listing every ordered pair."""
        units = [u for u in units if len(u) > 1]
        values = [v for u in units for v in u]
        n = len(values)
        observed = sum(sum(a != b for i, a in enumerate(u) for j, b in enumerate(u) if i != j) / (len(u) - 1) for u in units) / n
        expected = sum(a != b for i, a in enumerate(values) for j, b in enumerate(values) if i != j) / (n * (n - 1))
        return 1 - observed / expected

    def test_alpha_matches_textbook_form(self):
        rng = random.Random(1)
        for _ in range(30):
            units = [[rng.choice(["A", "A", "B", "tie"]) for _ in range(rng.randint(1, 4))] for _ in range(15)]
            self.assertAlmostEqual(metrics.agreement(units)["alpha"], self.slow_alpha(units), places=10)

    def test_alpha_ends(self):
        self.assertEqual(metrics.agreement([["A", "A"], ["B", "B"]])["alpha"], 1)
        self.assertIsNone(metrics.agreement([["A", "A"], ["A", "A"]])["alpha"])
        self.assertIsNone(metrics.agreement([["A"], []])["alpha"])

    def test_interval_contains_estimate_and_repeats(self):
        units = [["A", "A"]] * 20 + [["B", "B"]] * 15 + [["A", "B"]] * 8
        one = metrics.agreement(units)
        metrics.alpha_interval.cache_clear()
        self.assertEqual(one, metrics.agreement(units))
        self.assertTrue(one["interval"][0] < one["alpha"] < one["interval"][1])
        self.assertIsNone(metrics.agreement(units[:19])["interval"])

    def test_binomial_and_wilson(self):
        self.assertAlmostEqual(metrics.binomial_p(0, 10), 2 / 1024)
        self.assertEqual(metrics.binomial_p(5, 10), 1.0)
        low, high = metrics.wilson(8, 10)
        self.assertAlmostEqual(low, 0.4902, places=3)
        self.assertAlmostEqual(high, 0.9433, places=3)


class QualityExportTests(Case):
    def finished(self, n=30):
        pid = self.project(n)
        for name in ("r1", "r2"):
            while item := self.next(name, pid):
                number = item["id"] % 6
                self.vote(name, pid, item["id"], "tie" if number == 0 else "B" if number == 1 and name == "r2" else "A")
        return pid

    def test_quality_numbers(self):
        pid = self.finished()
        with self.db.read() as db:
            q = service.quality(db, self.users["lead"], pid)
        self.assertEqual(q["counts"], {"open": 0, "disputed": 5, "agreed": 25, "settled": 0, "total": 30})
        self.assertEqual((q["agreement"]["pairs"], q["agreement"]["raw"]), (30, 25 / 30))
        self.assertEqual(q["existing"], {"checked": 25, "changed": 5})
        self.assertEqual((q["models"][0]["one"], q["models"][0]["one_wins"], q["models"][0]["ties"]), ("new", 20, 5))
        self.assertEqual((q["longer"]["wins"], q["longer"]["of"]), (0, 20))

    def test_one_sided_reviewer_is_flagged(self):
        pid = self.project(30, reviews_per_item=1)
        with self.db.write() as db:
            while item := service.next_item(db, self.users["r1"], pid)["item"]:
                service.save_label(db, self.users["r1"], pid, item["id"], {"choice": "left", "reason": REASON, "left": HIGH, "right": LOW})
            flags = service.quality(db, self.users["admin"], pid)["reviewers"][0]["flags"]
        self.assertTrue(any("one side" in f for f in flags))

    def test_preference_export(self):
        pid = self.finished()
        files = self.export(pid, style="text", test_share=0.3)
        train, test = ([json.loads(x) for x in files[n].splitlines()] for n in ("train.jsonl", "test.jsonl"))
        self.assertEqual(len(train) + len(test), 20)
        self.assertTrue(train and test)
        for row in train + test:
            self.assertEqual(set(row), {"prompt", "chosen", "rejected"})
            self.assertTrue(row["chosen"].startswith("good") and row["rejected"].startswith("bad"))
        self.assertFalse({r["prompt"] for r in train} & {r["prompt"] for r in test})
        manifest = json.loads(files["manifest.json"])
        self.assertEqual((manifest["left_out"]["tie"], manifest["left_out"]["disputed"]), (5, 5))
        for name, digest in manifest["sha256"].items():
            self.assertEqual(hashlib.sha256(files[name].encode()).hexdigest(), digest)
        record = [json.loads(x) for x in files["record.jsonl"].splitlines()]
        self.assertEqual(len(record), 30)
        everything = "".join(files.values())
        self.assertNotIn('"r1"', everything)

    def test_pairs_sharing_a_prompt_stay_in_one_file(self):
        pid = self.project(0, reviews_per_item=1)
        text = json.dumps([{"prompt": f"q{i % 20}", "a": f"good {i}", "b": f"bad {i}"} for i in range(80)])
        with self.db.write() as db:
            service.import_items(db, self.users["admin"], pid, {"filename": "x.json", "text": text}, True)
        while item := self.next("r1", pid):
            self.vote("r1", pid, item["id"], "A")
        files = self.export(pid, style="text", test_share=0.4)
        train, test = ({json.loads(x)["prompt"] for x in files[n].splitlines()} for n in ("train.jsonl", "test.jsonl"))
        self.assertEqual((len(train) + len(test), train & test), (20, set()))

    def test_other_formats(self):
        pid = self.finished()
        rows_ = [json.loads(x) for x in self.export(pid, format="unpaired")["train.jsonl"].splitlines()]
        self.assertEqual((len(rows_), sum(r["label"] for r in rows_)), (40, 20))
        self.assertEqual(rows_[0]["completion"][0]["role"], "assistant")
        ratings = [json.loads(x) for x in self.export(pid, format="ratings", style="text")["train.jsonl"].splitlines()]
        self.assertEqual(len(ratings), 50)
        self.assertEqual(ratings[0]["scores"]["accuracy"], 5)

    def test_excluded_and_overruled_pairs(self):
        pid = self.project(2)
        for name in ("r1", "r2"):
            while item := self.next(name, pid):
                self.vote(name, pid, item["id"], "A")
        self.decide("lead", pid, 1, "B")
        self.decide("lead", pid, 2, "exclude")
        row = json.loads(self.export(pid, style="text")["train.jsonl"])
        self.assertTrue(row["chosen"].startswith("bad"))
        self.assertProblem(409, self.export, pid, only_unanimous=True)

    def test_export_text_is_escaped_in_report(self):
        pid = self.finished()
        with self.db.write() as db:
            service.update_project(db, self.users["admin"], pid, {"name": "<script>x</script>"})
        self.assertNotIn("<script>", self.export(pid)["report.html"])

    def test_chat_prompt_needs_chat_style(self):
        pid = self.project(0, reviews_per_item=1)
        text = json.dumps([{"prompt": [{"role": "user", "content": "Hi"}], "a": "x", "b": "y"}])
        with self.db.write() as db:
            service.import_items(db, self.users["admin"], pid, {"filename": "x.json", "text": text}, True)
        self.vote("r1", pid, self.next("r1", pid)["id"], "B")
        self.assertProblem(400, self.export, pid, style="text")
        row = json.loads(self.export(pid)["train.jsonl"])
        self.assertEqual(row, {"prompt": [{"role": "user", "content": "Hi"}], "chosen": [{"role": "assistant", "content": "y"}],
                               "rejected": [{"role": "assistant", "content": "x"}]})

    def test_upload_twice_adds_nothing_and_conflicting_ids_stop(self):
        pid = self.project(3)
        with self.db.write() as db:
            admin = self.users["admin"]
            self.assertEqual(service.import_items(db, admin, pid, {"filename": "x.jsonl", "text": rows(3)}, False)["ready"], 0)
            self.assertProblem(409, service.import_items, db, admin, pid,
                               {"filename": "x.json", "text": '[{"id":"p0","prompt":"new","a":"x","b":"y"}]'}, True)


class HttpTests(unittest.TestCase):
    PASSWORD = "correct horse battery"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Real hashing is tested once below; a small cost keeps the other tests quick.
        cost = mock.patch.object(auth, "N", 2 ** 4)
        cost.start()
        self.addCleanup(cost.stop)
        self.app = App(Path(self.tmp.name) / "h.sqlite3")
        self.server = make_server(self.app, port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def call(self, method, path, body=None, cookie=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        send = {"Host": f"127.0.0.1:{self.port}", **{k.replace("_", "-"): v for k, v in headers.items()}}
        if cookie:
            send["Cookie"] = cookie
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            send.setdefault("Content-Type", "application/json")
        c.request(method, path, data, send)
        r = c.getresponse()
        raw, set_cookie = r.read(), r.getheader("Set-Cookie")
        c.close()
        self.headers = r.headers
        return r.status, (json.loads(raw) if r.getheader("Content-Type", "").startswith("application/json") else raw), \
            set_cookie and set_cookie.split(";")[0]

    def admin(self):
        status, _, cookie = self.call("POST", "/api/setup", {"code": self.app.setup_code, "name": "Ada", "email": "Ada@x.example", "password": self.PASSWORD})
        self.assertEqual(status, 200)
        return cookie

    def test_setup_works_once_and_needs_the_code(self):
        self.assertEqual(self.call("POST", "/api/setup", {"code": "no", "name": "x", "email": "x@x.example", "password": self.PASSWORD})[0], 403)
        self.admin()
        self.assertIsNone(self.app.setup_code)
        self.assertEqual(self.call("POST", "/api/setup", {"code": "None", "name": "x", "email": "y@x.example", "password": self.PASSWORD})[0], 403)

    def test_every_private_route_needs_a_session(self):
        from prefstudio.server import ROUTES
        checked = 0
        for method, pattern, _, public, _ in ROUTES:
            if not public:
                path = pattern.pattern.replace(r"(\d+)", "1").replace("(disputed|agreed|settled)", "agreed")
                self.assertEqual(self.call(method, path, {} if method == "POST" else None)[0], 401, path)
                checked += 1
        self.assertGreater(checked, 20)

    def test_cookie_flags_headers_and_logout(self):
        cookie = self.admin()
        flags = self.headers["Set-Cookie"]
        self.assertIn("HttpOnly", flags)
        self.assertIn("SameSite=Strict", flags)
        self.assertNotIn("Secure", flags)
        self.assertEqual(self.call("GET", "/api/projects", cookie=cookie)[0], 200)
        self.assertIn("script-src 'self'", self.headers["Content-Security-Policy"])
        self.call("POST", "/api/logout", {}, cookie)
        self.assertEqual(self.call("GET", "/api/projects", cookie=cookie)[0], 401)

    def test_expired_session_is_refused(self):
        cookie = self.admin()
        with self.app.db.write() as db:
            db.execute("UPDATE sessions SET expires_at='2000'")
        self.assertEqual(self.call("GET", "/api/projects", cookie=cookie)[0], 401)

    def test_secure_cookie_behind_https(self):
        self.app.public = __import__("urllib.parse").parse.urlsplit("https://labels.example.com")
        self.admin()
        self.assertIn("Secure", self.headers["Set-Cookie"])

    def test_login_errors_do_not_reveal_accounts_and_are_limited(self):
        self.admin()
        wrong = self.call("POST", "/api/login", {"email": "ada@x.example", "password": "wrong password!"})
        self.assertEqual(wrong[:2], self.call("POST", "/api/login", {"email": "nobody@x.example", "password": "wrong password!"})[:2])
        for _ in range(7):
            self.call("POST", "/api/login", {"email": "ada@x.example", "password": "wrong"})
        self.assertEqual(self.call("POST", "/api/login", {"email": "ada@x.example", "password": self.PASSWORD})[0], 429)

    def test_invite_join_reset_and_turn_off(self):
        admin = self.admin()
        _, project, _ = self.call("POST", "/api/projects", {"name": "P"}, admin)
        _, made, _ = self.call("POST", "/api/invites", {"email": "Bo@x.example", "role": "reviewer", "project_ids": [project["id"]]}, admin)
        join = {"token": made["token"], "name": "Bo", "password": self.PASSWORD}
        self.assertEqual(self.call("POST", "/api/link/use", {**join, "password": "short"})[0], 400)
        status, _, bo = self.call("POST", "/api/link/use", join)
        self.assertEqual(status, 200)
        self.assertEqual(self.call("POST", "/api/link/use", join)[0], 404)
        self.assertEqual(len(self.call("GET", "/api/projects", cookie=bo)[1]["projects"]), 1)
        self.assertEqual(self.call("GET", "/api/people", cookie=bo)[0], 403)
        self.assertEqual(self.call("POST", "/api/invites", {"email": "c@x.example", "role": "admin"}, bo)[0], 403)
        bo_id = self.call("GET", "/api/me", cookie=bo)[1]["user"]["id"]
        _, reset, _ = self.call("POST", f"/api/people/{bo_id}/reset", {}, admin)
        status, _, fresh = self.call("POST", "/api/link/use", {"token": reset["token"], "password": "another long phrase"})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "/api/projects", cookie=bo)[0], 401)
        self.call("POST", f"/api/people/{bo_id}", {"role": "reviewer", "active": False}, admin)
        self.assertEqual(self.call("GET", "/api/projects", cookie=fresh)[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"email": "bo@x.example", "password": "another long phrase"})[0], 401)

    def test_cross_site_and_rebinding_requests_are_refused(self):
        cookie = self.admin()
        self.assertEqual(self.call("POST", "/api/projects", {"name": "x"}, cookie, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/api/projects", cookie=cookie, Host="evil.example")[0], 421)
        self.assertEqual(self.call("POST", "/api/projects", b"name=x", cookie, Content_Type="text/plain")[0], 415)

    def test_bad_bodies(self):
        cookie = self.admin()
        for body, code in ((b"{", 400), (b"[]", 400), (b"\xff", 400), (b"[" * 90000, 400), (b"{" + b" " * 200_001, 413)):
            self.assertEqual(self.call("POST", "/api/projects", body, cookie)[0], code)
        self.assertEqual(self.call("POST", "/api/projects", b'{"name":"\\ud800"}', cookie)[0], 400)

    def test_only_listed_files_are_served(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        for path in ("/../server.py", "/sample.jsonl", "/%2e%2e/db.py", "/static/app.js", "/api/projects/" + "9" * 30):
            self.assertIn(self.call("GET", path)[0], (401, 404))

    def test_whole_job_over_http(self):
        cookie = self.admin()
        pid = self.call("POST", "/api/projects", {"name": "P", "reviews_per_item": 1}, cookie)[1]["id"]
        data = {"filename": "x.jsonl", "text": rows(3)}
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/preview", data, cookie)[1]["ready"], 3)
        self.assertEqual(self.call("POST", f"/api/projects/{pid}/import", data, cookie)[0], 200)
        while item := self.call("POST", f"/api/projects/{pid}/next", {}, cookie)[1]["item"]:
            left = item["left"].startswith("good")
            body = {"choice": "left" if left else "right", "reason": REASON, "left": HIGH if left else LOW, "right": LOW if left else HIGH}
            self.assertEqual(self.call("POST", f"/api/projects/{pid}/items/{item['id']}/review", body, cookie)[0], 200)
        status, blob, _ = self.call("POST", f"/api/projects/{pid}/export", {"format": "preference"}, cookie)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            self.assertEqual(len(z.read("train.jsonl").splitlines()), 3)


class PasswordTests(unittest.TestCase):
    def test_real_hash(self):
        stored = auth.hash_password("a long enough phrase")
        self.assertTrue(auth.check_password("a long enough phrase", stored))
        self.assertFalse(auth.check_password("a long enough phrasE", stored))
        self.assertNotIn("phrase", stored)

    def test_weak_passwords(self):
        for bad in ("short", "aaaaaaaaaaaaaaaa", None, "x" * 201):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                auth.hash_password(bad)


class DatabaseTests(unittest.TestCase):
    def test_practice_database_is_not_touched(self):
        from storage import Store
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.sqlite3"
            Store(path)
            with self.assertRaises(SystemExit):
                Database(path)

    def test_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "a.sqlite3")
            with db.write() as c:
                auth.create_user(c, "a@x.example", "A", "admin", "h")
            db.backup(Path(folder) / "b.sqlite3")
            with Database(Path(folder) / "b.sqlite3").read() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
