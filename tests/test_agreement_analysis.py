import unittest

from agreement_analysis import analyze, cohen_kappa


def row(item, reviewer, label):
    return dict(pair_id=item, reviewer=reviewer, preference=label)


class AgreementTests(unittest.TestCase):
    def test_perfect_nonconstant(self):
        self.assertEqual(cohen_kappa([("A", "A"), ("B", "B")])["kappa"], 1)

    def test_chance(self):
        result = cohen_kappa([("A", "A"), ("A", "B"), ("B", "A"), ("B", "B")])
        self.assertEqual(result["kappa"], 0)

    def test_negative(self):
        self.assertEqual(cohen_kappa([("A", "B"), ("B", "A")])["kappa"], -1)

    def test_undefined(self):
        self.assertIsNone(cohen_kappa([("A", "A")])["kappa"])
        self.assertIsNone(cohen_kappa([])["kappa"])

    def test_ties(self):
        self.assertEqual(cohen_kappa([("tie", "tie"), ("A", "A")])["kappa"], 1)

    def test_partial_overlap_and_skip(self):
        result = analyze([row("1", "a", "A"), row("1", "b", "B"),
                          row("2", "a", "tie"), row("2", "b", "skip"),
                          row("3", "c", "skip")])
        self.assertEqual(result["skipped"], 2)
        self.assertEqual(result["pairwise"][0]["overlap"], 1)
        self.assertEqual(result["pairwise"][1]["overlap"], 0)
        self.assertEqual(result["disagreements"][0]["votes"], {"A": 1, "B": 1})

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            analyze([row("1", "a", "A"), row("1", "a", "B")])

    def test_invalid_labels(self):
        with self.assertRaises(ValueError):
            analyze([row("1", "a", "bad")])
