import asyncio
import os
import re
import pandas as pd
from playwright.async_api import async_playwright

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_CSV = os.path.join(
    PROJECT_ROOT, "data", "raw", "healthkart", "healthkart_mb_reviews.csv"
)
PROFILE_DIR = os.path.join(PROJECT_ROOT, ".local", "browser_profiles", "healthkart")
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

    # HealthKart redirects the search term to this brand/category page.
    search_url = "https://www.healthkart.com/muscleblaze-whey-protein?navKey=SCT-snt-pt-wp&brands=539"
    await page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(5000)

    for _ in range(5):
        await page.evaluate("window.scrollBy(0, 1400)")
        await page.wait_for_timeout(1000)

    links = await page.evaluate("""
        () => Array.from(document.querySelectorAll('a'))
                   .map(a => ({ href: a.href.split('?')[0], text: (a.innerText || '').trim() }))
                   .filter(item => item.href.includes('/sv/') && /muscleblaze/i.test(item.text))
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

        # HealthKart's review section exposes a "Load 4,014 more reviews" button.
        for _ in range(20):
            more_btn = page.locator("text=/Load .*more reviews/i").last
            if await more_btn.is_visible(timeout=1000):
                try:
                    await more_btn.scroll_into_view_if_needed()
                    await more_btn.click()
                    await page.wait_for_timeout(1500)
                except Exception:
                    break
            else:
                break

        # Parse HealthKart's visible review cards, including author, rating and date.
        dom_texts = await page.evaluate("""
            () => {
                const clean = value => (value || '').replace(/\\s+/g, ' ').trim();
                const body = document.body.innerText || '';
                const start = body.indexOf('Customer Reviews');
                const end = body.indexOf('Similar Products');
                const section = body.slice(start >= 0 ? start : 0, end >= 0 ? end : body.length);
                const lines = section.split('\\n').map(clean).filter(Boolean);
                const out = [];
                const seen = new Set();

                for (let i = 0; i < lines.length - 4; i++) {
                    if (!/^([1-5])$/.test(lines[i])) continue;

                    const date = lines[i + 1] || '';
                    if (!/^\\d{1,2}\\s+[A-Za-z]{3}\\s+\\d{4}$/.test(date)) continue;

                    const rating = lines[i];
                    const author = i > 0 ? lines[i - 1] : 'Verified Buyer';
                    const variant = lines[i + 2] || '';
                    const title = lines[i + 3] || '';
                    const comment = lines[i + 4] || '';

                    if (
                        comment.length >= 8 &&
                        comment.length <= 1000 &&
                        !/^(load|helpful|report abuse|write a review)/i.test(comment) &&
                        !seen.has(comment)
                    ) {
                        seen.add(comment);
                        out.push({
                            author,
                            user_rating: rating,
                            review_title: title,
                            review_comment: comment,
                            created_date: date,
                            variant
                        });
                    }
                }
                return out;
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

        # 2. Visible DOM review cards
        for review in dom_texts:
            c = clean_text(review["review_comment"])
            if c not in seen and not any(j in c.lower() for j in junk):
                seen.add(c)
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "overall_rating": overall_rating,
                    "author": review["author"],
                    "user_rating": review["user_rating"] or overall_rating,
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
                frame = pd.DataFrame(all_rows).drop_duplicates(
                    subset=["product_name", "review_comment"],
                    keep="first"
                )
                frame.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

        await context.close()
        final_frame = pd.DataFrame(all_rows).drop_duplicates(
            subset=["product_name", "review_comment"],
            keep="first"
        )
        final_frame.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
        print(f"\nDONE! Total {len(final_frame)} unique rows saved in '{OUTPUT_CSV}'.")


if __name__ == "__main__":
    asyncio.run(main())
