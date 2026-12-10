"""Bill / receipt / supplier-email import workflow.

upload -> extracted text -> DocumentImport draft -> user reviews/corrects lines
-> receive stock (via inventory.execute 'document_receipt') or create a purchase
order. A wrong receipt can be reversed with compensating movements.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
import hashlib
import re
from uuid import uuid4
from sqlalchemy import select
from ..extensions import db
from ..models import DocumentImport, Product, Supplier, Location, PurchaseOrder, PurchaseOrderItem, now
from .common import DomainError, lock_store, scoped, whole
from .document_reader import parse_text
from .document_checks import inspect_document


def money_cents(value, field='Unit cost'):
    """Parse a decimal money string into cents with a friendly error naming `field`."""
    try:
        number=Decimal(str(value).strip())
        if not number.is_finite() or number<0 or number>10_000_000 or number!=number.quantize(Decimal('.01')):
            raise InvalidOperation
        return int(number*100)
    except (InvalidOperation,ValueError):
        raise DomainError(f'{field}: enter a nonnegative amount with at most two decimal places.')


def bounded(value, limit, label, required=True):
    """Trim text and enforce a maximum length (and non-empty when required)."""
    value=str(value or '').strip()
    if len(value)>limit or (required and not value):
        raise DomainError(f'{label}: enter {"1" if required else "0"}–{limit} characters.')
    return value


SIZE_TOKEN=re.compile(r'^(?:\d+(?:[.,]\d+)?(?:l|ml|kg|g|oz|lb|lbs|pk|pack|ct)?|[il1]l|x\d+)$')


def name_key(name):
    """Comparable product name: lower case, no punctuation, no size words (1L, 400g, IL = OCR for 1L), no plural s."""
    words=re.sub(r'[^a-z0-9. ]',' ',name.casefold()).split()
    words=[w.rstrip('.') for w in words if not SIZE_TOKEN.match(w.rstrip('.'))]
    return ' '.join(w[:-1] if len(w)>3 and w.endswith('s') and not w.endswith('ss') else w for w in words)


def name_sizes(name):
    """Size words printed in a name ("1l", "400g", "12"); OCR "IL" counts as "1l"."""
    words=re.sub(r'[^a-z0-9. ]',' ',name.casefold()).split()
    return {('1l' if w in ('il','ll') else w) for w in (w.rstrip('.') for w in words) if SIZE_TOKEN.match(w)}


def match_suggestions(store_id, data):
    """Suggest an existing supplier and products for each extracted line (by name/SKU match)."""
    products=db.session.scalars(select(Product).where(Product.store_id==store_id,Product.archived.is_(False))).all()
    suppliers=db.session.scalars(select(Supplier).where(Supplier.store_id==store_id,Supplier.archived.is_(False))).all()
    data['supplier_id']=''
    for supplier in suppliers:
        if supplier.name.casefold()==data['metadata']['supplier_name'].casefold() or (
            supplier.email and supplier.email.casefold()==data['metadata']['email'].casefold()):
            data['supplier_id']=str(supplier.id);break
    for line in data['lines']:
        matched=next((p for p in products if (line['sku'] and p.sku.casefold()==line['sku'].casefold()) or p.name.casefold()==line['name'].casefold()),None)
        loose=False
        if not matched and name_key(line['name']):
            # One product with the same name apart from size words / OCR slips ("Oat Milk 1L" = "Oat milk").
            sizes=name_sizes(line['name'])
            same=[p for p in products if name_key(p.name)==name_key(line['name'])
                  and not (sizes and name_sizes(p.name) and sizes!=name_sizes(p.name))]  # 12 oz cups is not 16 oz cups
            if len(same)==1: matched,loose=same[0],True
        if matched:
            line['product_id']=str(matched.id)
            line['match']=(f'Matched “{matched.name}” by name (size words ignored) — confirm it is the same stock unit.' if loose
                           else 'Matched SKU/name — confirm it is the same stock unit.')
        else:
            likely=max(products,key=lambda p:SequenceMatcher(None,p.name.casefold(),line['name'].casefold()).ratio(),default=None)
            line['match']=f'Possible match: {likely.name}. Select it if correct.' if likely and SequenceMatcher(None,likely.name.casefold(),line['name'].casefold()).ratio()>.65 else 'New product — review name, SKU, category and selling price.'
            if not line['sku']: line['sku']='IMP-'+uuid4().hex[:8].upper()
        if matched:
            line['sku']=matched.sku;line['category']=matched.category;line['unit']=matched.unit
            line['price']=f'{matched.price_cents/100:.2f}'
        line['location_id']=''
    return data


def file_digest(content):
    """Fingerprint of an uploaded file's exact bytes (same photo/PDF -> same digest)."""
    return hashlib.sha256(content).hexdigest()


def find_duplicate(actor, digests):
    """Return an earlier import with any of these fingerprints, or None.

    Staff may only reopen their own uploads; a duplicate of someone else's bill is refused
    so nobody can receive the same delivery twice."""
    existing=db.session.scalar(select(DocumentImport).where(DocumentImport.store_id==actor.store_id,
        DocumentImport.source_hash.in_([d for d in digests if d])))
    if existing and actor.role!='owner' and existing.created_by!=actor.id:
        raise DomainError('This bill is already in the store document tray. Ask the owner to check it; no stock was added.')
    return existing


def create_import(actor, text, source_name, source_key=None, content_digest=None):
    """Create a draft import from extracted text; rejects a duplicate document already imported.

    Uploads are matched by the file's bytes (content_digest), which stays the same even when Gemini
    reads the same photo slightly differently each time; pasted text is matched by its normalized text.
    Older imports stored a text digest, so both are checked."""
    try:
        actor=lock_store(actor)
        if not text.strip() or len(text)>100_000:
            raise DomainError('No readable text found. Try a sharper photo, text PDF, or paste the email content.')
        text_digest=hashlib.sha256(re.sub(r'\s+',' ',text).strip().encode()).hexdigest()
        digest=content_digest or text_digest
        existing=find_duplicate(actor,[content_digest,text_digest])
        if existing:
            db.session.commit();return existing,False
        data=match_suggestions(actor.store_id,parse_text(text))
        draft=DocumentImport(store_id=actor.store_id,source_name=source_name[:200],source_hash=digest,
            source_text=text,data=data,created_by=actor.id,source_key=source_key)
        db.session.add(draft);db.session.commit()
        return draft,True
    except Exception:
        db.session.rollback();raise


def save_review(actor, ident, form):
    """Save the user's corrections to supplier details and item lines; bumps `version` so stale confirmations fail."""
    try:
        actor=lock_store(actor)
        draft=scoped(DocumentImport,ident,actor.store_id)
        if actor.role!='owner' and draft.created_by!=actor.id: raise DomainError('This document belongs to another team member.')
        if draft.status not in ('draft','reviewed'):
            raise DomainError('This import has already been finalized.')
        if whole(form.get('version'))!=draft.version:
            raise DomainError('This review changed in another tab. Reload before editing.')
        metadata={}
        limits={'supplier_name':100,'email':150,'phone':60,'address':500,'reference':100,
            'document_date':60,'currency':3,'notes':1000,'non_stock_reason':250}
        for key,limit in limits.items():
            metadata[key]=bounded(form.get(key),limit,key.replace('_',' ').title(),key in ('supplier_name','currency'))
        metadata['currency']=metadata['currency'].upper()
        if metadata['currency']!='USD':
            raise DomainError('This store uses USD. Convert unit costs to USD and note the source currency before confirming.')
        for key in ('subtotal','tax','shipping','discount','total','non_stock'):
            value=form.get(key,'').strip()
            metadata[key]=f'{money_cents(value,key)/100:.2f}' if value else ''
        supplier_id=form.get('supplier_id','').strip()
        if supplier_id:
            scoped(Supplier,whole(supplier_id,1),actor.store_id,True)
        elif not metadata['supplier_name']:
            raise DomainError('Enter the new supplier name.')
        keys=form.getlist('line_key')
        if not 1<=len(keys)<=100 or len(set(keys))!=len(keys):
            raise DomainError('Keep between 1 and 100 distinct product lines.')
        lines=[]
        for key in keys:
            if not re.fullmatch(r'\d{1,5}',key): raise DomainError('Invalid product row.')
            # Read one field of the current line from the submitted form.
            def get(field):
                """Look up the requested value in the parsed document."""
                return form.get(f'line_{key}_{field}','').strip()
            location=whole(get('location_id'),1)
            scoped(Location,location,actor.store_id,True)
            product_id=get('product_id')
            if product_id:
                product=scoped(Product,whole(product_id,1),actor.store_id,True)
                name,sku,category,unit,price=product.name,product.sku,product.category,product.unit,product.price_cents
            else:
                name=bounded(get('name'),120,'Product name')
                sku=bounded(get('sku'),60,'SKU')
                if not re.fullmatch(r'[A-Za-z0-9_.-]{1,60}',sku): raise DomainError('New product SKU uses letters, digits, dots, underscores or hyphens.')
                if db.session.scalar(select(Product.id).where(Product.store_id==actor.store_id,Product.sku==sku)):
                    raise DomainError(f'SKU {sku} exists. Select its existing product, or restore an archived product, instead of creating another.')
                category=bounded(get('category'),60,'Category')
                unit=bounded(get('unit'),30,'Unit')
                price=money_cents(get('price'),'Selling price for '+name)
            lines.append(dict(product_id=str(product_id),name=name,sku=sku,category=category,unit=unit,
                quantity=whole(get('quantity'),1),cost_cents=money_cents(get('cost')),cost=get('cost'),
                price_cents=price,price=f'{price/100:.2f}',location_id=location,
                source_total=f"{money_cents(get('source_total'),'Printed line total')/100:.2f}" if get('source_total') else '',description=bounded(get('description'),1000,'Description',False),reorder_level=whole(get('reorder_level') or '0')))
        new_skus=[line['sku'] for line in lines if not line['product_id']]
        if len(set(new_skus))!=len(new_skus):
            raise DomainError('New SKUs must be unique. Combine duplicate new-product rows into one quantity.')
        old=draft.data
        checks=inspect_document(metadata,lines)
        if checks['errors']: raise DomainError(' '.join(checks['errors']))
        draft.data=dict(metadata=metadata,supplier_id=supplier_id,lines=lines,
            unparsed=old.get('unparsed',[]),warnings=old.get('warnings',[]),validation=checks,extraction=old.get('extraction',{}),reprocessed_from=old.get('reprocessed_from'),update_supplier=form.get('update_supplier')=='yes')
        draft.status='reviewed';draft.version+=1
        db.session.commit();return draft
    except Exception:
        db.session.rollback();raise


def prepare_records(actor,draft):
    """Final validation before receiving: totals balance, then create/reuse supplier and products. Returns (supplier, lines)."""
    if actor.role!='owner' and draft.created_by!=actor.id: raise DomainError('This document belongs to another team member.')
    if actor.role!='owner' and draft.data.get('update_supplier'): raise DomainError('Only an owner can update supplier contacts.')
    data=draft.data;metadata=data['metadata']
    checks=inspect_document(metadata,data['lines'])
    if checks['errors']: raise DomainError(' '.join(checks['errors']))
    if data.get('reprocessed_from'):
        previous=scoped(DocumentImport,int(data['reprocessed_from']),actor.store_id)
        if previous.status=='received' and not previous.data.get('reversal'):
            raise DomainError(f'This replaces received import #{previous.id}. Reverse its incorrect receipt before receiving replacement stock.')
    if draft.status!='reviewed': raise DomainError('Review and save every line before final confirmation.')
    if data.get('supplier_id'):
        supplier=scoped(Supplier,int(data['supplier_id']),actor.store_id,True)
        if data.get('update_supplier'):
            supplier.email=metadata['email'];supplier.phone=metadata['phone'];supplier.address=metadata['address']
            supplier.contact=metadata['email'] or metadata['phone']
    else:
        if db.session.scalar(select(Supplier.id).where(Supplier.store_id==actor.store_id, Supplier.name.ilike(metadata['supplier_name']),Supplier.archived.is_(False))):
            raise DomainError('A supplier with this name already exists. Select that supplier in the review.')
        # Do not silently merge suppliers based on approximate names.
        supplier=Supplier(store_id=actor.store_id,name=metadata['supplier_name'],email=metadata['email'],
            phone=metadata['phone'],address=metadata['address'],contact=metadata['email'] or metadata['phone'])
        db.session.add(supplier);db.session.flush()
    reference=metadata['reference'].strip().casefold()
    if reference:
        dedupe=f'{supplier.id}:{reference}'
        duplicate=db.session.scalar(select(DocumentImport).where(DocumentImport.store_id==actor.store_id,
            DocumentImport.dedupe_key==dedupe,DocumentImport.id!=draft.id))
        if duplicate:
            raise DomainError(f'This supplier/reference was already finalized as import #{duplicate.id}. Open that import/order instead.')
        draft.dedupe_key=dedupe
    resolved=[]
    for line in data['lines']:
        scoped(Location,int(line['location_id']),actor.store_id,True)
        if line['product_id']:
            product=scoped(Product,int(line['product_id']),actor.store_id,True)
        else:
            product=Product(store_id=actor.store_id,supplier_id=supplier.id,name=line['name'],sku=line['sku'],
                category=line['category'],unit=line['unit'],description=line.get('description',''),
                cost_cents=line['cost_cents'],price_cents=line['price_cents'],reorder_level=line['reorder_level'])
            db.session.add(product);db.session.flush()
        resolved.append((product,line))
    draft.supplier_id=supplier.id
    return supplier,resolved


def receive_document(actor,op,payload):
    """Add every reviewed line to stock in one transaction (called from inventory.execute)."""
    from .inventory import move,quantity
    draft=scoped(DocumentImport,whole(payload['draft_id'],1),actor.store_id)
    if whole(payload['version'])!=draft.version: raise DomainError('Review changed; reload the confirmation.')
    supplier,lines=prepare_records(actor,draft)
    grouped={}
    for product,line in lines:
        pair=(product.id,int(line['location_id']))
        if pair not in grouped: grouped[pair]=[product,0]
        grouped[pair][1]+=line['quantity']
    for (pid,location),(product,qty) in sorted(grouped.items()):
        move(actor,op,product,location,qty,f'Import #{draft.id} · {supplier.name} · {draft.data["metadata"]["reference"]}', 'document_receipt')
    draft.status='received';draft.finalized_at=now()
    return {'draft_id':draft.id,'lines':len(lines)}


def create_document_order(actor,ident,version):
    """Owner option: turn the reviewed bill into a draft purchase order instead of receiving stock now."""
    try:
        actor=lock_store(actor,True)
        draft=scoped(DocumentImport,ident,actor.store_id)
        if draft.status=='ordered':
            db.session.commit();return draft.order_id
        if whole(version)!=draft.version: raise DomainError('Review changed; reload the confirmation.')
        supplier,lines=prepare_records(actor,draft)
        grouped={}
        for product,line in lines:
            if product.id in grouped:
                previous=grouped[product.id]
                if previous['location_id']!=line['location_id'] or previous['cost_cents']!=line['cost_cents']:
                    raise DomainError('Combine duplicate product lines with one receiving location and unit cost before saving an order.')
                previous['quantity']+=line['quantity']
            else: grouped[product.id]=dict(line)
        order=PurchaseOrder(store_id=actor.store_id,supplier_id=supplier.id,created_by=actor.id)
        db.session.add(order);db.session.flush()
        for pid,line in grouped.items():
            db.session.add(PurchaseOrderItem(store_id=actor.store_id,order_id=order.id,product_id=pid,
                destination_id=line['location_id'],quantity=line['quantity'],cost_cents=line['cost_cents']))
        draft.order_id=order.id;draft.status='ordered';draft.finalized_at=now()
        db.session.commit();return order.id
    except Exception:
        db.session.rollback();raise


def reverse_receipt(actor,op,payload):
    """Append a compensating receipt reversal; never edit the original ledger."""
    from ..models import Operation,StockMovement
    from .inventory import move
    draft=scoped(DocumentImport,whole(payload['draft_id'],1),actor.store_id)
    if draft.status!='received' or draft.data.get('reversal'):
        raise DomainError('Only an unreversed received import can be reversed.')
    reason=bounded(payload.get('reason'),250,'Reversal reason')
    movements=receipt_movements(actor,draft)
    for movement in movements:
        if movement.delta<=0: raise DomainError('The original receipt history is not valid for automatic reversal.')
        product=scoped(Product,movement.product_id,actor.store_id,True)
        move(actor,op,product,movement.location_id,-movement.delta,f'Reverse import #{draft.id}: {reason}','document_reversal')
    draft.dedupe_key=None  # A confirmed reversal releases this invoice for a corrected receipt.
    draft.data={**draft.data,'reversal':{'operation_id':op.id,'reason':reason,'at':now().isoformat(),'actor_id':actor.id}}
    return {'draft_id':draft.id,'reversed_movements':len(movements)}


def receipt_movements(actor,draft):
    """Find the ledger movements created by the original receipt of this document."""
    from ..models import Operation,StockMovement
    operations=db.session.scalars(select(Operation).where(Operation.store_id==actor.store_id,Operation.kind=='document_receipt')).all()
    original=[o for o in operations if o.result.get('draft_id')==draft.id]
    if len(original)!=1: raise DomainError('The original receipt operation cannot be uniquely identified. Review its ledger before correcting stock.')
    movements=db.session.scalars(select(StockMovement).where(StockMovement.store_id==actor.store_id,StockMovement.operation_id==original[0].id).order_by(StockMovement.product_id,StockMovement.location_id)).all()
    if not movements: raise DomainError('No original receipt movements were found.')
    return movements
