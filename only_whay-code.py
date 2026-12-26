import os
import re
import time
import pandas as pd
from playwright.sync_api import sync_playwright

def parse_flipkart_new_ui(full_text, product_name):
    """Flipkart के नए UI टेक्स्ट से हर रिव्यू, स्टार रेटिंग और कमेंट अलग करता है"""
    extracted = []
    # 'Verified Buyer' या 'Verified Buyers' के आधार पर पेज को टुकड़ों में बांटें
    chunks = re.split(r"Verified Buyers?|Certified Buyers?", full_text)

    for chunk in chunks[:-1]:
        lines = [l.strip() for l in chunk.split("\n") if l.strip()]
        if len(lines) < 3:
            continue

        # पीछे से स्टार रेटिंग (1, 2, 3, 4 या 5) ढूँढें
        rating = None
        rating_idx = -1
        for i in range(len(lines) - 1, max(-1, len(lines) - 15), -1):
            clean_r = lines[i].replace("★", "").strip()
            if clean_r in ["1", "2", "3", "4", "5"]:
                rating = int(clean_r)
                rating_idx = i
                break

        if rating is not None and rating_idx != -1:
            review_block = lines[rating_idx + 1 :]
            # आखिरी लाइन में यूज़र का नाम होता है, उसे हटा दें
            if len(review_block) >= 3:
                review_block = review_block[:-1]

            review_text = (
                " ".join(review_block)
                .replace("READ MORE", "")
                .replace("More", "")
                .strip()
            )
            review_text = re.sub(r"\s+", " ", review_text)

            if len(review_text) > 12:
                sentiment = (
                    "Positive"
                    if rating >= 4
                    else ("Neutral" if rating == 3 else "Negative")
                )
                extracted.append({
                    "product_name": product_name,
                    "price_inr": 3899,
                    "protein_per_scoop": "25g",
                    "rating": rating,
                    "sentiment": sentiment,
                    "aspect": "General",
                    "review_text": review_text,
                })

    return extracted

def scrape_flipkart_react_ui(max_pages_per_product=15):
    new_reviews = []
    master_file = "muscleblaze_whey_clean_master.csv"
    profile_dir = "flipkart_chrome_profile"

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=False,
            slow_mo=150,
            viewport={"width": 1366, "height": 768},
        )
        page = context.pages[0] if context.pages else context.new_page()

        print("Opening Flipkart...")
        page.goto(
            "https://flipkart.com",
            timeout=60000,
            wait_until="domcontentloaded",
        )
        page.wait_for_timeout(3000)

        try:
            page.keyboard.press("Escape")
        except Exception:
            pass

        search_box = page.locator("input[name='q']").first
        search_box.fill("muscleblaze whey protein")
        search_box.press("Enter")
        page.wait_for_timeout(4000)

        anchors = page.locator("a[href*='/p/']").all()
        mb_products = []
        seen_pids = set()

        for a in anchors:
            href = a.get_attribute("href")
            if not href:
                continue
            slug = href.split("/")[1].lower() if "/" in href else ""
            if slug.startswith("muscleblaze-") and "whey" in slug:
                pid_match = re.search(r"pid=([A-Z0-9]+)", href)
                if pid_match and pid_match.group(1) not in seen_pids:
                    seen_pids.add(pid_match.group(1))
                    full_prod_url = (
                        "https://flipkart.com" + href
                        if href.startswith("/")
                        else href
                    )
                    clean_name = (
                        slug.replace("muscleblaze-", "")
                        .replace("-", " ")
                        .title()[:45]
                    )
                    mb_products.append((clean_name, full_prod_url))

        print(
            f"Total Pure MuscleBlaze Whey Products Found: {len(mb_products)}"
        )

        for idx, (prod_name, prod_url) in enumerate(
            mb_products[:8], start=1
        ):
            print(
                f"\n[{idx}/{min(8, len(mb_products))}] Opening Product: {prod_name}"
            )
            try:
                page.goto(
                    prod_url, timeout=45000, wait_until="domcontentloaded"
                )
                page.wait_for_timeout(3000)

                
                for _ in range(5):
                    page.mouse.wheel(0, 1200)
                    page.wait_for_timeout(700)

                
                arrow_link = page.locator(
                    "div:has-text('Ratings and reviews') >> xpath=following-sibling::a"
                ).first
                if arrow_link.count() == 0:
                    
                    arrow_link = page.locator(
                        "a[href*='product-reviews']"
                    ).first

                if arrow_link.count() > 0:
                    arrow_link.click()
                    page.wait_for_timeout(3500)
                    print(f"  Opened Reviews Page: {page.url[:65]}...")
                else:
                    print(
                        "  Ratings and reviews arrow not found, reading current page..."
                    )

                # अब पेज 1 से max_pages_per_product तक स्क्रैप करें
                for pg in range(1, max_pages_per_product + 1):
                    # नीचे स्क्रॉल करें ताकि सभी रिव्यू रेंडर हो जाएं
                    for _ in range(3):
                        page.mouse.wheel(0, 1500)
                        page.wait_for_timeout(600)

                    page_text = page.locator("body").inner_text()
                    page_reviews = parse_flipkart_new_ui(page_text, prod_name)

                    new_reviews.extend(page_reviews)
                    print(
                        f"  Page {pg}: +{len(page_reviews)} reviews (Total new: {len(new_reviews)})"
                    )

                    if len(page_reviews) == 0:
                        break

                    # अगले पेज पर जाने के लिए 'Next' या अगला पेज नंबर क्लिक करें
                    next_clicked = False
                    for sel in [
                        f"a:text-is('{pg + 1}')",
                        f"div:text-is('{pg + 1}')",
                        "a:has-text('Next')",
                        "span:has-text('Next')",
                    ]:
                        btn = page.locator(sel).last
                        if btn.is_visible():
                            btn.click()
                            page.wait_for_timeout(2500)
                            next_clicked = True
                            break

                    if not next_clicked:
                        break

            except Exception as e:
                print(f"  Error on {prod_name}: {e}")
                continue

        context.close()

    if new_reviews:
        new_df = pd.DataFrame(new_reviews)
        if os.path.exists(master_file):
            old_df = pd.read_csv(master_file)
            combined_df = pd.concat([old_df, new_df], ignore_index=True)
        else:
            combined_df = new_df

        combined_df = combined_df.drop_duplicates(subset=["review_text"])
        combined_df.to_csv(master_file, index=False, encoding="utf-8")

        print("\n" + "=" * 50)
        print(
            f"SUCCESS! '{master_file}' now has {len(combined_df)} total unique MuscleBlaze reviews!"
        )
        print("\nSentiment Breakdown:")
        print(combined_df["sentiment"].value_counts())
    else:
        print(
            "\n0 reviews extracted. Try running the Amazon India script provided earlier."
        )

if __name__ == "__main__":
    scrape_flipkart_react_ui(max_pages_per_product=15)
