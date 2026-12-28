"""Levi's 511 products and reviews from the Amazon Reviews 2023 dataset (McAuley Lab).
Creates products.csv and reviews.csv. Needs Python 3 only.
"""
import csv, gzip, io, json, re, urllib.request
from pathlib import Path
from datetime import datetime, timezone

BASE = "https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/"
META = BASE + "meta_categories/meta_Clothing_Shoes_and_Jewelry.jsonl.gz"  
REVIEWS = BASE + "review_categories/Clothing_Shoes_and_Jewelry.jsonl.gz"
MAX_REVIEWS = 100
PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "data" / "external" / "amazon_reviews_2023"

def rows(url):
    with urllib.request.urlopen(url) as resp, gzip.GzipFile(fileobj=resp) as gz:
        for i, line in enumerate(io.TextIOWrapper(gz, encoding="utf-8"), 1):
            if i % 500_000 == 0:
                print(f"  {i:,} lines read")
            yield json.loads(line)

def is_match(m):
    title = (m.get("title") or "").lower()
    brand = (title + " " + (m.get("store") or "")).lower()
    return ("levi" in brand and re.search(r"\b511\b", title) is not None
            and not re.search(r"\b(boys?|girls?|women'?s?|kids?|shorts?)\b", title))

def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ids = set()
    print("Step 1: finding products")
    with open(OUTPUT_DIR / "products.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["parent_asin", "title", "brand_store", "price_usd", "average_rating",
                    "rating_number", "features", "details"])
        for m in rows(META):
            if is_match(m):
                ids.add(m["parent_asin"])
                w.writerow([m["parent_asin"], m.get("title"), m.get("store"), m.get("price"),
                            m.get("average_rating"), m.get("rating_number"),
                            " | ".join(m.get("features") or []),
                            json.dumps(m.get("details") or {}, ensure_ascii=False)])
    print(f"Found {len(ids)} products")
    if not ids:
        return

    print("Step 2: collecting reviews")
    n = 0
    with open(OUTPUT_DIR / "reviews.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["parent_asin", "rating", "title", "review_text", "date", "verified_purchase"])
        for r in rows(REVIEWS):
            if r.get("parent_asin") in ids and (r.get("text") or "").strip():
                day = datetime.fromtimestamp(r["timestamp"] / 1000, tz=timezone.utc).date()
                # user_id is deliberately not saved
                w.writerow([r["parent_asin"], r["rating"], r.get("title"), r["text"],
                            day, r.get("verified_purchase")])
                n += 1
                if n >= MAX_REVIEWS:
                    break
    print(f"Saved {n} reviews")

if __name__ == "__main__":
    main()  