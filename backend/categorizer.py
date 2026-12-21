"""Keyword-based transaction categorizer.

Matching is case-insensitive against the cleaned merchant/description. User
overrides stored in the DB take precedence over the static rules and are applied
retroactively when added.
"""

import re

try:
    from backend import db
except ImportError:  # allow `import db` when run from inside the backend folder
    import db

CATEGORY_RULES = {
    'Fuel': ['hpcl', 'hp pay', 'shell', 'filling station', 'fuel station', 'petrol', 'sbt fill', 'sri sathya', 'garuda petroleum', 'kona fill', 'siri fill', 'hp pay direct', 'indian oil corpo', 'petro service', 'avighna enterprises ja', 'sri chakra fuel statio', 'parrikar petro servi', 'andal siri', 'vrishabhadri', 'sree kodandarama', 'bharat petroleum', 'bpcl', 'iocl', 'indian oil', 'nayara', 'jio bp', 'petrol pump', 'hp petrol', 'essar petroleum', 'shell petrol'],
    'Groceries': ['zepto', 'blinkit', 'firstclub', 'milkbasket', 'delightful gourmet', 'freshtohome', 'bigbasket', 'jiomart', 'reliance retail', 'reliance payment', 'grocer', 'fresh to home', 'kirana', 'lulu international shopbangalore', 'lulu international sho bangalore in', 'lulu international sho', 'gramiyaa', 'rsp*gramiyaa', 'food on farm', 'gulab oils', 'foodonfarmpickles', 'rsp*blink commerce pvt', 'iap blink commerce pvt ltd bangalore', 'blink commerce pvt ltd bangalore in', 'big basket', 'star bazaar', 'venkateswara co', 'instamart', 'rel retail', 'sm grand mart', 'namdhari', 'ratnadeep', 'fortune hyper', 'dmart', 'd-mart', 'avenue supermarts', 'country delight', 'licious', 'tendercuts', 'supermarket', 'hypermarket', 'more retail', 'spencers', 'spencer retail', 'natures basket', 'nature basket', 'grofers', 'zopnow', 'freshmart', 'easyday', 'reliance fresh', 'reliance smart', 'supr daily', 'meatigo', 'godrej nature'],
    'Food Delivery': ['swiggy', 'zomato', 'dunzo', 'bundl', 'eatclub', 'faasos', 'behrouz', 'box8', 'oven story', 'ovenstory', 'freshmenu', 'eatfit', 'curefoods', 'rebel foods', 'biryani by kilo', 'lunchbox', 'mojo pizza', 'eat sure', 'eatsure'],
    'Food & Dining': ['restaurant', 'kfc', 'mcdonald', 'starbucks', 'taco bell', 'hungerbox', 'pizza', 'burger', 'cafe', 'anand sweets', 'la sunila', 'sukho thai', 'khansaheb', 'empire restaurant', 'samosaparty', 'pearltri food', 'tara s', 'kevala', 'smoor', 'simplifyfoods', 'mannash', 'ishaara', 'tru native', 'godavari vantillu', 'meenaks', 'olive', 'chanda nagar', 'anand s', 'sea poi', 'eatgood technologiebangalore', 'press to', 'milano ice cream', 'sb/starbuc/paymen', 'chutnefy', 'jst snacks 4861424 bengaluru in', 'mahendra 5ivepillars l', 'barbeque nation', 'seven turns', 'bhartiya jalpan', 'nagas', 'mc donalds', 'boba tree', 'le kene', 'onezo', 'zealofo', 'pearltrifoods', 'p761 ph', 'biryani', 'dhaba', 'bakery', 'sweets', 'mithai', 'dominos', "domino's", 'subway', 'burger king', 'wendys', 'haldiram', 'bikanervala', 'saravana', 'sangeetha', 'a2b', 'adyar ananda', 'cafe coffee day', 'ccd', 'chai point', 'chaayos', 'third wave coffee', 'blue tokai', 'barista', 'mainland china', 'ohri', 'paradise biryani', 'behrouz', 'wow momo', 'giani', 'naturals ice', 'amul parlour'],
    'Medical': ['apollo', 'medplus', 'pharmacy', 'hospital', 'dental', 'clinic', 'ebisu eye', 'ramdev medical', 'raam medical', 'rays ph', 'mosaic wellness', 'manmatters', 'kumon', 'superhealth', 'qikwell', 'asian instiute of gas', 'balaji heart center r', 'ram medicals', 'bharat vikas generic m', 'tata 1mg healthcare so', 'tatvartha health', 'aarthi scans pvt ltd', 'clinikally digital hea', 'pharmeasy inmumbai', '1mghealthcaresolutionspgurgaon', 'sri maruthi pharma', 'paediatrix', 'add on scans', 'house of vision', 'netmeds', 'pharmeasy', 'tata 1mg', '1mg', 'wellness forever', 'medkart', 'sastasundar', 'healthkart', 'practo', 'mfine', 'thyrocare', 'dr lal', 'lal path', 'metropolis health', 'srl diagnostics', 'diagnostics', 'pathology', 'radiology', 'eye care', 'optical', 'lensfit', 'lenskart', 'healthcare', 'health care', 'medical centre', 'medical center', 'multispeciality', 'multi speciality', 'nursing home', 'diagnostic centre', 'diagnostic center', 'path lab', 'blood test', 'scan centre', 'scan center', 'surgical', 'orthopaedic', 'orthopedic', 'cardiology', 'maternity', 'fertility', 'dialysis', 'physiotherapy', 'rehabilitation', 'ambulance', 'chemist', 'druggist', 'doctor', 'physician', 'surgeon'],
    'Education': ['nps trust', 'school', 'tuition', 'growthx', 'simpliaxis', 'national public sc', 'npsitplpune', 'rezi resume builder', 'insaid', 'babbel'],
    'Shopping': ['amazon', 'flipkart', 'myntra', 'nykaa', 'lulu international', 'fab india', 'factory outlet', 'svastik', 'portronics', 'skadoosh', 'silverz', 'dailyobject', 'ashi colour', 'kashaya', 'innovative retail', 'reliance digital', 'apple india', 'eureka forbes', 'uniqlo', 'lifelong', 'deena uniform', 'zudio a unit of trent', 'gokwik', 'brand drops', 'inayaaccessories', 'adret retail private l', 'prestige', 'hennes n mauritzbengaluru', 'worldofasaya', 'rsp*printo document s', 'aditya birla fashion anmumbai', 'toyota kirloskar motor', 'ind*vistaprint', 'bibliophiles', 'life style internationabengaluru', 'handpickd', 'mr diy', 'croma', 'diverse retails', 'hamleys', 'gyftr', 'flipkart internet', 'ikea', 'tuibinz', 'showoffff', 'aditya birla fashion', 'soch apparels', 'decathlon', 'ventota retail', 'flipkart payments', 'fabindia', 'nkp empire', 'miniso', 'kk oasis', 'meesho', 'ajio', 'tatacliq', 'tata cliq', 'westside', 'pantaloons', 'shoppers stop', 'lifestyle stores', 'zara', 'pepperfry', 'urban ladder', 'wakefit', 'boat lifestyle', 'noise', 'mamaearth', 'wow skin', 'the man company', 'beardo', 'sugar cosmetics', 'plum goodness', 'dot and key', 'mcaffeine', 'firstcry', 'hopscotch', 'licious', 'titan company', 'fastrack', 'sonata', 'puma', 'adidas', 'nike', 'reebok', 'skechers', 'bata', 'metro shoes', 'reliance trends', 'max fashion', 'v-mart', 'vmart', 'citykart', 'easybuy'],
    'Jewellery': ['jeweller', 'thangamaligai', 'ramala', 'malabar', 'tanishq', 'kalyan jewell', 'joyalukkas', 'senco gold', 'pc jeweller', 'bluestone', 'caratlane', 'c puttaiah and sons', 'sparkle gold', 'shree sai gold'],
    'Health & Wellness': ['kashayam ayurveda', 'body craft', 'chillchemy', 'o2 spa', 'vlcc', 'reboot', 'ultrahuman', 'sushrut ayurved', 'nutrition', 'tru native f&b private', 'razorpay*bright nutric', 'health and happine', 'happylab solutions pvt', 'traya health', 'herbs nutriproducts pr', 'rsp*fitshit health so', 'naturaltein lng privat', 'satiya nutraceutica', 'curefit', 'aeronutrix sports', 'avimee herbal private', 'helios lifestyle pvt l', 'herbaceous'],
    'Transport': ['uber', 'ola', 'parking', 'metro', 'cab', 'park plus', 'fastag', 'm s nexus hyderabad re 356', 'm s nexus hyderabad re', 'nexus koramangala', 'jsp auto core', 'rapido', 'namma metro', 'bmtc', 'best bus', 'dtc', 'irctc', 'redbus', 'abhibus', 'paytm travel', 'parkplus', 'valet', 'toll', 'nhai', 'fastag recharge'],
    'Travel': ['emirates', 'etihad', 'indigo', 'vistara', 'air india', 'spicejet', 'akasa air', 'oebb', 'wien ticket', 'jetpac', 'vfs global', 'mmt hotel', 'makemytrip', 'goibibo', 'cleartrip', 'yatra', 'redbus', 'flixbus', 'irctc', 'ixigo', 'easemytrip', 'agoda', 'booking.com', 'airbnb', 'oyo', 'treebo', 'fabhotels', 'mmt', 'happyeasygo', 'airasia', 'air india express', 'qatar airways', 'singapore airlines', 'lufthansa', 'british airways', 'klm', 'turkish airlines', 'sri lankan', 'thai airways', 'hotel', 'resort', 'visa fee', 'vfs'],
    'Bills & Utilities': ['airtel', 'vodafone', 'vil pay', 'electricity', 'broadband', 'tata sky', 'cred', 'credpay', 'airtel in si', 'www airtel', 'spaybbps 9004201229 banga', 'bharat billpayment 512602431859', 'bharat billpayment 509706133632', 'bharat billpayment 503604408941', 'gateway security', 'bescom', 'tata power', 'adani electricity', 'mseb', 'mahadiscom', 'torrent power', 'bses', 'jio', 'bsnl', 'act fibernet', 'hathway', 'tataplay', 'tata play', 'dish tv', 'd2h', 'mahanagar gas', 'indraprastha gas', 'igl', 'adani gas', 'water board', 'bwssb', 'municipal', 'property tax', 'bbps', 'electricity board', 'gas agency', 'indane', 'hp gas', 'bharat gas', 'vi recharge', 'jio recharge', 'airtel recharge', 'dth recharge', 'broadband bill'],
    'Subscriptions': ['netflix', 'hotstar', 'spotify', 'amazon prime', 'mflxnl', 'dream11', 'dreampl', 'alleven', 'uni seo', 'directo', 'claude.ai', 'anthropic', 'openai *chatgpt subscr', 'openai', 'rechargevali', 'bundl technologiesbengaluru', 'rsp*eenadu television', 'googlecloud', 'ind*linkedin', 'upwork', 'emudhra', 'youtube premium', 'youtube', 'prime video', 'zee5', 'sonyliv', 'jiocinema', 'jio cinema', 'apple services', 'apple.com', 'icloud', 'google play', 'google storage', 'google one', 'microsoft', 'adobe', 'canva', 'notion', 'zoom', 'dropbox', 'github', 'chatgpt', 'claude', 'perplexity', 'audible', 'kindle unlimited', 'storytel', 'gaana', 'wynk', 'jiosaavn', 'hungama', 'disney', 'hbo', 'paramount', 'apple tv', 'apple music', 'mubi', 'curiosity'],
    'Personal Care': ['loreal', 'hair', 'salon', 'grooming', 'foxtale', 'tru derma pvt ltd', 'youstabengaluru', 'twistylocks', 'seoulskin', 'mytrident', 'minimalist', 'fsn ecommerce', 'urban company', 'urbanclap', 'yes madam', 'naturals salon', 'lakme salon', 'jawed habib', 'enrich salon', 'bodycraft', 'o2 spa', 'kaya clinic', 'skin clinic', 'derma', 'haircut'],
    'Household Help': ['urbanclap'],
    'Entertainment': ['movie', 'pvr', 'inox', 'district', 'game', 'grips go karting and b', 'viacom18 media private', 'paul john', 'bookmyshow', 'pvr inox', 'cinepolis', 'carnival cinemas', 'paytm insider', 'insider.in', 'ticketnew', 'district by zomato', 'steam', 'playstation', 'xbox', 'nintendo', 'epic games', 'roblox'],
    'Kids': ['firstcry', 'ignited brain', 'ms kids', 'cuddly', 'hopscotch', 'babyhug', 'mamy poko', 'pampers', 'huggies', 'hamleys', 'toys'],
    'Health Insurance': ['hdfc general', 'hdfc ergo', 'star health', 'starhealth', 'niva bupa', 'care health', 'health insurance', 'mediclaim'],
    'Insurance': ['acko', 'lic', 'insurance', 'pramerica', 'policybazaar', 'ditto insurance', 'digit insurance', 'go digit', 'bajaj allianz', 'icici lombard', 'max life', 'hdfc life', 'sbi life', 'term insurance'],
    'Investments': ['nps trust', 'mutual fund', 'sip', 'groww', 'smallcase', 'npsitpl', 'zerodha', 'upstox', 'kuvera', 'coin by zerodha', 'nps', 'ppf', 'et money', 'paytm money', 'angel one', 'dhan', 'indmoney'],
    'Rent': ['redgirraffe', 'redgiraffe', 'red giraffe', 'rentenpe', 'rent en pe', 'rentpe', 'nobroker', 'no broker', 'housing.com rent', 'magicbricks rent', 'rentomojo', 'furlenco', 'nestaway', 'stanza living', 'oyo life', 'colive', 'zolo', 'house rent', 'rent payment', 'monthly rent', 'society maintenance', 'maintenance charges'],
    'Fees & Charges': ['joining fee', 'annual fee', 'igst', 'surcharge', 'fuel surcharge', 'forex markup', 'rent surcharge', 'igst @', 'forex mark-up fee retail dcc', 'redemption fee - cp002279270', 'processing fee #1965508', 'cbdt'],
    'Donations': ['bharat vikas parishad', 'impact guru'],
}

# --------------------------------------------------------------------------- #
# Merchant normalization
# --------------------------------------------------------------------------- #
# Gateway / channel prefixes banks prepend to the real merchant name, e.g.
# "RSP*SWIGGY", "PAYU*NETFLIX", "POS AMAZON", "UPI/123456/SWIGGY".
_GATEWAY_PREFIXES = (
    "rsp", "payu", "razorpay", "ccavenue", "ind", "iap", "pos", "upi", "upicc",
    "neft", "imps", "ach", "ecs", "nach", "bil", "vin", "mc", "visa",
    "mastercard", "rupay", "amex", "paytm", "phonepe", "gpay", "googlepay",
    "bharatpe", "pinelabs", "pine labs", "worldline", "atom", "billdesk",
    "juspay", "cashfree", "easebuzz", "instamojo", "dcc", "fcy", "moto",
    "ecom", "www",
)
_PREFIX_RE = re.compile(
    r"^(?:"
    + "|".join(re.escape(p) for p in sorted(_GATEWAY_PREFIXES, key=len, reverse=True))
    + r")\s*[*\/:\-_. ]\s*",
    re.IGNORECASE,
)

# Trailing place suffixes statements append, e.g. "SWIGGY BENGALURU IN".
_PLACE_SUFFIXES = {
    # cities
    "bengaluru", "bangalore", "mumbai", "delhi", "hyderabad", "chennai",
    "pune", "kolkata", "ahmedabad", "jaipur", "kochi", "cochin", "lucknow",
    "indore", "surat", "nagpur", "gurgaon", "gurugram", "noida", "thane",
    "goa", "mysore", "mysuru", "coimbatore", "vizag", "visakhapatnam",
    "bhopal", "patna", "vadodara", "ludhiana", "agra", "nashik", "faridabad",
    "meerut", "rajkot", "kalyan", "vasai", "varanasi", "srinagar",
    "aurangabad", "dhanbad", "amritsar", "prayagraj", "allahabad", "ranchi",
    "howrah", "jabalpur", "gwalior", "vijayawada", "jodhpur", "madurai",
    "raipur", "kota", "guwahati", "chandigarh", "solapur", "hubli",
    "tiruchirappalli", "trichy", "bareilly", "moradabad", "aligarh",
    "tiruppur", "mangalore", "mangaluru", "belgaum", "belagavi",
    "secunderabad", "ernakulam", "trivandrum", "thiruvananthapuram",
    "calicut", "kozhikode", "pondicherry", "puducherry", "dehradun",
    "shimla", "udaipur", "bhubaneswar", "cuttack", "guwahati", "siliguri",
    # states / regions
    "karnataka", "maharashtra", "telangana", "kerala", "gujarat",
    "rajasthan", "haryana", "punjab", "bihar", "odisha", "assam",
    "jharkhand", "chhattisgarh", "uttarakhand", "goa",
    # countries / country codes
    "india", "bharat", "in", "ind", "usa", "us", "uk", "uae", "sg",
    "singapore", "aus", "canada",
    # state codes as printed after the city ("PUNE MH", "BENGALURU KA")
    "mh", "ka", "tn", "dl", "wb", "gj", "kl", "hr", "pb", "rj", "up",
    "mp", "ts", "ap",
}
# Multi-word place suffixes checked before single tokens.
_PLACE_SUFFIX_PHRASES = (
    "new delhi", "tamil nadu", "andhra pradesh", "west bengal",
    "uttar pradesh", "madhya pradesh", "himachal pradesh",
    "arunachal pradesh", "jammu and kashmir",
)
# Legal-form suffixes that don't distinguish merchants for grouping.
_LEGAL_SUFFIXES = {
    "pvt", "private", "ltd", "limited", "llp", "inc", "corp", "corporation",
    "company", "co",
}
# Acronyms kept upper-case in display names.
_ACRONYMS = {
    "HPCL", "IOCL", "BPCL", "KFC", "PVR", "INOX", "UPI", "ATM", "EMI", "GST",
    "IGST", "CGST", "SGST", "HDFC", "ICICI", "SBI", "IDFC", "RBL", "HSBC",
    "MMT", "IRCTC", "BESCOM", "BMTC", "LIC", "NPS", "OTT", "DTH", "FASTAG",
    "BBPS", "NEFT", "IMPS", "POS", "AI", "IT", "TV", "AC", "DC", "EV",
    "HP", "MR", "DR", "DMART",
}


def _display_token(token):
    """Title-case one token, preserving acronyms and mixed-case brands."""
    if not token:
        return token
    if "-" in token:
        return "-".join(_display_token(part) for part in token.split("-"))
    upper = token.upper()
    if upper in {"OF", "AND", "THE", "FOR", "IN", "AT", "ON"}:
        return upper.capitalize()
    if upper in _ACRONYMS:
        return upper
    if any(ch.isdigit() for ch in token):
        # e.g. 1MG, 7ELEVEN-ish tokens read better upper-cased when short.
        return upper if len(token) <= 5 else token.capitalize()
    if token.isupper() and len(token) <= 2:
        return upper  # very short all-caps tokens are usually acronyms
    if not (token.isupper() or token.islower()):
        return token  # already mixed case (BigBasket, McDonald) — keep as-is
    # Handle apostrophes: "DOMINO'S" -> "Domino's", "O'BRIEN" -> "O'Brien".
    parts = token.split("'")
    titled = []
    for i, part in enumerate(parts):
        if not part:
            titled.append(part)
        elif i > 0 and len(part) == 1:
            titled.append(part.lower())
        else:
            titled.append(part[:1].upper() + part[1:].lower())
    return "'".join(titled)


def normalize_merchant(description):
    """Return a clean display/grouping name for a raw statement description.

    Strips payment-gateway prefixes (``RSP*``, ``PAYU*``, ``RAZORPAY*``,
    ``CCAvenue``, ``IND*``, ``IAP``, ``POS``, ``UPI/`` ...), trailing
    city/state/country suffixes, legal-form suffixes (Pvt Ltd etc.),
    trailing reference numbers / long digit runs, and normalizes
    punctuation spacing and casing (acronyms preserved). The stored
    transaction description is left untouched — this is used for
    categorization matching, merchant grouping and fingerprinting.

    >>> normalize_merchant("RSP*SWIGGY BENGALURU IN")
    'Swiggy'
    >>> normalize_merchant("PAYU*NETFLIX.COM 9876543210")
    'Netflix'
    """
    if not description:
        return ""
    text = re.sub(r"\s+", " ", str(description)).strip(" -|\t")
    if not text:
        return ""

    # UPI strings: UPI/<ref>/<merchant>/... — keep the first segment that is
    # not a numeric/long reference.
    if re.match(r"upi(?:cc)?/", text, re.IGNORECASE):
        segments = [seg.strip() for seg in text.split("/")[1:] if seg.strip()]
        for seg in segments:
            if not re.fullmatch(r"[\d\-]{4,}", seg) and not re.fullmatch(
                r"[A-Za-z0-9]{12,}", seg
            ):
                text = seg
                break
        else:
            text = segments[0] if segments else text

    # Strip gateway prefixes repeatedly ("POS RSP*SWIGGY" -> "SWIGGY").
    for _ in range(4):
        stripped = _PREFIX_RE.sub("", text, count=1).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    # "M/S " style prefixes.
    text = re.sub(r"^m\s*/\s*s\s+", "", text, flags=re.IGNORECASE)
    # UPI handles / VPAs: "merchant@okhdfcbank", "name@paytm".
    text = re.sub(r"@[A-Za-z][A-Za-z0-9.\-]*", " ", text)
    # "PAYMENT TO/FOR X", "PAID TO X", "TXN TO X" channel phrasing.
    text = re.sub(r"^(?:payment|paid|txn|transfer|sent)\s+(?:to|for)\s+",
                  "", text, flags=re.IGNORECASE)

    # Domain-style names: AMAZON.IN / NETFLIX.COM / WWW.SWIGGY.IN -> AMAZON etc.
    text = re.sub(
        r"\b([A-Za-z0-9\-]+)\.(?:com|in|co|net|org|io|ai)(?:\.[a-z]{2})?\b",
        r"\1",
        text,
        flags=re.IGNORECASE,
    )

    # Punctuation spacing: gateway stars, slashes, underscores become spaces;
    # other punctuation is dropped except apostrophes/hyphens inside words.
    text = re.sub(r"[*\/\\|_#]+", " ", text)
    text = re.sub(r"[^\w\s'&+\-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-")

    # Drop standalone long digit runs (reference numbers, PIN codes) anywhere,
    # and trailing alphanumeric reference tokens (TXN12345678, REF998877).
    tokens = [t for t in text.split(" ") if t and not re.fullmatch(r"\d{5,}", t)]
    while tokens and re.fullmatch(r"[A-Za-z]*\d{4,}[A-Za-z0-9]*", tokens[-1]):
        tokens.pop()
    text = " ".join(tokens)

    # Trailing place / legal suffixes, repeatedly ("... PVT LTD BANGALORE IN").
    changed = True
    while changed and text:
        changed = False
        low = text.lower()
        for phrase in _PLACE_SUFFIX_PHRASES:
            if low.endswith(" " + phrase):
                text = text[: -(len(phrase) + 1)].strip(" .-")
                changed = True
                break
        if changed:
            continue
        tokens = text.split(" ")
        if len(tokens) > 1:
            last = tokens[-1].strip(".").lower()
            if (last in _PLACE_SUFFIXES or last in _LEGAL_SUFFIXES) and \
                    tokens[-2].strip(".").lower() != "of":
                text = " ".join(tokens[:-1]).strip(" .-")
                changed = True
                continue
            # Glued city suffix: "TECHNOLOGIESBENGALURU" -> "TECHNOLOGIES".
            for place in ("bengaluru", "bangalore", "hyderabad", "mumbai",
                          "chennai", "kolkata", "ahmedabad", "gurugram",
                          "gurgaon"):
                if last.endswith(place) and len(last) > len(place) + 2:
                    tokens[-1] = tokens[-1][: -len(place)]
                    text = " ".join(tokens).strip(" .-")
                    changed = True
                    break

    if not text:
        return ""
    return " ".join(_display_token(t) for t in text.split(" ") if t)


DEFAULT_CATEGORY = "Miscellaneous"


def categorize(description):
    """Return a {"category", "confidence"} dict for a description.

    - User override match → confidence 1.0 (user-confirmed mappings are trusted).
    - Keyword rule match   → confidence 1.0.
    - No match             → Miscellaneous, confidence 0.0.

    User overrides (DB) win first; then the static keyword rules in declared
    order; otherwise Miscellaneous.
    """
    if not description:
        return {"category": DEFAULT_CATEGORY, "confidence": 0.0}
    text = description.lower()
    # Also match against the normalized merchant name so gateway prefixes,
    # city suffixes and reference numbers don't hide the merchant
    # (e.g. "RSP*SWIGGY BENGALURU IN" matches the "swiggy" rule either way,
    # and "HP-PAY" normalizes to "HP Pay" matching "hp pay").
    normalized = normalize_merchant(description).lower()
    haystacks = (text, normalized) if normalized and normalized != text else (text,)

    # User overrides take precedence.
    try:
        for pattern, category in db.get_overrides():
            if not pattern:
                continue
            pattern_norm = normalize_merchant(pattern).lower()
            if any(pattern in h or (pattern_norm and pattern_norm in h)
                   for h in haystacks):
                return {"category": category, "confidence": 1.0}
    except Exception:
        # DB may not be initialised yet during early parsing — fall through to rules.
        pass

    # A rent-platform surcharge/fee row is a fee, not rent — check before
    # the platform keywords in the Rent rules claim it.
    if any("surcharge" in h for h in haystacks):
        return {"category": "Fees & Charges", "confidence": 1.0}

    # Strong healthcare/rent descriptors win over broad grocery/bill
    # keywords that can appear inside their names or payment channel.
    for category in ("Health Insurance", "Medical", "Rent"):
        if any(kw in h for kw in CATEGORY_RULES[category] for h in haystacks):
            return {"category": category, "confidence": 1.0}

    for category, keywords in CATEGORY_RULES.items():
        for kw in keywords:
            if any(kw in h for h in haystacks):
                return {"category": category, "confidence": 1.0}

    # BillDesk is a payment gateway, not a merchant: rows naming an
    # underlying biller matched that biller's rule above (the gateway
    # prefix is stripped during normalization); a bare BillDesk debit
    # is a bill payment with no biller named.
    if any("billdesk" in h or "bill desk" in h for h in haystacks):
        return {"category": "Bills & Utilities", "confidence": 1.0}
    return {"category": DEFAULT_CATEGORY, "confidence": 0.0}


def recategorize(pattern, category):
    """Save a pattern→category override and apply it to existing rows.

    Returns the number of transactions retroactively updated.
    """
    db.save_override(pattern, category)
    return db.apply_override_retroactively(pattern, category)


def builtin_rules():
    """The static keyword rules, for display in the rules editor.

    User overrides (category_overrides) are checked first and always win
    over these; built-ins are read-only in the UI.
    """
    return [
        {"category": category, "keywords": list(keywords)}
        for category, keywords in CATEGORY_RULES.items()
    ]


def merchant_pattern(description):
    """The rule pattern learned from a correction to one transaction.

    Uses the normalized merchant name ("RSP*SWIGGY BENGALURU IN" -> "swiggy")
    so the rule generalizes across gateway prefixes/cities, instead of the
    full raw description. Falls back to the raw description when
    normalization leaves too little to match safely.
    """
    normalized = normalize_merchant(description or "").lower().strip()
    if len(normalized) >= 3:
        return normalized
    return (description or "").strip().lower()


def learn_from_correction(description, category):
    """Persist a merchant rule from a user correction and apply it
    retroactively. Returns (pattern, retroactively_updated_count)."""
    pattern = merchant_pattern(description)
    if not pattern:
        return "", 0
    return pattern, recategorize(pattern, category)
