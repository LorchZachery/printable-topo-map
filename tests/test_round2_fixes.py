"""Fixes from the second round of testing (2026-12-17)."""
import os
import unittest

import helpers  # noqa: F401  (sets sys.path)
import routes
from test_cli import BIERSTADT, run


def no_network(url):
    raise AssertionError("no download expected: %s" % url)


class OptionChecks(unittest.TestCase):
    def check(self, args, message):
        code, _, err = run([BIERSTADT, "--plan"] + args, no_network)
        self.assertEqual(code, 1)
        self.assertIn(message, err)

    def test_negative_tick_every_is_refused(self):
        # used to loop forever while placing distance markers
        self.check(["--tick-every", "-1"], "--tick-every must be positive")

    def test_negative_overlap_is_refused(self):
        self.check(["--overlap-mm", "-50"], "--overlap-mm must be between")

    def test_bad_date_is_refused(self):
        self.check(["--date", "hello"], "--date must be YYYY-MM-DD")


class Titles(unittest.TestCase):
    def test_acronyms_are_kept(self):
        self.assertEqual(routes.pretty_name("RMNP traverse"), "RMNP traverse")
        self.assertEqual(routes.pretty_name("USGS loop"), "USGS loop")

    def test_shouted_generic_words_are_softened(self):
        self.assertEqual(routes.pretty_name("Mont_Buet_ROUTE"), "Mont Buet Route")
        self.assertEqual(routes.pretty_name("Long LAKE TRAIL"), "Long Lake Trail")


if __name__ == "__main__":
    unittest.main()
