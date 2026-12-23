"""Synthetic hotel pages for demo mode. Fictional hotels, reserved .invalid URLs, no network use.

Layouts mimic a Guestline results payload (embedded JSON) and two price-summary pages (HTML), so demo mode
exercises the same extractors as live mode.
"""

UK_COMPLIANT_HTML = """<!doctype html><html lang="en-GB"><head><title>Fictional Cove Hotel - Book</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Hotel","name":"Fictional Cove Hotel (demo)",
"address":{"@type":"PostalAddress","addressCountry":"GB"}}</script>
<script type="application/json" id="guestline-quote">{"offer":{"hotelName":"Fictional Cove Hotel (demo)","roomName":"Classic Double",
"currency":"GBP","nights":2,"nightlyRate":165.00,"roomTotal":330.00,"priceIncludesTax":true,
"taxes":[{"name":"VAT (included in rate)","amount":55.00,"included":true}],"fees":[],"totalPrice":330.00}}</script>
</head><body><div id="root"><h1>Fictional Cove Hotel (demo)</h1><p>All prices include VAT. No mandatory extras.</p></div></body></html>"""

US_HIDDEN_FEE_HTML = """<!doctype html><html lang="en-US"><head><title>Demo Palms Resort - Reservations</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Hotel","name":"Demo Palms Resort (demo)",
"address":{"@type":"PostalAddress","addressCountry":"US"}}</script></head>
<body><h1>Demo Palms Resort (demo)</h1>
<section class="results"><h2>Deluxe King</h2>
<p class="from">From <strong>$219.00</strong> per night</p>
<div class="price-summary">
<div class="row"><span>Deluxe King, 3 nights</span><span>$657.00</span></div>
<div class="row"><span>Resort fee</span><span>$45.00 per night</span></div>
<div class="row"><span>Occupancy tax</span><span>$79.20</span></div>
<div class="row total"><span>Total</span><span>$871.20</span></div>
</div></section></body></html>"""

UK_SERVICE_CHARGE_HTML = """<!doctype html><html lang="en-GB"><head><title>Fictional Harbour Inn - Book direct</title>
<meta property="og:locale" content="en_GB">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"LodgingBusiness","name":"Fictional Harbour Inn (demo)",
"address":{"@type":"PostalAddress","addressCountry":"United Kingdom"}}</script></head>
<body><h1>Fictional Harbour Inn (demo)</h1>
<div class="quote"><h2>Sea View Double</h2>
<p>From <strong>&pound;189.00</strong> per night</p>
<ul class="summary">
<li><span>Sea View Double, 3 nights</span><span>&pound;567.00</span></li>
<li><span>VAT (included in room rate)</span><span>&pound;94.50</span></li>
<li><span>Service charge (12.5%)</span><span>&pound;70.88</span></li>
<li class="grand"><span>Total</span><span>&pound;637.88</span></li>
</ul></div></body></html>"""
