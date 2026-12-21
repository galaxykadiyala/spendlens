# Reward-point valuation research

Accessed **2026-12-21**. Issuer pages/terms preferred; secondary sources used
only where issuer pages were incomplete or dated. Items marked
*unverified/conflicting* should be confirmed in the issuer app/MITC before
relying on them. Effective % = earn × best-value point value, before
redemption fees and caps. Presets seeded from this research live in
`backend/rewards_config.py` and are editable per card.

## Summary

| Card | Currency | Best point value | Cash-like value | Base return | Best category return | Expiry |
|---|---|---:|---:|---:|---:|---|
| HDFC Diners Club Black | Reward Points | ₹1.00 SmartBuy travel / 1:1 miles | ₹0.30 cashback | 3.33% | SmartBuy accelerated; 6.66% weekend dining | 3 years |
| HDFC Swiggy | Cashback ₹ | ₹1 statement credit | ₹1 | 1% | 10% Swiggy app | none (auto-credit) |
| HSBC Live+ | Cashback ₹ | ₹1 statement credit | ₹1 | 1.5% | 10% dining/food/grocery/shopping/utilities | none (auto-credit) |
| IDFC FIRST Power+ | Reward Points | ₹0.25 flat | ₹0.25* | 0.5% | 5% HPCL fuel, groceries+utilities, FASTag (capped) | marketed never-expire* |
| IDFC FIRST Select | Reward Points | ₹0.25 flat | ₹0.25 pay-with-points | 0.375% | 1.25% dining/travel | 24 months |
| IndusInd CRED RuPay | CRED Points | ₹1.00 in CRED | ₹0.50 bill payment | 1% | 5% e-commerce/CRED (capped) | 24 months |
| RBL IndianOil XTRA | Fuel Points | ₹0.50 as IndianOil fuel | ₹0.10 portal | 1% | 7.5% select IndianOil fuel (capped) | 2 years |
| Standard Chartered Ultimate | 360 Rewards Points | ₹1.00 catalogue | none verified | 3.33% | 3.33% most spends; 2% bills/groceries/etc. | 3 years |
| Axis Horizon | EDGE Miles | ₹1.00 Travel EDGE / Pay By Rewards | ₹1.00 | 2% | 5% Travel EDGE / direct airlines | 3 years |
| Axis Amex Privilege | EDGE Reward Points | ₹0.20 vouchers/Travel EDGE | ₹0.20* | 1% | 1% + milestone | 3 years |
| ICICI Amazon Pay | Points → Amazon Pay balance | ₹1.00 Amazon balance | none | 1% | 5% Amazon.in with Prime | gift-card terms |
| Federal One (OneCard) | OneCard Points | ₹0.10 Pay With Points | ₹0.10 | 0.2% | 1% top-2 categories | lifetime while in use |

## Per-card notes

### HDFC Diners Club Black
5 RP/₹150 retail; SmartBuy hotels 10X, flights 5X, vouchers/trains 3X
(secondary, offer-dependent); 2X weekend standalone dining. No RP on fuel,
wallet loads, EMI. Redemption: SmartBuy flights/hotels 1 RP = ₹1; AirMiles
1:1 (partner list dated — *unverified current partners*); catalogue up to
₹0.50; cashback ₹0.30. SmartBuy bonus caps: legacy 7,500/month, Metal
10,000/month; max 70% of booking in points. Fee ₹10,000+GST, waiver ₹5L/yr
legacy / ₹8L Metal. Rent earn *conflicting* (capped vs zero).
Sources: https://v.hdfc.bank.in/htdocs/common/diners-club/products/diners-club-black-credit-card-premium.html ·
https://www.choice-iq.com/cards/hdfc-diners-club-black-metal

### HDFC Swiggy
Cashback card, no points. 10% Swiggy app (cap ₹1,500/cycle), 5% eligible
online categories (cap ₹1,500), 1% other (cap ₹500). Statement credit at
face value next statement. Fee ₹500+GST, waiver ₹2L/yr. Card being
phased out/migrated (Swiggy Ornge/BLCK) per secondary sources; minimum
transaction for 10% tier *conflicting* (₹100 issuer T&C vs ₹249 newer
secondary).
Sources: https://www.hdfcbank.com/content/bbp/repositories/723fb80a-2dde-42a3-9793-7ae1be57c87f/?path=%2FPersonal%2FPay%2FCards%2FCredit+Card%2FCredit+Card+Landing+Page%2FCredit+Cards%2FSwiggy+HDFC+Bank+Credit+Card%2FT-and-C-Swiggy-HDFC-Bank-Credit-Card.pdf ·
https://cardadvisor.in/cards/hdfc-swiggy

### HSBC Live+
Cashback card, no rewards programme (issuer). Revamped 26 Jul 2026: 10% up
to ₹1,200/month combined on dining, food delivery, grocery, shopping,
utilities; 1.5% most other spends; Amazon/Flipkart/Myntra earn 1.5%.
0% fuel, rent, insurance, wallets, education, government, jewellery,
international. Beyond-cap bucket spend may earn 0 (*probable, unverified
verbatim*). Credited within 45 days of statement. Fee ₹999+GST, reversed
if annual spends exceed ₹2L.
Sources: https://www.hsbc.bank.in/content/dam/hsbc/in/documents/credit-cards/live-plus-credit-card-services-guide.pdf ·
https://www.choice-iq.com/blog/hsbc-live-plus-card-guide

### IDFC FIRST Power+
30 RP/₹150 (5% at ₹0.25) HPCL fuel (cap 2,400 RP/cycle),
groceries+utilities (shared cap 400 RP/cycle), FASTag (200 RP/cycle);
3 RP/₹150 (0.5%) elsewhere/UPI. ₹0.25 flat: catalogue, app travel (up to
70% of booking), pay-with-points; statement credit *unverified for this
card*. ₹99+GST per redemption — redeem in large lots. Expiry marketed
never-expire; *verify in app*. Fee ₹499+GST, waiver ₹1.5L/yr.
Sources: https://stage.idfcfirstbank.com/content/dam/idfcfirstbank/pdf/cards/FIRST-Powerplus-TnC-Travel-Shop.pdf ·
https://cardmetric.in/cards/idfc-first-power-plus-credit-card

### IDFC FIRST Select
1X = 1 pt/₹200, 1 pt = ₹0.25. 10X dining/travel (1.25%), 3X most other
(0.375%), 1X utilities/insurance/railways/FASTag (0.125%), 0 fuel/EMI.
International earn *conflicting* (10X vs excluded, Dec 2026 sources
disagree). ₹0.25 flat: pay-with-points, vouchers, app travel (up to 70%),
merchandise; no miles transfer; ₹99+GST redemption fee. Expiry 24 months
from Jul 2026 cycle.
Sources: https://www.idfcfirst.bank.in/content/dam/idfcfirstbank/pdf/credit-card/FIRST-Select-Credit-Card-Communication-May-26.pdf ·
https://www.idfcfirst.bank.in/rewards-gallery?icid=firstrewards_inspotlight

### IndusInd CRED RuPay
5 pts/₹100 e-commerce/CRED Pay/Travel/Store/gift cards/UPI-online;
1 pt/₹100 Scan & Pay, CRED bills, international, other eligible; excluded
categories (fuel, rent, wallet, government, education, jewellery, tolls,
EMI, non-CRED UPI/utilities) earn 0. ₹1/pt CRED Travel/Store/CRED Pay
(70% ceiling, basis *unverified*); ₹0.50/pt bill/utility payment. No miles
transfer. Accelerated cap 5,000 pts/cycle. Expiry 24 months. Fee ₹499+GST,
no waiver.
Sources: https://www.indusind.bank.in/in/en/personal/cards/credit-card/CRED-IndusInd-Bank-ruPay-credit-card.html ·
https://www.indusind.bank.in/in/en/about-us/mediabrand/FY/2025-2026/September/launch-of-cred-indusInd-bank-rupay-credit-card.html

### RBL IndianOil XTRA
15 Fuel Points/₹100 at select IndianOil stations; 2 FP/₹100 other eligible.
Conversion 3 FP = 5 XTRAREWARDS pts (1 = ₹0.30) ⇒ ₹0.50/FP as fuel;
portal ₹0.10/FP; no statement credit. Cap 2,000 FP/month accelerated.
Expiry 2 years. Welcome 3,000 FP; quarterly milestone 1,000 FP at ₹75k.
Fee ₹1,500+GST, waiver ₹2.75L/yr. Redemption fee ₹99+GST, possible waiver
above 5,000 FP (*confirm*).
Sources: https://webassets.rbl.bank.in/document/credit-cards/tnc-indianoil-rbl-bank-extra-credit-card.pdf ·
https://www.rbl.bank.in/personal-banking/cards/credit-cards/indianoil-rbl-bank-xtra-credit-card

### Standard Chartered Ultimate
5 pts/₹150 (3.33%) most spends; 3 pts/₹150 (2%) utilities, supermarkets,
insurance, rent, education, government; 0 fuel (surcharge waiver instead);
5% duty-free cashback capped ₹1,000/cycle. 360 Rewards catalogue 1 pt = ₹1
(issuer T&C); no verified statement-credit route (₹0.25 claims appear to
conflate SC Rewards card — *conflicting*). Realised value depends on
catalogue face-value availability. Expiry 3 years; ₹99 redemption fee.
Joining 6,000 pts, renewal 5,000 pts on fee payment; no spend waiver.
Sources: https://av.sc.com/in/content/docs/in-ultimate-credit-card-tnc.pdf ·
https://swipewise.com.co/cards/sc-ultimate

### Axis Horizon
EDGE Miles: 5/₹100 Travel EDGE + direct airlines; 2/₹100 other eligible
incl. OTAs; 0 transport/tolls, utilities, insurance, education,
government, wallet, rent, fuel. ₹1/mile Travel EDGE and Pay By Rewards
(min 500); partner transfer mostly 1:1 (some 2:1, list changeable);
catalogue variable. Expiry 3 years, possible 365-day inactivity lapse.
Welcome 5,000 miles; renewal 1,500 miles.
Sources: https://www.axis.bank.in/docs/default-source/default-document-library/credit-cards/terms-and-conditions-for-horizon-credit-card.pdf ·
https://cardadvisor.in/articles/axis-edge-rewards-guide-2026

### Axis Amex Privilege
Earns Axis EDGE Reward Points (not Amex Membership Rewards): 10 pts/₹200
(1% at ₹0.20) eligible spends; 0 insurance, rent, fuel, education,
utilities, government, wallet, jewellery, gift cards, tolls. Vouchers/
Travel EDGE ₹0.20/pt (issuer welcome/milestone valuation); statement credit
₹0.20 *unverified for this card*; transfers mostly 10:1 (usually worse).
Milestone 10,000 pts at ₹2.5L/yr; fee waiver ₹5L/yr. Expiry 3 years.
Sources: https://archive.axis.bank.in/retail/cards/credit-card/privilege-credit-card-with-unlimited-benefits ·
https://cardadvisor.in/cards/axis-privilege

### ICICI Amazon Pay
5% Amazon.in with Prime, 3% without; 2% partner/digital/gift cards; 1%
other; 0 fuel, precious metals, tax, rent, education, international,
utilities outside Amazon, EMI. Points auto-convert to Amazon Pay balance
at ₹1/pt; no other redemption. No earn cap stated. Amazon travel earn
*conflicting* across terms editions.
Sources: https://www.icici.bank.in/managed-assets/docs/personal/cards/tc-for-amazon-pay-credit-card.pdf ·
https://www.choice-iq.com/cards/amazon-pay-icici

### Federal One (OneCard)
Federal Bank One co-brand (not Scapia). 1 pt/₹50 base (0.2% at ₹0.10);
5X (1%) in top-2 monthly categories if ≥₹750 spent in ≥3 categories;
0 fuel, rent, wallet, EMI, bills/utilities. Pay With Points ₹0.10/pt only
material route; minimum redemption *conflicting*. Lifetime validity while
in use; nullified after 365 days unused.
Sources: https://www.federal.bank.in/-/key-fact-statement-onecard ·
https://www.choice-iq.com/cards/onecard-federal
