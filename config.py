"""Shared constants for the Blinkit discovery engine."""

PRODUCT_NAME = "Blinkit"

# Canonical source names, matching the "source" field written by every scraper.
SOURCES = ["play_store", "app_store", "reddit", "product_reviews"]

# Play Store package name (google-play-scraper needs this exact id).
PLAY_STORE_APP_ID = "com.grofers.customerapp"

# Apple's public review RSS feed returns 0 entries for the India storefront for
# this app (observed, not assumed) but does carry genuine Blinkit reviews under
# these storefronts.
APP_STORE_COUNTRIES = ["us", "gb", "ae"]

# Subreddits to search via Pullpush for Blinkit-related discussion.
REDDIT_SUBREDDITS = [
    "india",
    "bangalore",
    "IndianStreetBets",
    "developersIndia",
    "indianstartups",
]
REDDIT_SEARCH_TERM = "blinkit"

# Individual MouthShut review permalinks (the listing page at
# mouthshut.com/product-reviews/blinkit-reviews-925738270 is client-rendered and
# not scrapable with plain requests; individual /review/blinkit-review-<slug>
# pages are server-rendered and safe to fetch directly). Collected via search —
# a real, small, honestly-labeled subset rather than a full site crawl.
PRODUCT_REVIEW_URLS = [
    "https://www.mouthshut.com/review/blinkit-review-susromnmqnp",
    "https://www.mouthshut.com/review/blinkit-review-mlqttrpqlnp",
    "https://www.mouthshut.com/review/blinkit-review-uttrnpqlonp",
    "https://www.mouthshut.com/review/blinkit-review-usmrqnmpsop",
    "https://www.mouthshut.com/review/blinkit-review-npstspuslop",
    "https://www.mouthshut.com/review/blinkit-review-plospulsrop",
    "https://www.mouthshut.com/review/blinkit-review-llmttpqrrnp",
    "https://www.mouthshut.com/review/blinkit-review-lsrnntpsoop",
    "https://www.mouthshut.com/review/blinkit-review-srnoortsrop",
    "https://www.mouthshut.com/review/blinkit-review-onmsqsunsop",
    "https://www.mouthshut.com/review/blinkit-review-mooqqtptunp",
    "https://www.mouthshut.com/review/blinkit-review-tlnqltsslop",
    "https://www.mouthshut.com/review/blinkit-review-tulntnsqnop",
    "https://www.mouthshut.com/review/blinkit-review-qqrmtmurnlp",
    "https://www.mouthshut.com/review/blinkit-review-omqomltomop",
    "https://www.mouthshut.com/review/blinkit-review-nnrslpprsop",
    "https://www.mouthshut.com/review/blinkit-review-ttqnotrtsnp",
    "https://www.mouthshut.com/review/blinkit-review-rmlmlnqolop",
]

TARGET_ITEMS_PER_SOURCE = 200

RAW_DIR = "data/raw"
PROCESSED_DIR = "data/processed"
THEMES_DIR = "data/themes"
INSIGHTS_DIR = "data/insights"

# The 8 guiding research questions from docs/part1.md — themes/insights map back to these.
RESEARCH_QUESTIONS = [
    "Why do users repeatedly buy from the same categories?",
    "What prevents users from exploring new categories?",
    "How do users discover products today?",
    "What role do habits play in shopping behavior?",
    "What information do users need before trying a new category?",
    "What frustrations emerge repeatedly?",
    "Which user segments are more likely to experiment?",
    "What unmet needs emerge consistently across discussions?",
]
