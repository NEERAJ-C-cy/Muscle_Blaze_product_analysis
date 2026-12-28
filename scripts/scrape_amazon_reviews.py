import asyncio
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd
from playwright.async_api import async_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_CSV = PROJECT_ROOT / "data" / "raw" / "amazon" / "amazon_muscleblaze_reviews.csv"
PROFILE_DIR = PROJECT_ROOT / ".local" / "browser_profiles" / "amazon"
AMAZON_HOME = "https://www.amazon.in"
SEARCH_URL = "https://www.amazon.in/s?k=muscleblaze+whey+protein"


def clean_text(text):
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def is_muscleblaze_whey(title):
    value = title.lower()
    exclude = ("gainer", "mass", "bcaa", "peanut", "oats", "bar", "shaker", "yeast")
    return "muscleblaze" in value and "whey" in value and not any(word in value for word in exclude)


async def get_product_urls(page, limit=10):
    await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(5000)

    for _ in range(5):
        await page.evaluate("window.scrollBy(0, 1200)")
        await page.wait_for_timeout(800)

    items = await page.evaluate("""
        () => Array.from(document.querySelectorAll('[data-component-type="s-search-result"]'))
            .map(card => {
                const title = card.querySelector("h2")?.innerText || "";
                const link = card.querySelector("a[href*='/dp/'], a[href*='/gp/product/']");
                const asinMatch = link?.href.match(/\\/dp\\/([A-Z0-9]{10})/);
                return {
                    title: title.trim(),
                    asin: asinMatch ? asinMatch[1] : "",
                    href: link ? link.href.split("?")[0] : ""
                };
            })
            .filter(x => x.asin && /muscleblaze/i.test(x.title) && /whey/i.test(x.title))
    """)

    unique = []
    seen = set()
    for item in items:
        if item["asin"] not in seen:
            seen.add(item["asin"])
            unique.append(item)
        if len(unique) >= limit:
            break
    if not unique:
        unique = [{
            "title": "MuscleBlaze Biozyme Performance Whey Protein Powder",
            "asin": "B091HTLXL3",
            "href": "https://www.amazon.in/dp/B091HTLXL3"
        }]
    return unique


async def extract_json_ld(page):
    scripts = await page.evaluate("""
        () => Array.from(document.querySelectorAll('script[type="application/ld+json"]'))
            .map(script => script.innerText)
    """)
    data = {"name": "", "price": "", "rating": "", "reviews": []}

    for script in scripts:
        try:
            payload = json.loads(script)
            objects = payload if isinstance(payload, list) else [payload]
            for obj in objects:
                if not isinstance(obj, dict):
                    continue
                if obj.get("@type") in ("Product", "IndividualProduct"):
                    data["name"] = clean_text(obj.get("name", ""))
                    offers = obj.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}
                    data["price"] = str(offers.get("price", "")).replace(",", "")
                    aggregate = obj.get("aggregateRating", {})
                    data["rating"] = str(aggregate.get("ratingValue", "") if isinstance(aggregate, dict) else "")

                    reviews = obj.get("review", [])
                    if isinstance(reviews, dict):
                        reviews = [reviews]
                    for review in reviews:
                        if not isinstance(review, dict):
                            continue
                        text = clean_text(
                            review.get("reviewBody")
                            or review.get("description")
                            or ""
                        )
                        if text:
                            author = review.get("author", {})
                            author = author.get("name", "") if isinstance(author, dict) else author
                            rating = review.get("reviewRating", {})
                            rating = rating.get("ratingValue", "") if isinstance(rating, dict) else ""
                            data["reviews"].append({
                                "author": clean_text(author) or "Amazon Customer",
                                "user_rating": str(rating),
                                "review_title": clean_text(review.get("name", "")),
                                "review_comment": text,
                                "created_date": clean_text(str(review.get("datePublished", "")))
                            })
        except Exception:
            continue
    return data


async def extract_visible_reviews(page):
    return await page.evaluate("""
        () => {
            const clean = value => (value || "").replace(/\\s+/g, " ").trim();
            const cards = Array.from(document.querySelectorAll(
                'article.arp-review, li.arp-review-item, [data-hook="review"], [id^="customer_review-"]'
            ));
            const rows = [];
            const seen = new Set();

            for (const card of cards) {
                const text = card.innerText || "";
                const lines = text.split(/\\r?\\n/).map(clean).filter(Boolean);
                const author = clean(card.querySelector('.a-profile-name')?.innerText) || "Amazon Customer";
                const authorIndex = lines.findIndex(line => line === author);
                let title = clean(
                    card.querySelector('.arp-review-heading')?.innerText ||
                    card.querySelector('[data-hook="review-title"]')?.innerText ||
                    ""
                );
                if (!title && authorIndex >= 0) {
                    title = lines.find((line, index) =>
                        index > authorIndex &&
                        index < lines.length &&
                        !/^Reviewed in/i.test(line) &&
                        !/^Flavour Name:/i.test(line) &&
                        !/^Size:/i.test(line)
                    ) || "";
                }
                const ratingMatch = card.innerText.match(/\\b([1-5])(?:\\.\\d)?\\s*out of 5|^([1-5])\\s*$/m);
                let rating = ratingMatch ? (ratingMatch[1] || ratingMatch[2] || "") : "";
                if (!rating) {
                    const star = card.querySelector('[class*="review-stars"] [class*="a-icon-alt"], .a-icon-alt, [data-hook="review-star-rating"]');
                    const starMatch = star?.innerText?.match(/([1-5](?:\\.\\d)?)/)
                        || star?.getAttribute("aria-label")?.match(/([1-5](?:\\.\\d)?)/);
                    rating = starMatch ? starMatch[1] : "";
                }
                if (!rating) {
                    const htmlMatch = card.innerHTML.match(/([1-5](?:\\.\\d+)?)\\s*(?:out of 5 stars|out of 5)/i);
                    rating = htmlMatch ? htmlMatch[1] : "";
                }

                const dateMatch = card.innerText.match(/Reviewed in India on ([^\\n]+)/i);
                const date = dateMatch ? clean(dateMatch[1]) : "";
                const verified = /Verified Purchase/i.test(card.innerText);

                let comment = "";
                const verifiedIndex = lines.findIndex(line => /^Verified Purchase$/i.test(line));
                if (verifiedIndex >= 0) {
                    comment = lines.slice(verifiedIndex + 1).find(line =>
                        line.length >= 10 &&
                        !/^Helpful$/i.test(line) &&
                        !/^Report$/i.test(line)
                    ) || "";
                }

                if (!comment) {
                    comment = clean(
                        card.querySelector('[data-hook="review-body"]')?.innerText ||
                        card.querySelector('[id^="reviewTextContainer"]')?.innerText
                    );
                }
                if (comment.length < 10 || seen.has(comment)) continue;

                seen.add(comment);
                rows.push({
                    author,
                    user_rating: rating,
                    review_title: title,
                    review_comment: comment,
                    created_date: date,
                    verified_purchase: verified ? "Yes" : ""
                });
            }
            return rows;
        }
    """)


async def scrape_product(page, item):
    url = f"{AMAZON_HOME}/dp/{item['asin']}"
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(4000)

        title_locator = page.locator("span#productTitle")
        title = clean_text(await title_locator.inner_text()) if await title_locator.count() else item["title"]
        if not is_muscleblaze_whey(title):
            return []

        json_ld = await extract_json_ld(page)
        price = json_ld["price"]
        if not price:
            price_text = await page.locator(".a-price .a-offscreen").first.inner_text() if await page.locator(".a-price .a-offscreen").count() else ""
            price_match = re.search(r"([\d,]+)", clean_text(price_text))
            price = price_match.group(1).replace(",", "") if price_match else ""

        overall_rating = json_ld["rating"]
        if not overall_rating:
            body_text = await page.inner_text("body")
            match = re.search(r"\b([1-5]\.\d)\s*out\s*of\s*5", body_text, re.I)
            overall_rating = match.group(1) if match else ""

        review_url = f"{AMAZON_HOME}/product-reviews/{item['asin']}?reviewerType=all_reviews&sortBy=recent"
        await page.goto(review_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(4000)
        if "/ap/signin" in page.url:
            print("   -> Amazon review page requires sign-in. Please sign in in the browser window.")
            try:
                await page.wait_for_url(
                    "**/product-reviews/**",
                    timeout=180000
                )
                await page.wait_for_timeout(4000)
            except Exception:
                print("   -> Sign-in was not completed in time; reviews unavailable.")
                return []

        reviews = await extract_visible_reviews(page)
        seen = {review["review_comment"] for review in reviews}
        for review in json_ld["reviews"]:
            if review["review_comment"] not in seen:
                seen.add(review["review_comment"])
                reviews.append(review)

        for page_number in range(2, 6):
            next_url = f"{AMAZON_HOME}/product-reviews/{item['asin']}?reviewerType=all_reviews&sortBy=recent&pageNumber={page_number}"
            try:
                await page.goto(next_url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(2500)
                extra = await extract_visible_reviews(page)
                for review in extra:
                    if review["review_comment"] not in seen:
                        seen.add(review["review_comment"])
                        reviews.append(review)
            except Exception:
                break

        rows = []
        for review in reviews:
            rows.append({
                "product_name": title,
                "product_url": url,
                "asin": item["asin"],
                "price_inr": price,
                "overall_rating": overall_rating,
                "author": review["author"],
                "user_rating": review["user_rating"],
                "review_title": review["review_title"],
                "review_comment": review["review_comment"],
                "created_date": review.get("created_date", ""),
                "verified_purchase": review.get("verified_purchase", "")
            })

        print(f"   -> {title[:55]} | Reviews Captured: {len(rows)}")
        return rows
    except Exception as exc:
        print(f"   -> Error on {url}: {exc}")
        return []


async def main():
    sys.stdout.reconfigure(encoding="utf-8")
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=False,
            viewport={"width": 1366, "height": 768},
            args=["--disable-blink-features=AutomationControlled"]
        )
        page = context.pages[0] if context.pages else await context.new_page()
        all_rows = []

        try:
            products = await get_product_urls(page)
            print(f"Found {len(products)} MuscleBlaze Whey ASINs on Amazon.")

            for index, item in enumerate(products, start=1):
                print(f"[{index}/{len(products)}] Scraping: {item['asin']} | {item['title'][:50]}")
                rows = await scrape_product(page, item)
                all_rows.extend(rows)

                if all_rows:
                    frame = pd.DataFrame(all_rows).drop_duplicates(
                        subset=["asin", "review_comment"],
                        keep="first"
                    )
                    frame.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
        finally:
            await context.close()

        final_frame = pd.DataFrame(all_rows).drop_duplicates(
            subset=["asin", "review_comment"],
            keep="first"
        )
        final_frame.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
        print(f"\nDONE! Saved {len(final_frame)} unique Amazon reviews to '{OUTPUT_CSV}'.")


if __name__ == "__main__":
    asyncio.run(main())
