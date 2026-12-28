import pandas as pd
import numpy as np
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_CSV = PROJECT_ROOT / "data" / "raw" / "muscleblaze" / "muscleblaze_reviews.csv"
OUTPUT_CSV = PROJECT_ROOT / "data" / "interim" / "muscleblaze_model_ready_2.csv"

df = pd.read_csv(SOURCE_CSV, encoding="utf-8-sig")
print(f"Loaded: {len(df)} rows")

REVIEW_HEAD = re.compile(
    r"(?P<name>(?:[A-Z][A-Za-z0-9._'-]*)(?:\s+[A-Z][A-Za-z0-9._'-]*){0,2})\s+"
    r"(?P<rating>[1-5])\s+"
    r"(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"(?P<day>\d{1,2}),?\s+"
    r"(?P<year>\d{4})\b"
    r"(?P<rest>.*)"
)

SEPARATOR = re.compile(
    r"\s*(?:\d+\s+people found this helpful\s+)?Helpful\s+Report Abuse\s*",
    re.IGNORECASE,
)

JUNK_LINE = re.compile(
    r"^(Customer Reviews|Based on [\d,]+ customer ratings|"
    r"\d star \d+%|Taste \d|Mixability \d|Efficacy \d|Value for money|"
    r"We would love to know|All Flavour|Sort by|"
    r"MuscleBlaze .* Reviews$|Wing [A-C],|BRIGHT LIFECARE|"
    r"Sapiens Labs|BACFO|Maxcure|Customer care|Designation:|"
    r"\d+\s+people found)",
    re.IGNORECASE,
)

# Longest alternatives first, anchored at word boundary
SIZE_FLAVOUR = re.compile(
    r"^\d+\.?\d*\s*lb\s+"
    r"[A-Za-z0-9 ]*?"
    r"(?:Performance Whey|Gold 100% Whey|Iso Zero|Whey PR|Whey)"
    r"(?=\s|$)\s*",
    re.IGNORECASE,
)

# Extra prefix if still present after first strip
LEAD_PRODUCT = re.compile(
    r"^(?:Performance Whey|Gold 100% Whey|Iso Zero|Whey PR|Whey)\s+",
    re.IGNORECASE,
)

NON_WHEY = re.compile(
    r"(pre.?workout|creatine|carnitine|magnesium|gainer|yeast protein)",
    re.IGNORECASE,
)
WHEY = re.compile(r"(whey|biozyme|isolate|concentrate)", re.IGNORECASE)


def extract_reviews(text):
    text = str(text or "").strip()
    if not text or JUNK_LINE.match(text):
        return []

    chunks = SEPARATOR.split(text)
    results = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        m = REVIEW_HEAD.search(chunk)
        if not m:
            continue
        name = m.group("name").strip()
        rating = int(m.group("rating"))
        body = m.group("rest")

        body = SIZE_FLAVOUR.sub("", body)
        body = LEAD_PRODUCT.sub("", body)
        body = re.sub(r"\s+", " ", body).strip(" .-")

        if len(body) >= 10:
            results.append((rating, body, name))
    return results


records = []
for _, row in df.iterrows():
    prod = str(row.get("product_name", "")).strip()
    if not WHEY.search(prod) or NON_WHEY.search(prod):
        continue
    for rating, body, name in extract_reviews(row.get("review_text", "")):
        records.append({
            "product_name": prod,
            "rating": rating,
            "review_text": body,
            "author": name,
        })

print(f"\nExtracted reviews: {len(records)}")

out = pd.DataFrame(records)
out["_key"] = (
    out["review_text"].str.lower()
    .str.replace(r"[^a-z0-9 ]", "", regex=True)
    .str.replace(r"\s+", " ", regex=True).str.strip()
)
out = out.drop_duplicates(subset=["_key"]).drop(columns=["_key"])
out["review_length"] = out["review_text"].str.len()
out["word_count"] = out["review_text"].str.split().str.len()

final = out[["product_name", "rating", "review_text",
             "review_length", "word_count", "author"]].reset_index(drop=True)
final.to_csv(OUTPUT_CSV, index=False, encoding="utf-8")

print(f"\nSaved -> {OUTPUT_CSV} ({len(final)} rows)")
print("\nRating distribution:")
print(final["rating"].value_counts().sort_index())
print("\nSample:")
print(final.to_string(index=False))