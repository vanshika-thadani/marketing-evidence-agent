import json, os, unittest

from agent.data import PermissionDenied, data_dir, load_meta
from agent.tools import ClientTools

WEEKS = dict(before_start="2026-11-23", before_end="2026-11-29", after_start="2026-11-30", after_end="2026-12-06")


def clients():
    return sorted(p.name for p in data_dir().iterdir() if (p / "meta.json").exists())


class Permissions(unittest.TestCase):
    def test_other_client_is_refused(self):
        ids = clients()
        for mine in ids:
            tools = ClientTools(mine)
            for other in ids:
                if other == mine:
                    continue
                with self.assertRaises(PermissionDenied):
                    tools.call("get_change_history", {"client_id": other, "start": "2026-11-30", "end": "2026-12-06"})

    def test_path_tricks_are_refused(self):
        for bad in ["../x", "a/b", "", ".", "nobody"]:
            with self.assertRaises(PermissionDenied):
                load_meta(bad)

    def test_results_hold_only_own_rows(self):
        for mine in clients():
            out = ClientTools(mine).call("get_campaign_metrics", {"start": "2026-11-30", "end": "2026-12-06"})
            self.assertTrue(all(i.startswith(mine) for r in out["rows"] for i in r["row_ids"]))


class Numbers(unittest.TestCase):
    def test_totals_match_raw_file(self):
        for c in clients():
            raw = json.loads((data_dir() / c / "ads_campaign_daily.json").read_text())["rows"]
            want = sum(r["cost"] for r in raw if "2026-11-30" <= r["date"] <= "2026-12-06")
            out = ClientTools(c).get_campaign_metrics("2026-11-30", "2026-12-06")
            self.assertAlmostEqual(sum(r["cost"] for r in out["rows"]), want, places=2)

    def test_parts_add_up(self):
        for c in clients():
            for dim in ["campaign_name", "device"]:
                out = ClientTools(c).explain_cpa_change(**WEEKS, dimension=dim)
                self.assertAlmostEqual(sum(p["contribution"] for p in out["parts"]), out["change"], places=2)
                self.assertAlmostEqual(out["click_price_effect"] + out["conversion_rate_effect"], out["change"], places=2)


if __name__ == "__main__":
    unittest.main()
