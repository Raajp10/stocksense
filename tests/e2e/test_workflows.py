"""Playwright browser tests: real clicks through sale, transfer, orders, scanner, imports, reviews, Ask, mobile."""
import re
import threading
import os
from pathlib import Path
import pytest
from werkzeug.serving import make_server
from playwright.sync_api import expect
from app.extensions import db
from app.models import Product
from app.services.inventory import quantity,reconciliation

pytestmark=pytest.mark.e2e


def capture_business_screen(page,name):
    """Save a screenshot of the current business page."""
    if os.getenv('CAPTURE_MVP_SCREENSHOTS')=='1':
        output=Path('docs/screenshots');output.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(output/name),full_page=True)



@pytest.fixture
def live_url(app):
    """Provide the live url fixture for isolated tests."""
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown();thread.join(timeout=5)


def login(page,url,staff=False):
    """Authenticate the browser or test client as the chosen user."""
    page.goto(url+'/login')
    page.get_by_label('Email address').fill('staff@test.test' if staff else 'owner@test.test')
    page.get_by_label('Password',exact=True).fill('test-password')
    page.get_by_role('button',name='Sign in',exact=False).click()
    expect(page.get_by_role('heading',name='Store overview')).to_be_visible()
    expect(page.locator('.overview')).to_be_visible()


def test_owner_end_to_end(page,live_url):
    """Verify owner end to end."""
    login(page,live_url)
    page.goto(live_url+'/scan?mode=sale')
    page.get_by_label('Search product name, SKU, or barcode.').fill('OAT-001')
    page.get_by_role('button',name='Find product').click()
    page.get_by_label('Quantity').fill('2')
    page.get_by_label('Source location').select_option('1')
    page.get_by_role('button',name='Review sale').click()
    expect(page.get_by_role('heading',name='Review sale')).to_be_visible()
    page.get_by_role('button',name='Confirm sale').click()
    expect(page.locator('.su-review-total')).to_contain_text('Current store total: 6')
    page.goto(live_url+'/refills')
    page.get_by_role('link',name='Review refill').click()
    dialog=page.locator('#review-dialog')
    expect(dialog.locator('[data-preview]')).to_contain_text('Target reached after this move')
    dialog.get_by_role('button',name='Confirm stock moved').click()
    expect(page.get_by_role('alert')).to_contain_text('Store total unchanged (6 units)')
    # Raise the manual threshold so a no-history fixture suggests a real order.
    page.goto(live_url+'/products/1/edit')
    page.get_by_label('Reorder level').fill('30')
    page.get_by_role('button',name='Save product').click()
    page.goto(live_url+'/reorder')
    expect(page.get_by_role('heading',name='Reorder assistant')).to_be_visible()
    expect(page.locator('details.reorder-help')).not_to_have_attribute('open','')  # explanation starts collapsed
    expect(page.locator('[data-summary]')).to_contain_text('1 selected')
    page.get_by_role('button',name='Review supplier drafts').click()
    expect(page.get_by_role('heading',name='Review supplier drafts')).to_be_visible()
    page.get_by_label('Receiving place for Oat milk').select_option('2')
    page.get_by_role('button',name='Create drafts').click()
    expect(page.get_by_role('alert')).to_contain_text('Drafts don’t change stock')
    page.get_by_role('button',name='Review & approve').click()
    page.get_by_role('button',name='Confirm approval',exact=False).click()
    expect(page.get_by_role('alert')).to_contain_text('Approved internally')
    page.get_by_label('SKU or QR payload').fill('OAT-001')
    page.get_by_role('button',name='Check line').click()
    expect(page.get_by_role('alert')).to_contain_text('Matched Oat milk')
    page.get_by_label('Accepted now: Oat milk').fill('20')
    page.get_by_label('I checked the accepted quantities').check()
    page.get_by_role('button',name='Receive delivery').click()
    expect(page.get_by_role('alert')).to_contain_text('4 still expected')
    page.get_by_label('Accepted now: Oat milk').fill('4')
    page.get_by_label('I checked the accepted quantities').check()
    page.get_by_role('button',name='Receive remaining items').click()
    expect(page.get_by_role('alert')).to_contain_text('Order complete')
    expect(page.get_by_role('button',name='Receive delivery')).to_have_count(0)
    page.set_viewport_size({'width':390,'height':844})
    page.goto(live_url+'/reorder?view=all')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.set_viewport_size({'width':1280,'height':800})
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('30')


def test_staff_denial_and_mobile(page,live_url):
    """Verify staff denial and mobile."""
    page.set_viewport_size({'width':390,'height':844})
    login(page,live_url,staff=True)
    expect(page.get_by_role('link',name='Team access')).to_have_count(0)
    response=page.goto(live_url+'/products/1/edit')
    assert response.status==403
    for path in ['/','/products','/scan','/locations','/refills','/reorder','/reorder?view=all','/orders','/counts','/stocktakes?tab=history']:
        page.goto(live_url+path)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),path


def test_camera_denial_fallback(page,live_url):
    """Verify camera denial fallback."""
    page.add_init_script("Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:()=>Promise.reject(new DOMException('Denied','NotAllowedError'))});")
    login(page,live_url)
    page.goto(live_url+'/scan?mode=sale')
    page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('status')).to_contain_text('permission was denied')
    page.get_by_label('Search product name, SKU, or barcode.').fill('OAT-001')
    page.get_by_role('button',name='Find product').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible()


def test_actual_decoder_with_synthetic_video_no_stock_writes(page,live_url):
    # This exercises the real vendored QR decoder on a generated video stream.
    # It does not claim to test a physical camera, lighting or permissions.
    """Verify actual decoder with synthetic video no stock writes."""
    page.add_init_script("""Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
       const image=new Image();image.src='/products/1/qr.png';await image.decode();
       const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;
       const context=canvas.getContext('2d');const draw=()=>{context.fillStyle='white';context.fillRect(0,0,640,480);context.drawImage(image,120,40,400,400);};
       draw();setInterval(draw,50);return canvas.captureStream(20);
    }});""")
    login(page,live_url)
    page.goto(live_url+'/scan?mode=sale')
    page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible(timeout=15000)
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')


@pytest.mark.parametrize('native',[False,True])
def test_ean13_barcode_decoder_with_synthetic_video(page,live_url,app,native):
    # Real vendored ZXing decoder (and the native BarcodeDetector when the browser has one)
    # on a generated stream: tilted, scaled EAN-13 on a grey background. Not a physical camera test.
    """Verify ean13 barcode decoder with synthetic video."""
    import base64
    from io import BytesIO
    from tests.barcode_image import ean13_image
    with app.app_context():
        db.session.get(Product,1).barcode='4006381333931';db.session.commit()
    buffer=BytesIO();ean13_image('4006381333931').save(buffer,'PNG')
    url='data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode()
    if not native: page.add_init_script('window.__forceZXing=true;')
    page.add_init_script("""Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
       const image=new Image();image.src='%s';await image.decode();
       const canvas=document.createElement('canvas');canvas.width=1280;canvas.height=720;
       const c=canvas.getContext('2d');
       const draw=()=>{c.fillStyle='#bbb';c.fillRect(0,0,1280,720);c.save();c.translate(640,360);c.rotate(0.05);
         c.drawImage(image,-image.width*0.85,-image.height*0.85,image.width*1.7,image.height*1.7);c.restore();};
       draw();setInterval(draw,50);return canvas.captureStream(20);
    }});""" % url)
    login(page,live_url)
    page.goto(live_url+'/scan?mode=sale')
    if native and not page.evaluate("'BarcodeDetector' in window"): pytest.skip('Browser has no native BarcodeDetector')
    page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible(timeout=15000)
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')  # scanning never changes stock


def test_owner_catalog_photo_location_and_staff_setup(page,live_url,tmp_path):
    """Verify owner catalog photo location and staff setup."""
    from PIL import Image
    login(page,live_url)
    page.goto(live_url+'/suppliers')
    page.get_by_role('link',name='+ Add supplier').click()
    page.get_by_label('Name').fill('New supplier')
    page.get_by_label('Email').fill('hello@supplier.test')
    page.get_by_role('button',name='Create supplier').click()
    expect(page.get_by_text('Added New supplier.')).to_be_visible()
    page.goto(live_url+'/manage/locations')
    page.get_by_label('Name',exact=True).fill('Endcap shelf')
    page.get_by_label('Code',exact=True).fill('E-01')
    page.get_by_label('Type',exact=True).select_option('shelf')
    page.get_by_role('button',name='Save location').click()
    page.goto(live_url+'/products/new')
    page.get_by_label('Product name').fill('Demo tea')
    page.get_by_label('SKU',exact=True).fill('TEA-NEW')
    page.get_by_label('Supplier',exact=True).select_option(label='New supplier')
    page.get_by_label('Description').fill('A product added during a browser workflow.')
    page.get_by_label('Opening quantity').fill('7')
    page.get_by_label('Opening stock location').select_option(label='E-01 · Endcap shelf')
    page.get_by_role('button',name='Save product').click()
    expect(page.locator('.stock-total')).to_contain_text('7')
    photo=tmp_path/'photo.png';Image.new('RGB',(100,80),'green').save(photo)
    page.get_by_label('Add a product photo',exact=True).set_input_files(str(photo))
    page.get_by_role('button',name='Save photo').click()
    expect(page.get_by_role('alert')).to_contain_text('Photo saved')
    page.get_by_role('link',name='Print QR label').click()
    expect(page.locator('.qr-label')).to_contain_text('TEA-NEW')
    page.goto(live_url+'/manage/staff')
    page.get_by_role('link',name='+ Add person').click()
    page.get_by_label('Name',exact=True).fill('New staff')
    page.get_by_label('Email',exact=True).fill('new@staff.test')
    page.get_by_label('Initial password',exact=True).fill('new-test-password')
    page.get_by_role('button',name='Add person').click()
    expect(page.get_by_text('new@staff.test',exact=False)).to_be_visible()


def test_receipt_list_review_and_receive_all_lines(page,live_url):
    """Verify receipt list review and receive all lines."""
    login(page,live_url)
    page.goto(live_url+'/imports?advanced=1')
    page.get_by_label('Email or receipt text').fill('Supplier: Supplier\nInvoice: BROWSER-101\nSKU,Description,Qty,Unit cost\nOAT-001,Oat milk,12,3.50\nTEA-NEW,Green tea,6,2.00')
    page.get_by_role('button',name='Find supplier & items').click()
    expect(page.get_by_role('heading',name='Check the details, together.')).to_be_visible()
    lines=page.locator('[data-import-line]')
    expect(lines).to_have_count(2)
    page.locator('#import-default-location').select_option('2')
    page.get_by_role('button',name='Apply to all rows').click()
    lines.nth(1).get_by_label('Selling price ($)',exact=True).fill('4.50')
    lines.nth(1).get_by_label('Reorder level',exact=True).fill('5')
    capture_business_screen(page,'receipt-review.png')
    page.get_by_role('button',name='Save review & continue').click()
    expect(page.get_by_role('heading',name='What should happen next?')).to_be_visible()
    page.get_by_label('I checked every product').check()
    page.get_by_role('button',name='Receive delivered goods').click()
    expect(page.get_by_role('alert')).to_contain_text('All reviewed delivery lines were received')
    expect(page.get_by_role('button',name='Receive delivered goods')).to_have_count(0)
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('20')
    page.goto(live_url+'/products?category=Beverages')
    expect(page.get_by_role('heading',name='Green tea')).to_be_visible()
    expect(page.get_by_role('heading',name='Oat milk')).to_have_count(0)


def test_owner_request_staff_multi_location_count_owner_approval(page,live_url,app):
    """Verify owner request staff multi location count owner approval."""
    db.session.add(Product(store_id=1,supplier_id=1,sku='TEA-CNT',name='Counted tea',category='Beverages'))
    db.session.commit()
    login(page,live_url)
    page.goto(live_url+'/counts')  # nothing pending yet, so Stock reviews opens on New review
    page.get_by_label('Title (optional)').fill('Annual shelf and backroom review')
    page.get_by_label('Assigned counter').select_option('2')
    page.get_by_role('button',name='Select all',exact=True).click()
    page.get_by_role('button',name='Select all matching').click()
    page.get_by_label('Every selected product at every selected location').check()
    expect(page.locator('[data-plan-summary]')).to_contain_text('4 positions to count')
    page.get_by_role('button',name='Create count sheet').click()
    expect(page.get_by_role('heading',name='Annual shelf and backroom review')).to_be_visible()
    address=page.url
    page.get_by_role('button',name='Sign out',exact=True).click()
    login(page,live_url,staff=True);page.goto(address)
    expect(page.get_by_text('Expected',exact=True)).to_have_count(0)  # blind count
    inputs=page.locator('input[name^="count_"]')
    expect(inputs).to_have_count(4)
    page.get_by_role('button',name='Counted zero').first.click()  # Counted tea at A-02
    for field,value in zip(inputs.all()[1:],['1','4','5']): field.fill(value)
    page.get_by_role('button',name='Save progress').click()
    expect(page.locator('input[name^="count_"]').first).to_have_value('0')
    page.get_by_role('button',name='Submit for review').click()
    expect(page.locator('.loc-heading .eyebrow')).to_contain_text('Awaiting review')
    page.get_by_role('button',name='Sign out',exact=True).click()
    login(page,live_url);page.goto(address)
    capture_business_screen(page,'stock-review-variance.png')
    page.locator('input[name="line_ids"]').evaluate_all('(boxes)=>boxes.forEach(b=>b.checked=true)')
    for select in page.locator('select[name^="reason_"]').all(): select.select_option('Cause not known')
    page.get_by_role('button',name='Apply selected corrections').click()
    expect(page.get_by_role('alert')).to_contain_text('2 corrections applied')
    page.get_by_role('button',name='Finish review').click()
    expect(page.get_by_role('alert')).to_contain_text('Review completed')
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('6')


def test_count_recount_and_print_buttons(page,live_url,owner):
    """Verify count recount and print buttons."""
    from app.services.stocktakes import create_session
    sheet=create_session(owner,'Recount request','Check a shelf',[1],[1])
    login(page,live_url)
    page.goto(live_url+f'/stocktakes/{sheet.id}')
    page.evaluate('window.print=()=>{window.printWasCalled=true;}')
    page.get_by_role('button',name='Print sheet').click()
    assert page.evaluate('window.printWasCalled')
    page.locator('input[name^="count_"]').fill('2')
    page.get_by_role('button',name='Submit for review').click()
    page.locator('input[name="line_ids"]').first.check()
    page.get_by_label('Reason / note').fill('Please open the reserve box and count individual units')
    page.get_by_role('button',name='Request recount of selected').click()
    expect(page.locator('input[name^="count_"]')).to_have_value('')
    expect(page.get_by_role('button',name='Request recount of selected')).to_have_count(0)
    expect(page.locator('.loc-heading .eyebrow')).to_contain_text('Recount required')


def test_import_add_remove_apply_location_and_mobile(page,live_url):
    """Verify import add remove apply location and mobile."""
    login(page,live_url)
    page.goto(live_url+'/imports?advanced=1')
    page.get_by_label('Email or receipt text').fill('Supplier: Supplier\nOat milk 2 3.50 7.00')
    page.get_by_role('button',name='Find supplier & items').click()
    page.get_by_role('button',name='Add a missing item').click()
    expect(page.locator('[data-import-line]')).to_have_count(2)
    page.locator('#import-default-location').select_option('1')
    page.get_by_role('button',name='Apply to all rows').click()
    assert page.locator('[data-line-location]').evaluate_all('(items)=>items.every(i=>i.value==="1")')
    page.get_by_role('button',name='Remove item').last.click()
    expect(page.locator('[data-import-line]')).to_have_count(1)
    review_url=page.url
    page.set_viewport_size({'width':390,'height':844})
    for address in ['/imports','/counts','/products',review_url]:
        page.goto(address if address.startswith('http') else live_url+address)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),address


def test_owner_navigation_links_are_live(page,live_url):
    """Verify owner navigation links are live."""
    login(page,live_url)
    links=page.locator('nav a, .task-launchers a').evaluate_all('(items)=>items.map(a=>a.href)')
    for address in set(links):
        response=page.request.get(address)
        assert response.status==200,address


def test_photo_receipt_upload_reads_list_without_stock_writes(page,live_url,tmp_path):
    """Verify photo receipt upload reads list without stock writes."""
    from PIL import Image,ImageDraw
    image=Image.new('RGB',(1800,800),'white');draw=ImageDraw.Draw(image)
    for i,text in enumerate(['Supplier: Supplier','Invoice: PHOTO-UI','Oat milk 4 3.50 14.00','Green tea 6 2.00 12.00']):
        draw.text((60,50+i*140),text,fill='black',font_size=44)
    photo=tmp_path/'receipt.png';image.save(photo)
    login(page,live_url);page.goto(live_url+'/imports?advanced=1')
    page.get_by_label('Receipt / document',exact=True).set_input_files(str(photo))
    page.get_by_role('button',name='Read document').click()
    expect(page.locator('[data-import-line]')).to_have_count(2)
    expect(page.locator('input[name="line_0_quantity"]')).to_have_value('4')
    source=page.get_by_role('link',name='Open source document')
    assert page.request.get(live_url+source.get_attribute('href')).status==200
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')


def test_actual_invoice_ml_upload_review_and_receive(page,live_url):
    """Verify actual invoice ml upload review and receive."""
    fixture=Path(__file__).parents[1]/'fixtures'/'invoice_test_1042.jpg'
    login(page,live_url);page.goto(live_url+'/imports?advanced=1')
    page.get_by_label('Receipt / document',exact=True).set_input_files(str(fixture))
    page.get_by_role('button',name='Read document').click()
    expect(page.locator('[data-import-line]')).to_have_count(3,timeout=30000)
    expect(page.get_by_label('Supplier name',exact=True)).to_have_value('Midwest Demo Supplies')
    expect(page.get_by_label('Invoice / order reference')).to_have_value('TEST-1042')
    for index,(qty,cost) in enumerate([('12','3.50'),('8','4.25'),('10','1.40')]):
        expect(page.locator(f'input[name="line_{index}_quantity"]')).to_have_value(qty)
        expect(page.locator(f'input[name="line_{index}_cost"]')).to_have_value(cost)
        if index: page.locator(f'input[name="line_{index}_price"]').fill('6.00')
    page.locator('#import-default-location').select_option('2')
    page.get_by_role('button',name='Apply to all rows').click()
    page.get_by_role('button',name='Save review & continue').click()
    expect(page.get_by_role('heading',name='What should happen next?')).to_be_visible()
    page.get_by_label('I checked every product, quantity, unit, supplier and destination').check()
    page.get_by_role('button',name='Receive delivered goods').click()
    expect(page.get_by_role('alert')).to_contain_text('All reviewed delivery lines')
    page.get_by_role('link',name='Reverse an incorrect receipt').click()
    page.get_by_label('Reversal reason').fill('Test explicit invoice correction')
    page.get_by_role('checkbox').check()
    page.get_by_role('button',name='Confirm receipt reversal').click()
    expect(page.get_by_text('Receipt reversed',exact=True)).to_be_visible()
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')

@pytest.mark.parametrize('staff',[False,True])
def test_quick_bill_scan_check_add_for_owner_and_worker(page,live_url,staff):
    """Verify quick bill scan check add for owner and worker."""
    login(page,live_url,staff=staff)
    page.locator('.nav-group summary',has_text='Purchasing').click()  # grouped sidebar: open Purchasing
    page.get_by_role('link',name='Receive deliveries',exact=False).click()
    fixture=Path(__file__).parents[1]/'fixtures'/'invoice_test_1042.jpg'
    page.get_by_label('Receipt / document',exact=True).set_input_files(str(fixture))
    page.get_by_role('button',name='Read document').click()
    expect(page.get_by_role('heading',name='Check your items')).to_be_visible(timeout=30000)
    expect(page.locator('[data-quick-item]')).to_have_count(3)
    expect(page.locator('select[name=destination]')).to_have_value('2')
    assert page.locator('input[name=supplier_name]').count()==0
    assert page.locator('input[name$=_price]').count()==0
    if not staff: capture_business_screen(page,'imports-quick.png')
    page.get_by_label('I checked these items and the delivery has arrived.').check()
    page.get_by_role('button',name='Add 3 items to stock').click()
    expect(page.get_by_role('heading',name='Items added',exact=True)).to_be_visible()
    expect(page.get_by_role('link',name='Scan another bill')).to_be_visible()
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('20')


def test_quick_item_controls_and_mobile(page,live_url):
    """Verify quick item controls and mobile."""
    login(page,live_url)
    page.goto(live_url+'/imports')
    page.get_by_label('Email or receipt text').fill('Supplier: Supplier\nOat milk 2 3.50 7.00\nTotal: 7.00')
    page.get_by_role('button',name='Find supplier & items').click()
    expect(page.locator('[data-quick-item]')).to_have_count(1)
    page.get_by_role('button',name='Add a missing item').click()
    expect(page.locator('[data-quick-item]')).to_have_count(2)
    expect(page.get_by_role('button',name='Add 2 items to stock')).to_be_visible()
    page.locator('[data-quick-remove]').last.click()
    expect(page.get_by_role('button',name='Add 1 item to stock')).to_be_visible()
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    expect(page.get_by_role('button',name='Add 1 item to stock')).to_be_enabled()


def test_ask_owner_examples_followup_clear_and_mobile(page,live_url):
    """Verify ask owner examples followup clear and mobile."""
    login(page,live_url)
    page.get_by_role('link',name='Ask StockSense',exact=False).click()
    page.get_by_role('button',name='Where is Oat milk stored?',exact=True).click()
    expect(page.get_by_role('heading',name='Where your stock is stored')).to_be_visible()
    expect(page.locator('tbody')).to_contain_text('A-02')
    expect(page.locator('tbody')).to_contain_text('B-04')
    page.get_by_label('Ask a follow-up or a new question').fill('What were my top 5 sellers last month?')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.get_by_role('heading',name=re.compile(r'^Top sellers'))).to_be_visible()
    page.get_by_label('Ask a follow-up or a new question').fill('And today?')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.get_by_role('heading',name=re.compile(r'^Top sellers'))).to_be_visible()
    page.get_by_label('Ask a follow-up or a new question').fill('bottom 5 sellers for last month')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.get_by_role('heading',name=re.compile(r'^Slowest sellers'))).to_be_visible()
    expect(page.locator('.ask-answer')).to_contain_text('lowest first (including zero sales)')
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.get_by_role('button',name='Start a new conversation').click()
    expect(page.get_by_role('heading',name='What would you like to know?')).to_be_visible()
    page.get_by_role('button',name='What should I reorder?',exact=True).click()
    expect(page.get_by_role('heading',name='Your reorder recommendations')).to_be_visible()
    capture_business_screen(page,'ask-stocksense.png')
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')


def test_owner_imports_products_from_excel(page,live_url,tmp_path):
    """Verify owner imports products from excel."""
    from openpyxl import Workbook
    book=Workbook();sheet_rows=book.active
    for row in [['Name','SKU','Category','Unit','Cost','Price','Reorder level','Opening stock'],
                ['Chai latte mix','CHAI-001','Pantry','bag',6.2,9.5,4,10],['Matcha powder','MAT-001','Pantry','tin',12.4,18,3,6]]:
        sheet_rows.append(row)
    book.save(tmp_path/'new_products.xlsx')
    login(page,live_url)
    page.goto(live_url+'/products')
    page.get_by_role('link',name='Import from Excel').click()
    expect(page.get_by_role('heading',name='Import products from Excel')).to_be_visible()
    page.get_by_label('Excel or CSV file').set_input_files(str(tmp_path/'new_products.xlsx'))
    page.get_by_role('button',name='Preview import').click()
    expect(page.get_by_text('Chai latte mix')).to_be_visible()
    page.get_by_role('button',name=re.compile(r'^Import \d+ products')).click()
    expect(page.get_by_role('alert')).to_contain_text('2 new products')
    expect(page.get_by_text('Matcha powder').first).to_be_visible()


def test_live_search_new_choices_and_scan_in_product_form(page, live_url, app):
    # Live search filters as you type, tolerates a typo, and shows "No results found".
    """Verify live search new choices and scan in product form."""
    login(page, live_url)
    page.goto(live_url + '/products')
    search = page.get_by_label('Search products')
    search.fill('mlik')
    expect(page.locator('[data-live-item]:visible')).to_have_count(1)
    expect(page.locator('[data-live-count]')).to_have_text('1 product in view')
    search.fill('qqqq')
    expect(page.get_by_role('heading', name='No results found')).to_be_visible()
    search.fill('')
    expect(page.locator('[data-live-empty]')).to_be_hidden()
    # Number boxes have no spin arrows.
    page.goto(live_url + '/products/new')
    assert page.evaluate("getComputedStyle(document.querySelector('input[name=reorder_level]')).appearance") in ('textfield', 'auto')
    # "+ New category…" reveals a box for the name.
    page.get_by_label('Category', exact=True).select_option('__new__')
    expect(page.get_by_label('New category name')).to_be_visible()
    page.get_by_label('Supplier', exact=True).select_option('__new__')
    expect(page.get_by_label('New supplier name')).to_be_visible()
    # Scan a barcode that already belongs to a product: the field fills and links to that product.
    import base64
    from io import BytesIO
    from tests.barcode_image import ean13_image
    with app.app_context():
        db.session.get(Product, 1).barcode = '4006381333931'; db.session.commit()
    buffer = BytesIO(); ean13_image('4006381333931').save(buffer, 'PNG')
    url = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
    page.evaluate("window.__forceZXing=true")
    page.evaluate("""url=>{Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async()=>{
       const image=new Image();image.src=url;await image.decode();
       const canvas=document.createElement('canvas');canvas.width=1280;canvas.height=720;const c=canvas.getContext('2d');
       const draw=()=>{c.fillStyle='#bbb';c.fillRect(0,0,1280,720);c.drawImage(image,-image.width*0.85+640,-image.height*0.85+360,image.width*1.7,image.height*1.7);};
       draw();setInterval(draw,50);return canvas.captureStream(20);}})}""", url)
    page.get_by_role('button', name='Scan', exact=True).click()
    expect(page.locator('[data-barcode-field]')).to_have_value('4006381333931', timeout=15000)
    expect(page.locator('[data-barcode-status]')).to_contain_text('Already in your store')
    expect(page.get_by_role('link', name='Open Oat milk →')).to_be_visible()


def test_rag_open_question_citations_and_unsupported_answer(page,live_url,monkeypatch):
    """Verify rag open question citations and unsupported answer."""
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        if q.startswith('Why'):
            return {'supported':False,'fact_ids':[],'gap':'cause_unknown'},'Test RAG'
        key=next(k for k,v in evidence.items() if 'configured lead time' in v)
        return {'supported':True,'fact_ids':[key],'gap':'none'},'Test RAG'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    login(page,live_url);page.goto(live_url+'/ask')
    page.get_by_label('Your question').fill('Tell me about my suppliers and their lead times')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.get_by_role('heading',name='Answer from your records')).to_be_visible()
    expect(page.locator('.rag-claims')).to_contain_text('configured lead time 3 days')
    citation=page.locator('.rag-claims a').first
    assert page.request.get(live_url+citation.get_attribute('href')).status==200
    page.get_by_text('Retrieved evidence',exact=False).click()
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.get_by_label('Ask a follow-up or a new question').fill('Why did Oat milk sales fall last month?')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.get_by_role('heading',name='I cannot establish that from the records')).to_be_visible()
    expect(page.locator('.rag-claims')).to_have_count(0)
    page.goto(live_url+'/products/1')
    expect(page.locator('.stock-total')).to_contain_text('8')


EAN13_JS = """
function ean13(code){const L=['0001101','0011001','0010011','0111101','0100011','0110001','0101111','0111011','0110111','0001011'];
 const R=L.map(p=>[...p].map(b=>b==='1'?'0':'1').join(''));
 const G=R.map(p=>[...p].reverse().join(''));
 const parity=['LLLLLL','LLGLGG','LLGGLG','LLGGGL','LGLLGG','LGGLLG','LGGGLL','LGLGLG','LGLGGL','LGGLGL'][+code[0]];
 let bits='101';for(let i=1;i<7;i++)bits+=(parity[i-1]==='L'?L:G)[+code[i]];bits+='01010';
 for(let i=7;i<13;i++)bits+=R[+code[i]];return bits+'101';}
"""


def test_camera_reads_a_package_barcode_ean13(page,live_url,app):
    # A drawn EAN-13 (4006381333931) on a synthetic camera stream, decoded by the vendored ZXing reader.
    """Verify camera reads a package barcode ean13."""
    from app.extensions import db
    from app.models import Product
    with app.app_context():
        db.session.get(Product,1).barcode='4006381333931';db.session.commit()
    page.add_init_script(EAN13_JS+"""Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
       const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;const c=canvas.getContext('2d');
       const bits=ean13('4006381333931');const draw=()=>{c.fillStyle='white';c.fillRect(0,0,640,480);c.fillStyle='black';
         [...bits].forEach((b,i)=>{if(b==='1')c.fillRect(80+i*5,140,5,200);});};
       draw();setInterval(draw,50);return canvas.captureStream(20);}});""")
    login(page,live_url)
    page.goto(live_url+'/scan?mode=sale')
    page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible(timeout=20000)
    assert 'product_id=1' in page.url


def test_owner_records_waste_and_dashboard_shows_it(page,live_url):
    """Verify owner records waste and dashboard shows it."""
    login(page,live_url)
    page.goto(live_url+'/scan?mode=waste')
    page.get_by_label('Search product name, SKU, or barcode.').fill('OAT-001')
    page.get_by_role('button',name='Find product').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible()
    page.locator('select[name=location_id]').select_option(index=1)
    page.get_by_label('Quantity').fill('1')
    page.get_by_label('Waste reason').select_option('Expired')
    page.locator('#review-action').click()
    expect(page.locator('.su-changes')).to_be_visible()
    page.locator('[data-confirm-button]').click()
    expect(page.get_by_role('heading',name='Update recorded')).to_be_visible()
    page.goto(live_url+'/')
    page.locator('a.ov-stat',has_text='Waste value').click()  # Overview waste card opens its detail view
    expect(page.locator('.ov-activity-list')).to_contain_text('Oat milk')


def test_owner_imports_till_sales_and_sees_the_money(page,live_url,tmp_path):
    """Verify owner imports till sales and sees the money."""
    (tmp_path/'square.csv').write_text('Item Name,Items Sold,Gross Sales\nOat milk,2,$11.00\nBlueberry muffin,1,$3.50\n')
    login(page,live_url)
    page.locator('.nav-group summary',has_text='Sales').click()  # grouped sidebar: open Sales
    page.get_by_role('link',name='Import sales').click()
    page.get_by_label('CSV or Excel file').set_input_files(str(tmp_path/'square.csv'))
    page.get_by_role('button',name='Preview sales').click()
    expect(page.get_by_text('Blueberry muffin')).to_be_visible()
    page.get_by_role('button',name='Record 1 sales line').click()
    expect(page.get_by_role('alert')).to_contain_text('Imported 1 line')
    expect(page.get_by_role('heading',name='Sales history')).to_be_visible()  # lands on what was just imported
    expect(page.get_by_label('Source')).to_have_value('imported')
    page.goto(live_url+'/')
    expect(page.locator('a.ov-stat',has_text='Recorded revenue')).to_be_visible()
    page.goto(live_url+'/?view=profit')
    expect(page.get_by_role('heading',name='Estimated gross profit at current cost')).to_be_visible()


def test_assistant_greeting_compact_history_and_invalid_date(page,live_url):
    """Verify assistant greeting compact history and invalid date."""
    login(page,live_url)
    for question,title in [('hi','Hello! How can I help with your store?'),
                           ('showlowstockfromlast20days','Low-stock history'),
                           ('show stock history today','Stock history')]:
        page.goto(live_url+'/ask')
        page.get_by_label('Your question').fill(question)
        page.get_by_role('button',name='Ask StockSense',exact=False).click()
        expect(page.get_by_role('heading',name=title,exact=True)).to_be_visible()
    expect(page.locator('main')).to_contain_text('A-02')
    page.get_by_label('Ask a follow-up or a new question').fill('low stock 2026-99-99')
    page.get_by_role('button',name='Ask StockSense',exact=False).click()
    expect(page.locator('main')).to_contain_text('Use valid calendar dates')
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


def test_stock_locations_pick_search_and_move(page,live_url):
    # Acceptance: select A-02 and B-04, search Oat milk, see both quantities, move 2 from B-04 to A-02.
    """Verify stock locations pick search and move."""
    login(page,live_url)
    page.goto(live_url+'/locations')
    page.get_by_role('button',name='Clear selection').click()
    expect(page.locator('#loc-nothing')).to_be_visible()
    page.locator('.loc-chip',has_text='A-02').click();page.locator('.loc-chip',has_text='B-04').click()
    page.get_by_placeholder('Search product, barcode, SKU, or location…').fill('Oat milk')
    a02=page.locator('[data-loc-group="1"] .stock-card:visible');b04=page.locator('[data-loc-group="2"] .stock-card:visible')
    expect(a02).to_have_count(1);expect(b04).to_have_count(1)
    expect(a02.locator('.stock-card-qty')).to_contain_text('3 units');expect(b04.locator('.stock-card-qty')).to_contain_text('5 units')
    expect(a02.locator('img')).to_have_attribute('src','/products/1/photo')
    b04.get_by_role('link',name='Move stock').click()
    dialog=page.locator('#stock-dialog');expect(dialog).to_be_visible()
    dialog.locator('[data-role=to]').select_option('1');dialog.locator('input[name=quantity]').fill('9')
    expect(dialog.locator('[data-submit]')).to_be_disabled()  # more than B-04 holds
    dialog.locator('input[name=quantity]').fill('2')
    expect(dialog.locator('[data-preview]')).to_contain_text('Store total stays the same')
    dialog.locator('[data-submit]').click()
    expect(page.get_by_role('alert')).to_contain_text('Moved 2 units of Oat milk from B-04 to A-02')
    expect(page.locator('[data-loc-group="1"] .stock-card:visible .stock-card-qty')).to_contain_text('5 units')
    expect(page.locator('[data-loc-group="2"] .stock-card:visible .stock-card-qty')).to_contain_text('3 units')
    assert 'q=Oat+milk' in page.url  # selection and search kept after saving


def test_suppliers_list_add_edit_unsaved_warning_and_archive(page,live_url,app,tmp_path):
    """Verify suppliers list add edit unsaved warning and archive."""
    from PIL import Image
    login(page,live_url)
    page.goto(live_url+'/suppliers')
    expect(page.get_by_role('heading',name='Suppliers')).to_be_visible()
    expect(page.locator('form input[name=name]')).to_have_count(0)  # list first, no permanent add form
    page.get_by_role('link',name='+ Add supplier').click()
    expect(page.get_by_role('heading',name='Add supplier')).to_be_visible()
    expect(page.get_by_label('Lead time (days)')).to_have_value('')
    page.get_by_label('Name').fill('Harbor Greens')
    page.get_by_label('Email').fill('orders@harbor.test')
    page.get_by_label('Lead time (days)').fill('6')
    logo=tmp_path/'logo.png';Image.new('RGB',(80,80),'orange').save(logo)
    page.get_by_label('Upload a logo').set_input_files(str(logo))
    page.get_by_role('button',name='Create supplier').click()
    expect(page.get_by_role('heading',name='Harbor Greens')).to_be_visible()
    expect(page.get_by_role('link',name='orders@harbor.test')).to_have_attribute('href','mailto:orders@harbor.test')
    page.reload();expect(page.get_by_text('6 days lead time')).to_be_visible()
    page.get_by_role('link',name='Edit',exact=True).click()
    expect(page.get_by_role('heading',name='Edit Harbor Greens')).to_be_visible()
    page.get_by_label('Lead time (days)').fill('9')
    expect(page.get_by_text('Unsaved changes')).to_be_visible()
    page.once('dialog',lambda d:d.accept())
    page.get_by_role('link',name='Cancel').click()
    expect(page).to_have_url(live_url+'/suppliers')
    page.get_by_role('link',name='Open Harbor Greens').click()
    expect(page.get_by_text('6 days lead time')).to_be_visible()  # cancelled edit changed nothing
    page.get_by_role('link',name='Edit',exact=True).click()
    page.get_by_label('Lead time (days)').fill('9')
    page.get_by_role('button',name='Save changes').click()
    expect(page.get_by_text('Lead time (days): 6 → 9')).to_be_visible()
    page.get_by_role('link',name='Archive…').click()
    expect(page.get_by_text('no new purchase orders can be created')).to_be_visible()
    page.get_by_role('button',name='Archive supplier').click()
    expect(page.get_by_role('alert')).to_contain_text('Archived Harbor Greens')
    page.get_by_role('link',name='Archived').click()
    page.get_by_label('More actions for Harbor Greens').click()
    page.get_by_role('button',name='Restore').click()
    expect(page.get_by_role('alert')).to_contain_text('Restored Harbor Greens')
    page.set_viewport_size({'width':390,'height':844})
    for path in ['/suppliers','/suppliers/new','/suppliers/1','/suppliers/1/edit','/suppliers/1/archive']:
        page.goto(live_url+path)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),path


def test_purchase_order_list_filters_return_and_mobile_cards(page,live_url,app):
    """Verify purchase order list filters return and mobile cards."""
    from app.models import PurchaseOrder,PurchaseOrderItem,Supplier
    with app.app_context():
        other=Supplier(store_id=1,name='Harbor Greens');db.session.add(other);db.session.flush()
        for supplier,status in ((1,'draft'),(other.id,'draft'),(other.id,'approved')):
            o=PurchaseOrder(store_id=1,supplier_id=supplier,created_by=1,status=status);db.session.add(o);db.session.flush()
            db.session.add(PurchaseOrderItem(store_id=1,order_id=o.id,product_id=1,destination_id=2,quantity=3,cost_cents=350))
        db.session.commit()
    login(page,live_url)
    page.goto(live_url+'/orders')
    expect(page.locator('.po-result-line')).to_contain_text('3 purchase orders')
    page.get_by_label('Search').fill('harbor');page.get_by_label('Search').press('Enter')
    expect(page.locator('.po-result-line')).to_contain_text('2 of 3 orders match')
    page.get_by_label('Status').select_option('Draft')  # applies immediately
    expect(page.locator('.po-result-line')).to_contain_text('1 of 3 orders match')
    page.get_by_label('Created from').fill('2026-12-01')
    expect(page.locator('#start-echo')).to_have_text('Dec 1, 2026')
    page.get_by_role('link',name='Open order #0002 from Harbor Greens').click()
    expect(page).to_have_url(live_url+'/orders/2')
    page.get_by_role('link',name='← Purchase orders').click()
    expect(page.get_by_label('Search')).to_have_value('harbor');expect(page.get_by_label('Status')).to_have_value('Draft')
    page.get_by_role('link',name='Clear filters').first.click()
    expect(page.locator('.po-result-line')).to_contain_text('3 purchase orders')
    page.set_viewport_size({'width':390,'height':844});page.reload()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    expect(page.locator('.po-list thead')).to_be_hidden()  # cards, not a sideways-scrolling table


def test_sales_history_filters_product_drilldown_view_all_and_back(page,live_url,app):
    """Verify sales history filters product drilldown view all and back."""
    from uuid import uuid4
    from app.models import User
    from app.services.inventory import execute
    with app.app_context():
        owner=db.session.get(User,1)
        execute(owner,'receipt',dict(product_id=1,location_id=1,quantity=20,reason='Top up'),uuid4().hex)
        for i in range(12):
            execute(owner,'sale',dict(product_id=1,location_id=1,quantity=1,source='scan' if i%2 else None),uuid4().hex)
    login(page,live_url)
    page.goto(live_url+'/sales')
    expect(page.get_by_text('Products sold').or_(page.get_by_text('Items sold'))).to_be_visible()
    page.get_by_label('Source').select_option('scan')  # applies immediately
    expect(page.locator('.stat').nth(2)).to_contain_text('6')
    page.get_by_label('Product',exact=True).fill('oat');page.get_by_label('Product',exact=True).press('Enter')
    expect(page.locator('#start-echo')).to_contain_text(',')
    page.get_by_role('link',name='Show the sales behind Oat milk').click()
    expect(page.get_by_role('heading',name='Sales of Oat milk')).to_be_visible()
    page.get_by_role('link',name='Transaction #',exact=False).first.click()
    page.get_by_role('link',name='← Sales history').click()
    expect(page.get_by_label('Source')).to_have_value('scan');expect(page.get_by_label('Product',exact=True)).to_have_value('oat')
    page.goto(live_url+'/sales')
    page.get_by_role('link',name='View all',exact=False).click()
    expect(page.get_by_role('heading',name='All sales',exact=False)).to_be_visible()
    page.set_viewport_size({'width':390,'height':844})
    for path in ['/sales','/sales/all']:
        page.goto(live_url+path)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'),path
