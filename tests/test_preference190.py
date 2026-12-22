"""Check unresolved feedback conflicts and recent preference changes."""
import unittest
import test_learning170 as fixtures


class Preferences(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.LearningTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def test_latest_opposing_votes_override_prior_majority(self):
        for sign in (-1,1):
            self.assertEqual(fixtures.P["feedback"]([sign,-sign,sign,sign,sign]),0)
            self.assertEqual(fixtures.P["feedback"]([sign,sign,-sign,-sign,-sign]),sign)

    def test_preference_transition(self):
        self.fx.add(12)
        self.fx.add(1, effort="High")
        self.assertEqual(self.fx.choice()[0], "Sol Medium")
        self.fx.add(1, effort="High")
        choice, info = self.fx.choice()
        self.assertEqual(choice, "Sol High")
        self.assertIn("최근 2건", info["personalEvidence"])
        self.assertEqual(info["personalConfidenceCap"], "보통")
