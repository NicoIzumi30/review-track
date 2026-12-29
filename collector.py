"""Read only the public aggregate displayed on a Maps page; no bypasses."""

import json
import math
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

GOOGLE = re.compile(
    r"^(?:www\.|maps\.)?google\.(?:com|co\.id|co\.uk|com\.au|ca|de|fr|sg|co\.jp|com\.sg|co\.in)$"
)


class CollectionError(Exception):
    pass


class AccessBlocked(CollectionError):
    pass


@dataclass(frozen=True)
class Snapshot:
    name: str
    rating: float
    review_count: int


def validate_url(url):
    url = url.strip()
    if len(url) > 2048 or any(c.isspace() for c in url):
        raise ValueError("Link tidak valid.")
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.username or p.password or p.port not in (None, 443):
            raise ValueError()
        h = p.hostname or ""
    except ValueError:
        raise ValueError("Gunakan link HTTPS Google Maps asli.")
    if (h == "maps.app.goo.gl" and len(p.path) > 1) or (
        h == "goo.gl" and p.path.startswith("/maps/")
    ):
        return url
    if GOOGLE.fullmatch(h) and (
        p.path == "/maps"
        or p.path.startswith("/maps/")
        or (h.startswith("maps.") and p.path == "/")
    ):
        return url
    raise ValueError("Gunakan link Google Maps (maps.app.goo.gl atau google.com/maps).")


# Locale is explicitly English in browser; Indonesian strings are also accepted.
NUMBER = r"([0-9]+(?:[,.\s][0-9]{3})*)"
REVIEW_TAB = re.compile(r"\b(?:ulasan|reviews?)\b", re.IGNORECASE)
REVIEW_WORD = r"(?:reviews?|ulasan)"
COUNT = re.compile(
    r"(?<![\d.,])" + NUMBER + r"\s*(?:Google\s+)?" + REVIEW_WORD + r"\b", re.IGNORECASE
)
COUNT_AFTER = re.compile(
    r"^(?:Google\s+)?" + REVIEW_WORD + r"\s*[:·(]?\s*" + NUMBER + r"\s*\)?$",
    re.IGNORECASE,
)
INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
RATING = re.compile(
    r"(?<![\d.])([0-5](?:[.,][0-9]+)?)\s*(?:out of 5|stars?|bintang)", re.IGNORECASE
)
PAREN_COUNT = re.compile(r"^\(?\s*([0-9]+(?:[,.\s\u00a0\u202f][0-9]{3})*)\s*\)?$")
PLAIN_RATING = re.compile(r"^[0-5](?:[.,][0-9]+)?$")

VISIBLE_SUMMARY = re.compile(
    r"^\s*([0-5](?:[.,]\d+)?)\s*[★⭐·•\s]*\(\s*(\d+(?:[,.\s]\d{3})*)\s*\)"
)


def parse_summary(name, labels, rating_text=None, count_text=None, visible=""):
    visible = INVISIBLE.sub("", visible)
    match = VISIBLE_SUMMARY.match(visible)
    if match:
        rating_text = rating_text or match[1]
        count_text = count_text or match[2]
    labels = [*labels, visible]
    ratings = []
    counts = []
    for label in labels:
        label = INVISIBLE.sub("", label).strip()
        m = RATING.search(label)
        if m:
            ratings.append(float(m.group(1).replace(",", ".")))
        m = COUNT.search(label) or COUNT_AFTER.fullmatch(label)
        if m:
            counts.append(int(re.sub(r"\D", "", m.group(1))))
    if not ratings and rating_text and PLAIN_RATING.fullmatch(rating_text.strip()):
        ratings.append(float(rating_text.strip().replace(",", ".")))
    if not counts and count_text:
        m = PAREN_COUNT.fullmatch(count_text.strip())
        if m:
            counts.append(int(re.sub(r"\D", "", m.group(1))))
    if not name.strip() or not ratings or not counts or not 0 <= ratings[0] <= 5:
        missing = []
        if not name.strip():
            missing.append("nama toko")
        if not ratings or not 0 <= ratings[0] <= 5:
            missing.append("rating")
        if not counts:
            missing.append("jumlah ulasan")
        raise CollectionError(
            "Tidak dapat membaca " + ", ".join(missing) + " pada ringkasan Google Maps."
        )
    return Snapshot(name.strip()[:200], ratings[0], counts[0])


def chart_total(rows):
    """Only sum a complete histogram with one exact count per star level."""
    counts = {}
    for row in rows:
        row = INVISIBLE.sub("", row).strip()
        star = re.match(r"^([1-5])\s*(?:stars?|bintang)\b", row, re.IGNORECASE)
        count = COUNT.search(row)
        if not star or not count or star[1] in counts:
            return None
        counts[star[1]] = int(re.sub(r"\D", "", count[1]))
    return sum(counts.values()) if len(counts) == 5 else None


def review_details(main):
    return main.evaluate(
        """panel => {
        const visible = el => el.getClientRects().length &&
            !el.closest('[data-review-id], .jftiEf, [role="feed"], [role="article"]');
        const texts = el => [el.getAttribute('aria-label'), el.title, el.innerText]
            .filter(t => t && t.length < 160);
        const header = panel.querySelector('div.F7nice');
        const controls = [...panel.querySelectorAll(
            'button[jsaction*="pane.rating.moreReviews"], [jsaction*="pane.reviewChart"], ' +
            'button.HHrUdb, .jANrl .fontBodySmall, [role="tab"], div.F7nice, [itemprop="reviewCount"]'
        )].filter(visible).filter(el => !el.closest('tr, [role="row"]'));
        const totals = controls.flatMap(el => el.matches('[itemprop="reviewCount"]')
            ? [(el.content || el.innerText) + ' reviews'] : texts(el));
        const nearby = header ? [...header.parentElement.children]
            .filter(el => el !== header && visible(el)).flatMap(texts) : [];
        const charts = [...panel.querySelectorAll('table, [role="table"]')].filter(visible)
            .map(table => [...table.querySelectorAll('tr[aria-label], [role="row"][aria-label]')]
                .map(row => row.getAttribute('aria-label'))).filter(rows => rows.length);
        const hints = [...panel.querySelectorAll('button, [aria-label], [role="tab"]')]
            .filter(visible).flatMap(texts)
            .filter(t => /review|ulasan/i.test(t) && /[0-9]/.test(t))
            .slice(0, 6).map(t => t.replace(/[a-zA-Z]+/g,
                word => /^(reviews?|ulasan|bintang|stars?)$/i.test(word) ? word : '_'));
        return {totals, nearby, charts, hints};
    }""",
        timeout=2000,
    )


def review_count(details):
    for text in details["totals"] + details["nearby"]:
        text = INVISIBLE.sub("", text).strip()
        if re.search(r"\b(?:stars?|bintang|local guide)\b", text, re.IGNORECASE):
            continue
        match = COUNT.fullmatch(text) or COUNT_AFTER.fullmatch(text)
        if not match and re.match(
            r"^(?:lihat semua|semua|see all|view all|more)\s", text, re.IGNORECASE
        ):
            match = COUNT.search(text)
        if match:
            return match[1]
    for rows in details["charts"]:
        total = chart_total(rows)
        if total is not None:
            return str(total)
    return None


def structured_count(documents, name, rating):
    """Accept only an unambiguous public aggregate for the displayed business."""
    counts = set()
    for raw in documents:
        try:
            doc = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        nodes = doc if isinstance(doc, list) else [doc]
        if isinstance(doc, dict) and isinstance(doc.get("@graph"), list):
            nodes += doc["@graph"]
        for node in nodes:
            if (
                not isinstance(node, dict)
                or str(node.get("name", "")).strip().casefold()
                != name.strip().casefold()
            ):
                continue
            data = node.get("aggregateRating")
            if not isinstance(data, dict):
                continue
            value = str(data.get("ratingValue", "")).replace(",", ".")
            count = str(data.get("reviewCount", ""))
            if (
                PLAIN_RATING.fullmatch(value)
                and float(value) == rating
                and str(data.get("bestRating", 5)) in ("5", "5.0")
                and re.fullmatch(r"[1-9][0-9]{0,9}", count)
            ):
                counts.add(count)
    return counts.pop() if len(counts) == 1 else None


class MissingCount(CollectionError):
    def __init__(self, message, name, rating):
        super().__init__(message)
        self.name, self.rating = name, rating


def parse_embed(html, cid, name, rating, feature_id=None):
    # Names can be translated. Match both identifiers in the same location record.
    marker = '"' + cid + '"],'
    decoder = json.JSONDecoder()
    for found in re.finditer(re.escape(marker), html):
        part = html[found.end():found.end()+8192]
        try:
            fields, pos = [], 0
            for _ in range(4):
                field, end = decoder.raw_decode(part, pos)
                fields.append(field)
                if part[end : end + 1] != ",":
                    break
                pos = end + 1
        except (ValueError, RecursionError):
            continue
        if len(fields) != 4:
            continue
        title, address, stars, label = fields
        if not isinstance(title, str) or not title.strip():
            continue
        if title != name:
            if not feature_id:
                continue
            start = html.rfind('["' + feature_id + '"', max(0, found.start()-4096), found.start())
            if start < 0:
                continue
            try:
                location = json.loads(html[start:found.end()-1])
            except (ValueError, RecursionError):
                continue
            if len(location) != 4 or location[0] != feature_id or location[-1] != cid:
                continue
        # Embed may serialize a single-precision rating (e.g. 4.699999809 for 4.7).
        if (
            not isinstance(address, list)
            or type(stars) not in (int, float)
            or not 0 <= stars <= 5
            or not math.isclose(stars, rating, abs_tol=1e-6)
        ):
            continue
        match = COUNT.fullmatch(label.strip()) if isinstance(label, str) else None
        if match:
            return Snapshot(name[:200], rating, int(re.sub(r"\D", "", match[1])))
    return None


def read_embed(page, missing):
    ids = set(
        re.findall(
            r"!1s(0x[0-9a-f]+:0x[0-9a-f]{1,16})(?=!|[?&]|$)", page.url.lower()
        )
    )
    if len(ids) != 1:
        raise missing
    feature_id = ids.pop()
    cid = str(int(feature_id.split(":")[1], 16))
    wrapper = page.context.new_page()
    blocked = []

    def check_response(response):
        if response.request.resource_type == "document" and response.status in (
            401,
            403,
            429,
        ):
            blocked.append(response.status)

    wrapper.on("response", check_response)
    try:
        wrapper.set_content(
            f'<iframe src="https://www.google.com/maps?cid={cid}&amp;output=embed"></iframe>',
            wait_until="load",
            timeout=20000,
        )
        frame = wrapper.frames[1] if len(wrapper.frames) > 1 else None
        if blocked or (
            frame
            and (
                "consent.google." in frame.url
                or "/sorry/" in frame.url
                or frame.locator('#captcha-form, iframe[src*="recaptcha"]').count()
            )
        ):
            raise AccessBlocked("Akses peta sematan dibatasi. Automation dijeda.")
        if frame and frame.url.startswith("https://www.google.com/maps/embed?"):
            result = parse_embed(frame.content(), cid, missing.name, missing.rating, feature_id)
            if result:
                return result
        raise missing
    except BrowserTimeout:
        if blocked:
            raise AccessBlocked("Akses peta sematan dibatasi. Automation dijeda.")
        raise missing
    finally:
        wrapper.close()


def extract_page(page):
    # The aggregate is normally in the overview header. Don't parse the entire page
    # (individual review ratings could be mistaken for the aggregate).
    main = page.locator('[role="main"]').first
    main.wait_for(state="visible", timeout=10000)
    title = main.locator("h1").first
    title.wait_for(state="visible", timeout=10000)
    overview = main.locator("div.F7nice").first
    try:
        overview.wait_for(state="visible", timeout=10000)
    except BrowserTimeout:
        raise CollectionError(
            "Ringkasan toko belum muncul atau layout Google Maps berubah."
        )
    # Maps can render the header before its rating and count arrive.
    for attempt in range(11):
        name = title.inner_text(timeout=2000)
        labels = overview.evaluate("""el => [el, ...el.querySelectorAll('[aria-label], [title]')]
            .flatMap(node => [node.getAttribute('aria-label'), node.title]).filter(Boolean)""")
        rating_text = overview.locator('span[aria-hidden="true"]').all_inner_texts()
        count_text = overview.locator("span").all_inner_texts()
        rating = next(
            (x for x in rating_text if PLAIN_RATING.fullmatch(x.strip())), None
        )
        count = next(
            (
                x
                for x in count_text
                if x.strip().startswith("(") and PAREN_COUNT.fullmatch(x.strip())
            ),
            None,
        )
        visible = overview.inner_text(timeout=2000)
        try:
            return parse_summary(name, labels, rating, count, visible)
        except CollectionError:
            details = review_details(main)
            fallback = review_count(details)
            if fallback is not None:
                return parse_summary(name, labels, rating, fallback, visible)
            if attempt == 10:
                displayed = rating or visible.strip()
                if PLAIN_RATING.fullmatch(displayed) and name.strip():
                    documents = page.locator(
                        'script[type="application/ld+json"]'
                    ).all_text_contents()
                    value = float(displayed.replace(",", "."))
                    exact = structured_count(documents, name, value)
                    if exact:
                        return parse_summary(name, [], displayed, exact)
                    raise MissingCount(
                        "Jumlah ulasan tidak tersedia atau lokasi tidak cocok pada peta sematan.",
                        name.strip(),
                        value,
                    )
                import logging

                logging.getLogger("review-tracker").warning(
                    "Maps summary: text=%r labels=%r controls=%r",
                    visible[:120],
                    str(labels)[:240],
                    str({k: str(v)[:180] for k, v in details.items()}),
                )
                raise
            page.wait_for_timeout(500)


def collect(url):
    validate_url(url)
    with sync_playwright() as p:
        options = {"headless": True}
        if os.getenv("CHROMIUM_PATH"):
            options["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = p.chromium.launch(**options)
        try:
            context = browser.new_context(locale="en-US", service_workers="block")

            def route_request(route):
                req = route.request
                target = urlsplit(req.url)
                host = target.hostname or ""
                # Permit only known Google public hosts/assets; disallow private hosts.
                safe = (
                    bool(GOOGLE.fullmatch(host))
                    or host in ("maps.app.goo.gl", "goo.gl", "consent.google.com")
                    or host.endswith(
                        (".gstatic.com", ".googleapis.com", ".googleusercontent.com")
                    )
                )
                try:
                    valid = (
                        target.scheme == "https"
                        and target.port in (None, 443)
                        and not target.username
                        and not target.password
                    )
                except ValueError:
                    valid = False
                if not safe or not valid:
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", route_request)
            page = context.new_page()
            response = page.goto(url, wait_until="domcontentloaded", timeout=35000)
            if response and response.status in (401, 403, 429):
                raise AccessBlocked(
                    f"Google membatasi akses (HTTP {response.status}). Automation dijeda."
                )
            page.wait_for_timeout(1200)

            def check_block():
                address = page.url.lower()
                if (
                    "consent.google." in address
                    or "/sorry/" in address
                    or page.locator('iframe[src*="recaptcha"], #captcha-form').count()
                ):
                    raise AccessBlocked(
                        "Halaman persetujuan atau CAPTCHA muncul. Automation dijeda; tidak ada bypass."
                    )
                try:
                    validate_url(page.url)
                except ValueError:
                    raise AccessBlocked(
                        "Halaman tujuan bukan detail Maps yang didukung. Automation dijeda."
                    )

            check_block()
            try:
                return extract_page(page)
            except MissingCount as missing:
                check_block()
                return read_embed(page, missing)
            except CollectionError:
                check_block()
                raise
            except BrowserTimeout:
                check_block()
                raise CollectionError(
                    "Detail toko tidak tampil sebelum batas waktu. Periksa URL."
                )
        finally:
            browser.close()
