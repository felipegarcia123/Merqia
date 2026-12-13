"""Read-only statistical and accounting validation of the Horizonte simulation."""
import hashlib
import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

SOURCE = Path('/workspace/demo/.runtime/data002_evidence.json')


def main():
    url = make_url(os.environ.get('DATABASE_URL', ''))
    if os.environ.get('HORIZON_SIMULATION') != '1' or (url.host, url.database, url.username) != (
            'horizon_db', 'horizonte_simulado', 'horizonte_admin'):
        raise SystemExit('Refusing validation outside Horizonte')
    source = json.loads(SOURCE.read_text(encoding='utf-8'))
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text('SET TRANSACTION READ ONLY'))
        def one(sql):
            return conn.execute(text(sql)).one()
        def scalar(sql):
            return conn.execute(text(sql)).scalar_one()
        meta = one('SELECT seed,source_sha256,summary FROM horizon_generation')
        counts = {table: int(scalar(f'SELECT count(*) FROM {table}')) for table in (
            'products', 'sales', 'sale_items', 'payments', 'purchases', 'purchase_items',
            'sale_returns', 'sale_refunds', 'cash_sessions', 'cash_movements', 'inventory_movements')}
        day_rows = conn.execute(text("""SELECT (completed_at AT TIME ZONE 'America/Bogota')::date sale_day,
            extract(isodow from completed_at AT TIME ZONE 'America/Bogota') dow,
            count(*) tickets,sum(total) revenue FROM sales WHERE status='COMPLETED'
            GROUP BY 1,2 ORDER BY 1""")).all()
        tickets = one("""SELECT avg(total) mean, percentile_cont(.1) WITHIN GROUP (ORDER BY total) p10,
            percentile_cont(.5) WITHIN GROUP (ORDER BY total) p50,
            percentile_cont(.9) WITHIN GROUP (ORDER BY total) p90,
            min(total) minimum,max(total) maximum FROM sales WHERE status='COMPLETED'""")
        units = one("""SELECT percentile_cont(.5) WITHIN GROUP (ORDER BY units) median,
            percentile_cont(.9) WITHIN GROUP (ORDER BY units) p90 FROM
            (SELECT sum(quantity) units FROM sale_items GROUP BY sale_id) x""")
        inconsistencies = {
            'sales_vs_lines': scalar("""SELECT count(*) FROM sales s LEFT JOIN
                (SELECT sale_id,sum(line_total) total FROM sale_items GROUP BY sale_id) i ON i.sale_id=s.id
                WHERE s.total IS DISTINCT FROM i.total"""),
            'sales_vs_payments': scalar("""SELECT count(*) FROM sales s LEFT JOIN
                (SELECT sale_id,sum(amount) total FROM payments GROUP BY sale_id) p ON p.sale_id=s.id
                WHERE s.total IS DISTINCT FROM p.total"""),
            'purchases_vs_lines': scalar("""SELECT count(*) FROM purchases p LEFT JOIN
                (SELECT purchase_id,sum(line_total) total FROM purchase_items GROUP BY purchase_id) i ON i.purchase_id=p.id
                WHERE p.total IS DISTINCT FROM i.total"""),
            'cash_sessions': scalar("""SELECT count(*) FROM cash_sessions c LEFT JOIN
                (SELECT cash_session_id,sum(amount) flow FROM cash_movements GROUP BY cash_session_id) m ON m.cash_session_id=c.id
                WHERE c.closing_expected IS DISTINCT FROM c.opening_amount+coalesce(m.flow,0)
                   OR c.closing_actual IS DISTINCT FROM c.closing_expected OR c.difference<>0"""),
            'negative_final_stock': scalar("""SELECT count(*) FROM
                (SELECT product_id,sum(quantity) balance FROM inventory_movements GROUP BY product_id) x WHERE balance<0"""),
            'negative_ledger_steps': scalar("""SELECT count(*) FROM
                (SELECT sum(quantity) OVER (PARTITION BY product_id ORDER BY created_at,id) balance
                 FROM inventory_movements) x WHERE balance<0"""),
            'returns_vs_refunds': scalar("""SELECT count(*) FROM sale_returns r LEFT JOIN
                (SELECT return_id,sum(amount) amount FROM sale_refunds GROUP BY return_id) f ON f.return_id=r.id
                WHERE r.total_amount IS DISTINCT FROM f.amount"""),
            'returns_vs_lines': scalar("""SELECT count(*) FROM sale_returns r LEFT JOIN
                (SELECT return_id,sum(amount) amount FROM sale_return_lines GROUP BY return_id) l ON l.return_id=r.id
                WHERE r.total_amount IS DISTINCT FROM l.amount"""),
            'chronology': scalar("""SELECT count(*) FROM sales WHERE created_at>completed_at"""),
        }
        payments = {row.method: float(row.amount) for row in conn.execute(text(
            'SELECT method,sum(amount) amount FROM payments GROUP BY method'))}
        category = {row.code: float(row.amount) for row in conn.execute(text(
            'SELECT category_code code,sum(line_total) amount FROM sale_items GROUP BY category_code'))}
        revenue = float(sum(row.revenue for row in day_rows))
        weekend = [float(row.revenue) for row in day_rows if row.dow >= 6]
        weekday = [float(row.revenue) for row in day_rows if row.dow < 6]
        source_sales = [float(row['total']) for row in source['sales']]
        source_sales.sort()
        def percentile(values, q):
            index = (len(values)-1)*q
            lo = int(index)
            return values[lo] + (values[min(lo+1,len(values)-1)]-values[lo])*(index-lo)
        checks = {
            'source_sha256_matches': meta.source_sha256 == digest,
            'seed_matches': meta.seed == 2002,
            'catalog_7676': counts['products'] == len(source['products']) == 7676,
            'dates_60_consecutive': len(day_rows) == 60 and str(day_rows[0].sale_day) == '2026-10-12'
                and str(day_rows[-1].sale_day) == '2026-12-10',
            'daily_revenue_range': all(1_500_000 <= row.revenue <= 4_000_000 for row in day_rows),
            'weekend_uplift': sum(weekend)/len(weekend) > sum(weekday)/len(weekday),
            'gross_revenue_matches': abs(revenue - meta.summary['gross_revenue']) < .01,
            'ticket_count_matches': counts['sales'] == meta.summary['tickets'],
            'all_accounting_balanced': all(value == 0 for value in inconsistencies.values()),
            'no_external_agent': os.environ.get('BUSINESS_AGENT_ENABLED', 'false').lower() == 'false',
            'no_alegra': os.environ.get('ALEGRA_ENABLED', 'false').lower() == 'false',
        }
        result = {'checks': checks, 'counts': counts, 'inconsistencies': inconsistencies,
                  'simulated': {'gross_revenue': revenue, 'daily_min': min(float(row.revenue) for row in day_rows),
                    'daily_max': max(float(row.revenue) for row in day_rows),
                    'weekday_mean': sum(weekday)/len(weekday), 'weekend_mean': sum(weekend)/len(weekend),
                    'ticket_mean': float(tickets.mean), 'ticket_p10': float(tickets.p10),
                    'ticket_median': float(tickets.p50), 'ticket_p90': float(tickets.p90),
                    'units_median': float(units.median), 'units_p90': float(units.p90),
                    'payments': payments, 'category_revenue': category},
                  'observed': {'tickets': len(source_sales), 'ticket_mean': sum(source_sales)/len(source_sales),
                               'ticket_p10': percentile(source_sales,.1),
                               'ticket_median': percentile(source_sales,.5),
                               'ticket_p90': percentile(source_sales,.9)},
                  'source_sha256': digest, 'seed': meta.seed}
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, default=str))
        if not all(checks.values()):
            raise SystemExit(2)
    engine.dispose()


if __name__ == '__main__':
    main()
