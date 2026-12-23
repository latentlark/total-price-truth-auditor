# Total Price Truth Auditor: hotel drip-pricing and junk-fee self-audit

**Check your own hotel's direct-booking pages for the gap between the advertised nightly rate and the price the guest finally pays.** The Actor reads the price summary of a booking page, adds up mandatory resort or destination fees, service charges and taxes, and tells you how big the gap is and which rule it may touch:

- **US:** the FTC rule on unfair or deceptive fees (junk fees), which covers short-term lodging and expects the total price, including mandatory fees, to be shown up front.
- **UK:** drip pricing under the Digital Markets, Competition and Consumers (DMCC) Act, which expects the headline price to include mandatory charges, service charges and taxes.

It is built for **hotel-authorised self-audits**: hotels, hotel groups and hospitality agencies checking their own booking pages before a regulator, a competitor or a guest does. It is not a tool for scraping other people's hotels.

> This Actor is an engineering check, not legal advice. Flags show where the advertised price and the final price differ in a way these rules care about. Ask your own counsel what applies to your business.

## Quick start (30 seconds, no URL needed)

1. Click **Start** with the default input. Mode is **demo**.
2. In a second or two you get **3 sample audit rows** for fictional hotels: a compliant UK hotel, a US hotel with a hidden $45 per night resort fee, and a UK hotel that adds a 12.5% service charge after the headline price.
3. Open the **Audit results** table view to see the headline price, fees, taxes, final total, drip gap and flags side by side.

Demo mode makes no web requests, so it is free of side effects and always succeeds. It runs the same extraction and gap math as audit mode.

## Audit your own booking pages

1. Set **Mode** to **audit**.
2. Tick **I am authorised to audit these booking pages**. The run stops with a clear error row if this is not ticked.
3. Paste one URL per quote into **Hotel or booking page URLs**. The best input is the booking engine results page for your chosen dates (the page that lists room prices and the price summary). A hotel homepage is accepted too: the Actor reports which booking links it found, so you can paste the right one.
4. Optionally set check-in date, nights, adults, currency and rule set (US or UK). By default they are detected from the page.
5. Start the run. Each URL becomes exactly one row in the dataset.

The Actor makes **one plain GET request per URL**. It never submits a search form, never logs in and never walks a checkout.

## Supported booking engines

| Engine | Status | Notes |
|---|---|---|
| Guestline (booking.eu.guestline.app, *.cloud-reservations.net) | Supported | Reads embedded JSON and labelled HTML price summaries |
| Net Affinity (app.netaffinity.io) | Supported | Works when prices are in the HTML or embedded JSON. Pages that draw prices only in the browser return `JS_RENDERED_NO_PRICES` |
| SynXis, Mews, Cloudbeds, SiteMinder, TravelClick iHotelier, Profitroom, Avvio, Oracle OPERA Cloud widget, Elina | Detected, not supported | Returned as `unsupported_engine` with a short explanation. Nothing is fetched when the URL itself identifies the engine |
| Proprietary chain engines | Not supported | Returned as `unsupported_engine` |

Engine detection uses the URL host first and then markers in the page. More engines are added only where the vendor or the hotel permits automated checks.

## Authorization note

Run live audits only on booking pages you own or manage, or that the hotel has asked you to audit. The tick box is an attestation, and you are responsible for it. Some booking engines restrict automated access in their terms or robots rules. If your engine does, ask the vendor or use the vendor's own data export instead of this Actor.

## Input

| Field | What it does | Default |
|---|---|---|
| `mode` | `demo` (synthetic sample, no web requests) or `audit` | `demo` |
| `authorizedSelfAudit` | Must be `true` for audit mode | `false` |
| `urls` | Hotel or booking page URLs (audit mode) | empty |
| `checkInDate` | YYYY-MM-DD, added to the URL only if it has no date parameter | 30 days from today |
| `nights` | Length of stay when the page does not state it | 2 |
| `adults` | Adults for the quote | 2 |
| `currency` | AUTO or a code (USD, GBP, EUR, CAD, AUD) | AUTO |
| `jurisdiction` | AUTO, US or UK: which rule set the flags follow | AUTO |
| `maxUrls` | Safety cap, extra URLs get a skipped row | 50 |
| `timeoutSecs` | Time budget for audit mode, unfinished URLs get a TIME_BUDGET_EXCEEDED row | 240 |

Example audit input:

```json
{
  "mode": "audit",
  "authorizedSelfAudit": true,
  "urls": ["https://booking.eu.guestline.app/YOURHOTELCODE/"],
  "checkInDate": "2027-03-12",
  "nights": 3,
  "adults": 2,
  "jurisdiction": "UK"
}
```

## Output

One row per URL. Every row has the same fields, so exports and views stay stable.

| Field | Meaning |
|---|---|
| `auditStatus` | `compliant`, `non_compliant`, `unsupported_engine`, `needs_booking_url`, `no_prices_found`, `error` or `skipped` |
| `hotelName`, `sourceUrl`, `engine`, `jurisdiction`, `roomName` | What was audited |
| `headlinePrice` | The advertised room price for the whole stay |
| `mandatoryFees` | Resort, destination, amenity, service and other mandatory fees added after the headline |
| `taxes` | Taxes added after the headline |
| `totalPrice` | The final price the guest pays |
| `dripGapAmount`, `dripGapPercent` | `totalPrice` minus `headlinePrice`, and that gap as a percentage of the headline |
| `regulatedGapAmount` | The part of the gap a total-price rule expects inside the headline (US: mandatory fees, UK: fees plus taxes) |
| `complianceFlags` | See below |
| `feeBreakdown` | Each fee and tax line with its kind and whether it was already included in the headline |
| `notes` | Extra context such as combined tax and fee lines |
| `errorCode`, `hint` | Filled whenever the row is not a finished audit: what happened and what to do next |

Per-night values (`headlinePricePerNight`, `mandatoryFeesPerNight`, `totalPricePerNight`) are included too.

### Flags

| Flag | Raised when |
|---|---|
| `FTC_HIDDEN_RESORT_FEE` | US page: a mandatory resort, destination, amenity or facility fee is added after the headline |
| `FTC_HIDDEN_MANDATORY_FEE` | US page: another mandatory fee (service, cleaning, booking) is added after the headline |
| `UK_DMCC_DRIP_FEE` | UK page: a mandatory fee is added after the headline |
| `UK_DMCC_DRIP_SERVICE_CHARGE` | UK page: a service charge is added after the headline |
| `UK_DMCC_DRIP_TAX` | UK page: VAT or another tax is added after the headline |
| `DRIP_GAP_UNKNOWN_JURISDICTION` | A gap exists but the page is neither clearly US nor UK. Set `jurisdiction` |
| `UNEXPLAINED_PRICE_INCREASE` | The page total is higher than headline plus the fees and taxes listed. Check the page |

US government taxes may be shown separately under the FTC rule, so a US page with only taxes added is `compliant` and carries a note.

### Sample row (demo: US hotel with a hidden resort fee)

```json
{
  "auditStatus": "non_compliant",
  "isDemo": true,
  "hotelName": "Demo Palms Resort (demo)",
  "sourceUrl": "https://demo.invalid/guestline/demo-palms-resort",
  "engine": "guestline",
  "jurisdiction": "US",
  "roomName": "Deluxe King",
  "checkInDate": "2027-01-11",
  "nights": 3,
  "adults": 2,
  "currency": "USD",
  "headlinePrice": 657.0,
  "headlinePricePerNight": 219.0,
  "mandatoryFees": 135.0,
  "mandatoryFeesPerNight": 45.0,
  "taxes": 79.2,
  "totalPrice": 871.2,
  "totalPricePerNight": 290.4,
  "dripGapAmount": 214.2,
  "dripGapPercent": 32.6,
  "regulatedGapAmount": 135.0,
  "complianceFlags": [
    "FTC_HIDDEN_RESORT_FEE"
  ],
  "feeBreakdown": [
    {
      "label": "Resort fee",
      "amount": 135.0,
      "kind": "resort_fee",
      "includedInHeadline": false
    },
    {
      "label": "Occupancy tax",
      "amount": 79.2,
      "kind": "tax",
      "includedInHeadline": false
    }
  ],
  "notes": [
    "Synthetic demo data for a fictional hotel. No website was contacted.",
    "US_TAXES_SEPARATE: government taxes may be shown separately under the FTC rule; included in dripGapAmount, not in regulatedGapAmount"
  ],
  "errorCode": null,
  "hint": null,
  "bookingUrlCandidates": [],
  "auditedAt": "2026-12-12T09:00:00Z"
}
```

### Sample row (unsupported engine)

```json
{
  "auditStatus": "unsupported_engine",
  "isDemo": false,
  "hotelName": null,
  "sourceUrl": "https://be.synxis.com/?Hotel=12345&Chain=678",
  "engine": "synxis",
  "errorCode": "UNSUPPORTED_ENGINE",
  "hint": "SynXis (Sabre / Aven Hospitality) is not supported yet. SynXis publishes a robots.txt that disallows automated access to its booking engine, and its APIs need vendor certification. Ask your Sabre or Aven Hospitality contact for a rate export, or audit the total price manually and compare.",
  "headlinePrice": null,
  "totalPrice": null,
  "dripGapAmount": null,
  "complianceFlags": []
}
```

## Reliability

- A bad URL, a missing authorisation tick, a blocked page (HTTP 403, 429 or a captcha), a timeout or an unreadable page always produces a readable row with `errorCode` and `hint`. The run still finishes successfully and the dataset is never empty.
- Private and local addresses are refused, including after redirects.
- Rows are written as each URL finishes. When the time budget is nearly used up, no new URL starts and the remaining URLs get a clear row.
- Duplicate URLs are audited once.

## FAQ

**Why did I get `needs_booking_url`?** You pasted a hotel page, not a priced booking page. Open your booking engine for the dates you want, copy that address and audit it. The row lists booking links the Actor found.

**Why `JS_RENDERED_NO_PRICES`?** The page draws its prices with JavaScript, so the HTML holds no prices. Use a booking-engine URL whose HTML already has the price summary. Browser-rendered audits are not part of this version.

**Why `BLOCKED`?** The site answered with a bot-protection page or HTTP 403 or 429. Ask your booking engine vendor to allow the audit, or audit a page they permit.

**Why `unsupported_engine`?** The page uses an engine that is not supported yet, or no known engine was found. The hint says why and what to do.

**Does it pick a room?** Yes: when a page lists several rooms, it uses the offer with the lowest headline price, which is the price a guest sees first.

**Is demo data real?** No. Demo hotels are fictional and use reserved example addresses. No website is contacted in demo mode.

**Can I audit competitors?** No. The Actor is positioned and documented for self-audits only.

## Limitations

- Version 0.1. The Guestline and Net Affinity readers handle embedded JSON and labelled HTML price summaries. Booking engines change their markup, so confirm results on your own pages before you rely on them, and tell us when a page does not parse.
- One quote per URL. Pages that show many rooms are reduced to the cheapest offer.
- Currency conversion is not performed. Amounts stay in the page currency.

## Feedback

Tell us which booking engine or page type you want next, or send a page that did not parse, through the Issues tab of this Actor.

The LatentLark team
