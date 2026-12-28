import asyncio
import json
import re
import pandas as pd
from playwright.async_api import async_playwright
from pathlib import Path

CATEGORY_URL = "https://muscleblaze.com"
OUTPUT_CSV = Path(__file__).resolve().parents[1] / "data" / "raw" / "muscleblaze" / "muscleblaze_all_reviews.csv"


def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


async def get_product_urls(page) -> list[str]:
    """Category page se saare whey protein URLs nikalta hai."""
    await page.goto(CATEGORY_URL, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(3000)

    # Scroll karke saare products load karein
    for _ in range(5):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(1500)
        load_more = page.locator("button:has-text('Load More'), a:has-text('Load More')").first
        if await load_more.is_visible():
            try:
                await load_more.click()
                await page.wait_for_timeout(2000)
            except Exception:
                break

    hrefs = await page.evaluate("""
        () => Array.from(document.querySelectorAll('a[href*="/sv/"]'))
                   .map(a => a.href.split('#')[0])
    """)
    unique_urls = list(dict.fromkeys([u for u in hrefs if "/sv/" in u]))
    print(f"Total products found: {len(unique_urls)}")
    return unique_urls


async def expand_all_reviews(page):
    """Chhupe hue reviews ko kholne ke liye 'See All' ya 'View More' buttons dabata hai."""
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.65)")
    await page.wait_for_timeout(2000)

    # Step 1: 'See All Reviews' ya 'View All Reviews' button dhundh kar click karein
    see_all_btn = page.locator(
        "button:has-text('All Reviews'), a:has-text('All Reviews'), "
        "button:has-text('View All'), span:has-text('See All Reviews')"
    ).first

    if await see_all_btn.is_visible():
        try:
            await see_all_btn.click()
            await page.wait_for_timeout(2500)
        except Exception:
            pass

    # Step 2: Reviews section ke andar 'Load More' / 'Show More' buttons ko baar-baar click karein (max 10 baar)
    for _ in range(10):
        more_rev_btn = page.locator(
            "button:has-text('More Reviews'), button:has-text('Load More'), "
            "button:has-text('Show More'), a:has-text('Next')"
        ).last

        if await more_rev_btn.is_visible():
            try:
                await more_rev_btn.scroll_into_view_if_needed()
                await more_rev_btn.click()
                await page.wait_for_timeout(1800)
            except Exception:
                break
        else:
            break


async def scrape_product_and_reviews(context, url: str) -> list[dict]:
    """Ek product ki overall details aur saare expanded reviews nikal kar flat rows banata hai."""
    page = await context.new_page()
    rows = []

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(2500)

        # Product ka naam aur basic details nikalna
        title = ""
        h1 = page.locator("h1").first
        if await h1.is_visible():
            title = clean_text(await h1.inner_text())

        body_text = await page.inner_text("body")
        
        price_match = re.search(r"₹\s*([\d,]+)", body_text)
        price = price_match.group(1).replace(",", "") if price_match else ""

        protein_match = re.search(r"(\d{2}\s*g)\s*(?:of\s*)?protein", body_text, re.IGNORECASE)
        protein = protein_match.group(1) if protein_match else ""

        overall_rating = ""
        json_ld_reviews = []

        # JSON-LD se overall rating aur initial reviews uthayein
        scripts = await page.evaluate("""
            () => Array.from(document.querySelectorAll('script[type="application/ld+json"]'))
                       .map(s => s.innerText)
        """)
        for s in scripts:
            try:
                data = json.loads(s)
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if item.get("@type") == "Product":
                        if not title:
                            title = clean_text(item.get("name", ""))
                        agg = item.get("aggregateRating", {})
                        overall_rating = str(agg.get("ratingValue", ""))
                        for rev in item.get("review", []):
                            text = clean_text(rev.get("reviewBody", ""))
                            if text:
                                json_ld_reviews.append({
                                    "author": clean_text(rev.get("author", {}).get("name", "Verified Buyer")),
                                    "user_rating": str(rev.get("reviewRating", {}).get("ratingValue", overall_rating)),
                                    "comment": text
                                })
            except Exception:
                continue

        # Chhupe hue saare reviews ko expand karein
        await expand_all_reviews(page)

        # Page/Modal se saare visible review blocks extract karein
        dom_reviews = await page.evaluate("""
            () => {
                const extracted = [];
                // Review containers ko target karein
                const nodes = document.querySelectorAll('[class*="review"], [class*="Review"], [class*="comment"]');
                nodes.forEach(node => {
                    const txt = (node.innerText || "").trim();
                    // Junk UI text filter karein aur sirf asli feedback rakhein
                    if (
                        txt.length >= 35 &&
                        txt.length <= 1200 &&
                        !txt.includes("Write a Review") &&
                        !txt.includes("Customer Reviews") &&
                        !txt.includes("Sort by")
                    ) {
                        extracted.push(txt);
                    }
                });
                return Array.from(new Set(extracted));
            }
        """)

        # Sabhi reviews ko combine aur deduplicate karein
        seen_comments = set()
        
        for r in json_ld_reviews:
            if r["comment"] not in seen_comments:
                seen_comments.add(r["comment"])
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "overall_rating": overall_rating,
                    "author": r["author"],
                    "user_rating": r["user_rating"],
                    "review_comment": r["comment"]
                })

        for raw_txt in dom_reviews:
            cleaned = clean_text(raw_txt)
            # Duplicate substring check
            if cleaned not in seen_comments and not any(cleaned in s or s in cleaned for s in seen_comments):
                seen_comments.add(cleaned)
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "overall_rating": overall_rating,
                    "author": "Verified User",
                    "user_rating": overall_rating,
                    "review_comment": cleaned
                })

        # Agar kisi naye product par 0 reviews hain, tab bhi uski product detail save karein
        if not rows and title:
            rows.append({
                "product_name": title,
                "product_url": url,
                "price_inr": price,
                "protein_per_scoop": protein,
                "overall_rating": overall_rating,
                "author": "",
                "user_rating": "",
                "review_comment": "No reviews yet"
            })

    except Exception as e:
        print(f"Error on {url}: {e}")
    finally:
        await page.close()

    return rows


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            viewport={"width": 1366, "height": 768},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )

        page = await context.new_page()
        urls = await get_product_urls(page)
        await page.close()

        master_data = []

        # Pehle 10 products ke saare reviews nikalne ke liye [:10] rakha hai; sabke liye [:10] hata dein
        for i, url in enumerate(urls[:10], start=1):
            print(f"[{i}/{len(urls[:10])}] Extracting full reviews from: {url}")
            product_rows = await scrape_product_and_reviews(context, url)
            master_data.extend(product_rows)

            # Har product ke baad CSV update karein (Crash-safe)
            if master_data:
                pd.DataFrame(master_data).to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

        await browser.close()
        print(f"\nComplete! Total {len(master_data)} rows saved in '{OUTPUT_CSV}'.")


if __name__ == "__main__":
    asyncio.run(main())
