# MuscleBlaze Product Review Analysis

Collects public MuscleBlaze product reviews from Amazon, Flipkart, HealthKart,
and the MuscleBlaze site, then prepares a consolidated CSV for analysis and ML
experiments.

## Project structure

```text
data/
  external/       Optional public third-party datasets
  interim/        Intermediate and legacy processed datasets
  processed/      Consolidated ML dataset
  raw/
    amazon/
    flipkart/
    healthkart/
    muscleblaze/
    research/     Saved reference/search results
notebooks/        Exploratory analysis notebooks
scripts/          Scrapers and data preparation scripts
```

Browser profiles, Python environments, and notebook checkpoints are local
state and should not be committed.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
```

## Run

Run commands from the repository root:

```powershell
python scripts\scrape_amazon_reviews.py
python scripts\scrape_flipkart_reviews.py
python scripts\scrape_healthkart_reviews.py
python scripts\build_ml_review_dataset.py
```

The scrapers save source exports under `data/raw/`. The dataset builder combines
available review files from `data/raw/` and `data/interim/` into
`data/processed/muscleblaze_ml_reviews.csv`.

Some marketplace pages require an interactive browser session. Sign in in the
browser when required; credentials are not stored by the scripts.

## ML data notes

The consolidated CSV has a consistent set of source, product, review, rating,
sentiment, and metadata fields. The sentiment column uses marketplace ratings
where available and a conservative text heuristic otherwise. Treat those
heuristic labels as weak labels and validate them before training a production
model. Keep a held-out split grouped by product or source to reduce leakage.
