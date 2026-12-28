import re
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
INTERIM_DIR = ROOT / "data" / "interim"
OUTPUT = ROOT / "data" / "processed" / "muscleblaze_ml_reviews.csv"

SOURCE_FILES = [
    RAW_DIR / "amazon" / "amazon_muscleblaze_reviews.csv",
    RAW_DIR / "flipkart" / "flipkart_mb_reviews.csv",
    RAW_DIR / "healthkart" / "healthkart_mb_reviews.csv",
    RAW_DIR / "healthkart" / "healthkart_muscleblaze_whey_full_dataset.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_all_reviews.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_all_whey_reviews.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_all_types.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_comments_dataset.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_products.csv",
    RAW_DIR / "muscleblaze" / "muscleblaze_reviews.csv",
    RAW_DIR / "muscleblaze" / "only_whay_protien.csv",
    INTERIM_DIR / "muscleblaze_whey_clean_master.csv",
    INTERIM_DIR / "muscleblaze_whey_master.csv",
]

UI_PATTERNS = [
    r"^customer reviews\b",
    r"^based on \d",
    r"^\d+\s*star\s",
    r"^taste\s+\d",
    r"^we would love to know",
    r"^all flavour",
    r"^reviews$",
    r"^add to cart$",
    r"^buy now$",
    r"^write a review",
    r"^load more",
    r"^sort by",
    r"^delivery by",
    r"^0% interest",
    r"^free shipping",
    r"^get upto",
    r"^flat rs",
    r"^cashback",
    r"^helpful report abuse",
    r"\breport abuse\b",
    r"customer care",
]


def clean_text(value):
    if pd.isna(value):
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text


def normalize_text(value):
    text = clean_text(value).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_real_review(text):
    if len(text) < 10:
        return False
    words = re.findall(r"\b[\w]+\b", text)
    if len(words) < 3:
        return False
    lowered = text.lower()
    if any(re.search(pattern, lowered) for pattern in UI_PATTERNS):
        return False
    if lowered.startswith("muscleblaze ") and " reviews" in lowered:
        return False
    return True


def rating_value(row):
    for column in ("user_rating", "rating", "overall_rating"):
        if column in row and pd.notna(row[column]):
            match = re.search(r"([1-5](?:\.\d+)?)", str(row[column]))
            if match:
                return float(match.group(1))
    return None


def sentiment_value(row, rating):
    existing = clean_text(row.get("sentiment")) if "sentiment" in row else ""
    if existing:
        lowered = existing.lower()
        if lowered in ("positive", "negative", "neutral"):
            return lowered
    if rating is None:
        text = text_value(row).lower()
        negative_terms = (
            "bad", "worst", "bloating", "gas", "fake", "damaged", "overpriced",
            "chalk", "waste", "disappoint", "disappointed", "stomach pain",
            "not good", "terrible", "broken", "leak", "smell", "vomit"
        )
        positive_terms = (
            "good", "best", "great", "excellent", "amazing", "love", "taste",
            "nice", "effective", "genuine", "authentic", "smooth", "recommend",
            "helpful", "value for money", "mixes", "mixability", "recovery"
        )
        negative_hits = sum(term in text for term in negative_terms)
        positive_hits = sum(term in text for term in positive_terms)
        if negative_hits > positive_hits:
            return "negative"
        if positive_hits > 0:
            return "positive"
        return "neutral"
    if rating <= 2:
        return "negative"
    if rating == 3:
        return "neutral"
    return "positive"


def text_value(row):
    for column in ("review_comment", "review_text", "comment", "text", "feedback"):
        if column in row and pd.notna(row[column]):
            value = clean_text(row[column])
            if value:
                return value
    return ""


def source_for(filename):
    lower = filename.lower()
    if "amazon" in lower:
        return "amazon"
    if "flipkart" in lower:
        return "flipkart"
    if "healthkart" in lower:
        return "healthkart"
    return "muscleblaze"


def main():
    rows = []
    skipped = {}

    for path in SOURCE_FILES:
        if not path.exists() or path.name == "muscleblaze_products.csv":
            continue
        try:
            frame = pd.read_csv(path, encoding="utf-8-sig")
        except Exception as exc:
            skipped[path.name] = f"read_error: {exc}"
            continue

        if not any(
            column in frame.columns
            for column in ("review_comment", "review_text", "comment", "text", "feedback")
        ):
            skipped[path.name] = "no review text column"
            continue

        source = source_for(path.name)
        accepted = 0
        for _, raw_row in frame.iterrows():
            row = raw_row.to_dict()
            text = text_value(row)
            if not is_real_review(text):
                continue

            product = clean_text(row.get("product_name", ""))
            rating = rating_value(row)
            rows.append({
                "source": source,
                "product_name": product,
                "price_inr": clean_text(row.get("price_inr", row.get("price", ""))),
                "protein_per_scoop": clean_text(row.get("protein_per_scoop", "")),
                "author": clean_text(row.get("author", "Anonymous")),
                "rating": rating if rating is not None else "",
                "sentiment": sentiment_value(row, rating),
                "review_title": clean_text(row.get("review_title", "")),
                "review_text": clean_text(text),
                "created_date": clean_text(row.get("created_date", row.get("date", ""))),
                "verified_purchase": clean_text(row.get("verified_purchase", "")),
                "aspect": clean_text(row.get("aspect", "")),
            })
            accepted += 1
        skipped[path.name] = f"accepted {accepted} rows"

    combined = pd.DataFrame(rows)
    if combined.empty:
        combined = pd.DataFrame(columns=[
            "source", "product_name", "price_inr", "protein_per_scoop",
            "author", "rating", "sentiment", "review_title", "review_text",
            "created_date", "verified_purchase", "aspect",
        ])

    combined["rating"] = pd.to_numeric(combined["rating"], errors="coerce")
    combined["dedupe_key"] = (
        combined["product_name"].fillna("").map(normalize_text)
        + "|"
        + combined["review_text"].fillna("").map(normalize_text)
    )
    combined = combined.drop_duplicates(subset=["dedupe_key"], keep="first")
    combined = combined.drop(columns=["dedupe_key"])
    combined = combined.drop_duplicates(subset=["review_text", "product_name"], keep="first")
    combined = combined.reset_index(drop=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(OUTPUT, index=False, encoding="utf-8-sig")

    print(f"Created {OUTPUT}")
    print(f"Final rows: {len(combined)}")
    print("Source counts:")
    print(combined["source"].value_counts().to_string())
    print("Sentiment counts:")
    print(combined["sentiment"].value_counts().to_string())
    print("Processing summary:")
    for name, status in sorted(skipped.items()):
        print(f"  {name}: {status}")


if __name__ == "__main__":
    main()
