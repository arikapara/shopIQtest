import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from shopiq.models import Offer
from shopiq.sources import SyntheticSource
from shopiq.wake import MAX_RUNS, read_rows, run_wake, shipping_flag

ROOT = Path(__file__).resolve().parent.parent


async def no_sleep(hours):
    return None


class PriceableSource(SyntheticSource):
    """Mock source whose syn-2 price can be changed between wakes."""

    def __init__(self):
        super().__init__(latency=0)
        self.syn2_price = 199.0
        self.broken = False
        self.search_broken = False

    async def search_products(self, query, limit=10):
        if self.search_broken:
            raise RuntimeError("search down")
        return await super().search_products(query, limit=limit)

    async def get_offers(self, product_id):
        if self.broken:
            raise RuntimeError("source down")
        if product_id == "syn-2":
            return [Offer("syn-2", "StoreOne", self.syn2_price, "USD", True, 3)]
        return await super().get_offers(product_id)


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="shopiq-wake-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "inbox").mkdir()
        self.source = PriceableSource()

    def write_csv(self, name, text):
        path = self.root / "inbox" / name
        path.write_text(text, encoding="utf-8")
        return path

    def wake(self, path):
        return run_wake(self.root, path, self.source, sleep=no_sleep)

    def test_first_wake_proposes_new_fit_only(self):
        rec = self.wake(self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n"))
        self.assertEqual(rec["stop_reason"], "completed")
        self.assertEqual(rec["runs"], 1)
        self.assertEqual(rec["events_in"], 1)  # syn-2 at 199; syn-1 is over the cap
        proposals = json.loads(next((self.root / "output" / "proposals").glob("*.json")).read_text())
        self.assertEqual(proposals[0]["action"], "review_offer")
        self.assertEqual(proposals[0]["level"], 1)
        self.assertEqual(proposals[0]["status"], "proposed")
        self.assertTrue(list((self.root / "output" / "digests").glob("*.md")))

    def test_same_input_again_is_all_duplicates(self):
        path = self.write_csv("night2.csv", "query,cap_usd\nwireless headphones,200\n")
        self.wake(path)
        rec = self.wake(path)
        self.assertEqual(rec["events_in"], 0)
        self.assertEqual(rec["duplicates"], 1)
        self.assertEqual(rec["proposed"], 0)

    def test_price_drop_of_five_percent_is_proposed(self):
        path = self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n")
        self.wake(path)
        self.source.syn2_price = 179.0  # 10% down
        rec = self.wake(path)
        self.assertEqual(rec["events_in"], 1)
        self.assertEqual(rec["proposed"], 1)

    def test_small_price_move_is_ignored(self):
        path = self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n")
        self.wake(path)
        self.source.syn2_price = 195.0  # about 2% down
        rec = self.wake(path)
        self.assertEqual(rec["events_in"], 0)

    def test_pause_stops_before_any_run(self):
        (self.root / "control").mkdir(exist_ok=True)
        (self.root / "control" / "PAUSE").write_text("on")
        rec = self.wake(self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n"))
        self.assertEqual(rec["stop_reason"], "paused")
        self.assertEqual(rec["runs"], 0)
        alerts = (self.root / "output" / "alerts.log").read_text()
        self.assertIn("PAUSED", alerts)

    def test_run_limit_is_enforced(self):
        rows = "query,cap_usd\n" + "".join(f"wireless headphones,{200 + i}\n" for i in range(MAX_RUNS + 1))
        rec = self.wake(self.write_csv("big.csv", rows))
        self.assertEqual(rec["runs"], MAX_RUNS)
        self.assertEqual(rec["stop_reason"], "run_limit")

    def test_bad_rows_are_quarantined_not_run(self):
        rec = self.wake(self.write_csv("bad.csv", "query,cap_usd\n,150\nwireless earbuds,abc\n"))
        self.assertEqual(rec["quarantined"], 2)
        self.assertEqual(rec["runs"], 0)

    def test_read_rows_splits_good_and_bad(self):
        path = self.write_csv("mix.csv", "query,cap_usd\nwireless earbuds,100\n,5\nx,-1\n")
        good, bad = read_rows(path)
        self.assertEqual(good, [("wireless earbuds", 100.0, None)])
        self.assertEqual(len(bad), 2)

    def test_failed_price_source_does_not_claim_no_longer_fits(self):
        path = self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n")
        self.wake(path)  # syn-2 is now known to fit
        self.source.broken = True
        rec = self.wake(path)
        self.assertEqual(rec["escalated"], 1)  # escalated, not reported as "no longer fits"
        proposals = [p for f in (self.root / "output" / "proposals").glob("*.json")
                     for p in json.loads(f.read_text())]
        self.assertFalse(any(p["kind"] == "no_longer_fits" for p in proposals))

    def test_failed_search_does_not_claim_no_longer_fits(self):
        path = self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n")
        self.wake(path)
        self.source.search_broken = True
        rec = self.wake(path)
        self.assertEqual(rec["escalated"], 1)
        proposals = [p for f in (self.root / "output" / "proposals").glob("*.json")
                     for p in json.loads(f.read_text())]
        self.assertFalse(any(p["kind"] == "no_longer_fits" for p in proposals))

    def test_wake_log_is_written(self):
        self.wake(self.write_csv("night1.csv", "query,cap_usd\nwireless headphones,200\n"))
        lines = (self.root / "state" / "wakes.jsonl").read_text().strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["model_cost_usd"], 0.0)


class NightFilesTests(unittest.TestCase):
    def test_night_files_parse(self):
        for n in range(1, 5):
            path = ROOT / "nights" / f"night{n}.csv"
            self.assertTrue(path.exists(), path)
            read_rows(path)  # must not raise
        good, bad = read_rows(ROOT / "nights" / "night4.csv")
        self.assertEqual(len(bad), 2)


if __name__ == "__main__":
    unittest.main()


class DateRuleTests(unittest.TestCase):
    def test_late_shipping_is_flagged_not_rejected(self):
        from shopiq.models import Offer as O
        flag = shipping_flag(O("x", "s", 10.0, "USD", True, 9), 5)
        self.assertIn("too late", flag)

    def test_unknown_shipping_is_flagged_for_a_human(self):
        from shopiq.models import Offer as O
        self.assertIn("check by hand", shipping_flag(O("x", "s", 10.0, "USD", True, None), 5))

    def test_no_deadline_says_not_checked(self):
        from shopiq.models import Offer as O
        self.assertIn("not checked", shipping_flag(O("x", "s", 10.0, "USD", True, 2), None))

    def test_wake_ids_are_unique_within_one_second(self):
        import shopiq.wake as w
        from unittest import mock
        with mock.patch.object(w.time, "strftime", return_value="20260101-000000"):
            ids = set()
            root = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, root, ignore_errors=True)
            (root / "inbox").mkdir()
            csv_path = root / "inbox" / "n.csv"
            csv_path.write_text("query,cap_usd\nwireless earbuds,100\n", encoding="utf-8")
            for _ in range(3):
                ids.add(run_wake(root, csv_path, SyntheticSource(latency=0), sleep=no_sleep)["wake"])
        self.assertEqual(len(ids), 3)

    def test_bad_deadline_is_quarantined(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        path = root / "d.csv"
        path.write_text("query,cap_usd,deliver_within_days\nwireless earbuds,100,soon\n", encoding="utf-8")
        good, bad = read_rows(path)
        self.assertEqual(good, [])
        self.assertEqual(len(bad), 1)

