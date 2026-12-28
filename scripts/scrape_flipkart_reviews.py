import asyncio
import json
import os
import re
import pandas as pd
from playwright.async_api import async_playwright

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "data", "raw", "flipkart")
OUTPUT_JSON = os.path.join(OUTPUT_DIR, "flipkart_mb_reviews.json")
OUTPUT_CSV = os.path.join(OUTPUT_DIR, "flipkart_mb_reviews.csv")
PROFILE_DIR = os.path.join(PROJECT_ROOT, ".local", "browser_profiles", "flipkart")
FK_HOME = "https://flipkart.com"


def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def is_mb_whey(title: str) -> bool:
    t = title.lower()
    exclude = ["gainer", "mass", "bcaa", "peanut", "oats", "bar", "shaker", "multivitamin", "yeast"]
    return "muscleblaze" in t and "whey" in t and not any(w in t for w in exclude)


def extract_reviews_from_fk_json(node, collected: list):
    """Recursively scans Flipkart's JSON state/API responses for review objects."""
    if isinstance(node, dict):
        val = node.get("value") if isinstance(node.get("value"), dict) else node
        text = next(
            (val[k] for k in ("text", "reviewText", "review_text", "comment", "body", "reviewComment")
             if isinstance(val.get(k), str) and len(val[k].strip()) >= 10),
            ""
        )
        rating = next(
            (val[k] for k in ("rating", "ratingValue", "starRating", "stars")
             if val.get(k) is not None),
            None
        )
        author_obj = val.get("author") or val.get("reviewer") or val.get("customer")
        author = author_obj.get("name") if isinstance(author_obj, dict) else author_obj
        if not isinstance(author, str):
            author = val.get("authorName") or val.get("reviewerName") or val.get("userName")

        if text and rating is not None:
            rev_title = next(
                (val[k] for k in ("title", "reviewTitle", "heading")
                 if isinstance(val.get(k), str)),
                ""
            )
            location = ""
            if isinstance(val.get("location"), dict):
                location = val["location"].get("city", "")
            elif isinstance(val.get("location"), str):
                location = val["location"]

            date = val.get("created") or val.get("createdDate") or val.get("date") or val.get("submittedAt") or ""
            collected.append({
                "author": clean_text(author) if isinstance(author, str) and author.strip() else "Flipkart Customer",
                "user_rating": str(rating).replace(".0", ""),
                "review_title": clean_text(rev_title),
                "review_comment": clean_text(text),
                "location": clean_text(location),
                "created_date": clean_text(str(date))
            })

        for v in node.values():
            extract_reviews_from_fk_json(v, collected)

    elif isinstance(node, list):
        for item in node:
            extract_reviews_from_fk_json(item, collected)


async def get_flipkart_product_urls(page) -> list[str]:
    print("Opening Flipkart...")
    await page.goto(FK_HOME, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(3000)

    # Dismiss login popup if visible
    try:
        close_btn = page.locator("span[role='button']:has-text('✕'), button:has-text('✕')").first
        if await close_btn.is_visible():
            await close_btn.click()
            await page.wait_for_timeout(1000)
    except Exception:
        pass

    search_box = page.locator("input[name='q']").first
    await search_box.click()
    await search_box.fill("muscleblaze whey protein")
    await search_box.press("Enter")
    await page.wait_for_timeout(4000)

    for _ in range(4):
        await page.evaluate("window.scrollBy(0, 1200)")
        await page.wait_for_timeout(1000)

    links = await page.evaluate("""
        () => Array.from(document.querySelectorAll('a[href*="/p/"]')).map(a => ({
            href: a.href.split('?')[0],
            text: (a.innerText || a.getAttribute('title') || '').trim()
        }))
    """)

    unique_urls = []
    for item in links:
        u = item["href"]
        if "flipkart.com" in u and "/p/" in u and u not in unique_urls:
            if "muscleblaze" in u.lower() or "muscleblaze" in item["text"].lower():
                unique_urls.append(u)

    print(f"Found {len(unique_urls)} MuscleBlaze Whey URLs on Flipkart.")
    return unique_urls


async def extract_visible_reviews(page) -> list[dict]:
    """Extract review cards from the review page DOM as a fallback for JSON responses."""
    return await page.evaluate("""
        () => {
            const clean = (value) => (value || "").replace(/\\s+/g, " ").trim();
            const rows = [];
            const seen = new Set();

            const reviewLinks = Array.from(document.querySelectorAll(
                'a[href*="/product-reviews/"]'
            ));

            for (const link of reviewLinks) {
                const comment = clean(link.innerText);
                if (comment.length < 10 || seen.has(comment)) continue;
                if (/^(effect on body|nutrition|flavour|mixability|genuineness|quality)(\\s+\\d+(?:\\.\\d+)?)?$/i.test(comment)) continue;

                let card = link;
                let cardText = "";
                for (let i = 0; i < 7 && card && card.parentElement; i++) {
                    card = card.parentElement;
                    const candidate = card.innerText || "";
                    const collapsed = clean(candidate);
                    if (collapsed.length > comment.length && collapsed.length <= 3000) {
                        cardText = candidate;
                        if (/\\n[1-5]\\n/i.test(candidate)) break;
                    }
                }

                const lines = cardText.split("\\n").map(clean).filter(Boolean);
                let rating = "";
                let title = "";
                let date = "";
                let author = "Flipkart Customer";

                for (let i = 0; i < lines.length; i++) {
                    if (/^[1-5]$/.test(lines[i])) {
                        rating = lines[i];
                        title = lines[i + 1] || "";
                        break;
                    }
                }

                const dateLine = lines.find(line =>
                    /(?:ago|months?|years?|days?|weeks?)$/i.test(line)
                );
                if (dateLine) date = dateLine;

                const commentIndex = lines.findIndex(line => line === comment);
                if (commentIndex >= 0) {
                    for (let i = commentIndex + 1; i < lines.length; i++) {
                        if (/^[1-5]$/.test(lines[i]) || /^\\d+$/.test(lines[i])) continue;
                        if (/helpful|report abuse/i.test(lines[i])) break;
                        if (lines[i].length >= 2) {
                            author = lines[i];
                            break;
                        }
                    }
                }

                if (rating) {
                    seen.add(comment);
                    rows.push({
                        author,
                        user_rating: rating,
                        review_title: title,
                        review_comment: comment,
                        location: "",
                        created_date: date
                    });
                }
            }

            if (rows.length === 0) {
                const allText = clean(document.body.innerText);
                const blocks = allText.split(/\\n(?=.{0,40}(?:Certified Buyer|Flipkart Customer))/i);
                for (const block of blocks) {
                    const ratingMatch = block.match(/(?:^|\\n)\\s*([1-5])(?:\\.0)?\\s*(?:\\n|★)/);
                    const lines = block.split("\\n").map(clean).filter(x => x.length >= 10);
                    if (ratingMatch && lines.length) {
                        const comment = lines.find(x =>
                            x.length >= 25 &&
                            !/^\\d(?:\\.0)?$/.test(x) &&
                            !/^CERTIFIED BUYER/i.test(x)
                        );
                        if (comment && !seen.has(comment)) {
                            seen.add(comment);
                            rows.push({
                                author: "Flipkart Customer",
                                user_rating: ratingMatch[1],
                                review_title: "",
                                review_comment: comment,
                                location: "",
                                created_date: ""
                            });
                        }
                    }
                }
            }
            return rows;
        }
    """)


async def scrape_product_via_json(page, prod_url: str) -> dict | None:
    raw_json_reviews = []

    # Network interceptor for Flipkart's internal JSON APIs
    async def handle_response(response):
        try:
            r_url = response.url.lower()
            if any(k in r_url for k in ["/api/4/page/fetch", "/api/3/page/dynamic", "review"]):
                if "json" in response.headers.get("content-type", "").lower():
                    payload = await response.json()
                    extract_reviews_from_fk_json(payload, raw_json_reviews)
        except Exception:
            pass

    page.on("response", handle_response)

    try:
        await page.goto(prod_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)

        # 1. Extract product metadata & initial reviews from window.__INITIAL_STATE__
        initial_state = await page.evaluate("""
            () => {
                try {
                    return window.__INITIAL_STATE__ || null;
                } catch (e) {
                    return null;
                }
            }
        """)

        if initial_state:
            extract_reviews_from_fk_json(initial_state, raw_json_reviews)

        # Also check JSON-LD scripts if present
        ld_scripts = await page.evaluate("""
            () => Array.from(document.querySelectorAll('script[type="application/ld+json"]'))
                       .map(s => s.innerText)
        """)
        for s in ld_scripts:
            try:
                extract_reviews_from_fk_json(json.loads(s), raw_json_reviews)
            except Exception:
                pass

        # Get Product Title & Basic Specs
        title = ""
        h1 = page.locator("h1").first
        if await h1.is_visible():
            title = clean_text(await h1.inner_text())

        if not title or not is_mb_whey(title):
            print(f"   -> Skipping non-whey product: {title[:45]}")
            return None

        body_text = await page.inner_text("body")
        price_match = re.search(r"₹\s*([\d,]+)", body_text)
        price = price_match.group(1).replace(",", "") if price_match else ""

        protein_match = re.search(r"(\d{2}\s*g)\s*(?:of\s*)?protein", body_text, re.IGNORECASE)
        protein_per_scoop = protein_match.group(1) if protein_match else "25g"

        overall_rating = ""
        rat_match = re.search(r"\b([3-5]\.\d)\s*(?:\||\n|★|Ratings)", body_text)
        if rat_match:
            overall_rating = rat_match.group(1)

        # 2. Scroll down to trigger lazy-loaded review API requests
        for _ in range(6):
            await page.evaluate("window.scrollBy(0, 1000)")
            await page.wait_for_timeout(1000)

        raw_json_reviews.extend(await extract_visible_reviews(page))

        # 3. Locate '/product-reviews/' URL and fetch pages 1 to 3 to capture their JSON payloads
        all_reviews_href = await page.evaluate("""
            () => {
                const links = Array.from(document.querySelectorAll('a[href*="/product-reviews/"]'));
                const allReviews = links.find(el =>
                    el.href.includes("lid") &&
                    el.href.includes("marketplace=FLIPKART")
                );
                if (allReviews) return allReviews.href;

                const first = links.find(el => el.href.includes("lid"));
                return first ? first.href : '';
            }
        """)

        if all_reviews_href:
            sep = "&" if "?" in all_reviews_href else "?"
            for page_num in range(1, 4):
                rev_url = f"{all_reviews_href}{sep}page={page_num}"
                try:
                    await page.goto(rev_url, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_timeout(2500)

                    rev_state = await page.evaluate("() => window.__INITIAL_STATE__ || null")
                    if rev_state:
                        extract_reviews_from_fk_json(rev_state, raw_json_reviews)
                    raw_json_reviews.extend(await extract_visible_reviews(page))
                except Exception:
                    break

        # 4. Deduplicate extracted JSON reviews
        seen = set()
        clean_reviews = []
        for r in raw_json_reviews:
            c = r["review_comment"]
            if c and c not in seen:
                seen.add(c)
                clean_reviews.append(r)

        print(f"   -> {title[:45].encode('ascii', 'replace').decode()} | Price: INR {price} | Reviews Captured: {len(clean_reviews)}")

        return {
            "product_name": title,
            "product_url": prod_url,
            "price_inr": price,
            "protein_per_scoop": protein_per_scoop,
            "overall_rating": overall_rating,
            "total_reviews_extracted": len(clean_reviews),
            "reviews": clean_reviews
        }

    except Exception as e:
        print(f"   -> Error on {prod_url}: {e}")
        return None
    finally:
        page.remove_listener("response", handle_response)


async def main():
    async with async_playwright() as p:
        structured_json_data = []
        flat_csv_rows = []
        context = None

        try:
            context = await p.chromium.launch_persistent_context(
                user_data_dir=PROFILE_DIR,
                headless=False,
                viewport={"width": 1366, "height": 768},
                args=["--disable-blink-features=AutomationControlled"]
            )
            page = context.pages[0] if context.pages else await context.new_page()

            urls = await get_flipkart_product_urls(page)

            # Scrapes first 10 MuscleBlaze Whey URLs (remove [:10] for all)
            for idx, url in enumerate(urls[:10], start=1):
                print(f"[{idx}/{len(urls[:10])}] Fetching JSON for: {url}")
                product_obj = await scrape_product_via_json(page, url)

                if product_obj:
                    structured_json_data.append(product_obj)

                    for rev in product_obj["reviews"]:
                        flat_csv_rows.append({
                            "product_name": product_obj["product_name"],
                            "product_url": product_obj["product_url"],
                            "price_inr": product_obj["price_inr"],
                            "protein_per_scoop": product_obj["protein_per_scoop"],
                            "overall_rating": product_obj["overall_rating"],
                            "author": rev["author"],
                            "user_rating": rev["user_rating"],
                            "review_title": rev["review_title"],
                            "review_comment": rev["review_comment"],
                            "location": rev["location"],
                            "created_date": rev["created_date"]
                        })

            with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
                json.dump(structured_json_data, f, ensure_ascii=False, indent=2)

            if flat_csv_rows:
                pd.DataFrame(flat_csv_rows).to_csv(
                    OUTPUT_CSV,
                    index=False,
                    encoding="utf-8-sig"
                )

            print(
                f"\nDONE! Saved {len(structured_json_data)} products to '{OUTPUT_JSON}' "
                f"and {len(flat_csv_rows)} reviews to '{OUTPUT_CSV}'."
            )
        finally:
            if context:
                await context.close()


if __name__ == "__main__":
    asyncio.run(main())