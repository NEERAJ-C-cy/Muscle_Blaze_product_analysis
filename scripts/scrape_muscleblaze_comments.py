import asyncio
import json
import re
import pandas as pd
from playwright.async_api import async_playwright
from pathlib import Path

CATEGORY_URL = "https://muscleblaze.com"
OUTPUT_CSV = Path(__file__).resolve().parents[1] / "data" / "raw" / "muscleblaze" / "muscleblaze_comments_dataset.csv"


def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def extract_comments_from_json(obj, found: list):
    """Kisi bhi nested API JSON response se review/comment text recursively nikalta hai."""
    if isinstance(obj, dict):
        # Common API keys jinme customer comments hote hain
        comment_keys = ["reviewBody", "comment", "review_text", "body", "content", "description", "feedback", "reviewText"]
        author_keys = ["author", "user_name", "reviewer_name", "name", "customer_name"]
        rating_keys = ["rating", "ratingValue", "score", "stars"]

        text_val = ""
        for k in comment_keys:
            if k in obj and isinstance(obj[k], str) and len(obj[k].strip()) > 15:
                text_val = clean_text(obj[k])
                break

        if text_val:
            author_val = "Verified Buyer"
            for ak in author_keys:
                if ak in obj:
                    if isinstance(obj[ak], dict):
                        author_val = clean_text(obj[ak].get("name", "Verified Buyer"))
                    elif isinstance(obj[ak], str):
                        author_val = clean_text(obj[ak])
                    break

            rating_val = ""
            for rk in rating_keys:
                if rk in obj and obj[rk] is not None:
                    rating_val = str(obj[rk])
                    break

            found.append({
                "author": author_val,
                "user_rating": rating_val,
                "comment": text_val
            })

        for v in obj.values():
            extract_comments_from_json(v, found)

    elif isinstance(obj, list):
        for item in obj:
            extract_comments_from_json(item, found)


async def get_product_urls(page) -> list[str]:
    await page.goto(CATEGORY_URL, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(3000)

    for _ in range(4):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(1500)

    hrefs = await page.evaluate("""
        () => Array.from(document.querySelectorAll('a[href*="/sv/"]'))
                   .map(a => a.href.split('#')[0])
    """)
    return list(dict.fromkeys([u for u in hrefs if "/sv/" in u]))


async def scrape_product_with_comments(context, url: str) -> list[dict]:
    page = await context.new_page()
    api_captured_comments = []

    # 1. Background Network Sniffer: Review API responses ko directly capture karein
    async def handle_response(response):
        try:
            res_url = response.url.lower()
            if any(word in res_url for word in ["review", "rating", "feedback", "comment", "yotpo", "judge", "stamped"]):
                if "json" in response.headers.get("content-type", ""):
                    data = await response.json()
                    extract_comments_from_json(data, api_captured_comments)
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

        body_text = await page.inner_text("body")
        price_match = re.search(r"₹\s*([\d,]+)", body_text)
        price = price_match.group(1).replace(",", "") if price_match else ""

        protein_match = re.search(r"(\d{2}\s*g)\s*(?:of\s*)?protein", body_text, re.IGNORECASE)
        protein = protein_match.group(1) if protein_match else ""

        # Step-by-step neeche scroll karein taaki lazy-loaded review widget trigger ho
        for step in [0.3, 0.6, 0.8, 1.0]:
            await page.evaluate(f"window.scrollTo(0, document.body.scrollHeight * {step})")
            await page.wait_for_timeout(1500)

        # 'All Reviews' ya 'Load More' buttons par click karein
        for _ in range(5):
            btn = page.locator(
                "button:has-text('All Reviews'), a:has-text('All Reviews'), "
                "button:has-text('More Reviews'), button:has-text('Load More')"
            ).first
            if await btn.is_visible():
                try:
                    await btn.scroll_into_view_if_needed()
                    await btn.click()
                    await page.wait_for_timeout(2000)
                except Exception:
                    break
            else:
                break

        # 2. Sabhi Frames (Main Page + Iframes) se visible comments extract karein
        dom_comments = []
        for frame in page.frames:
            try:
                texts = await frame.evaluate("""
                    () => {
                        const out = [];
                        // Paragraphs aur review body blocks scan karein
                        const candidates = document.querySelectorAll('p, div[class*="review"], div[class*="comment"], span[class*="review"]');
                        candidates.forEach(el => {
                            // Sirf leaf ya chhote text blocks lein taaki poora page copy na ho
                            if (el.children.length <= 3) {
                                const t = (el.innerText || "").trim();
                                if (t.length >= 25 && t.length <= 800) {
                                    out.push(t);
                                }
                            }
                        });
                        return out;
                    }
                """)
                dom_comments.extend(texts)
            except Exception:
                continue

        # 3. Combine & Clean: API comments + Filtered DOM comments
        seen = set()
        junk_phrases = [
            "add to cart", "buy now", "free shipping", "authenticity",
            "write a review", "terms & conditions", "privacy policy",
            "country of origin", "fssai", "manufactured by"
        ]

        # Pehle API se captured clean comments add karein
        for item in api_captured_comments:
            c = item["comment"]
            if c not in seen and not any(j in c.lower() for j in junk_phrases):
                seen.add(c)
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "author": item["author"],
                    "user_rating": item["user_rating"],
                    "comment": c
                })

        # Phir DOM/Iframe se mile comments add karein
        for raw_c in dom_comments:
            c = clean_text(raw_c)
            if (
                c not in seen
                and len(c.split()) >= 5  # Kam se kam 5 words ka asli sentence ho
                and not any(j in c.lower() for j in junk_phrases)
                and not any(c in s or s in c for s in seen)
            ):
                seen.add(c)
                rows.append({
                    "product_name": title,
                    "product_url": url,
                    "price_inr": price,
                    "protein_per_scoop": protein,
                    "author": "Verified User",
                    "user_rating": "",
                    "comment": c
                })

        print(f"   -> Captured {len(rows)} comments for: {title[:45]}")

    except Exception as e:
        print(f"   -> Error on {url}: {e}")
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

        print(f"Found {len(urls)} product URLs. Starting extraction...")
        all_rows = []

        # Pehle 8 products test karein; sabke liye [:8] hata dein
        for idx, url in enumerate(urls[:8], start=1):
            print(f"[{idx}/{len(urls[:8])}] Checking: {url}")
            product_rows = await scrape_product_with_comments(context, url)
            all_rows.extend(product_rows)

            if all_rows:
                pd.DataFrame(all_rows).to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

        await browser.close()
        print(f"\nFinished! Total {len(all_rows)} comments saved to '{OUTPUT_CSV}'.")


if __name__ == "__main__":
    asyncio.run(main())
