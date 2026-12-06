#!/usr/bin/env python3
"""Tests for stats_lib. Run: python3 -I tests/test_stats_lib.py  (no scipy, standard library only).

Cases:
- Student's t quantile against the table (error < 0.001);
- pair factor (3 pairs -> 2.48);
- CI of the mean (n = 3) and Welch CI on a fixed hand-computed case;
- pairing (blocks (1,2), (3,4) ...) and a block with a repeated arm;
- comparability: different commits between groups (unpaired) and within the same arm (paired).
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "benchlab"))
import stats_lib as L  # noqa: E402

# Student's t table, two-sided 95% (quantile 0.975)
T_TABLE = {1: 12.706, 2: 4.303, 4: 2.776, 10: 2.228, 30: 2.042}


class TQuantile(unittest.TestCase):
    def test_table_values(self):
        for df, ref in T_TABLE.items():
            with self.subTest(df=df):
                self.assertLess(abs(L.t975(df) - ref), 0.001, f"df {df}: {L.t975(df)} vs {ref}")

    def test_symmetry_and_median(self):
        self.assertAlmostEqual(L.t_quantile(0.5, 5), 0.0)
        self.assertAlmostEqual(L.t_quantile(0.025, 7), -L.t_quantile(0.975, 7), places=6)

    def test_cdf_inverts_quantile(self):
        q = L.t_quantile(0.975, 6)
        self.assertAlmostEqual(L.t_cdf(q, 6), 0.975, places=6)

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            L.t_quantile(1.0, 3)
        with self.assertRaises(ValueError):
            L.t_cdf(0.0, 0)


class PairFactor(unittest.TestCase):
    def test_three_pairs_is_248(self):
        self.assertEqual(L.pair_factor(3), 2.48)

    def test_pair_summary_uses_factor(self):
        ds = [0.01, 0.02, 0.03]
        s = L.pair_summary(ds)
        self.assertAlmostEqual(s["D"], 0.02)
        self.assertAlmostEqual(s["sd"], 0.01)
        self.assertAlmostEqual(s["half"], 2.48 * 0.01)
        self.assertAlmostEqual(s["lo"], 0.02 - 0.0248)
        self.assertAlmostEqual(s["hi"], 0.02 + 0.0248)

    def test_pair_summary_needs_two(self):
        with self.assertRaises(ValueError):
            L.pair_summary([0.1])

    def test_detectable(self):
        self.assertTrue(L.detectable(0.10, 0.02, 0.05))   # CI excludes 0 and |D| > floor
        self.assertFalse(L.detectable(0.10, 0.12, 0.05))  # CI contains 0
        self.assertFalse(L.detectable(0.03, 0.01, 0.05))  # |D| below the floor


class MeanCI(unittest.TestCase):
    def test_three_values(self):
        # mean 2, s = 1, CI = 2 ± t(0.975; 2)·1/√3 = 2 ± 2.48414
        r = L.mean_ci([1, 2, 3])
        self.assertEqual(r["n"], 3)
        self.assertAlmostEqual(r["mean"], 2.0)
        self.assertAlmostEqual(r["sd"], 1.0)
        self.assertAlmostEqual(r["half"], 2.48414, places=4)
        self.assertAlmostEqual(r["cv"], 50.0)

    def test_single_value_has_no_interval(self):
        r = L.mean_ci([5.0])
        self.assertIsNone(r["half"])
        self.assertIsNone(r["lo"])


class Welch(unittest.TestCase):
    def test_hand_computed_case(self):
        # Fixed case: a = [1, 2, 3], b = [4, 5, 6].
        # mean a = 2, mean b = 5 -> difference = 3.
        # var(a) = var(b) = 1, n = 3 -> standard error = √(1/3 + 1/3) = √(2/3) = 0.816497.
        # Welch df = (2/3)² / ((1/3)²/2 + (1/3)²/2) = 4.0.
        # CI = 3 ± t(0.975; 4)·0.816497 = 3 ± 2.776445·0.816497 = 3 ± 2.266958
        #   -> [0.733042 ; 5.266958]
        r = L.welch([1, 2, 3], [4, 5, 6])
        self.assertAlmostEqual(r["diff"], 3.0)
        self.assertAlmostEqual(r["se"], math.sqrt(2 / 3), places=9)
        self.assertAlmostEqual(r["df"], 4.0, places=9)
        self.assertAlmostEqual(r["lo"], 0.733042, places=5)
        self.assertAlmostEqual(r["hi"], 5.266958, places=5)

    def test_needs_two_per_group(self):
        with self.assertRaises(ValueError):
            L.welch([1.0], [2.0, 3.0])

    def test_zero_variance_guard(self):
        r = L.welch([2.0, 2.0], [2.0, 2.0])
        self.assertEqual(r["diff"], 0.0)
        self.assertEqual(r["lo"], 0.0)
        self.assertEqual(r["hi"], 0.0)


class Pairing(unittest.TestCase):
    def test_review5_pattern_abbaab(self):
        arms = {1: "off", 2: "all", 3: "all", 4: "off", 5: "off", 6: "all"}
        pairs, incomplete = L.make_pairs(arms, "off")
        self.assertEqual(pairs, [(1, 2), (4, 3), (5, 6)])
        self.assertEqual(incomplete, [])

    def test_incomplete_block_is_reported(self):
        pairs, incomplete = L.make_pairs({1: "off", 2: "all", 3: "off"}, "off")
        self.assertEqual(pairs, [(1, 2)])
        self.assertEqual(incomplete, [(3, 4)])

    def test_same_arm_in_block_is_an_error(self):
        with self.assertRaises(ValueError):
            L.make_pairs({1: "off", 2: "off"}, "off")


class Comparability(unittest.TestCase):
    def ident(self, commit, package="sha1", xml="x1", cpus="0,1", params="{}"):
        return {"commit": commit, "package": package, "package sha256": "abc", "workload XML (md5)": xml,
                "CPUs": cpus, "params": params}

    def test_mixed_commits_in_one_group_is_not_comparable(self):
        # two builds mixed in the same group: different commit
        mixed = [("group", self.ident("c_0112")), ("group", self.ident("c_0212"))]
        c = L.comparability(mixed, paired=False)
        self.assertFalse(c["comparable"])
        self.assertEqual(c["diff"], ["commit"])
        self.assertEqual(c["commits"], {"group": "c_0112"})  # the arm's first commit

    def test_commits_of_two_groups_are_reported_per_group(self):
        # one commit per group: the difference between groups is the version, not a group error
        rounds = [("base", self.ident("c_0112")), ("base", self.ident("c_0112")),
                  ("pbm_off", self.ident("c_0212")), ("pbm_off", self.ident("c_0212"))]
        self.assertEqual(L.differing_keys(rounds, paired=False), ["commit"])
        self.assertEqual(L.differing_keys(rounds, paired=True), [])  # paired: one commit per arm, each consistent

    def test_same_group_same_commit_is_comparable(self):
        c = L.comparability([("a", self.ident("c1")), ("a", self.ident("c1"))], paired=False)
        self.assertTrue(c["comparable"])
        self.assertEqual(c["diff"], [])

    def test_different_package_or_xml_is_not_comparable(self):
        c = L.comparability([("a", self.ident("c1")), ("a", self.ident("c1", package="sha2"))], paired=False)
        self.assertEqual(c["diff"], ["package"])
        c2 = L.comparability([("a", self.ident("c1")), ("a", self.ident("c1", xml="x2"))], paired=False)
        self.assertEqual(c2["diff"], ["workload XML (md5)"])

    def test_paired_allows_commit_per_arm_but_not_within_arm(self):
        ok = [("off", self.ident("c_off")), ("all", self.ident("c_all")),
              ("off", self.ident("c_off")), ("all", self.ident("c_all"))]
        self.assertEqual(L.differing_keys(ok, paired=True), [])
        bad = [("off", self.ident("c_off")), ("off", self.ident("c_other")),
               ("all", self.ident("c_all")), ("all", self.ident("c_all"))]
        self.assertEqual(L.differing_keys(bad, paired=True), ["commit"])
        params = [("off", self.ident("c", params='{"a":1}')), ("all", self.ident("c", params='{"a":2}'))]
        self.assertEqual(L.differing_keys(params, paired=True), [])  # params differ between arms: expected
        self.assertEqual(L.differing_keys(params, paired=False), ["params"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
