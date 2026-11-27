"""Seed only the isolated Comprefácil demo database and provision limited roles."""

import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.domain.enums import (InventoryMovementType, PaymentGroup, PaymentMethod,
                              PurchasePaymentTerms, PurchaseStatus, SaleStatus)
from app.models import (BusinessReminder, InventoryMovement, PaymentChannel, Product,
                        Purchase, PurchaseItem, Sale, SaleItem, SalePayment, Supplier, User)
from app.seed import seed


BOGOTA = ZoneInfo("America/Bogota")
MARKER = "DEMO-S2-"


def require_demo() -> tuple[str, UUID, str, str]:
    database_url = os.environ.get("DATABASE_URL", "")
    url = make_url(database_url)
    if (os.environ.get("COMPREFACIL_DEMO_BOOTSTRAP") != "1" or url.host != "db"
            or url.database != "comprefacil_demo" or url.username != "demo_admin"
            or url.drivername != "postgresql+psycopg"):
        raise SystemExit("Only the isolated comprefacil-demo PostgreSQL is allowed")
    actor_id = UUID(os.environ["DEMO_ACTOR_USER_ID"])
    read_password = os.environ["DEMO_READ_PASSWORD"]
    writer_password = os.environ["DEMO_WRITER_PASSWORD"]
    if not all(re.fullmatch(r"[a-f0-9]{48}", value) for value in (read_password, writer_password)):
        raise SystemExit("Invalid demo role passwords")
    return database_url, actor_id, read_password, writer_password


def seed_store(db: Session, actor_id: UUID) -> None:
    if db.scalar(select(Sale.id).where(Sale.number == f"{MARKER}001")):
        return
    db.add(User(id=actor_id, name="Comerciante de demostración"))
    supplier = Supplier(name="Distribuidora Andina (sintética)")
    drinks = Supplier(name="Bebidas del Valle (sintética)")
    db.add_all([supplier, drinks])
    db.flush()

    products = {item.name: item for item in db.scalars(select(Product)).all()}
    products["Café colombiano 500 g"].minimum_stock = 26
    products["Leche entera 1 L"].minimum_stock = 46
    extra = [
        ("7702050000001", "Arroz blanco 1 kg", "6200", "4200", 40, 8, supplier),
        ("7702050000002", "Gaseosa colombiana 1,5 L", "7200", "4700", 3, 6, drinks),
        ("7702050000003", "Galletas de avena", "3900", "2500", 28, 6, supplier),
    ]
    for barcode, name, price, cost, quantity, minimum, vendor in extra:
        product = Product(barcode=barcode, name=name, sale_price=Decimal(price),
                          unit_cost=Decimal(cost), minimum_stock=minimum, supplier_id=vendor.id)
        db.add(product)
        db.flush()
        products[name] = product
        db.add(InventoryMovement(product_id=product.id,
               movement_type=InventoryMovementType.INITIAL_STOCK, quantity=Decimal(quantity),
               unit_cost=Decimal(cost), user_id=actor_id))

    cash = PaymentChannel(name="Efectivo demo", payment_type=PaymentMethod.CASH,
                          affects_cash=True, payment_group=PaymentGroup.CASH)
    transfer = PaymentChannel(name="Transferencia demo", payment_type=PaymentMethod.TRANSFER,
                              affects_cash=False, payment_group=PaymentGroup.ELECTRONIC)
    db.add_all([cash, transfer])
    db.flush()

    now = datetime.now(BOGOTA)
    baskets = [
        [("Café colombiano 500 g", 2), ("Pan tajado", 1)],
        [("Leche entera 1 L", 3), ("Chocolate de mesa", 1)],
        [("Arroz blanco 1 kg", 2), ("Galletas de avena", 2)],
        [("Café colombiano 500 g", 2), ("Leche entera 1 L", 2)],
        [("Agua 600 ml", 4), ("Pan tajado", 2)],
        [("Leche entera 1 L", 2), ("Gaseosa colombiana 1,5 L", 1)],
        [("Café colombiano 500 g", 2), ("Arroz blanco 1 kg", 1)],
    ]
    for index, basket in enumerate(baskets, 1):
        completed = (now - timedelta(days=7 - index)).replace(hour=11 + index,
            minute=15, second=0, microsecond=0).astimezone(timezone.utc)
        total = sum((products[name].sale_price * quantity for name, quantity in basket), Decimal(0))
        sale = Sale(number=f"{MARKER}{index:03}", status=SaleStatus.COMPLETED,
                    created_at=completed, completed_at=completed, created_by=actor_id, total=total)
        db.add(sale)
        db.flush()
        for name, quantity in basket:
            product = products[name]
            sale.items.append(SaleItem(product_id=product.id, product_name=product.name,
                quantity=Decimal(quantity), unit_price=product.sale_price,
                unit_cost=product.unit_cost, line_total=product.sale_price * quantity))
            db.add(InventoryMovement(product_id=product.id,
                movement_type=InventoryMovementType.SALE, quantity=-Decimal(quantity),
                unit_cost=product.unit_cost, reference_id=sale.id, user_id=actor_id,
                created_at=completed))
        sale.payments.append(SalePayment(payment_channel_id=(cash if index % 2 else transfer).id,
            amount=total, method=PaymentMethod.CASH if index % 2 else PaymentMethod.TRANSFER))

    for invoice, offset, vendor, product_name in [
        ("DEMO-OBL-PROXIMA", 2, supplier, "Arroz blanco 1 kg"),
        ("DEMO-OBL-VENCIDA", -2, drinks, "Gaseosa colombiana 1,5 L"),
    ]:
        product = products[product_name]
        purchase = Purchase(supplier_id=vendor.id, status=PurchaseStatus.RECEIVED,
            invoice_number=invoice, created_by=actor_id, received_at=now.astimezone(timezone.utc),
            payment_terms=PurchasePaymentTerms.CREDIT,
            payment_due_date=now.date() + timedelta(days=offset),
            subtotal=product.unit_cost * 10, total=product.unit_cost * 10,
            estimated_total=product.unit_cost * 10)
        purchase.items.append(PurchaseItem(product_id=product.id, quantity=Decimal(10),
            unit_cost=product.unit_cost, line_total=product.unit_cost * 10))
        db.add(purchase)

    product = products["Gaseosa colombiana 1,5 L"]
    scheduled = Purchase(supplier_id=drinks.id, status=PurchaseStatus.SCHEDULED,
        created_by=actor_id, scheduled_at=now.astimezone(timezone.utc),
        expected_delivery_date=now.date() + timedelta(days=3),
        payment_terms=PurchasePaymentTerms.CASH_ON_DELIVERY,
        estimated_total=product.unit_cost * 12, subtotal=product.unit_cost * 12,
        total=product.unit_cost * 12)
    scheduled.items.append(PurchaseItem(product_id=product.id, quantity=Decimal(12),
        unit_cost=product.unit_cost, line_total=product.unit_cost * 12,
        ordered_quantity=Decimal(12), ordered_unit_cost=product.unit_cost))
    db.add(scheduled)

    reminder_due = (now + timedelta(days=1)).replace(hour=8, minute=0, second=0,
                                                       microsecond=0).astimezone(timezone.utc)
    db.add(BusinessReminder(business_id="comprefacil-demo", user_id=actor_id,
        title="Revisar el pedido de bebidas", due_at=reminder_due,
        timezone="America/Bogota", status="PENDING", idempotency_key=uuid4()))
    db.commit()


def provision_roles(engine, read_password: str, writer_password: str) -> None:
    with engine.begin() as conn:
        for role, password in (("demo_read", read_password), ("demo_writer", writer_password)):
            exists = conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role})
            if exists:
                conn.execute(text(f"ALTER ROLE {role} WITH PASSWORD '{password}'"))
            else:
                conn.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD '{password}'"))
        conn.execute(text("GRANT CONNECT ON DATABASE comprefacil_demo TO demo_read, demo_writer"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO demo_read, demo_writer"))
        conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA public TO demo_read"))
        conn.execute(text("GRANT SELECT, INSERT, UPDATE ON business_reminders TO demo_writer"))


def main() -> None:
    database_url, actor_id, read_password, writer_password = require_demo()
    seed()
    engine = create_engine(database_url)
    with Session(engine) as db:
        seed_store(db, actor_id)
    provision_roles(engine, read_password, writer_password)
    with engine.connect() as conn:
        version = conn.scalar(text("SELECT version_num FROM alembic_version"))
        counts = [conn.scalar(text(f"SELECT count(*) FROM {table}"))
                  for table in ("products", "sales", "purchases", "business_reminders")]
    engine.dispose()
    if version != "0033" or counts[1] < 7 or counts[2] < 3 or counts[3] < 1:
        raise SystemExit("Demo data or migration incomplete")
    print(f"demo_ready migration={version} products={counts[0]} sales={counts[1]} "
          f"purchases={counts[2]} reminders={counts[3]}")


if __name__ == "__main__":
    main()
