import asyncio
import os
import unittest

from orchestrator import invoke, researcher


@unittest.skipUnless(os.getenv("RUN_LIVE") == "1", "paid live test disabled")
class LiveSearch(unittest.TestCase):
    def test_search(self):
        audit = []
        try:
            result = asyncio.run(invoke(researcher, {
                "request": "Search NASA for the year Apollo 11 landed on the Moon. Return one claim."
            }, audit))
            self.assertTrue(result.claims)
        finally:
            for call in audit:
                print(call.stage, call.call_id, call.status, len(call.urls or ()))
