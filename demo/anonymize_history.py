"""Anonymize only the isolated restored history; preserve keys and commercial amounts."""

import os
import re
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def require_stage():
    raw_url = os.environ.get("DATABASE_URL", "")
    url = make_url(raw_url)
    if (os.environ.get("COMPREFACIL_HISTORY_ANON") != "1"
            or url.drivername != "postgresql+psycopg" or url.host != "db"
            or url.database != "comprefacil_history" or url.username != "history_admin"):
        raise SystemExit("Refusing to anonymize anything outside the isolated history stage")
    read_password = os.environ["DEMO_HISTORY_READ_PASSWORD"]
    writer_password = os.environ["DEMO_HISTORY_WRITER_PASSWORD"]
    if not all(re.fullmatch(r"[a-f0-9]{48}", item) for item in (read_password, writer_password)):
        raise SystemExit("Invalid demo role passwords")
    return raw_url, UUID(os.environ["DEMO_HISTORY_ACTOR_USER_ID"]), read_password, writer_password


def execute(conn, statement: str):
    conn.execute(text(statement))


def main():
    raw_url, actor_id, read_password, writer_password = require_stage()
    engine = create_engine(raw_url)
    with engine.begin() as conn:
        if conn.scalar(text("SELECT version_num FROM alembic_version")) != "0033":
            raise RuntimeError("Revision 0033 required before anonymization")
        if conn.scalar(text("SELECT count(*) FROM business_reminders")):
            raise RuntimeError("Unexpected reminders in the source copy")

        execute(conn, """WITH numbered AS (
            SELECT id, row_number() OVER (ORDER BY id) AS n FROM users)
            UPDATE users u SET name = 'Usuario demo ' || lpad(numbered.n::text, 3, '0')
            FROM numbered WHERE u.id = numbered.id""")
        execute(conn, """WITH numbered AS (
            SELECT id, row_number() OVER (ORDER BY id) AS n FROM customers)
            UPDATE customers c SET name = 'Cliente demo ' || lpad(numbered.n::text, 4, '0'),
                identification_number = 'DEMO-C-' || lpad(numbered.n::text, 6, '0'),
                dv = NULL, first_name = NULL, last_name = NULL, email = NULL,
                phone = NULL, address = NULL, alegra_contact_id = NULL
            FROM numbered WHERE c.id = numbered.id""")
        execute(conn, """WITH numbered AS (
            SELECT id, row_number() OVER (ORDER BY id) AS n FROM suppliers)
            UPDATE suppliers s SET name = 'Proveedor demo ' || lpad(numbered.n::text, 4, '0'),
                document = 'DEMO-P-' || lpad(numbered.n::text, 6, '0'),
                contact_name = NULL, phone = NULL, email = NULL, address = NULL, notes = NULL
            FROM numbered WHERE s.id = numbered.id""")
        execute(conn, """WITH numbered AS (
            SELECT id, row_number() OVER (ORDER BY id) AS n FROM business_accounts)
            UPDATE business_accounts a SET name = 'Cuenta demo ' || lpad(numbered.n::text, 3, '0')
            FROM numbered WHERE a.id = numbered.id""")
        execute(conn, "UPDATE products SET description = NULL, alegra_item_id = NULL, alegra_tax_id = NULL")
        execute(conn, "UPDATE payment_channels SET account_reference = NULL, description = NULL, provider = NULL")
        execute(conn, """WITH numbered AS (
            SELECT id, row_number() OVER (ORDER BY id) AS n FROM purchases)
            UPDATE purchases p SET invoice_number = CASE WHEN p.invoice_number IS NULL THEN NULL
                ELSE 'DEMO-COMPRA-' || lpad(numbered.n::text, 5, '0') END,
                notes = NULL, offer_notes = NULL
            FROM numbered WHERE p.id = numbered.id""")
        execute(conn, "UPDATE purchase_items SET offer_note = NULL, difference_reason = NULL")
        execute(conn, "UPDATE sales SET notes = NULL")
        execute(conn, "UPDATE sale_items SET product_name = 'Producto manual demo' WHERE product_id IS NULL")
        execute(conn, "UPDATE sale_external_items SET description = 'Producto manual demo'")
        execute(conn, "UPDATE payments SET reference = NULL")
        execute(conn, "UPDATE supplier_payments SET reference = NULL, notes = NULL")
        execute(conn, "UPDATE inventory_movements SET reason = NULL")
        execute(conn, "UPDATE cash_sessions SET opening_note = NULL, closing_note = NULL")
        execute(conn, "UPDATE cash_movements SET notes = NULL")
        execute(conn, "UPDATE sale_returns SET reason_text = NULL, performed_by_text = NULL")
        execute(conn, "UPDATE sale_refunds SET confirmed_by_text = NULL")
        execute(conn, "UPDATE sale_notes SET text = 'Nota anonimizada', performed_by_text = NULL")
        execute(conn, "UPDATE sale_exchanges SET reason_text = NULL, performed_by_text = NULL")
        execute(conn, "UPDATE sale_exchange_replacement_lines SET product_name = 'Producto de cambio demo'")
        execute(conn, "UPDATE sale_exchange_settlements SET reference = NULL, confirmed_by_text = NULL")
        execute(conn, "UPDATE payment_corrections SET reason = 'Dato anonimizado para demo', performed_by_text = NULL")
        execute(conn, "UPDATE expenses SET description = 'Gasto demo', notes = NULL")
        execute(conn, "UPDATE internal_consumptions SET description = 'Consumo demo', notes = NULL")
        execute(conn, "UPDATE business_account_movements SET note = NULL")
        execute(conn, "UPDATE business_account_snapshots SET note = NULL")
        execute(conn, "UPDATE business_account_snapshot_corrections SET reason = 'Dato anonimizado para demo'")
        execute(conn, "UPDATE patrimony_declarations SET note = NULL, performed_by_text = NULL")
        execute(conn, "UPDATE patrimony_declaration_corrections SET reason = 'Dato anonimizado para demo'")
        execute(conn, "UPDATE patrimony_source_changes SET reason = 'Dato anonimizado para demo', performed_by_text = NULL")
        execute(conn, """UPDATE electronic_invoices SET provider_invoice_id = NULL,
            provider_number = NULL, cufe = NULL, pdf_url = NULL, xml_url = NULL,
            alegra_contact_id = NULL, customer_snapshot = NULL, provider_payload = NULL,
            provider_response = NULL, error_code = NULL, error_message = NULL""")
        execute(conn, """UPDATE catalog_sync_operations SET old_alegra_item_id = NULL,
            new_alegra_item_id = NULL, reference = NULL, error = NULL""")
        execute(conn, "UPDATE catalog_sync_runs SET rows = NULL, summary = NULL, error = NULL")
        execute(conn, """UPDATE daily_reports SET report_data = jsonb_set(
            report_data, '{highlights}', '[]'::jsonb) WHERE report_data ? 'highlights'""")
        execute(conn, "UPDATE receipt_equivalences SET source_description = NULL, material_code = 'DEMO-CODE'")

        if conn.scalar(text("SELECT count(*) FROM users WHERE id = :id"), {"id": actor_id}):
            raise RuntimeError("Demo actor already exists; refusing repeated anonymization")
        conn.execute(text("INSERT INTO users (id, name) VALUES (:id, 'Comerciante demo')"),
                     {"id": actor_id})
        for role, password in (("history_read", read_password), ("history_writer", writer_password)):
            if conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": role}):
                raise RuntimeError("Demo database role already exists; refusing repeated anonymization")
            execute(conn, f"CREATE ROLE {role} LOGIN PASSWORD '{password}'")
        execute(conn, "GRANT CONNECT ON DATABASE comprefacil_history TO history_read, history_writer")
        execute(conn, "GRANT USAGE ON SCHEMA public TO history_read, history_writer")
        execute(conn, "GRANT SELECT ON ALL TABLES IN SCHEMA public TO history_read")
        execute(conn, "GRANT SELECT, INSERT, UPDATE ON business_reminders TO history_writer")

    engine.dispose()
    print("history_anonymized=pass actor_added=1 limited_roles=2")


if __name__ == "__main__":
    main()
