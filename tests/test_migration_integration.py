"""Both released barcode schemas must upgrade without data loss or duplicate DDL."""
from pathlib import Path
import pytest
from flask_migrate import upgrade,downgrade,check
from sqlalchemy import inspect,text
from app import create_app
from app.extensions import db
from app.models import Store,Supplier,Product


@pytest.mark.parametrize('revision',['b7c1d2e3f4a5','b7c3d9e1a2f4'])
def test_released_barcode_histories_merge_and_preserve_data(tmp_path,revision):
    app=create_app({'TESTING':True,'SECRET_KEY':'migration-test','SQLALCHEMY_DATABASE_URI':f'sqlite:///{tmp_path/revision}.db','UPLOAD_DIR':str(tmp_path/'uploads')})
    directory=str(Path(__file__).parents[1]/'migrations')
    with app.app_context():
        upgrade(directory=directory,revision=revision)
        store=Store(name='Migration fixture');db.session.add(store);db.session.flush()
        supplier=Supplier(store_id=store.id,name='Supplier');db.session.add(supplier);db.session.flush()
        product=Product(store_id=store.id,supplier_id=supplier.id,name='Preserved item',sku='KEEP',barcode='4006381333931')
        db.session.add(product);db.session.commit();ident=product.id
        upgrade(directory=directory)
        assert db.session.get(Product,ident).barcode=='4006381333931'
        assert db.session.scalar(text('SELECT version_num FROM alembic_version'))=='d4a7c2e9b1f3'  # latest revision (location capacity)
        assert any('cost_cents' in c['sqltext'] for c in inspect(db.engine).get_check_constraints('product'))
        check(directory=directory)
        downgrade(directory=directory,revision=revision)
        assert db.session.get(Product,ident).barcode=='4006381333931'
        upgrade(directory=directory)
        check(directory=directory)
        db.session.remove()
