"""Both released barcode schemas must upgrade without data loss or duplicate DDL."""
from pathlib import Path
import pytest
from flask_migrate import upgrade,downgrade,check
from sqlalchemy import inspect,text
from app import create_app
from app.extensions import db
from app.models import Store


@pytest.mark.parametrize('revision',['b7c1d2e3f4a5','b7c3d9e1a2f4'])
def test_released_barcode_histories_merge_and_preserve_data(tmp_path,revision):
    """Verify released barcode histories merge and preserve data."""
    app=create_app({'TESTING':True,'SECRET_KEY':'migration-test','SQLALCHEMY_DATABASE_URI':f'sqlite:///{tmp_path/revision}.db','UPLOAD_DIR':str(tmp_path/'uploads')})
    directory=str(Path(__file__).parents[1]/'migrations')
    with app.app_context():
        upgrade(directory=directory,revision=revision)
        store=Store(name='Migration fixture');db.session.add(store);db.session.flush()
        # Plain SQL: today's Supplier and Product models have columns this old schema doesn't have yet.
        db.session.execute(text("INSERT INTO supplier (store_id,name,contact,email,phone,address,lead_time_days,safety_days,archived) "
            "VALUES (:s,'Supplier','','','','',3,2,0)"),{'s':store.id})
        supplier_id=db.session.scalar(text("SELECT max(id) FROM supplier"))
        db.session.execute(text("INSERT INTO product (store_id,supplier_id,sku,name,description,qr_token,barcode,category,unit,"
            "cost_cents,price_cents,reorder_level,created_at,archived) VALUES (:s,:p,'KEEP','Preserved item','','a'||hex(randomblob(15)),"
            "'4006381333931','General','unit',0,0,0,CURRENT_TIMESTAMP,0)"),{'s':store.id,'p':supplier_id})
        db.session.commit();ident=db.session.scalar(text("SELECT id FROM product WHERE sku='KEEP'"))
        upgrade(directory=directory)
        assert db.session.scalar(text('SELECT barcode FROM product WHERE id=:i'),{'i':ident})=='4006381333931'
        assert db.session.scalar(text('SELECT version_num FROM alembic_version'))=='a7c3e9d1f5b2'  # latest revision (sales sources, refunds, staff permissions, encryption)
        assert any('cost_cents' in c['sqltext'] for c in inspect(db.engine).get_check_constraints('product'))
        check(directory=directory)
        downgrade(directory=directory,revision=revision)
        assert db.session.scalar(text('SELECT barcode FROM product WHERE id=:i'),{'i':ident})=='4006381333931'
        upgrade(directory=directory)
        check(directory=directory)
        db.session.remove()
