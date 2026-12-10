"""Live check of the free Google Gemini features with YOUR key (makes 3 real API calls).

  1. Put GEMINI_API_KEY=... in .env (free key: https://aistudio.google.com/apikey)
  2. uv run python scripts/check_gemini.py

Checks Ask StockSense question interpretation, Ask's answer writing (from a small set of
fictional sample figures) and the Gemini bill reader on the repository's fictional test invoice.
No real store data is sent.
"""
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from PIL import Image
from app import create_app


def main():
    """Assemble the report or run this script’s command-line workflow."""
    if not os.getenv('GEMINI_API_KEY'):
        sys.exit('No GEMINI_API_KEY in .env. Get a free key at https://aistudio.google.com/apikey and add it.')
    app = create_app({'ASK_PROVIDER': 'gemini', 'BILL_GEMINI': 'always'})
    ok = True
    with app.app_context():
        from app.services.ask_provider import model_plan, model_answer, ProviderError
        from app.services.ask import validate_plan
        from app.services import gemini_bill
        from app.services.document_reader import parse_text
        print(f"Model for Ask: {app.config['ASK_GEMINI_MODEL']}  |  Model for bills: {app.config['BILL_GEMINI_MODEL']}")
        try:
            raw, engine = model_plan('What were my top 5 sellers last month?', None, date.today())
            plan = validate_plan(raw)
            good = plan['tool'] == 'top_sellers'
            print(('PASS' if good else 'CHECK'), 'Ask StockSense ->', engine, plan)
            ok &= good
        except ProviderError as exc:
            ok = False; print('FAIL Ask StockSense:', exc.__cause__ or exc)
        try:
            sample = {'lookup': {'title': 'Sales · October 2026', 'headers': ['Product', 'Units sold', 'Recorded revenue'],
                                 'rows': [['Oat milk', '42', '$231.00'], ['12 oz cups', '30', '$45.00']]}}
            text, engine = model_answer('How were sales in October?', sample)
            from app.services.ask import numbers
            good = 'Oat milk' in text and not (numbers(text) - numbers(str(sample)) - numbers('2026'))
            print(('PASS' if good else 'CHECK'), 'Ask answer writing ->', engine, '|', text[:160])
            ok &= good
        except ProviderError as exc:
            ok = False; print('FAIL Ask answer writing:', exc.__cause__ or exc)
        try:
            with Image.open(ROOT / 'tests/fixtures/invoice_test_1042.jpg') as image:
                text, engine = gemini_bill.read_bill(image)
            data = parse_text(text)
            rows = [(l['name'], l['quantity'], l['cost']) for l in data['lines']]
            good = data['validation']['balanced'] and len(rows) == 3
            print(('PASS' if good else 'CHECK'), 'Bill reader ->', engine, rows, 'total', data['metadata']['total'])
            ok &= good
        except ProviderError as exc:
            ok = False; print('FAIL Bill reader:', exc.__cause__ or exc)
    print('\nAll Gemini checks passed. Set ASK_PROVIDER=gemini and/or BILL_GEMINI=fallback in .env.' if ok else
          '\nSome checks failed. A 429 error means the free daily/minute limit was hit; 400/403 means the key or model name is wrong (or your network blocks generativelanguage.googleapis.com).')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
