"""Rebuild only missing, derived daily snapshots for the isolated 60-day demo.

Default is read-only. ``--apply`` inserts reports in one transaction after every
day and all cross-day totals reconcile. It never creates commercial transactions.
"""
import argparse
import json
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.db import SessionLocal
from app.domain.enums import SaleStatus
from app.models import CashSession, DailyReport, Product, Sale
from app.services.daily_reports import build_daily_report


FIRST = date(2026, 10, 12)
LAST = date(2026, 12, 10)
EXPECTED_NET = Decimal("147481966")
EXPECTED_GROSS = Decimal("147726066")
EXPECTED_TICKETS = 6495


def main(apply: bool) -> None:
    url = make_url(settings.database_url)
    if (url.host, url.database, url.username) != (
        "horizon_db", "horizonte_simulado", "horizonte_admin"
    ) or not settings.commercial_horizon_enabled:
        raise RuntimeError("Esta operación se limita a la base simulada aislada")

    with SessionLocal() as db:
        product_count = db.scalar(select(func.count()).select_from(Product))
        sales_count, gross = db.execute(select(func.count(Sale.id), func.sum(Sale.total))
            .where(Sale.status == SaleStatus.COMPLETED, Sale.number.like("SIM-HOR-%"))).one()
        if (product_count, sales_count, gross) != (7676, EXPECTED_TICKETS, EXPECTED_GROSS):
            raise RuntimeError("El catálogo o las ventas ya no coinciden con el escenario validado")

        sessions = db.scalars(select(CashSession).where(CashSession.closed_at.is_not(None))
            .order_by(CashSession.opened_at)).all()
        if len(sessions) != 60:
            raise RuntimeError("Se esperaban exactamente 60 jornadas cerradas")
        dates = [session.opened_at.date() for session in sessions]
        expected_dates = [FIRST + timedelta(days=index) for index in range(60)]
        if dates != expected_dates or expected_dates[-1] != LAST:
            raise RuntimeError("Las jornadas no cubren los 60 días consecutivos")

        existing = db.scalar(select(func.count()).select_from(DailyReport))
        if existing not in (0, 60):
            raise RuntimeError("Hay una cantidad parcial de informes: revisión manual necesaria")
        reports = [build_daily_report(db, session) for session in sessions]
        for session, report in zip(sessions, reports):
            if (report["tickets"] <= 0 or report["closing_difference"] != 0
                or report["cash_total"] + report["electronic_total"] != report["sales_total"]
                or abs(report["average_ticket"] - report["sales_total"] / report["tickets"]) > Decimal("0.01")
                or report["gross_profit"] != report["sales_total"] - report["gross_cost"]):
                raise RuntimeError(f"Informe no conciliado para {session.opened_at.date()}")
        net = sum((row["sales_total"] for row in reports), Decimal(0))
        tickets = sum(row["tickets"] for row in reports)
        if (net, tickets) != (EXPECTED_NET, EXPECTED_TICKETS):
            raise RuntimeError("Totales del período no conciliados")

        if apply and existing == 0:
            db.add_all(DailyReport(**report) for report in reports)
            db.commit()
        output = {"days": len(reports), "first": FIRST.isoformat(), "last": LAST.isoformat(),
                  "tickets": tickets, "gross_sales_cop": str(gross), "net_sales_cop": str(net),
                  "gross_profit_cop": str(sum(row["gross_profit"] for row in reports)),
                  "cash_cop": str(sum(row["cash_total"] for row in reports)),
                  "electronic_cop": str(sum(row["electronic_total"] for row in reports)),
                  "max_cash_difference_cop": "0", "existing_reports": existing,
                  "inserted_reports": 60 if apply and existing == 0 else 0}
        print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
