"""Look up a retail barcode (EAN/UPC) in the free Open Food Facts database to prefill a new product.

Only the barcode digits are sent; nothing about the store. Set BARCODE_LOOKUP=off to disable.
Open Food Facts mainly covers food, drinks and household goods; anything else returns None
and the owner types the details. Network errors and timeouts also return None (never an error page).
"""
import json
import os
import re
import urllib.error
import urllib.request

URL = 'https://world.openfoodfacts.org/api/v2/product/{code}.json?fields=product_name,brands,quantity,categories,generic_name'
TIMEOUT = 6


def _clean(value, limit):
    """Normalize the product name returned by the barcode lookup."""
    return ' '.join(str(value or '').split())[:limit]


def category_from(tags):
    """Open Food Facts categories are 'Dairies, Milks, Whole milks' (broad -> narrow): use the broadest readable one."""
    for part in str(tags or '').split(','):
        part = part.strip()
        if part and ':' not in part:  # skip language-prefixed tags like "en:plant-based-milks"
            return part[:60]
    return ''


def lookup(code):
    """Barcode digits -> {'name', 'brand', 'size', 'category', 'description'} or None."""
    if os.getenv('BARCODE_LOOKUP', 'on').strip().lower() in ('off', '0', 'false', 'no'):
        return None
    if not re.fullmatch(r'\d{8,14}', code or ''):
        return None
    request = urllib.request.Request(URL.format(code=code), headers={'User-Agent': 'StockSense/1.0 (inventory app)'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = json.loads(response.read(500_000))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if data.get('status') != 1 or not isinstance(data.get('product'), dict):
        return None
    product = data['product']
    name, brand, size = _clean(product.get('product_name'), 100), _clean(product.get('brands'), 60), _clean(product.get('quantity'), 30)
    if not name:
        return None
    brand = brand.split(',')[0].strip()
    full_name = ' '.join(x for x in (brand if brand and brand.casefold() not in name.casefold() else '', name, size) if x)[:120]
    return {'name': full_name, 'brand': brand, 'size': size, 'category': category_from(product.get('categories')),
            'description': _clean(product.get('generic_name'), 300)}
