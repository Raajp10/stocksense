"""Local document text/OCR extraction and conservative, editable line suggestions."""
import csv
from decimal import Decimal, InvalidOperation
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from html.parser import HTMLParser
from io import BytesIO, StringIO
import re
import threading
from pathlib import Path
import warnings
from PIL import Image, ImageOps
from pypdf import PdfReader
from .common import DomainError

PDF_LOCK = threading.Lock()  # PDFium is not thread-safe within one process.
MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 100_000
MONEY = r'\$?\s*\d[\d,]*\.\d{2}'


class PlainHTML(HTMLParser):
    """Minimal HTML-to-text converter for emails (drops script/style, keeps table cells as tabs)."""
    def __init__(self):
        """Start with no collected text and not inside a hidden tag."""
        super().__init__(); self.parts=[]; self.hidden=0
    def handle_starttag(self, tag, attrs):
        """Track hidden tags and turn block tags into line breaks."""
        if tag in ('script','style'): self.hidden+=1
        if tag in ('br','p','div','tr','table'): self.parts.append('\n')
    def handle_endtag(self, tag):
        """Close hidden tags; table cells become tabs, blocks become new lines."""
        if tag in ('script','style'): self.hidden=max(0,self.hidden-1)
        if tag in ('td','th'): self.parts.append('\t')
        if tag in ('p','div','tr'): self.parts.append('\n')
    def handle_data(self, data):
        """Keep visible text only."""
        if not self.hidden: self.parts.append(data)


def ocr_image(image):
    """Read a bill photo, trying readers until the bill adds up, and keep the best reading.

    Local and offline by default (BILL_OCR_ENGINE=auto): PP-OCRv6 first, then PP-OCRv4
    if the bill does not balance. Optional free Google Gemini (BILL_GEMINI): 'fallback'
    asks Gemini only when local models cannot balance the bill; 'always' asks it first.
    """
    from .local_ocr import read_image,engine_order,DocumentText
    from . import gemini_bill
    readings=[];tried=[];notes={}

    def consider(name,read):
        """Try one reader, parse its text and remember the result with a quality score.

        Returns True when the bill balances (so no further readers are needed). Gemini errors are
        recorded and ignored; local OCR errors are real bugs and are raised.
        """
        try:
            text=read()
        except Exception as exc:
            if name!='gemini': raise
            notes['gemini_error']=str(exc)[:200];return False
        tried.append(name)
        data=parse_text(text)
        complete=sum(bool(l['quantity'] and l['cost']) for l in data['lines'])
        readings.append(((data['validation']['balanced'],complete,bool(data['metadata']['total']),-len(data['validation']['errors'])),text,data))
        return data['validation']['balanced']

    def gemini():
        """Read the photo with Gemini and tag the text as a cloud reading."""
        text,label=gemini_bill.read_bill(image)
        return DocumentText(text,{'engine':label,'cloud':True})

    gemini_mode=gemini_bill.mode()
    done=gemini_mode=='always' and consider('gemini',gemini)
    for name in ([] if done else engine_order()):
        if consider(name,lambda name=name:read_image(image,name)): break
    else:
        if gemini_mode=='fallback' and not done and not any(r[0][0] for r in readings):
            consider('gemini',gemini)
    if not readings:
        consider(engine_order()[0],lambda:read_image(image,engine_order()[0]))
    readings.sort(key=lambda r:r[0],reverse=True)
    score,text,data=readings[0]
    if not data['metadata']['total']:
        # Keep the reading with the best item rows, but borrow a total another reader found clearly.
        other=next((d['metadata']['total'] for _,_,d in readings[1:] if d['metadata']['total']),'')
        if other: text=DocumentText(str(text)+'\nTotal: '+other,dict(text.extraction,total_from_second_model=True))
    text.extraction.update(notes,engines_tried=tried)
    return text


def extract_document(data, filename):
    """Turn uploaded bytes (PDF, image, CSV, .eml, HTML or text) into plain text for parsing. Max 10 MB / 5 PDF pages."""
    if not data:
        raise DomainError('That file is empty. Choose the bill photo or PDF again.')
    if len(data)>MAX_BYTES:
        raise DomainError('Choose a document no larger than 10 MB.')
    extension=Path(filename).suffix.lower()
    if data.startswith(b'%PDF'):
        try:
            reader=PdfReader(BytesIO(data))
            if reader.is_encrypted or not 1<=len(reader.pages)<=5:
                raise DomainError('Choose an unencrypted PDF with 1–5 pages.')
            parts=[]
            for i,page in enumerate(reader.pages):
                content=page.get_contents()
                if content and len(content.get_data())>8*1024*1024:
                    raise DomainError('PDF page is too complex. Upload a simpler document.')
                text=page.extract_text(extraction_mode='layout') or ''
                if len(text.strip())<25:
                    import pypdfium2 as pdfium
                    with PDF_LOCK:
                        pdf=pdfium.PdfDocument(data)
                        try:
                            rendered=pdf[i]
                            width,height=rendered.get_size()
                            scale=min(2,2400/max(width,1),3200/max(height,1))
                            bitmap=rendered.render(scale=scale)
                            try: text=ocr_image(bitmap.to_pil())
                            finally: bitmap.close();rendered.close()
                        finally: pdf.close()
                if not hasattr(text,'extraction'):
                    from .local_ocr import normalize_pdf_layout
                    text=normalize_pdf_layout(text)
                parts.append(text)
            from .local_ocr import DocumentText
            return DocumentText('\n'.join(parts)[:MAX_TEXT],{'engine':'PDF pages','pages':[getattr(part,'extraction',{}) for part in parts]})
        except DomainError: raise
        except Exception as exc:
            raise DomainError('This PDF could not be read. Try a photo or paste the text.') from exc
    if extension in ('.eml',):
        try:
            message=BytesParser(policy=policy.default).parsebytes(data)
            body=message.get_body(preferencelist=('plain','html')) if message.is_multipart() else message
            content=body.get_content() if body else ''
            if body and body.get_content_type()=='text/html':
                parser=PlainHTML();parser.feed(str(content));content=''.join(parser.parts)
            name,address=parseaddr(str(message.get('From','')))
            return f'Supplier: {name or address}\nEmail: {address}\nSubject: {message.get("Subject", "")}\n{content}'[:MAX_TEXT]
        except Exception as exc:
            raise DomainError('Email file could not be read. Paste the message text instead.') from exc
    if extension=='.xlsx' or (data[:2]==b'PK' and extension not in ('.jpg','.jpeg','.png','.webp')):
        # Supplier bill or order exported to Excel: first sheet becomes a tab table for the normal parser.
        from .catalog_import import read_rows
        rows=read_rows(data,filename or 'bill.xlsx')
        cell=lambda v:'' if v is None else (str(int(v)) if isinstance(v,float) and v.is_integer() else f'{v:.2f}' if isinstance(v,float) else ' '.join(str(v).split()))
        lines=['\t'.join(cell(v) for v in row).rstrip('\t') for row in rows]
        # "Total:" style label cells next to a number read as "Total: 12.00".
        lines=[re.sub(r'^\t*([A-Za-z][A-Za-z ]{1,25}:?)\t+(\$?[\d.,]+)$',lambda m:m.group(1).rstrip(':')+': '+m.group(2),l) for l in lines]
        return '\n'.join(l for l in lines if l.strip())[:MAX_TEXT]
    if extension in ('.txt','.csv','.html','.htm'):
        text=data.decode('utf-8-sig',errors='replace')
        if extension in ('.html','.htm'):
            parser=PlainHTML();parser.feed(text);text=''.join(parser.parts)
        return text[:MAX_TEXT]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format not in ('JPEG','PNG','WEBP'):
                    raise DomainError('Use a JPEG/PNG/WebP photo, PDF, CSV, text or .eml email.')
                return ocr_image(image)
    except DomainError: raise
    except (OSError,Image.DecompressionBombError,Image.DecompressionBombWarning) as exc:
        raise DomainError('Choose a valid receipt photo, PDF, CSV, text or .eml email.') from exc


def amount(value):
    """Normalize a money string to '12.50' format, or '' if it is not a valid amount."""
    try:
        number=Decimal(re.sub(r'[$,\s]','',str(value)))
        if number.is_finite() and 0<=number<=Decimal('10000000'):
            return format(number.quantize(Decimal('.01')),'f')
    except (InvalidOperation,ValueError): pass
    return ''


def suggested_category(name):
    """Guess a product category from keywords in its name (milk -> Dairy alternatives, cup -> Supplies ...)."""
    name=name.lower()
    for category,words in [('Dairy alternatives',('milk','cream','cheese','yogurt')),
        ('Supplies',('cup','lid','napkin','bag','straw','packaging')),
        ('Bakery',('bread','croissant','muffin','bagel','cake')),
        ('Beverages',('water','juice','soda','tea','coffee','syrup'))]:
        if any(word in name for word in words): return category
    return 'General'


def line_item(name,qty='',cost='',sku='',warning=''):
    """Build one editable item-line dict for the review screen."""
    name=re.sub(r'\s+',' ',name).strip(' |\t-')[:120]
    return dict(name=name,quantity=str(qty).strip(),cost=amount(cost),sku=sku[:60],
        category=suggested_category(name),unit='unit',price='',product_id='',location_id='',warning=warning)


TOTAL_SKIP=re.compile(r'excl|item|qty|quantity|tender|saving|discount|sub\s*tota|before|tax\b|gst\s*$',re.I)


def receipt_total(lines):
    """Find a receipt total when it is not a plain "Total: 12.00" line.

    Handles labels such as "Total Amt Rounded", "Nett Total", "Total Amount Payable",
    "Total Incl. GST" and tab-separated cells. Rounded/payable/nett/grand totals win,
    then GST-inclusive totals, then plain totals; the last one on the bill is used.
    """
    best=(0,'')
    for raw in lines:
        line=raw.replace('\t',' ')
        found=re.findall(MONEY,line)
        if not found: continue
        label=line[:line.rfind(found[-1])]
        if not re.search(r'total|amount due|balance due|payable',label,re.I) or TOTAL_SKIP.search(label): continue
        if len(re.findall(MONEY,label))>0 and not re.search(r'@\s*\d',label): continue
        rank=3 if re.search(r'round|payable|nett|net\b|grand|due',label,re.I) else 2 if re.search(r'incl',label,re.I) else 1
        if rank>=best[0]: best=(rank,amount(found[-1]))
    return best[1]


def standalone_total(lines,items_cents,extra_cents):
    """Handwritten bills sometimes lose the word "Total": accept a lone amount equal to items + tax/shipping."""
    for raw in reversed(lines):
        if re.fullmatch(r'\$?\s*'+MONEY,raw.strip()):
            value=amount(raw.strip().lstrip('$').strip())
            if value and int(Decimal(value)*100) in (items_cents,items_cents+extra_cents) and items_cents:
                return value
    return ''


def standalone_tax(lines,items_cents,total_cents,other_cents):
    """Handwritten bills sometimes lose the word "Tax": accept a lone amount equal to total - items - shipping + discount.

    Only an exact match is used, so a stray number can never be guessed into a tax amount.
    """
    gap=total_cents-items_cents-other_cents
    if not items_cents or gap<=0: return ''
    for raw in lines:
        if re.fullmatch(r'\$?\s*'+MONEY,raw.strip()):
            value=amount(raw.strip().lstrip('$').strip())
            if value and int(Decimal(value)*100)==gap:
                return value
    return ''


def summary_label(name):
    """True for OCR noise or a misread Total/Tax label ("AX", "T0+01", "Totai") that must not become a product."""
    from difflib import SequenceMatcher
    if not re.search(r'[A-Za-z]{2}',name): return True
    letters=re.sub(r'[^a-z]','',name.lower())
    if len(letters)<=5 and re.search(r'[+=~^|\\]',name): return True
    return len(letters)<=5 and (SequenceMatcher(None,letters,'total').ratio()>=.75 or SequenceMatcher(None,letters,'tax').ratio()>=.8)


def parse_text(text):
    """Parse extracted text into metadata (supplier, reference, totals...) and item lines (name, qty, unit cost)."""
    extraction=getattr(text,'extraction',{})
    text=text.replace('\r','')[:MAX_TEXT]
    lines=[line.strip() for line in text.split('\n') if line.strip()]
    metadata={key:'' for key in ('supplier_name','email','phone','address','reference','document_date','subtotal','tax','shipping','discount','total','notes','non_stock','non_stock_reason')}
    metadata['currency']='USD'
    for key,pattern in {
        'supplier_name':r'^(?:supplier|vendor|sold by|from)[ \t]*:[ \t]*([^\n]+)',
        'reference':r'(?:invoice|receipt|purchase order|order|bill)\s*(?:number|no\.?|#|ref(?:erence)?)?[ \t]*[:#-][ \t]*([\w./-]+)',
        'phone':r'(?:phone|tel(?:ephone)?)\s*[:.]?\s*([+()\d][+()\d .-]{6,40})',
        'address':r'^address\s*:\s*([^\n]+)',
        'document_date':r'(?:invoice date|order date|date)\s*:\s*([^\n]+)',
    }.items():
        match=re.search(pattern,text,re.I|re.M)
        if match: metadata[key]=match.group(1).strip()[:500]
    match=re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',text)
    if match: metadata['email']=match.group(0)[:150]
    if not metadata['phone']:
        match=re.search(r'(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}',text)
        if match: metadata['phone']=match.group(0)
    if not metadata['address']:
        match=re.search(r'^\d+\s+[\w .,-]+(?:street|st\.?|road|rd\.?|avenue|ave\.?|drive|dr\.?|blvd|lane|ln\.?)\b[^\n]*',text,re.I|re.M)
        if match: metadata['address']=match.group(0)[:500]
    for key,labels in [('subtotal','subtotal|sub total'),('tax','tax|sales tax|vat'),('shipping','shipping|delivery|delivery fee'),('discount','discount'),('total','grand total|amount due|total due|total')]:
        # Separators may be spaces, tabs (OCR table cells) or a currency word such as RM/USD.
        matches=re.findall(r'^\s*(?:'+labels+r')\s*[:$\s]+(?:(?:RM|USD|MYR)\s*[:$\s]*)?('+MONEY+r')\s*$',text,re.I|re.M)
        if matches: metadata[key]=amount(matches[-1])
    if not metadata['total']:
        metadata['total']=receipt_total(lines)
    match=re.search(r'\b(USD|CAD|EUR|GBP|INR)\b',text)
    if match: metadata['currency']=match.group(1)
    if not metadata['supplier_name']:
        for line in lines[:8]:
            # Skip labelled fields ("Phone: ...", "Bill no: ...") and contact/number lines; a store name is plain text.
            if re.match(r'^[A-Za-z][A-Za-z .#]{0,20}:',line) or re.search(r'\b(?:tel|phone|fax)\b|\d{3}[ .-]\d{3,4}',line,re.I):
                continue
            if not re.search(r'@|invoice|receipt|order|date|qty|quantity|description|^\d|^subject:|^email:|\d[.,]\d{2}\b|^(?:sub\s*total|total|tax|shipping|delivery|discount)\b',line,re.I) and len(line)<100:
                metadata['supplier_name']=line;break
    items=[];unparsed=[];header=None;delimiter=None
    aliases={'qty':'quantity','quantity':'quantity','units':'quantity','item':'name','description':'name','product':'name','name':'name','sku':'sku','itemcode':'sku','code':'sku','unitprice':'cost','unitcost':'cost','price':'cost','cost':'cost','amount':'total','linetotal':'total','total':'total','category':'category','unit':'unit'}
    for raw in lines:
        separated=bool(re.search(r'[,|\t;]',raw))
        if separated:
            candidate=max((',','|','\t',';'),key=raw.count)
            cells=next(csv.reader([raw],delimiter=candidate))
        else:
            cells=re.split(r'\s{2,}',raw)
            candidate='spaces'
        keys=[aliases.get(re.sub(r'[^a-z]','',cell.lower()),'') for cell in cells]
        if 'name' in keys and 'quantity' in keys:
            header=keys;delimiter=candidate;continue
        if header:
            cells=re.split(r'\s{2,}',raw) if delimiter=='spaces' else next(csv.reader([raw],delimiter=delimiter))
            values={k:v.strip() for k,v in zip(header,cells) if k}
            if values.get('name') and re.fullmatch(r'\d+',values.get('quantity','')):
                cost=amount(values.get('cost',''))
                if not cost and values.get('total') and int(values['quantity']):
                    total=amount(values['total'])
                    if total: cost=amount(Decimal(total)/int(values['quantity']))
                if re.fullmatch(r'(?:subtotal|total|tax|shipping|delivery|discount|delivery fee)',values['name'].strip().rstrip(':'),re.I): continue
                item=line_item(values['name'],values['quantity'],cost,values.get('sku',''))
                item['source_total']=amount(values.get('total',''))
                for k in ('category','unit'):
                    if values.get(k): item[k]=values[k][:60 if k=='category' else 30]
                items.append(item);continue
        if re.match(r'^(?:sub\s*total|total|tax|vat|shipping|discount|balance|amount due|payment|cash|change|delivery|phone|tel|email|address|date|invoice|receipt|order|supplier|vendor|subject|thank|www\.)\b',raw,re.I) or re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',raw):
            continue
        match=re.match(r'^\s*(\d+)\s*[x×]\s+(.+?)\s*(?:@|at)\s*('+MONEY+r')',raw,re.I)
        if match:
            items.append(line_item(match.group(2),match.group(1),match.group(3)));continue
        # Two-line receipt item: product name on one line, then "2 x 3.50   7.00" (optional line total / tax code).
        match=re.match(r'^(\d+)(?:\.0+)?\s*([x×@*])?\s*('+MONEY+r')(?:\s+('+MONEY+r'))?(?:\s+[A-Z]{1,2})?\s*$',raw.replace('\t',' '),re.I)
        if match and not match.group(2):
            # No "x" was read: only accept when quantity × price equals the printed line total.
            total=amount(match.group(4) or '');price=amount(match.group(3))
            if not (total and price and int(match.group(1))*Decimal(price)==Decimal(total)): match=None
        if match and unparsed:
            previous=unparsed[-1]
            # The name line needs letters; it may start with a size such as "24MM TAPE".
            if re.search(r'[A-Za-z]{2}',previous) and not re.search(MONEY+r'\s*$',previous):
                unparsed.pop();item=line_item(previous,match.group(1),match.group(3))
                item['source_total']=amount(match.group(4) or '');items.append(item);continue
        match=re.match(r'^(\d+)\s+(.+?)\s+('+MONEY+r')(?:\s+('+MONEY+r'))?\s*$',raw)
        if match:
            items.append(line_item(match.group(2),match.group(1),match.group(3)));continue
        match=re.match(r'^(.+?)\s+(\d+)\s*(?:[x×@]\s*)?('+MONEY+r')(?:\s+('+MONEY+r'))?\s*$',raw)
        if match:
            name=match.group(1);sku=''
            first=name.split()[0]
            if re.fullmatch(r'[A-Z0-9]+[-_.][A-Z0-9_.-]+',first):
                sku=first;name=name[len(first):].strip()
            items.append(line_item(name,match.group(2),match.group(3),sku));continue
        match=re.match(r'^(.+?)\s+('+MONEY+r')\s*$',raw)
        if match and not re.match(r'^\d|^\$',match.group(1)):
            items.append(line_item(match.group(1),'',match.group(2),warning='Quantity was not detected. Check the original document.'));continue
        match=re.match(r'^([A-Za-z][A-Za-z0-9 ()./-]+?)\s+(\d{1,6})$',raw)
        if match:
            items.append(line_item(match.group(1),match.group(2),'',warning='Unit cost was not detected. Check the supplier document.'));continue
        if raw!=metadata['supplier_name']: unparsed.append(raw)
    if len(items)>100:
        raise DomainError('More than 100 product rows were detected. Split this document into smaller lists so no items are omitted.')
    unique=[]
    for item in items:
        if not item['name']: continue
        if summary_label(item['name']):
            unparsed.append(item['name']);continue
        unique.append(item)
    from .document_checks import inspect_document
    if not metadata['total'] and unique:
        checks=inspect_document(metadata,unique)
        extra=sum(int(Decimal(metadata[k] or 0)*100)*(-1 if k=='discount' else 1) for k in ('tax','shipping','discount'))
        metadata['total']=standalone_total(lines,checks['items_cents'],extra)
    if metadata['total'] and not metadata['tax'] and unique:
        checks=inspect_document(metadata,unique)
        other=sum(int(Decimal(metadata[k] or 0)*100)*(-1 if k=='discount' else 1) for k in ('shipping','discount'))
        metadata['tax']=standalone_tax(lines,checks['items_cents'],int(Decimal(metadata['total'])*100),other)
    return {'validation':inspect_document(metadata,unique),'metadata':metadata,'lines':unique,'unparsed':unparsed[:100],
        'extraction':extraction,
        'warnings':['Recognition is a suggestion. Check every quantity, unit, cost and product match against the original.','Tax, shipping and discount are retained as document details; they are not inventory units.']}
