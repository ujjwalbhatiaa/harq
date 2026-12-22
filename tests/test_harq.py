import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import harq


def make_entry(method="GET", url="https://example.com/", status=200, time=100,
               body_size=1000, headers_size=200, timings=None, headers=None,
               extra=None):
    entry = {
        "time": time,
        "request": {"method": method, "url": url, "headers": []},
        "response": {
            "status": status,
            "headers": headers or [],
            "bodySize": body_size,
            "headersSize": headers_size,
            "content": {"size": body_size, "mimeType": "text/html"},
        },
        "timings": timings or {
            "blocked": 1, "dns": 10, "connect": 20, "ssl": 15,
            "send": 1, "wait": 40, "receive": 13,
        },
        "cache": {},
    }
    if extra:
        entry.update(extra)
    return entry


def sample_har():
    """Small synthetic HAR document; example.com hosts only."""
    return {
        "log": {
            "version": "1.2",
            "creator": {"name": "test", "version": "1"},
            "entries": [
                make_entry(url="https://example.com/", status=200, time=300),
                make_entry(url="https://example.com/app.js", status=200, time=120),
                make_entry(url="https://api.example.com/data", method="POST",
                           status=201, time=500, body_size=500),
                make_entry(url="https://example.com/missing", status=404, time=50),
                make_entry(url="https://example.com/logo.png", status=304, time=20,
                           body_size=0, headers_size=150),
            ],
        }
    }


class TestAnalyze(unittest.TestCase):
    def setUp(self):
        self.report = harq.analyze(sample_har()["log"]["entries"])

    def test_request_count(self):
        self.assertEqual(self.report["request_count"], 5)

    def test_by_status(self):
        self.assertEqual(self.report["by_status"]["200"], 2)
        self.assertEqual(self.report["by_status"]["404"], 1)
        self.assertEqual(self.report["by_status"]["304"], 1)

    def test_by_method(self):
        self.assertEqual(self.report["by_method"]["GET"], 4)
        self.assertEqual(self.report["by_method"]["POST"], 1)

    def test_by_host(self):
        self.assertEqual(self.report["by_host"]["example.com"], 4)
        self.assertEqual(self.report["by_host"]["api.example.com"], 1)

    def test_total_transfer(self):
        # 4 entries at 1000+200, one POST at 500+200, one 304 at 0+150
        # -> actually 3 full + POST + 304:
        expected = 3 * 1200 + 700 + 150
        self.assertEqual(self.report["total_transfer_bytes"], expected)

    def test_slowest_first(self):
        slowest = self.report["slowest"][0]
        self.assertEqual(slowest["url"], "https://api.example.com/data")
        self.assertEqual(slowest["time_ms"], 500)

    def test_top_limit(self):
        report = harq.analyze(sample_har()["log"]["entries"], top=2)
        self.assertEqual(len(report["slowest"]), 2)

    def test_waterfall_totals(self):
        wf = self.report["waterfall"]
        self.assertEqual(wf["dns"]["total_ms"], 50)   # 10 ms x 5
        self.assertEqual(wf["wait"]["avg_ms"], 40)
        self.assertEqual(wf["ssl"]["count"], 5)

    def test_waterfall_skips_negative(self):
        entry = make_entry(timings={"dns": -1, "connect": -1, "ssl": -1,
                                    "wait": 30, "receive": 5})
        report = harq.analyze([entry])
        self.assertEqual(report["waterfall"]["dns"]["count"], 0)
        self.assertEqual(report["waterfall"]["dns"]["total_ms"], 0)
        self.assertEqual(report["waterfall"]["wait"]["total_ms"], 30)

    def test_cache_hint_304(self):
        self.assertEqual(self.report["cache_hit_count"], 1)
        self.assertIn("304", self.report["cache_hits"][0]["hint"])

    def test_cache_hint_headers(self):
        hit = make_entry(headers=[{"name": "X-Cache", "value": "HIT"}])
        self.assertIn("x-cache", harq.cache_hint(hit))
        aged = make_entry(headers=[{"name": "Age", "value": "120"}])
        self.assertIn("Age", harq.cache_hint(aged))
        miss = make_entry(headers=[{"name": "X-Cache", "value": "MISS"}])
        self.assertIsNone(harq.cache_hint(miss))

    def test_cache_hint_from_cache_flag(self):
        entry = make_entry(extra={"_fromDiskCache": True})
        self.assertIn("browser cache", harq.cache_hint(entry))

    def test_transfer_fallback_to_content_size(self):
        entry = make_entry(body_size=-1, headers_size=-1)
        entry["response"]["content"]["size"] = 2048
        report = harq.analyze([entry])
        self.assertEqual(report["total_transfer_bytes"], 2048)

    def test_empty_entries(self):
        report = harq.analyze([])
        self.assertEqual(report["request_count"], 0)
        self.assertEqual(report["slowest"], [])
        self.assertIn("Requests: 0", harq.format_text(report))


class TestLoadingAndCli(unittest.TestCase):
    def _write_har(self, data):
        fd, path = tempfile.mkstemp(suffix=".har")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.addCleanup(os.unlink, path)
        return path

    def test_extract_entries_rejects_bad_shape(self):
        with self.assertRaises(ValueError):
            harq.extract_entries({"nope": True})
        with self.assertRaises(ValueError):
            harq.extract_entries({"log": {"entries": "not-a-list"}})

    def test_cli_json_output(self):
        path = self._write_har(sample_har())
        script = os.path.join(os.path.dirname(__file__), "..", "harq.py")
        out = subprocess.run(
            [sys.executable, script, path, "--json"],
            capture_output=True, text=True, check=True,
        )
        report = json.loads(out.stdout)
        self.assertEqual(report["request_count"], 5)
        self.assertIn("waterfall", report)

    def test_cli_text_output(self):
        path = self._write_har(sample_har())
        script = os.path.join(os.path.dirname(__file__), "..", "harq.py")
        out = subprocess.run(
            [sys.executable, script, path, "--top", "3"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("Slowest requests:", out.stdout)
        self.assertIn("Waterfall totals", out.stdout)

    def test_cli_missing_file(self):
        script = os.path.join(os.path.dirname(__file__), "..", "harq.py")
        out = subprocess.run(
            [sys.executable, script, "/nonexistent/nope.har"],
            capture_output=True, text=True,
        )
        self.assertEqual(out.returncode, 1)


if __name__ == "__main__":
    unittest.main()
