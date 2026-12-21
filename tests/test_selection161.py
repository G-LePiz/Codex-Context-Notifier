from pathlib import Path
import runpy
import time
import unittest


dashboard = Path(__file__).resolve().parents[1] / "plugins/context-notifier/dashboard.py"
choose_screen = runpy.run_path(str(dashboard))["choose_screen"]


class SelectionRaceTests(unittest.TestCase):
    def setUp(self):
        self.a = ("a", "a", time.time())
        self.b = ("b", "b", time.time())
        self.valid = {"a", "b"}

    def test_input_between_matching_headers_then_real_switch(self):
        for first in (self.a, None):
            with self.subTest(first=first):
                state = None
                for row, title, expected in [(first,"a","a"), (self.b,"a","a"),
                                             (self.b,None,"a"), (self.b,"b","a"),
                                             (self.b,"b","b")]:
                    sid, _, state = choose_screen(row, row[1] if row else "a", title,
                                                  self.valid, state, True)
                    self.assertEqual(sid, expected)

    def test_weak_or_invalid_confirmation_keeps_input_guard(self):
        for first_header, second_header, valid in [(False, True, self.valid),
                                                   (True, False, self.valid),
                                                   (True, True, {"b"})]:
            _, _, state = choose_screen(self.a, "a", "a", self.valid, None, first_header)
            sid, _, state = choose_screen(self.b, "b", "a", valid, state, second_header)
            self.assertEqual(sid, "b")
            self.assertFalse(state[6])

    def test_pending_title_is_not_a_confirmed_selection(self):
        old = ("b", "b", time.time() - 60)
        _, _, state = choose_screen(old, "b", "a", self.valid, None, True)
        sid, _, state = choose_screen(self.b, "b", "a", self.valid, state, True)
        self.assertEqual(sid, "b")
        self.assertFalse(state[6])
