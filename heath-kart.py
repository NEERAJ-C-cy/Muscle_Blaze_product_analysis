import asyncio
import json
import os
import re
import pandas as pd
from playwright.async_api import async_playwright

OUTPUT_CSV = "healthkart_mb_reviews.csv"
PROFILE_DIR = os.path.join(os.getcwd(), "hk_chrome_profile")
HK_HOME = "https://healthkart.com"


def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def extract_api_reviews(obj, collected: list):
    """HealthKart ke background JSON API responses se reviews aur ratings nikalta hai."""
    if isinstance(obj, dict):
        comment_text = ""
        for k in ["reviewDesc", "reviewText", "reviewBody", "comment", "review", "feedback"]:
            val = obj.get(k)
            if isinstance(val, str) and len(val.strip()) > 12:
                comment_text = clean_text(val)
                break

        if comment_text:
            rating = ""
            for rk in ["rating", "userRating", "starRating", "ratingValue", "score"]:
                if obj.get(rk) is not None:
                    rating = str(obj.get(rk))
                    break

            author = "Verified Buyer"
            for ak in ["userName", "author", "reviewerName", "name", "customerName"]:
                if isinstance(obj.get(ak), str) and obj.get(ak).strip():
                    author = clean_text(obj.get(ak))
                    break

            collected.append({
                "author": author,
                "user_rating": rating,
                "review_comment": comment_text
            })

        for v in obj.values():
            extract_api_reviews(v, collected)

    elif isinstance(obj, list):
        for item in obj:
            extract_api_reviews(item, collected)


async def search_and_get_hk_urls(page) -> list[str]:
    print("Opening HealthKart...")
    await page.goto(HK_HOME, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(3000)

    # Search input box dhundhein aur "muscleblaze whey protein" search karein
    search_input = page.locator("input[placeholder*='Search'], input[type='search'], input[type='text']").first
    await search_input.click()
    await search_input.fill("muscleblaze whey protein")
    await search_input.press("Enter")
    await page.wait_for_timeout(4000)

    # Scroll karke search results load karein
    for _ in range(4):
        await page.evaluate("window.scrollBy(0, 1200)")
        await page.wait_for_timeout(1200)

    # Saare product links nikalna
    links = await page.evaluate("""
        () => Array.from(document.querySelectorAll('a'))
                   .map(a => ({ href: a.href.split('?')[0], text: (a.innerText || '').toLowerCase() }))
                   .filter(item => item.href.includes('https://healthkart.com'))
    """)

    unique_urls = []
    for item in links:
        u = item["href"]
        if u not in unique_urls and ("whey" in u.lower() or "whey" in item["text"]):
            unique_urls.append(u)

    print(f"Found {len(unique_urls)} MuscleBlaze Whey URLs on HealthKart.")
    return unique_urls


async def scrape_hk_product(page, url: str) -> list[dict]:
    api_reviews = []

    async def handle_response(response):
        try:
            if "json" in response.headers.get("content-type", "").lower():
                r_url = response.url.lower()
                if any(word in r_url for word in ["review", "rating", "feedback", "catalog"]):
                    data = await response.json()
                    extract_api_reviews(data, api_reviews)
        except Exception:
            pass

    page.on("response", handle_response)
    rows = []

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)

        title = ""
        h1 = page.locator("h1").first
        if await h1.is_visible():
            title = clean_text(await h1.inner_text())

        if not title or "whey" not in title.lower():
            return []

        body_text = await page.inner_text("body")
        price_match = re.search(r"₹\s*([\d,]+)", body_text)
        price = price_match.group(1).replace(",", "") if price_match else ""

        protein_match = re.search(r"(\d{2}\s*g)\s*(?:of\s*)?protein", body_text, re.IGNORECASE)
        protein = protein_match.group(1) if protein_match else "25g"

        overall_rating = ""
        rat_match = re.search(r"\b([3-5]\.\d)\s*(?:/\s*5|★|Ratings)", body_text)
        if rat_match:
            overall_rating = rat_match.group(1)

        # Page ke neeche scroll karein taaki reviews load hon
        for _ in range(5):
            await page.evaluate("window.scrollBy(0, 1000)")
            await page.wait_for_timeout(1000)

        # 'Read All Reviews' ya 'All Reviews' button click karein
        all_btn = page.locator("text=/All Reviews/i, button:has-text('More Reviews')").first
        if await all_btn.is_visible():
            try:
                await all_btn.scroll_into_view_if_needed()
                await all_btn.click()
                await page.wait_for_timeout(2500)
            except Exception:
                pass

        # Extra reviews load karne ke liye 'Load More' / 'Show More' click karein
        for _ in range(4):
            more_btn = page.locator("button:has-text('Load More'), button:has-text('Show More'), button:has-text('Next')").last
            if await more_btn.is_visible():
                try:
                    await more_btn.click()
                    await page.wait_for_timeout(1500)
                except Exception:
                    break
            else:
                break

        # DOM fallback: Visible review paragraphs uthayein
        dom_texts = await page.evaluate("""
            () => {
                const out = [];
                document.querySelectorAll('p, div, span').forEach(el => {
                    if (el.children.length === 0) {
                        const t = (el.innerText || '').trim();
                        if (t.length >= 25 && t.length <= 600) {
                            out.push(t);
                        }
                    }
                });
                return Array.from(new Set(out));
            }
        """)

        seen = set()
        junk = [
            "add to cart", "buy now", "delivery", "pincode", "fssai", "authenticity",
            "return policy", "manufactured", "country of origin", "customer care",
            "healthkart", "free shipping", "earn hk cash", "offers available", "consult"
        ]

        # 1. API captured reviews
        for r in api_reviews:
            c = r["review_comment"]
            if c not in seen and not any(j in c.lower() for j in junk):
                seen.add(c)
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "overall_rating": overall_rating,
                    "author": r["author"],
                    "user_rating": r["user_rating"] or overall_rating,
                    "review_comment": c
                })

        # 2. DOM fallback (agar API se 0 reviews aaye hon)
        if not rows:
            for raw in dom_texts:
                c = clean_text(raw)
                if (
                    c not in seen
                    and len(c.split()) >= 6
                    and not any(j in c.lower() for j in junk)
                ):
                    seen.add(c)
                    rows.append({
                        "product_name": title,
                        "product_url": url,
                        "price_inr": price,
                        "protein_per_scoop": protein,
                        "overall_rating": overall_rating,
                        "author": "Verified Buyer",
                        "user_rating": overall_rating,
                        "review_comment": c
                    })

        print(f"   -> {title[:45]} | Reviews Captured: {len(rows)}")

    except Exception as e:
        print(f"   -> Error on {url}: {e}")
    finally:
        page.remove_listener("response", handle_response)

    return rows


async def main():
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=False,
            viewport={"width": 1366, "height": 768},
            args=["--disable-blink-features=AutomationControlled"]
        )
        page = context.pages[0] if context.pages else await context.new_page()

        urls = await search_and_get_hk_urls(page)
        all_rows = []

        for idx, url in enumerate(urls[:10], start=1):
            print(f"[{idx}/{len(urls[:10])}] Scraping: {url}")
            prod_rows = await scrape_hk_product(page, url)
            all_rows.extend(prod_rows)

            if all_rows:
                pd.DataFrame(all_rows).to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

        await context.close()
        print(f"\nDONE! Total {len(all_rows)} rows saved in '{OUTPUT_CSV}'.")


if __name__ == "__main__":
    asyncio.run(main())
