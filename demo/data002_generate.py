"""Generate a reproducible 60-day supermarket in the isolated Horizonte database.

The source JSON was exported through a read-only transaction. This script refuses
any database except the dedicated Horizonte host, user and database. No network
service receives the source file; the simulation is local and explicitly marked.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import random
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.domain.enums import (CashMovementType, InventoryMovementType, PaymentGroup,
                              PaymentMethod, PurchasePaymentTerms, PurchaseStatus, SaleStatus)
from app.models import (CashMovement, CashSession, InventoryMovement, OperationalCategory,
                        Payment, PaymentChannel, Product, Purchase, PurchaseItem, Sale,
                        SaleItem, SaleRefund, SaleReturn, SaleReturnLine, Supplier,
                        SupplierPayment, User)

SOURCE = Path('/workspace/demo/.runtime/data002_evidence.json')
START = date(2026, 10, 12)
DAYS = 60
SEED = 2002
PREFIX = 'SIM-HOR-'
MARKER = 'Supermercado Horizonte | simulacion estadistica COMP-DATA-002'
BOGOTA = ZoneInfo('America/Bogota')
ZERO = Decimal('0')


def target_url():
    raw = os.environ.get('DATABASE_URL', '')
    url = make_url(raw)
    if (os.environ.get('HORIZON_SIMULATION') != '1' or url.drivername != 'postgresql+psycopg'
            or url.host != 'horizon_db' or url.database != 'horizonte_simulado'
            or url.username != 'horizonte_admin' or os.environ.get('ALEGRA_ENABLED', '').lower() != 'false'):
        raise SystemExit('Refusing writes outside isolated Horizonte database')
    return raw


def uid(kind, key):
    return uuid5(NAMESPACE_URL, f'comp-data-002:{SEED}:{kind}:{key}')


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), BOGOTA).astimezone(timezone.utc)


def batches(db, model, rows, size=1000):
    for i in range(0, len(rows), size):
        db.execute(model.__table__.insert(), rows[i:i + size])


def source_data():
    raw = SOURCE.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def build(db, evidence, digest):
    products = evidence['products']
    if len(products) != 7676:
        raise RuntimeError('Source product count changed; rerun read-only EDA before generation')
    if db.scalar(select(func.count(Product.id))) or db.scalar(select(func.count(Sale.id))):
        raise RuntimeError('Horizonte contains unrecognized rows; refusing to merge simulations')

    actor = uid('actor', 'horizonte')
    suppliers = {row['id']: uid('supplier', row['id']) for row in evidence['suppliers']}
    fallback = uid('supplier', 'fallback')
    categories = {row['id']: row for row in evidence['categories']}
    category_ids = {row['code']: UUID(row['id']) for row in evidence['categories']}
    product_by_id = {row['id']: row for row in products}
    source_stock = {row['product_id']: Decimal(row['balance']) for row in evidence['stock']}

    # Basket frequencies have direct evidence for only 379 products. The small
    # nonzero prior spreads the unexplained demand over the rest of the catalog.
    baskets = defaultdict(set)
    quantities = []
    for line in evidence['items']:
        if line['product_id']:
            baskets[line['sale_id']].add(line['product_id'])
            q = int(Decimal(line['quantity']))
            if 1 <= q <= 5:
                quantities.append(q)
    frequency = Counter(pid for basket in baskets.values() for pid in basket)
    # The copied ledger values are not a physical count. Use a documented
    # conservative opening-stock hypothesis, preserving relative evidence for
    # frequently sold products but never copying the large unverified balance.
    stock = {p['id']: min(source_stock.get(p['id'], ZERO),
                          Decimal(1 + min(4, frequency[p['id']]))) if p['active'] else ZERO
             for p in products}
    pair_frequency = Counter(pair for basket in baskets.values() for pair in combinations(sorted(basket), 2))
    # Only the one pair repeated at least 3 times is eligible for a weak,
    # explicitly estimated association. It is not presented as observed lift
    # of the original supermarket after the synthetic sample is generated.
    eligible_pairs = {a: b for (a, b), count in pair_frequency.items() if count >= 3}
    line_counts = Counter(line['sale_id'] for line in evidence['items'])
    ticket_sizes = [max(1, min(5, line_counts[sale['id']])) for sale in evidence['sales']]
    hours = []
    for sale in evidence['sales']:
        hour = datetime.fromisoformat(sale['completed_at']).astimezone(BOGOTA).hour
        if 8 <= hour <= 22:
            hours.append(hour)
    payment_counts = Counter(row['method'] for row in evidence['payments'])
    methods = [method for method in ('CASH', 'TRANSFER', 'CARD') if payment_counts[method]]
    weights = [payment_counts[method] for method in methods]
    rng = random.Random(SEED)
    eligible = [p for p in products if p['active'] and Decimal(p['sale_price']) > 0
                and Decimal(p['unit_cost']) > 0]
    selection_weights = [(0.08 + frequency[p['id']] ** 1.3) *
                         min(1.8, max(.6, (float(p['sale_price']) / 3700) ** .25))
                         for p in eligible]
    cumulative = []
    running_weight = 0.0
    for weight in selection_weights:
        running_weight += weight
        cumulative.append(running_weight)
    def choose_product():
        return eligible[bisect.bisect_left(cumulative, rng.random() * running_weight)]
    all_ids = {p['id'] for p in eligible}

    users = [{'id': actor, 'name': 'Operador Horizonte (simulado)'}]
    supplier_rows = [{'id': fallback, 'name': 'Proveedor Horizonte (simulado)', 'active': True}]
    supplier_rows += [{'id': new_id, 'name': f'Proveedor Horizonte {index:02d} (simulado)', 'active': True}
                      for index, new_id in enumerate(suppliers.values(), 1)]
    category_rows = [{'id': UUID(row['id']), 'code': row['code'], 'name': row['name'], 'active': True,
                      'display_order': index} for index, row in enumerate(evidence['categories'])]
    seeded_categories = {row.code: row.id for row in db.scalars(select(OperationalCategory))}
    if seeded_categories != category_ids:
        raise RuntimeError('Migration categories differ from source category keys')
    seeded_channels = {row.name: row for row in db.scalars(select(PaymentChannel))}
    channel_names = {'CASH': 'Efectivo', 'TRANSFER': 'Transferencia', 'CARD': 'Datáfono'}
    channel_ids = {method: seeded_channels[channel_names[method]].id for method in methods}
    product_rows = [{'id': UUID(p['id']), 'barcode': p['barcode'], 'name': p['name'],
                     'sale_price': Decimal(p['sale_price']), 'unit_cost': Decimal(p['unit_cost']),
                     'minimum_stock': int(p['minimum_stock'] or 0), 'unit': p['unit'] or 'unidad',
                     'active': bool(p['active']), 'supplier_id': suppliers.get(p['supplier_id'], fallback),
                     'operational_category_id': UUID(p['operational_category_id']) if p['operational_category_id'] else None,
                     'description': MARKER} for p in products]
    movements = [{'id': uid('opening-stock', p['id']), 'product_id': UUID(p['id']),
                  'movement_type': InventoryMovementType.INITIAL_STOCK,
                  'quantity': stock.get(p['id'], ZERO), 'unit_cost': Decimal(p['unit_cost']),
                  'user_id': actor, 'created_at': at(START - timedelta(days=1), 7),
                  'reason': MARKER} for p in products if stock.get(p['id'], ZERO) > 0]

    sessions, sales, items, payments = [], [], [], []
    purchases, purchase_items, supplier_payments, cash_movements = [], [], [], []
    returns, return_lines, refunds = [], [], []
    day_summary = []
    serial = 0
    for offset in range(DAYS):
        day = START + timedelta(days=offset)
        weekend = day.weekday() >= 5
        # Owner-provided range is an external constraint, not an estimate from
        # the sparse POS history. Weekend uplift is a simulation hypothesis.
        target = rng.randint(2_750_000, 3_650_000) if weekend else rng.randint(1_650_000, 2_650_000)
        session_id = uid('session', day)
        day_revenue = ZERO
        cash_net = ZERO
        replenishments = defaultdict(lambda: defaultdict(lambda: ZERO))
        planned = []
        while day_revenue < Decimal(target):
            serial += 1
            if serial > 30000:
                raise RuntimeError('Ticket count exceeded safety bound')
            size = rng.choice(ticket_sizes)
            selected = []
            first = choose_product()
            selected.append(first)
            companion = eligible_pairs.get(first['id'])
            if size > 1 and companion in all_ids and rng.random() < 0.20:
                selected.append(product_by_id[companion])
            while len(selected) < size:
                candidate = choose_product()
                if candidate['id'] not in {item['id'] for item in selected}:
                    selected.append(candidate)
            basket = []
            total = ZERO
            for p in selected:
                q = Decimal(rng.choice(quantities))
                amount = q * Decimal(p['sale_price'])
                total += amount
                basket.append((p, q, amount))
            planned.append((serial, basket, total))
            day_revenue += total
        if not Decimal(1_500_000) <= day_revenue <= Decimal(4_000_000):
            raise RuntimeError(f'Daily revenue outside owner range: {day}: {day_revenue}')

        # Bootstrap the observed local-hour histogram with a modest uniform
        # component to avoid treating missing POS hours as zero activity.
        moments = sorted((rng.choice(hours) if rng.random() < .9 else rng.randint(8, 22),
                          rng.randint(0, 59)) for _ in planned)
        for (number, basket, total), (hour, minute) in zip(planned, moments):
            completed = at(day, hour, minute)
            sale_id = uid('sale', number)
            sales.append({'id': sale_id, 'number': f'{PREFIX}{number:06d}',
                          'status': SaleStatus.COMPLETED, 'created_at': completed - timedelta(minutes=2),
                          'completed_at': completed, 'created_by': actor, 'total': total,
                          'notes': MARKER, 'idempotency_key': f'HOR-{SEED}-{number}'})
            for line_number, (p, q, amount) in enumerate(basket, 1):
                pid = p['id']
                threshold = Decimal(max(3, int(p['minimum_stock'] or 0)))
                if stock.get(pid, ZERO) < q + threshold:
                    refill = Decimal(max(8, min(24, int(p['minimum_stock'] or 0) * 2), int(q) * 3))
                    supplier_id = suppliers.get(p['supplier_id'], fallback)
                    replenishments[supplier_id][pid] += refill
                    stock[pid] = stock.get(pid, ZERO) + refill
                stock[pid] -= q
                if stock[pid] < 0:
                    raise RuntimeError('Negative stock while planning')
                category_code = p['category_code'] or 'SIN_CLASIFICAR'
                line_id = uid('line', f'{number}:{line_number}')
                items.append({'id': line_id, 'sale_id': sale_id, 'product_id': UUID(pid),
                              'operational_category_id': category_ids.get(category_code),
                              'category_code': category_code, 'product_name': p['name'],
                              'quantity': q, 'unit_price': Decimal(p['sale_price']),
                              'unit_cost': Decimal(p['unit_cost']), 'line_total': amount})
                movements.append({'id': uid('sale-stock', f'{number}:{line_number}'), 'product_id': UUID(pid),
                                  'movement_type': InventoryMovementType.SALE, 'quantity': -q,
                                  'unit_cost': Decimal(p['unit_cost']), 'reference_id': sale_id,
                                  'user_id': actor, 'created_at': completed, 'reason': MARKER})
            method = rng.choices(methods, weights=weights, k=1)[0]
            payment_id = uid('payment', number)
            payments.append({'id': payment_id, 'sale_id': sale_id, 'method': PaymentMethod(method),
                             'payment_channel_id': channel_ids[method], 'amount': total,
                             'received_amount': total if method == 'CASH' else None,
                             'change_amount': ZERO if method == 'CASH' else None,
                             'created_at': completed})
            if method == 'CASH':
                cash_net += total
                cash_movements.append({'id': uid('cash-sale', number), 'cash_session_id': session_id,
                                       'movement_type': CashMovementType.SALE, 'amount': total,
                                       'reference_id': sale_id, 'user_id': actor,
                                       'created_at': completed, 'notes': MARKER})
                if rng.random() < .009:
                    p, q, _ = basket[0]
                    amount = Decimal(p['sale_price'])
                    returned_at = completed + timedelta(minutes=10)
                    return_id = uid('return', number)
                    stock[p['id']] += 1
                    movement_id = uid('return-stock', number)
                    refund_movement_id = uid('cash-refund', number)
                    returns.append({'id': return_id, 'sale_id': sale_id,
                                    'kind': 'TOTAL' if len(basket) == 1 and q == 1 else 'PARTIAL',
                                    'reason_code': 'CUSTOMER_RETURN', 'reason_text': MARKER,
                                    'total_amount': amount, 'cash_session_id': session_id,
                                    'user_id': actor, 'idempotency_key': f'HOR-RETURN-{number}',
                                    'created_at': returned_at})
                    movements.append({'id': movement_id, 'product_id': UUID(p['id']),
                                      'movement_type': InventoryMovementType.RETURN, 'quantity': Decimal(1),
                                      'unit_cost': Decimal(p['unit_cost']), 'reference_id': return_id,
                                      'user_id': actor, 'created_at': returned_at, 'reason': MARKER})
                    return_lines.append({'id': uid('return-line', number), 'return_id': return_id,
                                         'sale_item_id': uid('line', f'{number}:1'), 'quantity': Decimal(1),
                                         'unit_price': amount, 'amount': amount,
                                         'category_code': p['category_code'] or 'SIN_CLASIFICAR',
                                         'restock': True, 'inventory_movement_id': movement_id})
                    cash_movements.append({'id': refund_movement_id, 'cash_session_id': session_id,
                                           'movement_type': CashMovementType.REFUND, 'amount': -amount,
                                           'reference_id': sale_id, 'user_id': actor,
                                           'created_at': returned_at, 'notes': MARKER})
                    refunds.append({'id': uid('refund', number), 'return_id': return_id,
                                    'payment_id': payment_id, 'channel_id': channel_ids['CASH'],
                                    'affects_cash': True, 'amount': amount, 'status': 'COMPLETED',
                                    'cash_movement_id': refund_movement_id, 'confirmed_at': returned_at,
                                    'confirmed_by': actor, 'created_at': returned_at})
                    cash_net -= amount

        for supplier_id, quantities_by_product in sorted(replenishments.items(), key=lambda x: str(x[0])):
            purchase_id = uid('purchase', f'{day}:{supplier_id}')
            purchase_total = sum((Decimal(product_by_id[pid]['unit_cost']) * quantity
                                  for pid, quantity in quantities_by_product.items()), ZERO)
            purchases.append({'id': purchase_id, 'supplier_id': supplier_id,
                              'status': PurchaseStatus.RECEIVED, 'invoice_number': f'HOR-{day:%Y%m%d}-{len(purchases):04d}',
                              'purchased_at': at(day, 6), 'received_at': at(day, 7),
                              'subtotal': purchase_total, 'total': purchase_total,
                              'estimated_total': purchase_total, 'created_at': at(day, 6),
                              'created_by': actor, 'payment_terms': PurchasePaymentTerms.DIGITAL_ON_DELIVERY})
            channel = channel_ids.get('TRANSFER') or channel_ids['CASH']
            supplier_payments.append({'id': uid('supplier-payment', purchase_id),
                                      'purchase_id': purchase_id, 'supplier_id': supplier_id,
                                      'amount': purchase_total, 'payment_channel_id': channel,
                                      'paid_at': at(day, 7, 1), 'created_by': actor, 'notes': MARKER})
            for pid, quantity in sorted(quantities_by_product.items()):
                cost = Decimal(product_by_id[pid]['unit_cost'])
                purchase_items.append({'id': uid('purchase-line', f'{purchase_id}:{pid}'),
                                       'purchase_id': purchase_id, 'product_id': UUID(pid),
                                       'quantity': quantity, 'unit_cost': cost, 'line_total': cost * quantity,
                                       'ordered_quantity': quantity, 'ordered_unit_cost': cost})
                movements.append({'id': uid('purchase-stock', f'{purchase_id}:{pid}'),
                                  'product_id': UUID(pid), 'movement_type': InventoryMovementType.PURCHASE,
                                  'quantity': quantity, 'unit_cost': cost, 'reference_id': purchase_id,
                                  'user_id': actor, 'created_at': at(day, 7), 'reason': MARKER})
        opening = Decimal(200000)
        sessions.append({'id': session_id, 'opening_amount': opening,
                         'opened_at': at(day, 6), 'opened_by': actor,
                         'closed_at': at(day, 23, 59), 'closed_by': actor,
                         'closing_expected': opening + cash_net, 'closing_actual': opening + cash_net,
                         'difference': ZERO, 'opening_note': MARKER, 'closing_note': MARKER})
        day_summary.append({'day': day.isoformat(), 'weekday': day.weekday(),
                            'target': target, 'revenue': float(day_revenue), 'tickets': len(planned)})

    summary = {'seed': SEED, 'start': START.isoformat(),
               'end': (START + timedelta(days=DAYS - 1)).isoformat(), 'days': DAYS,
               'source_sha256': digest, 'products': len(product_rows), 'tickets': len(sales),
               'sale_lines': len(items), 'payments': len(payments), 'purchases': len(purchases),
               'purchase_lines': len(purchase_items), 'returns': len(returns),
               'cash_sessions': len(sessions), 'cash_movements': len(cash_movements),
               'inventory_movements': len(movements),
               'gross_revenue': float(sum((Decimal(row['total']) for row in sales), ZERO)),
               'daily_min': min(row['revenue'] for row in day_summary),
               'daily_max': max(row['revenue'] for row in day_summary),
               'weekend_mean': round(sum(row['revenue'] for row in day_summary if row['weekday'] >= 5)
                                     / sum(row['weekday'] >= 5 for row in day_summary), 2),
               'weekday_mean': round(sum(row['revenue'] for row in day_summary if row['weekday'] < 5)
                                     / sum(row['weekday'] < 5 for row in day_summary), 2),
               'daily': day_summary,
               'methodology': {'ticket_count': 'stochastic stopping at owner-constrained daily target',
                               'basket_size': 'bootstrap of observed POS baskets',
                               'quantity': 'bootstrap of observed catalog-line quantities, capped at five',
                               'product_frequency': 'observed basket counts raised to 1.3 plus 0.08 smoothing prior; mild price-band tilt',
                               'opening_stock': 'min(source ledger, 1 + min(4, observed product baskets)); conservative unverified-stock hypothesis',
                               'pairs': 'weak conditional association only for original pairs in at least 3 baskets',
                               'hours': '90% empirical bootstrap, 10% uniform 08-22',
                               'weekend_uplift': 'owner statement; simulation hypothesis',
                               'returns': '0.9% of cash tickets; simulation estimate'}}
    if summary['weekend_mean'] <= summary['weekday_mean'] or any(value < 0 for value in stock.values()):
        raise RuntimeError('Weekend uplift or stock constraint failed')

    batches(db, User, users)
    batches(db, Supplier, supplier_rows)
    batches(db, Product, product_rows)
    batches(db, CashSession, sessions)
    batches(db, Purchase, purchases)
    batches(db, Sale, sales)
    batches(db, PurchaseItem, purchase_items)
    batches(db, SupplierPayment, supplier_payments)
    batches(db, SaleItem, items)
    batches(db, Payment, payments)
    batches(db, InventoryMovement, movements)
    batches(db, CashMovement, cash_movements)
    batches(db, SaleReturn, returns)
    batches(db, SaleReturnLine, return_lines)
    batches(db, SaleRefund, refunds)
    db.execute(text('INSERT INTO horizon_generation (seed, source_sha256, summary) VALUES (:seed,:digest,CAST(:summary AS jsonb))'),
               {'seed': SEED, 'digest': digest, 'summary': json.dumps(summary, ensure_ascii=False)})
    db.commit()
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not args.apply:
        raise SystemExit('Explicit --apply required for isolated Horizonte database')
    engine = create_engine(target_url())
    try:
        with Session(engine) as db:
            db.execute(text('CREATE TABLE IF NOT EXISTS horizon_generation (seed integer PRIMARY KEY, source_sha256 text NOT NULL, summary jsonb NOT NULL)'))
            db.commit()
            prior = db.execute(text('SELECT source_sha256,summary FROM horizon_generation WHERE seed=:seed'),
                               {'seed': SEED}).first()
            if prior:
                generated_tickets = db.scalar(select(func.count(Sale.id)).where(Sale.number.like(f'{PREFIX}%')))
                if generated_tickets != prior.summary['tickets']:
                    raise RuntimeError('Existing Horizonte simulation has an incomplete generated ticket set')
                print(json.dumps({'status': 'already_generated', **{k: prior.summary[k] for k in
                      ('products', 'tickets', 'days', 'gross_revenue', 'daily_min', 'daily_max')}}))
                return
            evidence, digest = source_data()
            summary = build(db, evidence, digest)
        print(json.dumps({'status': 'generated', **{k: summary[k] for k in
              ('products', 'tickets', 'days', 'gross_revenue', 'daily_min', 'daily_max')}}))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
