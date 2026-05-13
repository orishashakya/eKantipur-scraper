"""
ekantipur_scraper.py
────────────────────
Scrapes ekantipur.com for:
  1. Top 5 Entertainment (मनोरञ्जन) news articles
  2. Cartoon of the Day (व्यंग्यचित्र)

Run:
    uv run ekantipur_scraper.py

Dependencies (uv manages these):
    playwright, asyncio (stdlib)

Setup (first time only):
    uv add playwright
    uv run playwright install chromium
"""

# /// script
# dependencies = ["playwright"]
# ///

import asyncio
import json
import re
from playwright.async_api import async_playwright, Page, TimeoutError as PlaywrightTimeout

OUTPUT_FILE   = "output.json"
BASE_URL      = "https://ekantipur.com"
ENTERTAIN_URL = f"{BASE_URL}/entertainment"
TIMEOUT       = 20_000  # ms


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def make_absolute(url: str) -> str:
    if not url:
        return ""
    if url.startswith("http"):
        return url
    if url.startswith("//"):
        return "https:" + url
    return BASE_URL + url if url.startswith("/") else url


def best_img_src(attrs: dict) -> str:
    """Pick the best image URL from a dict of element attributes."""
    for key in ("data-src", "data-lazy-src", "data-original", "src"):
        val = attrs.get(key, "")
        if val and "data:image" not in val and val != "":
            return make_absolute(val)
    return ""


# ─────────────────────────────────────────────────────────────────────────────
# Task 1 — Entertainment news
# ─────────────────────────────────────────────────────────────────────────────

async def scrape_entertainment(page: Page) -> list:
    """
    Scrape the top 5 articles from the Entertainment section.

    Actual HTML structure (from live page inspection):
        div.category
          div.category-inner-wrapper
            div.category-description
              h2 > a          ← title + href
              div.author-name > p > a   ← author
              p               ← summary
              div.time-wrapper > span   ← read time
            div.category-image
              a > figure > img[data-src]  ← thumbnail
    """
    print(f"  → Loading: {ENTERTAIN_URL}")
    await page.goto(ENTERTAIN_URL, wait_until="domcontentloaded", timeout=TIMEOUT)
    
    # Wait for at least one article card to be present
    try:
        await page.wait_for_selector("div.category div.category-inner-wrapper", timeout=10_000)
    except PlaywrightTimeout:
        print("  ⚠ Timed out waiting for cards — trying anyway")

    cards = await page.query_selector_all("div.category div.category-inner-wrapper")
    print(f"  Found {len(cards)} cards, extracting top 5…")

    results = []

    for card in cards[:5]:
        # ── Title & URL ────────────────────────────────────────────────────
        title, article_url = "", ""
        title_el = await card.query_selector("div.category-description h2 a, div.category-description h3 a")
        if title_el:
            title = (await title_el.inner_text()).strip()
            href  = await title_el.get_attribute("href")
            article_url = make_absolute(href or "")

        # ── Author ─────────────────────────────────────────────────────────
        author = None
        author_el = await card.query_selector("div.author-name a, .author-name p a, .reporter a")
        if author_el:
            raw = (await author_el.inner_text()).strip()
            author = re.sub(r"^(by|रिपोर्टर|लेखक)[:\s]+", "", raw, flags=re.IGNORECASE).strip() or None

        # ── Image ──────────────────────────────────────────────────────────
        image_url = ""
        img_el = await card.query_selector("div.category-image img")
        if img_el:
            attrs = {}
            for attr in ("data-src", "data-lazy-src", "data-original", "src"):
                val = await img_el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            image_url = best_img_src(attrs)

        # # ── Summary ────────────────────────────────────────────────────────
        # summary = None
        # # The description <p> sits directly inside .category-description
        # # (not inside .author-name or .time-wrapper)
        # desc_ps = await card.query_selector_all("div.category-description > p")
        # for p_el in desc_ps:
        #     text = (await p_el.inner_text()).strip()
        #     if text and len(text) > 15:
        #         summary = text
        #         break

        # # ── Read time ──────────────────────────────────────────────────────
        # read_time = None
        # time_el = await card.query_selector("div.time-wrapper span")
        # if time_el:
        #     read_time = (await time_el.inner_text()).strip() or None

        results.append({
            "title":       title,
            "url":         article_url,
            "image_url":   image_url,
            "category":    "मनोरञ्जन",
            "author":      author,
            # "summary":     summary,
            # "read_time":   read_time,

        })
        print(f"    [{len(results)}] {title[:70]}…")

    return results


# ─────────────────────────────────────────────────────────────────────────────
# Task 2 — Cartoon of the Day
# ─────────────────────────────────────────────────────────────────────────────

async def scrape_cartoon(page: Page) -> dict:
    """
    Find the Cartoon of the Day (व्यंग्यचित्र).

    ekantipur uses /cartoon as the dedicated section.
    Each cartoon card follows the same .category structure as news cards.
    """
    empty = {"title": None, "url": "", "image_url": "", "author": None}

    candidate_urls = [
        f"{BASE_URL}/cartoon",
        f"{BASE_URL}/byangya-chitra",
        f"{BASE_URL}/opinion/cartoon",
        BASE_URL,  # homepage — sometimes has a cartoon widget
    ]

    for url in candidate_urls:
        print(f"  → Trying: {url}")
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT)
            if resp and resp.status >= 400:
                print(f"  ⚠ HTTP {resp.status} — skipping")
                continue
        except Exception as e:
            print(f"  ⚠ Navigation failed: {e}")
            continue

        result = await _extract_cartoon_from_page(page, url)
        if result:
            return result

    print("  ⚠ Cartoon not found anywhere — returning empty")
    return empty


async def _extract_cartoon_from_page(page: Page, source_url: str) -> dict | None:
    """
    Look for cartoon content on the currently loaded page.

    Two strategies:
      A) Dedicated /cartoon page → grab first .category-inner-wrapper card
      B) Homepage widget → find section with heading containing 'व्यंग्य'
    """

    # ── Strategy A: dedicated cartoon listing page ─────────────────────────
    if "/cartoon" in source_url or "/byangya" in source_url:
        card = await page.query_selector("div.category div.category-inner-wrapper")
        if card:
            return await _parse_cartoon_card(card)

    # ── Strategy B: search for व्यंग्यचित्र heading anywhere on page ──────
    headings = await page.query_selector_all("h1, h2, h3, h4, .section-title, .widget-title, .title-bar")
    for h in headings:
        text = (await h.inner_text()).strip()
        if "व्यंग्य" in text or "cartoon" in text.lower():
            # Walk up to a container that might hold the image
            container = await h.evaluate_handle(
                "el => el.closest('section, .widget, .sidebar-block, .cartoon-block, .block') "
                "     || el.parentElement"
            )
            if container:
                return await _parse_cartoon_card(container, is_widget=True)

    return None


async def _parse_cartoon_card(el, is_widget: bool = False) -> dict | None:
    """Extract title, url, image_url, author from a cartoon card element."""

    # Title
    title, article_url = None, ""
    for sel in ["h2 a", "h3 a", "h4 a", ".title a", "a.title", "figcaption", ".caption"]:
        title_el = await el.query_selector(sel)
        if title_el:
            title = (await title_el.inner_text()).strip() or None
            href  = await title_el.get_attribute("href")
            if href:
                article_url = make_absolute(href)
            if title:
                break

    # Image
    image_url = ""
    img_el = await el.query_selector("img")
    if img_el:
        attrs = {}
        for attr in ("data-src", "data-lazy-src", "data-original", "src"):
            val = await img_el.get_attribute(attr)
            if val:
                attrs[attr] = val
        image_url = best_img_src(attrs)

    # Author / cartoonist
    author = None
    for sel in [".author-name a", ".reporter a", ".cartoonist", ".byline", "span.author"]:
        auth_el = await el.query_selector(sel)
        if auth_el:
            raw = (await auth_el.inner_text()).strip()
            author = re.sub(r"^(by|कार्टुनिस्ट|रेखाङ्कन|लेखक)[:\s]+", "", raw, flags=re.IGNORECASE).strip() or None
            if author:
                break

    if image_url or title:
        print(f"  ✓ Cartoon: {title}")
        return {"title": title, "url": article_url, "image_url": image_url, "author": author}

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    print("=" * 60)
    print("  ekantipur.com Scraper  (fixed selectors)")
    print("=" * 60)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            locale="ne-NP",
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()

        # Block heavy/irrelevant resources
        await page.route(
            "**/*.{mp4,mp3,woff,woff2,ttf,otf,gif}",
            lambda route: route.abort(),
        )

        output = {}

        # Task 1 ─────────────────────────────────────────────────────────────
        print("\n[Task 1] Entertainment News")
        print("-" * 40)
        try:
            output["entertainment_news"] = await scrape_entertainment(page)
            print(f"  ✓ Extracted {len(output['entertainment_news'])} articles")
        except Exception as e:
            import traceback
            print(f"  ✗ Failed: {e}")
            traceback.print_exc()
            output["entertainment_news"] = []

        # Task 2 ─────────────────────────────────────────────────────────────
        print("\n[Task 2] Cartoon of the Day")
        print("-" * 40)
        try:
            output["cartoon_of_the_day"] = await scrape_cartoon(page)
            print(f"  ✓ {output['cartoon_of_the_day']}")
        except Exception as e:
            import traceback
            print(f"  ✗ Failed: {e}")
            traceback.print_exc()
            output["cartoon_of_the_day"] = {"title": None, "url": "", "image_url": "", "author": None}

        await browser.close()

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"\n{'=' * 60}")
    print(f"  ✓ Saved → {OUTPUT_FILE}")
    print(f"{'=' * 60}")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())