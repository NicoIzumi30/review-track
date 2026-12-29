import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import db
from collector import (
    CollectionError,
    Snapshot,
    chart_total,
    extract_page,
    parse_embed,
    parse_summary,
    review_count,
    structured_count,
    validate_url,
)


class CollectorTests(unittest.TestCase):
    def test_url(self):
        for url in [
            "https://maps.app.goo.gl/123",
            "https://www.google.co.id/maps/place/Test",
            "https://goo.gl/maps/test",
            "https://maps.google.com/?cid=123",
        ]:
            self.assertEqual(validate_url(url), url)
        for url in [
            "http://google.com/maps",
            "https://google.com.evil.com/maps",
            "https://127.0.0.1/maps",
            "https://user@google.com/maps",
            "https://www.google.com:8000/maps",
            "https://www.google.com/search",
        ]:
            with self.assertRaises(ValueError):
                validate_url(url)

    def test_summary(self):
        self.assertEqual(
            parse_summary("Cafe", ["4.7 stars", "1,234 reviews"]),
            Snapshot("Cafe", 4.7, 1234),
        )
        self.assertEqual(
            parse_summary("Cafe", ["4,3 bintang", "1.234 ulasan"]),
            Snapshot("Cafe", 4.3, 1234),
        )
        self.assertEqual(
            parse_summary("Cafe", [], "4.2", "(12)"), Snapshot("Cafe", 4.2, 12)
        )
        with self.assertRaises(CollectionError):
            parse_summary("Cafe", ["4.5 stars"])

    def test_review_labels(self):
        for label in [
            "1,234 Google reviews",
            "Ulasan (1.234)",
            "Reviews: 1234",
            "1\u200e234 ulasan",
        ]:
            self.assertEqual(
                parse_summary("Cafe", ["4.6 stars", label]), Snapshot("Cafe", 4.6, 1234)
            )
        for label in ["1.2K reviews", "123 photos", "Reviews: 1,2 rb"]:
            with self.assertRaises(CollectionError):
                parse_summary("Cafe", ["4.6 stars", label])

    def test_visible_summary(self):
        for text in ["4,7\n(1.234)", "4.7 ★ (1,234)", "4.7\u200e (1 234)"]:
            self.assertEqual(
                parse_summary("Cafe", [], visible=text), Snapshot("Cafe", 4.7, 1234)
            )
        with self.assertRaisesRegex(CollectionError, "jumlah ulasan"):
            parse_summary("Cafe", ["4.7 stars"], visible="4.7 (1.2K)")

    def test_chart(self):
        rows = [f"{i} bintang, {i}.000 ulasan" for i in range(1, 6)]
        self.assertEqual(chart_total(rows), 15000)
        self.assertIsNone(chart_total(rows[:-1]))
        self.assertIsNone(chart_total(rows[:-1] + rows[:1]))
        self.assertIsNone(chart_total(rows[:-1] + ["5 stars, 1.2K reviews"]))
        details = {
            "totals": ["Ulasan", "Local Guide · 50 ulasan"],
            "nearby": [],
            "charts": [rows],
        }
        self.assertEqual(review_count(details), "15000")
        details["nearby"] = ["123 ulasan"]
        self.assertEqual(review_count(details), "123")

    def test_structured_count(self):
        doc = '{"@graph":[{"name":"Bento Kopi Bantul","aggregateRating":{"ratingValue":4.5,"reviewCount":123}}]}'
        self.assertEqual(
            structured_count(["bad", doc], "Bento Kopi Bantul", 4.5), "123"
        )
        self.assertIsNone(structured_count([doc], "Bento Kopi Lain", 4.5))
        self.assertIsNone(structured_count([doc], "Bento Kopi Bantul", 4.4))
        self.assertIsNone(
            structured_count([doc, doc.replace("123", "456")], "Bento Kopi Bantul", 4.5)
        )
        self.assertIsNone(
            structured_count(
                [doc.replace("reviewCount", "ratingCount")], "Bento Kopi Bantul", 4.5
            )
        )

    def test_translated_embed_name_requires_matching_location(self):
        html = (
            '["0xaa:0x7b","University, Street",[-7.7,110.4],"123"],'
            '"University",["Street"],4.800000190734863,"2.825 reviews",null'
        )
        self.assertEqual(
            parse_embed(html, "123", "Universitas", 4.8, "0xaa:0x7b"),
            Snapshot("Universitas", 4.8, 2825),
        )
        self.assertIsNone(parse_embed(html, "123", "Universitas", 4.8, "0xbb:0x7b"))
        self.assertIsNone(parse_embed(html, "123", "Universitas", 4.7, "0xaa:0x7b"))
        self.assertIsNone(parse_embed(html, "124", "Universitas", 4.8, "0xaa:0x7b"))
        other = '["0xbb:0x7b","Elsewhere",[0,0],"123"],null,' + html
        self.assertIsNone(parse_embed(other, "123", "Universitas", 4.8, "0xbb:0x7b"))

    def test_embed_rating_precision(self):
        html = '["123"],"School",["Street"],4.699999809265137,"468 reviews",null'
        self.assertEqual(
            parse_embed(html, "123", "School", 4.7), Snapshot("School", 4.7, 468)
        )
        for value in ("4.69", "4.8", "null", "true"):
            invalid = html.replace("4.699999809265137", value)
            self.assertIsNone(parse_embed(invalid, "123", "School", 4.7))

    def test_embed(self):
        html = '["123"],"Cafe",["Street"],4.5,"1,234 reviews",null'
        self.assertEqual(
            parse_embed(html, "123", "Cafe", 4.5), Snapshot("Cafe", 4.5, 1234)
        )
        for cid, name, rating in [
            ("23", "Cafe", 4.5),
            ("123", "Other", 4.5),
            ("123", "Cafe", 4.4),
        ]:
            self.assertIsNone(parse_embed(html, cid, name, rating))
        self.assertIsNone(
            parse_embed(html.replace("1,234", "1.2K"), "123", "Cafe", 4.5)
        )

    def test_browser_fixture(self):
        with sync_playwright() as p:
            options = {"headless": True}
            if os.getenv("CHROMIUM_PATH"):
                options["executable_path"] = os.environ["CHROMIUM_PATH"]
            try:
                browser = p.chromium.launch(**options)
            except PlaywrightError as e:
                self.skipTest("Chromium tidak tersedia: " + str(e).splitlines()[0])
            try:
                page = browser.new_page()
                page.set_content(
                    '<div role="main"><h1>Fixture Cafe</h1><div class="F7nice"><span aria-label="4.7 stars">4.7</span><span aria-label="1,234 reviews"></span></div></div>'
                )
                self.assertEqual(
                    extract_page(page), Snapshot("Fixture Cafe", 4.7, 1234)
                )
                page.evaluate("""() => {
                    const summary = document.querySelector('.F7nice');
                    summary.replaceChildren();
                    setTimeout(() => summary.textContent = '4,6 (345)', 250);
                }""")
                self.assertEqual(extract_page(page), Snapshot("Fixture Cafe", 4.6, 345))
                page.set_content(
                    '<div role="main"><h1>Cafe</h1><div class="F7nice" aria-label="4.3 stars">4.3</div><button>987 reviews</button><button jsaction="pane.rating.moreReviews">42 Google reviews</button></div>'
                )
                self.assertEqual(extract_page(page), Snapshot("Cafe", 4.3, 42))
                page.set_content(
                    '<div role="main"><h1>Cafe</h1><div class="F7nice"><span aria-label="4,5 bintang ">4,5</span></div><div data-review-id="a"><button class="HHrUdb">987 ulasan</button></div><div class="jANrl"><div class="fontBodySmall">283 ulasan</div></div></div>'
                )
                self.assertEqual(extract_page(page), Snapshot("Cafe", 4.5, 283))
            finally:
                browser.close()


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / "test.sqlite3"
        db.init()
        self.client = TestClient(app.app)  # no lifespan: deterministic worker tests
        self.payload = {
            "name": "Cafe",
            "url": "https://maps.app.goo.gl/abc",
            "interval_minutes": 60,
        }
        response = self.client.post("/api/stores", json=self.payload)
        self.assertEqual(response.status_code, 201)
        self.store = response.json()["id"]

    def tearDown(self):
        self.client.close()
        db.DB_PATH = self.old
        self.tmp.cleanup()

    def test_activity(self):
        self.assertEqual(
            self.client.get("/api/activity").json(), {"hours": [], "recent": []}
        )
        db.finish(db.claim(), Snapshot("Cafe", 4.5, 12))
        with db.db() as c:
            c.execute("UPDATE stores SET next_run=0")
        db.finish(db.claim(), error="test")
        data = self.client.get("/api/activity").json()
        self.assertEqual(sum(row["total"] for row in data["hours"]), 1)
        self.assertEqual([r["status"] for r in data["recent"]], ["error", "success"])
        self.assertEqual(data["recent"][0]["name"], "Cafe")

    def test_snapshot_progress(self):
        job = db.claim()
        self.assertEqual(job["id"], self.store)
        db.finish(job, Snapshot("Cafe", 4.2, 100))
        self.assertIsNone(db.claim())
        with db.db() as c:
            c.execute("UPDATE stores SET next_run=0")
        db.finish(db.claim(), Snapshot("Cafe", 4.3, 124))
        s = self.client.get("/api/stores").json()[0]
        self.assertEqual(
            (s["baseline_count"], s["review_count"], s["rating"]), (100, 124, 4.3)
        )
        self.assertEqual(
            len(self.client.get(f"/api/stores/{self.store}").json()["snapshots"]), 2
        )
        self.assertEqual(
            self.client.put(
                f"/api/stores/{self.store}",
                json={**self.payload, "url": "https://maps.app.goo.gl/other"},
            ).status_code,
            409,
        )

    def test_interval_pause_resume_and_delete(self):
        i = self.store
        self.assertEqual(
            self.client.put(
                f"/api/stores/{i}", json={**self.payload, "interval_minutes": 15}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/stores/{i}/enabled", json={"enabled": False}
            ).status_code,
            200,
        )
        self.assertIsNone(db.claim())
        self.assertEqual(self.client.post(f"/api/stores/{i}/sync").status_code, 200)
        job = db.claim()
        self.assertEqual(job["interval_minutes"], 15)
        db.finish(job, error="blocked", blocked=True)
        self.assertEqual(self.client.get("/api/stores").json()[0]["enabled"], 0)
        self.assertEqual(
            self.client.patch(
                f"/api/stores/{i}/enabled", json={"enabled": True}
            ).status_code,
            200,
        )
        self.assertEqual(self.client.delete(f"/api/stores/{i}").status_code, 200)
        self.assertEqual(self.client.get("/api/stores").json(), [])

    def test_worker_integration(self):
        with (
            patch.object(app, "collect", return_value=Snapshot("Cafe", 4.8, 150)),
            TestClient(app.app) as client,
        ):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if client.get("/api/stores").json()[0]["review_count"] == 150:
                    break
                time.sleep(0.1)
            else:
                self.fail("Scheduled job did not finish")
            self.assertEqual(client.get("/api/stores").json()[0]["status"], "success")

    def test_input_and_static(self):
        self.assertEqual(
            self.client.post(
                "/api/stores", json={**self.payload, "interval_minutes": 1}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/stores", json={**self.payload, "url": "https://example.com"}
            ).status_code,
            422,
        )
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
