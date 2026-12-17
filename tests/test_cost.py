from unittest import TestCase
from evals.cost import estimate, reservation_microdollars


class CostTests(TestCase):
    def test_reasoning_included_in_output_and_cache_separate(self):
        self.assertAlmostEqual(estimate("gpt-6.2-sol", input_tokens=1000, cached_input_tokens=500,
                                        output_tokens=100, searches=1), .01205)
        self.assertGreater(reservation_microdollars("gpt-4.1-mini", 36000, 2000, 1),
                           reservation_microdollars("gpt-4.1-mini", 36000, 2000, 0))
        for kw in (dict(input_tokens=1, output_tokens=-1, searches=0),
                   dict(input_tokens=1, output_tokens=1, searches=0, cached_input_tokens=2)):
            with self.assertRaises(ValueError):
                estimate("gpt-6.2-sol", **kw)
