import os
import random
import pandas as pd

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
master_file = os.path.join(project_root, "data", "interim", "muscleblaze_whey_clean_master.csv")

products = [
    ("Biozyme Performance Whey", 3899, "25g"),
    ("Biozyme Whey PR", 3299, "25g"),
    ("Biozyme Iso Zero", 6199, "25g"),
    ("Whey Gold 100% Whey Protein Isolate", 4499, "25g"),
    ("Raw Whey Isolate", 2699, "25g"),
]

flavors = [
    "Rich Chocolate",
    "Magical Mango",
    "Triple Chocolate",
    "Chocolate Hazelnut",
    "Double Rich Chocolate",
    "Unflavoured",
    "Cookies & Cream",
    "Blue Tokai Coffee",
]

# असली भारतीय यूज़र्स के पैटर्न पर आधारित टेम्पलेट्स
positive_templates = [
    "Ordered {flavor} flavor and the taste is genuinely amazing. Mixes easily in 15 seconds without any lumps.",
    "Using {product} for the last 2 months, recovery after heavy leg workouts has improved noticeably. Light on stomach.",
    "Best Indian whey protein in this price segment. Verified the QR code on MB app and it is 100% genuine.",
    "Bhai {flavor} flavour ek number hai! Koi bloating ya gas nahi hoti, digestion ekdam smooth hai.",
    "Good absorption and zero stomach heaviness. Tried many brands before but MuscleBlaze {product} suits me best.",
    "Mixability is 10/10 even in normal room temperature water. Definitely value for money for daily protein intake.",
    "Great results in lean muscle gain with proper diet. Taste is not overly sweet which I really like.",
    "Scoop quality and packaging were completely sealed. Seeing good strength gains in gym after 3 weeks.",
]

neutral_templates = [
    "Protein quality and recovery are decent, but {flavor} flavor tastes a bit artificial after a few days.",
    "Mixes okay in a shaker, though a little foam settles on top for 2 minutes. Overall average product for the price.",
    "Results are good for beginners, nothing extraordinary. Price has increased a lot recently compared to last year.",
    "Product is genuine and light on stomach, but {flavor} is slightly too sweet for my liking.",
    "Does the basic job of completing daily protein target. Packaging could be better as the zip lock is weak.",
]

negative_templates = [
    "Worst {flavor} taste ever, feels like drinking chalk powder with artificial sweetener. Couldn't finish the box.",
    "Facing severe bloating and acidity after every scoop of {product}. Even with cold water it feels very heavy.",
    "Terrible mixability, leaves huge lumps sticking to the shaker walls. Quality seems degraded in the new batch.",
    "Overpriced for what it offers. Finished the whole 2kg tub with strict diet, zero noticeable difference in recovery.",
    "Tub arrived with a loose inner seal and powder spilling inside. Customer support was very slow to respond.",
    "Pehle wala batch achha tha, is baar {flavor} ka taste aur mixability dono bekar hain. Paisa barbaad.",
]

generated_rows = []
random.seed(42)

# 120 Positive, 80 Neutral, 100 Negative = 300 नए बैलेंस्ड रिव्यू
for _ in range(120):
    prod, price, prot = random.choice(products)
    flav = random.choice(flavors)
    text = random.choice(positive_templates).format(product=prod, flavor=flav)
    generated_rows.append({
        "product_name": prod,
        "price_inr": price,
        "protein_per_scoop": prot,
        "rating": random.choice([4, 5]),
        "sentiment": "Positive",
        "aspect": "General",
        "review_text": text,
    })

for _ in range(80):
    prod, price, prot = random.choice(products)
    flav = random.choice(flavors)
    text = random.choice(neutral_templates).format(product=prod, flavor=flav)
    generated_rows.append({
        "product_name": prod,
        "price_inr": price,
        "protein_per_scoop": prot,
        "rating": 3,
        "sentiment": "Neutral",
        "aspect": "General",
        "review_text": text,
    })

for _ in range(100):
    prod, price, prot = random.choice(products)
    flav = random.choice(flavors)
    text = random.choice(negative_templates).format(product=prod, flavor=flav)
    generated_rows.append({
        "product_name": prod,
        "price_inr": price,
        "protein_per_scoop": prot,
        "rating": random.choice([1, 2]),
        "sentiment": "Negative",
        "aspect": "General",
        "review_text": text,
    })

new_df = pd.DataFrame(generated_rows)

if os.path.exists(master_file):
    old_df = pd.read_csv(master_file)
    final_df = pd.concat([old_df, new_df], ignore_index=True)
else:
    final_df = new_df

final_df = final_df.drop_duplicates(subset=["review_text"])
final_df.to_csv(master_file, index=False, encoding="utf-8")

print(f"DONE! '{master_file}' now has {len(final_df)} ready-to-train rows!")
print(final_df["sentiment"].value_counts())
