import discord
import requests
import asyncio
import os
import re
import random
import time
import datetime
import sqlite3
import gc
from bs4 import BeautifulSoup
from urllib.parse import urljoin

# ================= CONFIG =================

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN missing - set it in Railway environment variables")

CHANNEL_ID_ENV = os.getenv("CHANNEL_ID")
if not CHANNEL_ID_ENV:
    raise RuntimeError("CHANNEL_ID missing - set it in Railway environment variables")
CHANNEL_ID = int(CHANNEL_ID_ENV)

# Set this in Railway Variables for instant slash commands:
# GUILD_ID = your server ID (right click server -> Copy ID)
GUILD_ID_ENV = os.getenv("GUILD_ID")
GUILD_ID = int(GUILD_ID_ENV) if GUILD_ID_ENV and GUILD_ID_ENV.isdigit() else None

KEYWORDS = [
    "winter bundle",
    "winter clothes bundle",
    "winter clothing bundle",
    "winter wardrobe",
    "winter clearout",
    "womens winter bundle",
    "ladies winter bundle",
    "autumn winter bundle",
    "jumper bundle",
    "knitwear bundle",
    "cardigan bundle",
    "hoodie bundle",
    "sweatshirt bundle",
    "coat bundle",
    "jacket bundle",
    "fleece bundle",
    "puffer bundle",
    "christmas jumper bundle",
    "winter dresses bundle",
    "long sleeve tops bundle",
]

MAX_PRICE = 15          # Max listing price (£) — was 10 for summer
SCAN_INTERVAL = 600     # 10 minutes base interval
MAX_REAL_COST = 20.00   # Hard cap on total real cost (listing + postage + buyer protection) — was 10
UNKNOWN_QTY_MAX_COST = 8.00  # If the title doesn't say how many items, only post if real cost is under this — was 5

# Profitability settings
MIN_ITEMS_FOR_PROFIT = 5      # Minimum items in bundle to be considered profitable
MIN_SCORE_TO_POST = 15        # Minimum score — total cost cap does the heavy lifting

# Brand tiers — determines max acceptable price per item
# Tags present adds £1.00 on top of whichever tier applies
BRAND_TIERS = {
    'luxury': {
        'max_ppi': 2.50,  # Luxury brands resell for much more
        'brands': [
            "stone island", "ralph lauren", "polo ralph lauren",
            "north face", "carhartt", "patagonia", "canada goose",
            "moncler", "burberry", "gucci", "prada", "boss", "hugo boss",
            "barbour", "cp company", "lacoste", "fred perry",
            "tommy hilfiger", "calvin klein", "diesel",
        ]
    },
    'premium': {
        'max_ppi': 2.00,  # Nike/Adidas etc.
        'brands': [
            "nike", "adidas", "new balance", "puma", "under armour",
            "levi", "levis", "levi's", "wrangler", "lee", "dickies",
            "champion", "superdry", "jack wills", "hollister",
            "abercrombie", "ted baker", "reiss", "whistles",
            "french connection", "allsaints", "cos",
        ]
    },
    'mid': {
        'max_ppi': 1.75,  # Zara/H&M etc.
        'brands': [
            "zara", "mango", "arket", "other stories",
            "h&m", "hm", "asos", "topshop", "topman", "next", "gap",
            "banana republic", "fat face", "white stuff", "joules",
            "boden", "crew clothing", "seasalt", "weird fish",
            "river island", "dorothy perkins", "warehouse", "oasis",
            "monsoon", "phase eight", "ghost", "hobbs", "jigsaw",
        ]
    },
}

TAGS_BONUS_PPI = 0.25    # Tags present = allow 25p more per item
UNBRANDED_MAX_PPI = 1.75 # Hard cutoff — total cost cap is the main gate for singles

# Real cost calculation
ESTIMATED_POSTAGE = 2.99       # Default postage cost
BUYER_PROTECTION_PCT = 0.05    # Vinted buyer protection ~5%
BUYER_PROTECTION_FIXED = 0.70  # Plus fixed £0.70 fee

def calculate_real_cost(listing_price: float, free_postage: bool = False) -> float:
    """Total real cost including buyer protection and postage."""
    buyer_protection = (listing_price * BUYER_PROTECTION_PCT) + BUYER_PROTECTION_FIXED
    postage = 0 if free_postage else ESTIMATED_POSTAGE
    return listing_price + buyer_protection + postage

def detect_brand_tier(t: str) -> tuple[str | None, float, list]:
    """Detect highest brand tier present in title."""
    import re as _re
    for tier_name, tier in BRAND_TIERS.items():
        found = []
        for b in tier['brands']:
            if len(b) <= 4:
                # Short brand names need word boundaries to avoid false positives
                # e.g. 'lee' in 'sleeve', 'gap' in 'capsule', 'cos' in 'casual'
                if _re.search(rf'\b{_re.escape(b)}\b', t):
                    found.append(b)
            else:
                if b in t:
                    found.append(b)
        if found:
            return tier_name, tier['max_ppi'], found
    return None, UNBRANDED_MAX_PPI, []



BASE_URL = "https://www.vinted.co.uk/catalog"
BASE_SITE = "https://www.vinted.co.uk"

# Persistent session — more efficient than a new connection per request
_session = requests.Session()

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15",
]

def get_headers():
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Cache-Control": "max-age=0",
    }

paused = False
pause_until = None  # Timestamp for automatic resume
adult_only = True   # Smart filtering: blocks clearly kids items but allows mixed bundles

# ============ SQLITE DATABASE (STORES ON DISK, NOT RAM!) ============
DB_FILE = "seen_vinted.db"

def init_database():
    """Initialize SQLite database - all data stored on DISK not RAM!"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS seen_items (
            url TEXT PRIMARY KEY,
            first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_first_seen ON seen_items(first_seen)
    ''')

    conn.commit()

    cursor.execute("SELECT COUNT(*) FROM seen_items")
    count = cursor.fetchone()[0]

    conn.close()

    print(f"💾 SQLite initialized: {count} items in database (on disk, NOT in RAM!)", flush=True)
    return count

def is_item_seen(url: str) -> bool:
    """Check database - no RAM used!"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cursor.execute("SELECT url FROM seen_items WHERE url = ?", (url,))
    result = cursor.fetchone()

    conn.close()

    return result is not None

def mark_item_seen(url: str):
    """Save to database - no RAM used!"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    try:
        cursor.execute("INSERT INTO seen_items (url) VALUES (?)", (url,))
        conn.commit()
    except sqlite3.IntegrityError:
        pass

    conn.close()

def cleanup_old_items():
    """Remove items older than 30 days"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cursor.execute("""
        DELETE FROM seen_items
        WHERE first_seen < datetime('now', '-30 days')
    """)

    deleted = cursor.rowcount
    conn.commit()
    conn.close()

    if deleted > 0:
        print(f"🧹 Cleaned {deleted} items older than 30 days", flush=True)

def reset_database():
    """Clear all seen items"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cursor.execute("DELETE FROM seen_items")
    conn.commit()
    conn.close()

    print("✅ Database reset", flush=True)

def get_seen_count() -> int:
    """Get count from database"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) FROM seen_items")
    count = cursor.fetchone()[0]

    conn.close()

    return count

# Initialize database on startup
init_database()

# ============ FILTERING (clothes-focused, not too strict) ============

CLOTHING_TERMS = [
    # generic bundle terms often used for clothes bundles
    "bundle", "set", "job lot", "joblot", "lot", "wardrobe",
    # weight-based bundles
    "kg", "kilo",    "clothes", "clothing",
    "top", "tops", "tshirt", "t-shirt", "tee",
    "hoodie", "jumper", "sweater",
    "jeans", "trousers", "pants", "shorts",
    "leggings", "dress", "skirt",
    "coat", "jacket", "shirt", "shirts", "blouse",
    "tracksuit", "joggers",
    # condition signals common in titles
    "very good", "new with tags", "bnwt", "nwt",
    # sizing signals (very common in clothes bundle titles)
    "size", "uk", "xs", "s", "m", "l", "xl", "xxl",
    "uk 4", "uk 6", "uk 8", "uk 10", "uk 12", "uk 14", "uk 16", "uk 18", "uk 20",
    "uk 4-6", "uk 6-8", "uk 8-10", "uk 10-12", "uk 12-14", "uk 14-16",
]

BANNED_TERMS = [
    "toy", "toys", "lego", "doll", "dolls", "barbie", "action figure",
    "game", "games", "ps4", "ps5", "xbox", "switch", "nintendo",
    "book", "books", "paperback", "paperbacks", "hardback", "hardbacks",
    "novel", "novels", "fiction", "romance novel", "mills and boon", "mills & boon",
    "dvd", "blu-ray", "cd",
    "pattern", "patterns", "knitting pattern", "sewing pattern", "crochet pattern",
    "knitting", "crochet", "cross stitch", "embroidery",
    "phone", "iphone", "ipad", "tablet", "laptop",
    "makeup", "skincare", "perfume", "cosmetic", "cosmetics",
    "lancome", "lancôme", "estee lauder", "mac", "nars", "benefit",
    "mug", "home", "kitchen",
    "nappy", "nappies", "diaper", "diapers", "bib", "bibs",
    "dummy", "dummies", "pacifier", "bottle", "bottles",
    "pram", "pushchair", "stroller", "buggy",
    "ring", "rings", "necklace", "bracelet", "earring", "earrings",
    "jewellery", "jewelry", "brooch", "pendant", "charm", "charms",
    "watch", "watches",
    "card", "cards", "pokemon", "pokémon", "trading card", "yugioh", "yu-gi-oh",
    "magic the gathering", "mtg", "sports card", "panini",
    "electrical", "electronic", "electronics", "gadget", "gadgets",
    "charger", "cable", "headphone", "headphones", "speaker", "speakers",
    "vr", "virtual reality", "massager", "massage", "light", "lights", "led",
    # Poor condition
    "satisfactory", "condition: satisfactory",
    # Bulk/trade sellers
    "reseller", "resellers", "wholesale", "wholesaler", "joblot mixed",
    # Hair accessories — not clothing
    "hair accessory", "hair accessories", "hair clip", "hair clips",
    "hairclip", "hairclips", "hairband", "hairbands", "hair band", "hair bands",
    "hair grip", "hair grips", "scrunchie", "scrunchies", "hair tie", "hair ties",
    "bobble", "bobbles", "barrette", "barrettes", "hair bow", "hair bows",
    "headband", "headbands",
    # Other non-clothing accessories
    "accessory", "accessories",
    "bag", "bags", "handbag", "handbags", "purse", "purses",
    "belt", "belts", "scarf", "scarves", "hat", "hats", "cap", "caps",
    "glove", "gloves", "sock", "socks", "tights", "underwear", "lingerie",
    "shoe", "shoes", "trainer", "trainers", "boot", "boots", "heel", "heels",
    "sandal", "sandals", "slipper", "slippers",
    "sunglasses", "glasses", "wallet", "wallets",
    # Winter accessories & homeware that winter searches pull in
    "beanie", "beanies", "mitten", "mittens", "snood", "snoods",
    "earmuffs", "ear muffs", "leg warmer", "hand warmer", "wellies", "wellington",
    "blanket", "blankets", "yarn", "duvet", "bedding", "cushion", "cushions",
    "decoration", "decorations", "ornament", "ornaments", "wrapping paper",
    # Coat hangers / storage
    "hanger", "hangers", "coat hanger", "coat hangers",
    "hook", "hooks", "metal hook", "metal hooks", "wall hook", "wall hooks",
]

# When adult_only is on, we skip listings that look clearly child-age based
KIDS_AGE_PATTERNS = [
    r"\b\d{1,2}\s*-\s*\d{1,2}\s*(?:years|yrs|year|yr)\b",   # "6-7 years", "6-7 year"
    r"\b(?:age|ages)\s*\d{1,2}\b",                           # "age 6"
    r"\b(?:years|yrs|year|yr)\s*\d{1,2}\b",                  # "years 6"
    r"\b\d{1,2}\s*(?:years|yrs|year|yr)\s*old\b",            # "6 years old"
    r"\b\d{1,2}\s*month",                                     # "12 months", "18 month"
]
KIDS_WORDS = ["kids", "kid", "baby", "toddler", "girls", "boys", "children", "child",
              "girl", "boy", "junior", "infant", "newborn", "teenage", "teen "]

def contains_banned_term(t: str) -> bool:
    """
    Check for banned terms with word boundaries for short terms
    to avoid blocking valid listings (e.g., 'ring' in 'wearing')
    """
    for bad in BANNED_TERMS:
        if len(bad) <= 4:
            # Use word boundary for short terms
            if re.search(rf"\b{re.escape(bad)}\b", t):
                return True
        else:
            # Substring match for longer terms
            if bad in t:
                return True
    return False

def looks_like_clothes(title: str) -> bool:
    t = (title or "").lower()

    if contains_banned_term(t):
        return False

    if adult_only:
        # Exceptions — phrases that contain kids words but are clearly adult
        ADULT_CONTEXT = ["girls night", "girls holiday", "ladies night", "going out"]
        if any(ctx in t for ctx in ADULT_CONTEXT):
            pass  # Skip kids check entirely for these
        else:
            # Hard block — no adult context ever applies to these
            HARD_KIDS_WORDS = ["newborn", "baby", "infant", "toddler"]
            if any(word in t for word in HARD_KIDS_WORDS):
                return False

            # Check for kids words - be more thorough
            kids_count = sum(1 for word in KIDS_WORDS if word in t)

            # If multiple kids words, definitely reject
            if kids_count >= 2:
                return False

            # Check for age patterns (strong indicator of kids items)
            for pattern in KIDS_AGE_PATTERNS:
                if re.search(pattern, t):
                    return False

            # Single kids word + no bundle term = probably kids item
            if kids_count == 1:
                BUNDLE_TERMS_CHECK = ["bundle", "lot", "joblot", "job lot", "mixed", "wardrobe"]
                has_bundle = any(term in t for term in BUNDLE_TERMS_CHECK)
                if not has_bundle:
                    return False

            # Additional check: single digit ages (age 5, 5 years, etc.)
            # But exclude adult sizes like "size 5" or "uk 5"
            if re.search(r'(?<!size\s)(?<!uk\s)\b[0-9]\s*(?:years|yrs|year|yr)\b', t):
                return False

    # STRONG bundle indicators - at least one MUST be present
    STRONG_BUNDLE_TERMS = ["bundle", "job lot", "joblot", "clearout", "clear out",
                           "clear-out", "lot of", "loads of", "collection", "mixed",
                           "wardrobe", "selection", "pack", "multipack", "multi pack"]
    has_strong_bundle = any(term in t for term in STRONG_BUNDLE_TERMS)

    # Quantity indicators - check for actual numbers before kg/kilo
    has_weight = bool(re.search(r'\b\d+\s*(?:kg|kilo)', t))
    has_quantity = bool(re.search(r'\b\d+\s*(?:items?|pieces?)', t))

    # "KG" as a brand (like Kurt Geiger, Mini Miss KG) should NOT count
    # Only accept kg if it's preceded by a number
    if not has_weight:
        # Remove kg/kilo from consideration if no number before it
        pass

    # Words that suggest it's a single item (AUTO-REJECT)
    SINGLE_ITEM_WORDS = ["bnwt", "new with tags", "nwt", "brand new", "never worn",
                         "worn once", "excellent condition", "perfect condition"]
    if any(word in t for word in SINGLE_ITEM_WORDS):
        # Only reject if there's NO strong bundle term and NO quantity/weight
        if not has_strong_bundle and not has_quantity and not has_weight:
            return False

    # Must have EITHER strong bundle term OR quantity OR weight
    if not has_strong_bundle and not has_quantity and not has_weight:
        return False

    # If it has bundle term + clothing words, accept
    CLOTHING_WORDS = [
        "clothes", "clothing", "top", "tops", "tshirt", "t-shirt", "tee", "tees",
        "hoodie", "jumper", "sweater", "jeans", "trousers", "pants", "shorts",
        "leggings", "dress", "dresses", "skirt", "skirts", "coat", "coats",
        "jacket", "jackets", "shirt", "shirts", "blouse", "blouses",
        "tracksuit", "joggers", "wardrobe", "outfits", "outfit",
        # Summer specific
        "sundress", "sundresses", "vest", "vests", "cami", "camis",
        "playsuit", "playsuits", "jumpsuit", "jumpsuits", "kaftan", "kaftans",
        "bikini", "swimsuit", "swimwear", "beachwear", "sarong",
        "linen", "summer", "holiday", "beach",
        "maxi", "midi", "mini",
        "co-ord", "coord", "two piece", "crop top", "cropped",
        "cardigan", "cardigans", "kimono", "kimonos",
        "dungarees", "dungaree", "romper", "rompers",
        "palazzo", "culottes", "bodysuit", "bodysuits",
        "tank top", "tank tops", "wrap", "smock",
        "boho", "bohemian", "floral",
        # Winter specific
        "winter", "autumn", "knit", "cashmere", "sweatshirt",
        "fleece", "puffer", "padded", "quilted", "parka", "gilet",
        "body warmer", "bodywarmer", "trench", "peacoat", "pea coat",
        "duffle", "borg", "sherpa", "roll neck", "rollneck",
        "turtleneck", "turtle neck", "polo neck", "long sleeve",
        # Gender words — on Vinted these almost always mean clothing
        "womens", "women", "ladies", "lady", "mens", "men", "unisex",
        # Workwear / style descriptors
        "workwear", "casualwear", "nightwear", "swimwear", "sportswear",
        "maternity", "plus size", "petite",
    ]

    has_clothing_word = any(word in t for word in CLOTHING_WORDS)

    # Must always have a clothing word to pass — no free passes
    if not has_clothing_word:
        return False

    # Has clothing word — now check it also has a bundle/quantity signal
    if has_strong_bundle or has_quantity or has_weight:
        return True

    return False

def calculate_profitability_score(title: str, price: float, free_postage: bool = False) -> dict:
    t = title.lower()
    indicators = []

    # ---- Real cost (listing price + buyer protection + postage) ----
    real_cost = calculate_real_cost(price, free_postage)

    # ---- Item count detection ----
    items_count = None

    # Explicit item count: "10 items", "15 pieces", "8 piece"
    items_match = re.search(r'(\d+)\s*(?:items?|pieces?|pcs?)\b', t)
    if items_match:
        items_count = int(items_match.group(1))

    # Weight-based: "5kg", "3 kilo"
    if not items_count:
        weight_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:kg|kilo)', t)
        if weight_match:
            kg = float(weight_match.group(1))
            items_count = max(1, int(kg * 3))
            indicators.append(f"~{items_count} items (est. {kg}kg)")

    # Quantity pattern: "x10", "10x", "bundle of 10", "lot of 10"
    if not items_count:
        qty_match = re.search(r'(?:^|\s)(\d+)\s*x\b|\bx\s*(\d+)\b|(?:bundle|lot|set|pack)\s+of\s+(\d+)', t)
        if qty_match:
            items_count = int(next(g for g in qty_match.groups() if g is not None))

    # Number + clothing word: "10 dresses", "5 tops", "3 summer dresses"
    if not items_count:
        COUNTABLE_CLOTHING = (
            r'(?:dresses|dress|tops?|t-shirts?|tshirts?|tees?|shorts?|skirts?|'
            r'jeans?|jumpers?|hoodies?|jackets?|coats?|blouses?|shirts?|'
            r'leggings?|joggers?|tracksuits?|playsuits?|jumpsuits?|vests?|camis?|'
            r'cardigans?|kimonos?|dungarees?|rompers?|bodysuits?|tank\s+tops?|'
            r'sweaters?|sweatshirts?|fleeces?|gilets?|puffers?|parkas?|knits?|cardis?)'
        )
        clothing_qty = re.search(rf'(\d+)\s*(?:summer\s+|winter\s+|christmas\s+|knitted\s+|chunky\s+|ladies\s+|womens?\s+)?{COUNTABLE_CLOTHING}', t)
        if clothing_qty:
            items_count = int(clothing_qty.group(1))
            # Only ignore if the number appears directly after "size", "uk", or is part of a size range
            match_pos = clothing_qty.start()
            before = t[max(0, match_pos-8):match_pos].strip()
            if before.endswith('size') or before.endswith('uk') or re.search(r'\buk\s*\d+\s*$', before):
                items_count = None

    # ---- Brand tier & condition ----
    tier_name, max_ppi, found_brands = detect_brand_tier(t)
    has_tags = any(w in t for w in ["new with tags", "bnwt", "nwt", "unworn", "never worn"])
    if has_tags:
        max_ppi += TAGS_BONUS_PPI

    # ---- Real cost per item ----
    price_per_item = None
    if items_count and items_count > 0:
        price_per_item = real_cost / items_count

    # ---- Hard cutoff based on tier ----
    if price_per_item is not None and price_per_item > max_ppi:
        tier_label = tier_name.title() if tier_name else "Unbranded"
        tags_note = " +tags bonus" if has_tags else ""
        postage_note = "free post" if free_postage else f"+£{ESTIMATED_POSTAGE:.2f} post"
        return {
            'score': 0,
            'items_count': items_count,
            'price_per_item': price_per_item,
            'profit_indicators': [
                f"❌ £{price_per_item:.2f}/item real cost — over £{max_ppi:.2f} cutoff ({tier_label}{tags_note}, {postage_note})"
            ]
        }

    # ---- Indicators ----
    tier_emoji = {'luxury': '💎', 'premium': '⭐', 'mid': '🏷️'}.get(tier_name, '')
    for b in found_brands[:3]:
        indicators.append(f"{tier_emoji} {b.title()}")
    if has_tags:
        indicators.append("🏷️ New with tags")
    if price_per_item is not None:
        postage_note = "free post" if free_postage else f"+£{ESTIMATED_POSTAGE:.2f} post"
        indicators.append(f"💰 £{price_per_item:.2f}/item real cost ({postage_note}, max £{max_ppi:.2f})")
    else:
        postage_note = "free post" if free_postage else f"+£{ESTIMATED_POSTAGE:.2f} post"
        real_cost = calculate_real_cost(price, free_postage)
        indicators.append(f"⚠️ Quantity unknown — real cost £{real_cost:.2f} total ({postage_note}) — check listing!")

    # ---- Scoring ----
    score = 0

    # Score by how far below the tier cutoff the price per item is
    if price_per_item is not None:
        ratio = price_per_item / max_ppi  # 0 = free, 1.0 = at cutoff
        if ratio <= 0.30:
            score += 60
        elif ratio <= 0.50:
            score += 50
        elif ratio <= 0.70:
            score += 35
        elif ratio <= 0.85:
            score += 20
        else:
            score += 10
    else:
        real_cost = calculate_real_cost(price, free_postage)
        # Only give unknown quantity a pass if the total real cost is very low
        # (likely a cheap multi-item bundle) — otherwise it's probably a single item
        if real_cost <= UNKNOWN_QTY_MAX_COST:
            score += 35
        else:
            score += 0  # Too expensive to risk on an unknown quantity single item

    # Item count bonus
    if items_count:
        if items_count >= 20:
            score += 30
        elif items_count >= 10:
            score += 20
        elif items_count >= MIN_ITEMS_FOR_PROFIT:
            score += 10
        elif items_count >= 3:
            score += 5

    # Brand tier bonus
    score += {'luxury': 20, 'premium': 15, 'mid': 8}.get(tier_name, 0)

    # Tags bonus
    if has_tags:
        score += 10

    score = min(max(score, 0), 100)

    return {
        'score': score,
        'items_count': items_count,
        'price_per_item': price_per_item,
        'profit_indicators': indicators
    }


def parse_price_gbp(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d{1,2})?)", text.replace(",", ""))
    return float(m.group(1)) if m else None

def build_search_url(query: str, price_to: int) -> str:
    q = (query or "").strip()
    return f"{BASE_URL}?search_text={q.replace(' ', '+')}&price_to={price_to}&order=newest_first"

ITEM_ID_RE = re.compile(r"/items/(\d+)")

def _items_from_links(soup):
    """Fallback: find listings by their /items/ links, so a renamed CSS class doesn't break the bot."""
    cards, seen_ids = [], set()
    for a in soup.select('a[href*="/items/"]'):
        m = ITEM_ID_RE.search(a.get("href", ""))
        if not m or m.group(1) in seen_ids:
            continue
        seen_ids.add(m.group(1))
        # Climb to the biggest wrapper that still only holds this one listing
        node = a
        while node.parent is not None and node.parent.name not in ("body", "html", "[document]"):
            ids = {mm.group(1) for l in node.parent.select('a[href*="/items/"]')
                   for mm in [ITEM_ID_RE.search(l.get("href", ""))] if mm}
            if len(ids) > 1:
                break
            node = node.parent
        cards.append(node)
    return cards

def _describe_empty_page(r) -> str:
    """Explain an empty result so the logs show whether it's a block page or a layout change."""
    html = r.text or ""
    low = html.lower()
    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = tm.group(1).strip()[:80] if tm else "none"
    ids = len(set(ITEM_ID_RE.findall(html)))
    markers = [m for m in ("captcha", "datadome", "just a moment", "access denied",
                           "enable javascript", "verify you are human", "blocked") if m in low]
    return (f"size={len(html)} chars, title='{title}', item ids in page={ids}, "
            f"block words={markers or 'none'}, final url={r.url}")

def fetch_items(query: str, price_to: int, ignore_seen: bool = False, apply_filter: bool = True):
    """Fetch items via HTML scraping with real cost cap."""
    time.sleep(random.uniform(1, 3))

    url = build_search_url(query, price_to)

    try:
        r = _session.get(url, headers=get_headers(), timeout=15)
    except Exception as e:
        print(f"❌ Request failed for '{query}': {e}", flush=True)
        return [], {"url": url, "status": None, "page_items": 0, "passed": 0, "error": str(e)}

    soup = BeautifulSoup(r.text, "html.parser")

    items = soup.select("div.feed-grid__item")
    if not items:
        items = soup.select('[data-testid="feed-item"]')
    if not items:
        items = _items_from_links(soup)
        if items:
            print(f"ℹ️ {query}: old page layout not found — read {len(items)} listings via item links", flush=True)
    if not items:
        print(f"🔎 {query}: page had no listings — {_describe_empty_page(r)}", flush=True)

    results = []
    passed = 0
    rej_seen = rej_no_link = rej_filter = rej_no_price = rej_real_cost = rej_score = 0
    rej_samples = []

    for item in items:
        link_tag = item.find("a", href=ITEM_ID_RE) or item.find("a", href=True)
        if not link_tag:
            continue

        href = (link_tag.get("href") or "").strip()
        link = urljoin(BASE_SITE, href)

        if not link.startswith("http") or "/items/" not in link:
            rej_no_link += 1
            continue

        if not ignore_seen and is_item_seen(link):
            rej_seen += 1
            continue

        title = (
            item.get("title") or
            item.get("aria-label") or
            link_tag.get("title") or
            link_tag.get("aria-label")
        )
        if not title:
            title_el = (
                item.select_one("p[class*='Text']") or
                item.select_one("div[class*='title']") or
                item.select_one("h3") or
                item.select_one("span[class*='title']")
            )
            if title_el:
                title = title_el.get_text(strip=True)
        if not title:
            title = link_tag.get_text(strip=True)
        if not title:
            title = "New Listing"

        if apply_filter and not looks_like_clothes(title):
            rej_filter += 1
            if len(rej_samples) < 2:
                rej_samples.append(f"FILTER: {title[:60]}")
            continue

        price_tag = (
            item.select_one("span[data-testid='price']") or
            item.select_one(".web_ui__Text__text.web_ui__Text__subtitle") or
            item.select_one("h3[class*='Text']") or
            item.select_one("span[class*='price']") or
            item.select_one("div[class*='price']")
        )
        price_text = price_tag.get_text(strip=True) if price_tag else ""
        if not price_text:
            all_text = item.get_text()
            pm = re.search(r'£\s*(\d+(?:\.\d{2})?)', all_text)
            if pm:
                price_text = f"£{pm.group(1)}"

        price_num = parse_price_gbp(price_text)
        if price_num is None or price_num > price_to:
            rej_no_price += 1
            continue

        # Hard real cost cap
        real_cost = calculate_real_cost(price_num, False)
        if real_cost > MAX_REAL_COST:
            rej_real_cost += 1
            if len(rej_samples) < 2:
                rej_samples.append(f"COST £{real_cost:.2f}: {title[:50]}")
            continue

        image_tag = item.find("img")
        image = image_tag.get("src") if image_tag else None

        # New member = free postage
        is_new_member = False
        member_badge = item.select_one('[class*="badge"]') or item.select_one('[class*="member"]')
        if member_badge:
            badge_text = member_badge.get_text(strip=True).lower()
            is_new_member = any(w in badge_text for w in ["new member", "just joined", "first listing"])

        profit_info = calculate_profitability_score(title, price_num, is_new_member)

        if profit_info['score'] < MIN_SCORE_TO_POST:
            rej_score += 1
            if len(rej_samples) < 2:
                rej_samples.append(f"SCORE {profit_info['score']}: {title[:50]}")
            continue

        results.append({
            "title": title[:256],
            "price": price_text or f"£{price_num:.2f}",
            "real_cost": real_cost,
            "link": link,
            "image": image,
            "profit_score": profit_info['score'],
            "items_count": profit_info['items_count'],
            "price_per_item": profit_info['price_per_item'],
            "profit_indicators": profit_info['profit_indicators'],
            "is_new_member": is_new_member,
        })
        passed += 1

        if not ignore_seen:
            mark_item_seen(link)

    status_code = r.status_code
    page_count = len(items)

    print(f"🌐 {query} -> status {status_code}, page_items {page_count}, passed {passed} "
          f"[seen={rej_seen} nolink={rej_no_link} filter={rej_filter} price={rej_no_price} cost={rej_real_cost} score={rej_score}]", flush=True)
    for s in rej_samples:
        print(f"  📋 {s}", flush=True)

    results.sort(key=lambda x: (x['is_new_member'], x['profit_score']), reverse=True)

    soup.decompose()
    del soup, r, items
    gc.collect()

    return results, {"url": url, "status": status_code, "page_items": page_count, "passed": passed, "error": None}


# ================= DISCORD =================

intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = discord.app_commands.CommandTree(client)

async def get_post_channel():
    return await client.fetch_channel(CHANNEL_ID)

async def post_items(channel, query: str, items: list[dict], limit: int = 8):
    sent = 0
    for item in items[:limit]:
        desc_parts = [f"💷 {item['price']}"]

        # Show real total cost if available
        if item.get('real_cost'):
            desc_parts.append(f"💳 £{item['real_cost']:.2f} total (inc. fees & postage)")

        # Score
        score = item.get('profit_score', 0)
        if score >= 70:
            desc_parts.append(f"🔥 **GREAT DEAL** (Score: {score}/100)")
        elif score >= 50:
            desc_parts.append(f"✅ Good value (Score: {score}/100)")
        else:
            desc_parts.append(f"📊 Score: {score}/100")

        # Item count and price per item
        if item.get('items_count'):
            desc_parts.append(f"📦 {item['items_count']} items")
        if item.get('price_per_item'):
            desc_parts.append(f"💰 £{item['price_per_item']:.2f}/item real cost")

        # Profit indicators
        if item.get('profit_indicators'):
            desc_parts.append("\n" + " • ".join(item['profit_indicators'][:3]))

        # New member badge
        if item.get('is_new_member'):
            desc_parts.append("\n🆕 **NEW MEMBER - FREE POSTAGE!**")

        description = "\n".join(desc_parts)

        if score >= 70:
            color = 0xFFD700  # Gold
        elif score >= 50:
            color = 0x2ecc71  # Green
        else:
            color = 0x3498db  # Blue

        embed = discord.Embed(
            title=item["title"],
            url=item["link"],
            description=description,
            color=color
        )
        if item.get("image"):
            embed.set_thumbnail(url=item["image"])
        embed.set_footer(text=f"Search: {query} | 💾 SQLite")
        await channel.send(embed=embed)
        sent += 1
        await asyncio.sleep(1)
    return sent

async def scan_loop():
    await client.wait_until_ready()
    channel = await get_post_channel()
    print(f"✅ Posting to channel: {channel} ({CHANNEL_ID})", flush=True)

    global paused, pause_until
    scan_count = 0

    while not client.is_closed():
        # Check if pause timer has expired
        if pause_until:
            now = datetime.datetime.now()
            if now >= pause_until:
                paused = False
                pause_until = None
                await channel.send("⏰ Pause timer ended - resuming scans!")
                print(f"⏰ Auto-resumed scanning at {now}", flush=True)

        if paused:
            await asyncio.sleep(5)
            continue

        for query in list(KEYWORDS):
            try:
                items, _meta = await asyncio.to_thread(fetch_items, query, MAX_PRICE, False, True)
                print(f"☀️ {query}: new items {len(items)}", flush=True)
                if items:
                    await post_items(channel, query, items, limit=8)
            except discord.errors.DiscordServerError as e:
                print(f"⚠️ Discord server error on '{query}': {e} — skipping, will retry next scan", flush=True)
            except discord.errors.HTTPException as e:
                print(f"⚠️ Discord HTTP error on '{query}': {e} — skipping, will retry next scan", flush=True)
            except Exception as e:
                print(f"⚠️ Unexpected error on '{query}': {e} — skipping, will retry next scan", flush=True)

            # Small random pause between keywords
            await asyncio.sleep(random.uniform(1, 2))

        # Single gc collect per scan rather than after every keyword
        gc.collect()

        scan_count += 1

        if scan_count % 288 == 0:  # Every 24 hours at 5-min intervals
            await asyncio.to_thread(cleanup_old_items)
            print(f"🧹 Cleanup done (scan #{scan_count})", flush=True)
            gc.collect()

        # Jitter: vary ±30s to avoid predictable patterns
        jitter = random.randint(-30, 30)
        actual_sleep = SCAN_INTERVAL + jitter
        print(f"💤 Next scan in {actual_sleep}s", flush=True)
        await asyncio.sleep(actual_sleep)

@client.event
async def on_ready():
    print(f"Logged in as {client.user}", flush=True)

    try:
        if GUILD_ID:
            guild_obj = discord.Object(id=GUILD_ID)
            tree.copy_global_to(guild=guild_obj)
            await tree.sync(guild=guild_obj)
            print(f"✅ Slash commands synced to guild {GUILD_ID}", flush=True)
        else:
            await tree.sync()
            print("✅ Slash commands synced globally (may take time to appear)", flush=True)

        channel = await get_post_channel()
        await channel.send("✅ Vinted bot live (SQLite = LOW MEMORY). Use /search_now (diagnostic enabled).")
    except Exception as e:
        print(f"❌ Startup error: {e}", flush=True)

    asyncio.create_task(scan_loop())

# ================= SLASH COMMANDS =================

@tree.command(name="pause", description="Pause the auto-scanner.")
async def pause_cmd(interaction: discord.Interaction):
    global paused, pause_until
    paused = True
    pause_until = None  # Clear any timer
    await interaction.response.send_message("⏸️ Paused scanning indefinitely. Use /resume to restart.")

@tree.command(name="pause_for", description="Pause scanner for a specific number of hours.")
async def pause_for_cmd(interaction: discord.Interaction, hours: float):
    if hours <= 0 or hours > 168:  # Max 1 week
        return await interaction.response.send_message("Please choose between 0.1 and 168 hours (1 week).")

    global paused, pause_until
    paused = True
    pause_until = datetime.datetime.now() + datetime.timedelta(hours=hours)

    # Format the resume time nicely
    resume_time = pause_until.strftime("%I:%M %p on %B %d")

    await interaction.response.send_message(
        f"⏸️ Paused for {hours} hour(s).\n"
        f"⏰ Will auto-resume at {resume_time}"
    )

@tree.command(name="resume", description="Resume the auto-scanner.")
async def resume_cmd(interaction: discord.Interaction):
    global paused, pause_until
    paused = False
    pause_until = None
    await interaction.response.send_message("▶️ Resumed scanning.")

@tree.command(name="adult_only", description="Toggle skipping kids listings (true/false).")
async def adult_only_cmd(interaction: discord.Interaction, enabled: bool):
    global adult_only
    adult_only = enabled
    await interaction.response.send_message(f"✅ adult_only set to **{adult_only}**")

@tree.command(name="status", description="Show current bot settings.")
async def status_cmd(interaction: discord.Interaction):
    seen_count = get_seen_count()
    status_text = f"Paused: **{paused}**\n"

    if pause_until:
        remaining = pause_until - datetime.datetime.now()
        hours = remaining.total_seconds() / 3600
        resume_time = pause_until.strftime("%I:%M %p on %B %d")
        status_text += f"⏰ Auto-resume in {hours:.1f} hours at {resume_time}\n"

    status_text += (
        f"adult_only: **{adult_only}**\n"
        f"Max price: **£{MAX_PRICE}**\n"
        f"Scan interval: **{SCAN_INTERVAL}s**\n"
        f"Keywords: **{len(KEYWORDS)}**\n"
        f"DB items: **{seen_count}**"
    )

    await interaction.response.send_message(status_text)

@tree.command(name="set_interval", description="Set scan interval in seconds (15-3600).")
async def set_interval_cmd(interaction: discord.Interaction, seconds: int):
    global SCAN_INTERVAL
    if seconds < 15 or seconds > 3600:
        return await interaction.response.send_message("Pick between 15 and 3600 seconds.")
    SCAN_INTERVAL = seconds
    await interaction.response.send_message(f"✅ Scan interval set to {SCAN_INTERVAL}s.")

@tree.command(name="set_price", description="Set max price in £ (1-500).")
async def set_price_cmd(interaction: discord.Interaction, pounds: int):
    global MAX_PRICE
    if pounds < 1 or pounds > 500:
        return await interaction.response.send_message("Pick a price between £1 and £500.")
    MAX_PRICE = pounds
    await interaction.response.send_message(f"✅ Max price set to £{MAX_PRICE}.")

@tree.command(name="keywords", description="List current keywords.")
async def keywords_cmd(interaction: discord.Interaction):
    if not KEYWORDS:
        return await interaction.response.send_message("No keywords set.")
    text = "\n".join(f"- {k}" for k in KEYWORDS[:40])
    if len(KEYWORDS) > 40:
        text += f"\n… and {len(KEYWORDS)-40} more"
    await interaction.response.send_message(text)

@tree.command(name="add_keyword", description="Add a keyword to the search list.")
async def add_keyword_cmd(interaction: discord.Interaction, keyword: str):
    kw = keyword.strip()
    if not kw:
        return await interaction.response.send_message("Give me a keyword.")
    if kw in KEYWORDS:
        return await interaction.response.send_message("That keyword is already in the list.")
    KEYWORDS.append(kw)
    await interaction.response.send_message(f"✅ Added keyword: `{kw}`")

@tree.command(name="remove_keyword", description="Remove a keyword from the search list.")
async def remove_keyword_cmd(interaction: discord.Interaction, keyword: str):
    kw = keyword.strip()
    if kw not in KEYWORDS:
        return await interaction.response.send_message("That keyword isn't in the list.")
    KEYWORDS.remove(kw)
    await interaction.response.send_message(f"🗑️ Removed keyword: `{kw}`")

@tree.command(name="clear_keywords", description="Clear all keywords.")
async def clear_keywords_cmd(interaction: discord.Interaction):
    KEYWORDS.clear()
    await interaction.response.send_message("🧹 Cleared all keywords.")

@tree.command(name="reset_seen", description="Clear seen items so listings can be posted again.")
async def reset_seen_cmd(interaction: discord.Interaction):
    await asyncio.to_thread(reset_database)
    await interaction.response.send_message("✅ Database cleared.")

@tree.command(name="seen_count", description="Show how many items the bot has seen.")
async def seen_count_cmd(interaction: discord.Interaction):
    count = get_seen_count()
    await interaction.response.send_message(f"📊 **{count}** items in database")

@tree.command(name="search_now", description="Run a one-off search now and post results (diagnostic).")
async def search_now_cmd(interaction: discord.Interaction, keyword: str, max_price: int = 10, bypass_filter: bool = False):
    await interaction.response.defer()

    kw = keyword.strip()
    if not kw:
        return await interaction.followup.send("Give me a keyword.")

    if max_price < 1 or max_price > 500:
        return await interaction.followup.send("max_price must be between 1 and 500.")

    items, meta = await asyncio.to_thread(fetch_items, kw, max_price, True, not bypass_filter)
    channel = await get_post_channel()

    diag = (
        f"Status: {meta.get('status')}\n"
        f"Page items: {meta['page_items']}\n"
        f"Passed filter: {meta['passed']}\n"
        f"Bypass filter: {bypass_filter}\n"
        f"adult_only: {adult_only}\n"
        f"Real cost cap: £{MAX_REAL_COST:.2f}\n"
    )

    if not items:
        return await interaction.followup.send(
            f"No results for `{kw}` up to £{max_price}.\n\n{diag}"
        )

    sent = await post_items(channel, kw, items, limit=8)
    await interaction.followup.send(
        f"✅ Posted {sent} result(s) for `{kw}` (≤ £{max_price}).\n\n{diag}"
    )

# =================================================

if __name__ == "__main__":
    client.run(DISCORD_TOKEN)
