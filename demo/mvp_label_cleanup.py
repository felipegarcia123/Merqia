"""Remove the retired store name from user-facing fields in the demo ledger only."""
import json

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.db import SessionLocal
from app.models import Product, Sale
from app.domain.enums import SaleStatus

OLD = "Supermercado Horizonte | simulacion estadistica COMP-DATA-002"
NEW = "Datos de demostración · escenario comercial simulado"
FIELDS = {
    "products": ["description"],
    "sales": ["notes"],
    "inventory_movements": ["reason"],
    "purchases": ["notes"],
    "sale_refunds": ["reason_text"],
    "supplier_payments": ["notes"],
    "cash_sessions": ["opening_note", "closing_note"],
}


def main():
    url = make_url(settings.database_url)
    if ((url.host, url.database, url.username) !=
            ("horizon_db", "horizonte_simulado", "horizonte_admin")
            or not settings.commercial_horizon_enabled):
        raise SystemExit("Sólo la base de demostración local aislada")
    with SessionLocal() as db:
        if (db.scalar(select(func.count()).select_from(Product)) != 7676
                or db.scalar(select(func.count()).select_from(Sale)
                    .where(Sale.status == SaleStatus.COMPLETED, Sale.number.like("SIM-HOR-%"))) != 6495):
            raise RuntimeError("Escenario no reconocido")
        changed = {}
        for table, columns in FIELDS.items():
            for column in columns:
                present = db.scalar(text("""
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema='public' AND table_name=:table AND column_name=:column
                """), {"table": table, "column": column})
                if not present:
                    continue
                count = db.execute(text(f"UPDATE {table} SET {column}=:new WHERE {column}=:old"),
                                   {"old": OLD, "new": NEW}).rowcount
                if count:
                    changed[f"{table}.{column}"] = count
        operator_count = db.execute(text("""
            UPDATE users SET name='Operador de demostración'
            WHERE name='Operador Horizonte (simulado)'
        """)).rowcount
        supplier_count = db.execute(text("""
            UPDATE suppliers SET name=replace(name, 'Proveedor Horizonte', 'Proveedor demo')
            WHERE name LIKE 'Proveedor Horizonte%'
        """)).rowcount
        if operator_count:
            changed["users.name"] = operator_count
        if supplier_count:
            changed["suppliers.name"] = supplier_count
        db.commit()
        print(json.dumps(changed, ensure_ascii=False))


if __name__ == "__main__":
    main()
