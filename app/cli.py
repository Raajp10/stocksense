"""Command-line tools:
  flask --app app seed-demo   -> create the demo café (18 products, 30 days of sales)
  flask --app app reconcile   -> verify balances equal the ledger
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import click
from sqlalchemy import select
from werkzeug.security import generate_password_hash
from PIL import Image, ImageDraw, ImageFont
from .extensions import db
from .models import Store, User, Supplier, Location, LocationSpace, LocationProduct, Product, ShelfRule, Sale, StockMovement, PurchaseOrder, PurchaseOrderItem, now
from .services.inventory import execute, reconciliation
from .services.reorder import utc_bounds


SEED_IMAGES=Path(__file__).parent/'seed_images'


def fixture_photo(directory, index, name, sku=None):
    """Product photo for the demo seed: app/seed_images/<SKU>.jpg if present, else a drawn package illustration."""
    key=f'{index+1:032x}.jpg'
    photo=SEED_IMAGES/f'{sku}.jpg' if sku else None
    if photo and photo.exists():
        with Image.open(photo) as image:
            image.convert('RGB').save(Path(directory)/key,'JPEG',quality=88)
        return key
    colors=[('#e4e8d5','#6d8150'),('#e4ddce','#8e7755'),('#e5d8cd','#aa7b59'),('#dce6df','#628674')]
    bg,fg=colors[index%len(colors)]
    image=Image.new('RGB',(480,400),bg)
    draw=ImageDraw.Draw(image)
    draw.ellipse((120,330,370,370),fill='#d1d5c5')
    draw.rounded_rectangle((160,85,330,342),radius=16,fill='#fffdf4',outline=fg,width=3)
    draw.polygon([(160,85),(195,40),(295,40),(330,85)],fill=fg)
    draw.rectangle((190,42,300,61),fill='#f5f2e7')
    draw.rectangle((160,145,330,266),fill=fg)
    draw.text((181,165),'STOCKSENSE',fill='white',font_size=19)
    words=name.upper().split()
    for n,word in enumerate(words[:3]):
        draw.text((180,195+n*22),word[:13],fill='white',font_size=17)
    draw.text((202,293),'1 UNIT',fill=fg,font_size=17)
    image.save(Path(directory)/key,quality=90)
    return key


def sales_pattern(daily, today, seed_value):
    """30 days of sales averaging `daily` per day: busier Fri-Sun, quieter Mon, a little noise (deterministic)."""
    import random
    if not daily: return [0]*30
    rng=random.Random(seed_value)
    weekday=[0.75,0.9,0.95,1.0,1.2,1.35,1.15]
    raw=[daily*weekday[(today-timedelta(days=day)).weekday()]*rng.uniform(0.75,1.25) for day in range(30,0,-1)]
    scale=daily*30/sum(raw)
    plan=[max(0,round(x*scale)) for x in raw]
    plan[-1]+=daily*30-sum(plan)  # keep the 30-day total exact
    if plan[-1]<0: plan[plan.index(max(plan))]+=plan[-1];plan[-1]=0
    return plan


USED = (3, 4, 5, 8, 11)        # 12 oz cups, 12 oz lids, paper napkins, cocoa powder, sugar sachets
BOTH = (0, 1, 2, 6, 7, 9, 10)  # milks, coffee beans, tea and syrups: sold at the counter and used for drinks


# Public sign-ins for the local demo store. Change them in .env for anything beyond a local demo.
DEFAULT_DEMO_PASSWORDS = {'owner': 'StockSense-owner', 'staff': 'StockSense-staff'}


def seed(app, reference=None):
    """Create the fictional demo store, users (passwords from .env), suppliers, locations, products, sales and orders. Refuses to overwrite."""
    # Demo passwords come from .env; nothing secret is stored in the repository.
    owner_password=os.getenv('DEMO_OWNER_PASSWORD','')
    staff_password=os.getenv('DEMO_STAFF_PASSWORD','')
    if min(len(owner_password),len(staff_password))<10:
        raise click.ClickException('Set DEMO_OWNER_PASSWORD and DEMO_STAFF_PASSWORD to at least 10 characters.')
    if db.session.scalar(select(Store.id).limit(1)):
        raise click.ClickException('Database already contains a store. Seed is intentionally non-destructive; use a fresh database.')
    today=datetime.strptime(reference,'%Y-%m-%d').date() if reference else datetime.now(timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('America/Chicago')).date()
    store=Store(name='The Corner Café',timezone='America/Chicago')
    db.session.add(store);db.session.flush()
    owner=User(store_id=store.id,email='owner@stocksense.test',name='Raaj Patel',role='owner',password_hash=generate_password_hash(owner_password))
    staff=User(store_id=store.id,email='staff@stocksense.test',name='Jamie Lee',role='staff',password_hash=generate_password_hash(staff_password))
    db.session.add_all([owner,staff]);db.session.flush()
    # Fictional contacts on the reserved .test domain, so "Email supplier" has an address to fill in.
    suppliers=[Supplier(store_id=store.id,name=name,contact='Orders desk',email='orders@'+domain+'.test',phone=phone,
        lead_time_days=lead,safety_days=2) for name,domain,lead,phone in [('Midwest Dairy','midwest',3,'(219) 555-0142'),
        ('CupCo Supplies','cupco',5,'(219) 555-0177'),('Sunrise Pantry','sunrise',2,'(219) 555-0190')]]
    db.session.add_all(suppliers)
    shelf=Location(store_id=store.id,code='A-02',name='Shelf A-02',kind='shelf',area='Sales floor',aisle='A',shelf='02',bin='Front',place_type='shelf',
        description='Main shelf on the sales floor',directions='First aisle on the left as you walk in')
    back=Location(store_id=store.id,code='B-04',name='Backroom B-04',kind='backroom',area='Backroom',aisle='B',shelf='04',bin='Reserve',place_type='backroom',
        description='Reserve stock for refilling the floor',directions='Through the staff door, second rack')
    fridge=Location(store_id=store.id,code='F-01',name='Fridge F-01',kind='general',area='Counter',aisle='F',shelf='01',bin='Cold',place_type='fridge',
        description='Glass-door fridge for milk',directions='Behind the counter, under the coffee machine')
    db.session.add_all([shelf,back,fridge]);db.session.flush()
    names=['Oat milk','Almond milk','Whole milk','12 oz cups','12 oz lids','Paper napkins','Coffee beans','Earl Grey tea','Cocoa powder','Vanilla syrup','Caramel syrup','Sugar sachets','Croissants','Granola bars','Sparkling water','Orange juice','New seasonal blend','Gift cards']
    # Demo barcodes: valid EAN-13 codes in the GS1 in-store
    # range (prefix 2), so they can never clash with a real retail product's barcode.
    barcodes=['2169446567466','2268126837483','2324841706654','2364160528490','2461267020954','2469172703450',
        '2538614345203','2544495372245','2580028159631','2606131394087','2676734031474','2678739976682',
        '2777285492094','2784330736768','2848044255592','2890649212623','2939944477846','2991594200434']
    products=[]
    for i,name in enumerate(names):
        supplier=suppliers[0 if i<3 else 1 if i<6 else 2]
        created=utc_bounds(today-timedelta(days=45 if i!=16 else 0),today,store.timezone)[0]
        p=Product(store_id=store.id,supplier_id=supplier.id,name=name,sku='OAT-001' if i==0 else f'SKU-{i+1:03}',
            description=f'{name} for the café. Count each sealed retail unit separately; use the printed SKU label to record stock.',
            category='Dairy alternatives' if i<3 else 'Supplies' if i<6 else 'Pantry',
            unit='carton' if i<3 else 'unit',cost_cents=350 if i==0 else 80+(i*37)%600,
            price_cents=550 if i==0 else 150+(i*53)%1000,reorder_level=5 if i==0 else 10,
            created_at=created,barcode=barcodes[i],image_key=fixture_photo(app.config['UPLOAD_DIR'],i,name,'OAT-001' if i==0 else f'SKU-{i+1:03}'),
            # Cups, lids, napkins, cocoa and sugar sachets are used to make drinks, never sold: recorded as "used in store".
            usage='used' if i in USED else 'both' if i in BOTH else 'sold')
        db.session.add(p);products.append(p)
    db.session.commit()
    for i,p in enumerate(products):
        if i==0:
            # 180 historical units + current 8. Reclassify history timestamps below.
            execute(owner,'opening',dict(product_id=p.id,location_id=shelf.id,quantity=183),f'seed_opening_{i:020}')
            execute(owner,'receipt',dict(product_id=p.id,location_id=back.id,quantity=5,reason='Seed backroom stock'),f'seed_backroom_{i:019}')
            # Realistic day-to-day variation. The last 14 completed days are the proposal chart
            # (5,7,6,4,8,9,5,6,5,7,6,4,6,6 = 84 units = 6/day), so the reorder example stays 22.
            oat=[6,5,7,6,4,8,7,5,6,6,7,5,6,6,7,5]+[5,7,6,4,8,9,5,6,5,7,6,4,6,6]
            for day in range(30,0,-1):
                result=execute(owner,'sale',dict(product_id=p.id,location_id=shelf.id,quantity=oat[30-day]),f'seed_sale_{i:03}_{day:020}')
                sale=db.session.scalar(select(Sale).where(Sale.operation_id==result['operation_id']))
                lo,_=utc_bounds(today-timedelta(days=day),today,store.timezone)
                sale.effective_at=lo+timedelta(hours=12)
                db.session.commit()
        else:
            daily=0 if i in (16,17) else (i%4)+1
            end_stock=4 if i==1 else 18+i*3
            plan=sales_pattern(daily,today,i)
            execute(owner,'opening',dict(product_id=p.id,location_id=shelf.id,quantity=end_stock+sum(plan)),f'seed_opening_{i:020}')
            execute(owner,'receipt',dict(product_id=p.id,location_id=back.id,quantity=15+i,reason='Seed backroom stock'),f'seed_backroom_{i:019}')
            if daily:
                for day in range(30,0,-1):
                    if not plan[30-day]: continue
                    lo,_=utc_bounds(today-timedelta(days=day),today,store.timezone)
                    if i in USED:  # used in the store: stock goes down, no sale and no revenue
                        result=execute(owner,'use',dict(product_id=p.id,location_id=shelf.id,quantity=plan[30-day],reason='Drinks made'),f'seed_use_{i:03}_{day:021}')
                        for movement in db.session.scalars(select(StockMovement).where(StockMovement.operation_id==result['operation_id'])):
                            movement.created_at=lo+timedelta(hours=12+i%5)
                        db.session.commit()
                        continue
                    result=execute(owner,'sale',dict(product_id=p.id,location_id=shelf.id,quantity=plan[30-day]),f'seed_sale_{i:03}_{day:020}')
                    sale=db.session.scalar(select(Sale).where(Sale.operation_id==result['operation_id']))
                    sale.effective_at=lo+timedelta(hours=12+i%5)
                    db.session.commit()
    # A little recorded waste (perishables), back-dated into the last week, so the waste panel has history.
    for n,(index,qty,reason,days_ago) in enumerate([(12,4,'Expired — unsold at close',2),(2,2,'Spoiled — fridge door left open',5),(12,3,'Expired — unsold at close',6),(15,1,'Damaged — dropped bottle',3)]):
        result=execute(owner,'waste',dict(product_id=products[index].id,location_id=back.id,quantity=qty,reason=reason),f'seed_waste_{n:021}')
        moment=utc_bounds(today-timedelta(days=days_ago),today,store.timezone)[0]+timedelta(hours=21)
        for movement in db.session.scalars(select(StockMovement).where(StockMovement.operation_id==result['operation_id'])):
            movement.created_at=moment
        db.session.commit()
    db.session.add(ShelfRule(store_id=store.id,product_id=products[0].id,shelf_id=shelf.id,source_id=back.id,target=5,refill_at=3))
    # Fictional demo store's measured space (the backroom is left unset to show "Capacity not set").
    shelf.capacity_slots=20;fridge.capacity_slots=6
    for product,place,room in [(products[0],shelf,12),(products[0],back,24),(products[1],shelf,12),(products[2],shelf,10)]:
        db.session.add(LocationSpace(store_id=store.id,product_id=product.id,location_id=place.id,capacity=room))
    # Levels for the Stock locations demo: whole milk on the shelf should never drop below 4.
    db.session.add(LocationProduct(store_id=store.id,product_id=products[2].id,location_id=shelf.id,minimum=4,target=10))
    # Demonstrate both order states without affecting the oat-milk example.
    products[1].reorder_level=35
    for status,product,qty in [('approved',products[1],10),('draft',products[3],7)]:
        order=PurchaseOrder(store_id=store.id,supplier_id=product.supplier_id,
            status=status,created_by=owner.id,approved_by=owner.id if status=='approved' else None,
            approved_at=now() if status=='approved' else None)
        db.session.add(order);db.session.flush()
        db.session.add(PurchaseOrderItem(store_id=store.id,order_id=order.id,product_id=product.id,
            destination_id=back.id,quantity=qty,cost_cents=product.cost_cents))
    # A separate store is deliberately present to exercise isolation.
    other=Store(name='Isolation Test Store',timezone='America/Chicago')
    db.session.add(other);db.session.flush()
    db.session.add(User(store_id=other.id,email='other@stocksense.test',name='Other Owner',role='owner',password_hash=generate_password_hash(owner_password)))
    db.session.commit()
    if reconciliation(store.id):
        raise click.ClickException('Seed reconciliation failed.')
    click.echo(f'Seeded 18 products, 3 suppliers, 3 locations, 30 days of synthetic sales. Reference date: {today}.')
    click.echo('Owner: owner@stocksense.test; staff: staff@stocksense.test. Passwords are your environment values.')


def register_commands(app):
    """Attach the seed-demo and reconcile commands to the Flask CLI."""
    @app.cli.command('seed-demo')
    @click.option('--reference-date',default=None,help='YYYY-MM-DD, for reproducible calculation fixtures.')
    def seed_demo(reference_date):
        """CLI: flask seed-demo [--reference-date YYYY-MM-DD]."""
        seed(app,reference_date)

    @app.cli.command('reconcile')
    def reconcile():
        """CLI: flask reconcile - exits with an error if any balance disagrees with its ledger."""
        problems=[]
        for store in db.session.scalars(select(Store)):
            problems.extend(reconciliation(store.id))
        if problems:
            raise click.ClickException(str(problems))
        click.echo('All location balances reconcile with the stock movement ledger.')

    @app.cli.command('encrypt-data')
    def encrypt_data():
        """CLI: flask encrypt-data - encrypt plain supplier contacts and bill text; re-encrypt with the newest key after a rotation."""
        from .crypto import encrypt_existing
        with db.engine.begin() as connection:
            changed=encrypt_existing(connection)
        click.echo(f'Encrypted {changed} stored values with the current DATA_ENCRYPTION_KEY.')
