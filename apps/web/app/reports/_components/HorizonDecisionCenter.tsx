"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { DEMO_PERIOD, type CenterProduct, type DecisionInsight, type EvidenceMetric, type InsightCenter, type TimeBucket } from "@/lib/insightCenter";
import { errorText } from "@/lib/format";

const START = DEMO_PERIOD.from;
const END = DEMO_PERIOD.to;
const money = new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 0 });
const number = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 1 });
const priorityLabel = { high: "Prioridad alta", medium: "Para revisar", low: "Exploratorio" } as const;
const originLabel = {
  simulation_derived: "Derivado de la simulación",
  simulator_seeded: "Patrón inducido por el simulador",
  assumed_inventory: "Depende de inventario supuesto",
  simulator_supplier_mapping: "Proveedor asignado por el simulador",
} as const;

function metricValue(item: EvidenceMetric) {
  const value = Number(item.value);
  if (item.unit === "COP") return money.format(value);
  if (item.unit === "%") return `${percent.format(value)} %`;
  if (item.unit === "×") return `${number.format(value)}×`;
  return `${number.format(value)} ${item.unit}`;
}

function Stat({ label, value, context }: { label: string; value: string; context?: string }) {
  return <div className="horizon-stat"><span>{label}</span><strong>{value}</strong>{context && <small>{context}</small>}</div>;
}

function InsightCard({ item, initialOpen = false }: { item: DecisionInsight; initialOpen?: boolean }) {
  return <details className={`horizon-insight horizon-insight--${item.priority}`} open={initialOpen}>
    <summary>
      <span className="horizon-insight__heading"><small>{priorityLabel[item.priority]} · {originLabel[item.provenance_kind]}</small><strong>{item.title}</strong><em>{item.summary}</em></span>
      <span className="horizon-insight__chevron" aria-hidden="true">⌄</span>
    </summary>
    <div className="horizon-insight__body">
      <div className="horizon-insight__metrics">{item.evidence.map(entry => <div key={entry.label}><small>{entry.label}</small><strong>{metricValue(entry)}</strong></div>)}</div>
      <p className="horizon-insight__action"><strong>Acción</strong>{item.recommendation}</p>
      {item.impact_cop !== null && <p><strong>{item.impact_label ?? "Importe calculado"}:</strong> {money.format(Number(item.impact_cop))}</p>}
      <dl className="horizon-insight__method">
        <div><dt>Período</dt><dd>{item.date_from} a {item.date_to}</dd></div>
        <div><dt>Muestra</dt><dd>{number.format(item.sample_size)} {item.sample_unit}</dd></div>
        <div><dt>Método</dt><dd>{item.methodology}</dd></div>
        <div><dt>Límite</dt><dd>{item.limitations}</dd></div>
        <div><dt>Procedencia</dt><dd>{item.provenance}</dd></div>
      </dl>
    </div>
  </details>;
}

function Bars({ rows, label, valueLabel, max, partial }: {
  rows: TimeBucket[]; label: (row: TimeBucket) => string; valueLabel: (row: TimeBucket) => string;
  max: number; partial?: (row: TimeBucket) => boolean;
}) {
  return <div className="horizon-bars">{rows.map(row => <div className="horizon-bars__row" key={row.label}>
    <span>{label(row)}{partial?.(row) && <small> · parcial</small>}</span>
    <div className="horizon-bars__track" role="img" aria-label={`${label(row)}: ${valueLabel(row)}`}><i style={{ width: `${max > 0 ? Math.max(2, Number(row.revenue) / max * 100) : 0}%` }} /></div>
    <strong>{valueLabel(row)}</strong>
  </div>)}</div>;
}

function ProductList({ items, mode }: { items: CenterProduct[]; mode: "revenue" | "profit" | "velocity" | "capital" }) {
  return <div className="horizon-products">{items.map(item => <div key={item.product_id} className="horizon-product">
    <div><strong>{item.name}</strong><small>{item.alias} · {item.category_code.replaceAll("_", " ")} · {number.format(item.baskets)} tickets{item.abc && ` · ABC ${item.abc}`}</small></div>
    <div className="horizon-product__value"><strong>{mode === "revenue" ? money.format(Number(item.revenue)) : mode === "profit" ? money.format(Number(item.gross_profit)) : mode === "velocity" ? `${item.days_of_cover ?? "—"} días` : money.format(Number(item.stock_capital))}</strong>
      <small>{mode === "revenue" || mode === "profit" ? `Ingresos ${money.format(Number(item.revenue))} · utilidad ${money.format(Number(item.gross_profit))} · margen ${item.margin_percent ?? "—"} %` : mode === "velocity" ? `${number.format(Number(item.closing_stock))} unidades en inventario` : `${number.format(Number(item.closing_stock))} unidades · cobertura ${item.days_of_cover ?? "sin ventas"}`}</small></div>
  </div>)}{items.length === 0 && <p className="horizon-muted">No hay productos con evidencia suficiente para esta vista.</p>}</div>;
}

export function HorizonDecisionCenter() {
  const [from, setFrom] = useState(START);
  const [to, setTo] = useState(END);
  const [category, setCategory] = useState("");
  const [data, setData] = useState<InsightCenter | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [productMode, setProductMode] = useState<"revenue" | "profit" | "velocity" | "capital">("revenue");

  async function load(dateFrom: string, dateTo: string, code: string) {
    setLoading(true); setError("");
    try { setData(await api.insightCenter(dateFrom, dateTo, code || undefined)); }
    catch (cause) { setError(errorText(cause, "No se pudo calcular Inteligencia")); }
    finally { setLoading(false); }
  }
  useEffect(() => { void load(START, END, ""); }, []);

  const summary = data?.summary;
  const top = data?.insights.slice(0, 3) ?? [];
  const more = data?.insights.slice(3) ?? [];
  const productRows = productMode === "revenue" ? data?.top_products : productMode === "profit" ? data?.top_profit_products : productMode === "velocity" ? data?.high_rotation : data?.low_rotation;
  const monthly = Object.values((data?.daily ?? []).reduce<Record<string, { label: string; tickets: number; revenue: number }>>((acc, row) => {
    const key = row.label.slice(0, 7);
    const month = acc[key] ?? { label: key, tickets: 0, revenue: 0 };
    month.tickets += row.tickets;
    month.revenue += Number(row.revenue);
    acc[key] = month;
    return acc;
  }, {}));
  const maxWeek = Math.max(0, ...(data?.weekly.map(row => Number(row.revenue)) ?? []));
  const maxCategory = Math.max(0, ...(data?.category_performance.map(row => Number(row.revenue)) ?? []));
  const peakHours = [...(data?.hourly ?? [])].sort((a, b) => b.tickets - a.tickets).slice(0, 5);
  const maxHour = Math.max(0, ...peakHours.map(row => row.tickets));

  return <div className="horizon-center" aria-busy={loading}>
    <header className="horizon-center__hero">
      <p className="horizon-eyebrow">MERQIA · DATOS DE DEMOSTRACIÓN</p>
      <h2>Centro de decisiones comerciales</h2>
      <p>Hallazgos calculados sobre transacciones sintéticas. Úsalos para explorar decisiones; no describen el rendimiento real del negocio original.</p>
    </header>

    <form className="horizon-filters" onSubmit={event => { event.preventDefault(); void load(from, to, category); }}>
      <label>Desde<input type="date" value={from} onChange={event => setFrom(event.target.value)} required /></label>
      <label>Hasta<input type="date" value={to} min={from} onChange={event => setTo(event.target.value)} required /></label>
      <label>Categoría<select value={category} onChange={event => setCategory(event.target.value)}>
        <option value="">Todas las categorías</option>
        {data?.available_categories.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}
      </select></label>
      <button type="submit" disabled={loading || !from || !to}>Aplicar filtros</button>
      <button type="button" className="horizon-filters__reset" onClick={() => { setFrom(START); setTo(END); setCategory(""); void load(START, END, ""); }}>60 días</button>
    </form>
    {error && <p className="horizon-error" role="alert">{error}</p>}
    {loading && !data && <p className="horizon-muted">Calculando indicadores…</p>}
    {data && summary && <>
      <p className="horizon-period">{data.date_from} a {data.date_to} · {data.category_code ? data.available_categories.find(item => item.code === data.category_code)?.name : "Todas las categorías"} · {number.format(summary.analyzed_products)} productos analizados</p>
      <section className="horizon-section" aria-labelledby="horizon-summary-title">
        <div className="horizon-section__title"><div><p className="horizon-eyebrow">PANORAMA</p><h3 id="horizon-summary-title">Resumen ejecutivo</h3></div><span>{number.format(summary.tickets)} tickets · {number.format(summary.active_days)} días con ventas del filtro</span></div>
        <div className="horizon-stats">
          <Stat label="Ventas netas" value={money.format(Number(summary.net_revenue))} context={`Brutas ${money.format(Number(summary.gross_revenue))} · devoluciones ${money.format(Number(summary.refunds))}`} />
          <Stat label="Utilidad bruta" value={money.format(Number(summary.gross_profit))} context={`Margen ${summary.gross_margin_percent ?? "—"} % · antes de gastos`} />
          <Stat label="Ticket promedio" value={summary.average_ticket === null ? "—" : money.format(Number(summary.average_ticket))} context={`Mediana ${summary.median_ticket === null ? "—" : money.format(Number(summary.median_ticket))}`} />
          <Stat label="Productos vendidos" value={number.format(summary.sold_products)} context={`${number.format(summary.eligible_products)} elegibles · ${number.format(summary.abc_counts.no_sales)} sin ventas netas`} />
        </div>
        <p className="horizon-executive">{top[0] ? <><strong>Primera acción:</strong> {top[0].title}. {top[0].recommendation}</> : "No hay oportunidades que superen los umbrales de evidencia del período."}</p>
      </section>

      <section className="horizon-section" aria-labelledby="horizon-opportunities-title">
        <div className="horizon-section__title"><div><p className="horizon-eyebrow">ACCIONES</p><h3 id="horizon-opportunities-title">Oportunidades prioritarias</h3></div><span>{data.insights.length} hallazgos con método y muestra</span></div>
        <div className="horizon-insight-list">{top.map((item, index) => <InsightCard key={item.id} item={item} initialOpen={index === 0} />)}</div>
        {top.length === 0 && <p className="horizon-muted">Este filtro no tiene muestra suficiente para recomendar una acción.</p>}
      </section>

      <div className="horizon-panels">
        <section className="horizon-panel" aria-labelledby="horizon-week-title"><div className="horizon-panel__head"><h3 id="horizon-week-title">Ventas por semana</h3><small>Ventas netas · COP</small></div>
          <Bars rows={data.weekly} label={row => row.label.slice(5)} valueLabel={row => money.format(Number(row.revenue))} max={maxWeek}
            partial={row => row.label < data.date_from || new Date(`${row.label}T12:00:00`).getTime() + 6 * 86_400_000 > new Date(`${data.date_to}T12:00:00`).getTime()} />
          <p className="horizon-muted">La pauta semanal y el aumento de fin de semana fueron introducidos por el simulador.</p>
        </section>
        <section className="horizon-panel" aria-labelledby="horizon-category-title"><div className="horizon-panel__head"><h3 id="horizon-category-title">Categorías</h3><small>Ingreso y utilidad bruta</small></div>
          <Bars rows={data.category_performance.map(row => ({ label: row.name, tickets: row.sold_products, revenue: row.revenue }))}
            label={row => row.label} valueLabel={row => money.format(Number(row.revenue))} max={maxCategory} />
          <div className="horizon-category-profit">{data.category_performance.map(item => <div key={item.code}><span>{item.name}</span><strong>Utilidad {money.format(Number(item.gross_profit))} · margen {item.margin_percent ?? "—"} %</strong></div>)}</div>
        </section>
      </div>

      <div className="horizon-panels">
        <section className="horizon-panel" aria-labelledby="horizon-time-title"><div className="horizon-panel__head"><h3 id="horizon-time-title">Ritmo comercial</h3><small>Horas con más tickets</small></div>
          <div className="horizon-bars">{peakHours.map(row => <div className="horizon-bars__row" key={row.label}><span>{row.label}</span><div className="horizon-bars__track" role="img" aria-label={`${row.label}: ${row.tickets} tickets`}><i style={{ width: `${maxHour ? row.tickets / maxHour * 100 : 0}%` }} /></div><strong>{number.format(row.tickets)} tickets</strong></div>)}</div>
          <div className="horizon-weekend"><div><small>Promedio entre semana</small><strong>{summary.weekday_daily_average === null ? "—" : money.format(Number(summary.weekday_daily_average))}</strong></div><div><small>Promedio fin de semana</small><strong>{summary.weekend_daily_average === null ? "—" : money.format(Number(summary.weekend_daily_average))}</strong></div></div>
          <p className="horizon-muted">Perfil horario remuestreado y variación de fin de semana fijada en la simulación.</p>
        </section>
        <section className="horizon-panel" aria-labelledby="horizon-concentration-title"><div className="horizon-panel__head"><h3 id="horizon-concentration-title">Surtido e inventario</h3><small>Todos los productos elegibles procesados</small></div>
          <div className="horizon-mini-stats"><Stat label="Top 10 de ingresos" value={summary.top_10_share === null ? "—" : `${percent.format(Number(summary.top_10_share) * 100)} %`} /><Stat label="Capital de baja rotación" value={money.format(Number(summary.low_rotation_capital))} /></div>
          <div className="horizon-abc">{(["A", "B", "C", "no_sales"] as const).map(key => <div key={key}><strong>{key === "no_sales" ? "Sin venta" : key}</strong><span>{number.format(summary.abc_counts[key])}</span></div>)}</div>
          <p className="horizon-muted">ABC usa ingreso neto acumulado: A hasta 80 %, B hasta 95 %, C el resto. Sin venta neta queda fuera de ABC. El capital depende de existencias iniciales supuestas.</p>
        </section>
      </div>

      <section className="horizon-panel" aria-labelledby="horizon-products-title"><div className="horizon-panel__head"><h3 id="horizon-products-title">Productos para revisar</h3><small>Ingresos, cobertura y capital</small></div>
        <div className="horizon-segments" role="group" aria-label="Vista de productos">
          <button type="button" aria-pressed={productMode === "revenue"} onClick={() => setProductMode("revenue")}>Más ingresos</button>
          <button type="button" aria-pressed={productMode === "profit"} onClick={() => setProductMode("profit")}>Más utilidad</button>
          <button type="button" aria-pressed={productMode === "velocity"} onClick={() => setProductMode("velocity")}>Alta rotación</button>
          <button type="button" aria-pressed={productMode === "capital"} onClick={() => setProductMode("capital")}>Capital retenido</button>
        </div>
        <ProductList items={productRows ?? []} mode={productMode} />
      </section>

      <div className="horizon-panels">
        <section className="horizon-panel" aria-labelledby="horizon-month-title"><div className="horizon-panel__head"><h3 id="horizon-month-title">Evolución mensual</h3><small>Ventas netas y tickets · COP</small></div>
          <div className="horizon-category-profit">{monthly.map(row => <div key={row.label}><span>{row.label}</span><strong>{money.format(row.revenue)} · {number.format(row.tickets)} tickets</strong></div>)}</div>
          <details className="horizon-limitations"><summary>Ver los {data.daily.length} días</summary><div className="horizon-category-profit">{data.daily.map(row => <div key={row.label}><span>{row.label}</span><strong>{money.format(Number(row.revenue))} · {number.format(row.tickets)} tickets</strong></div>)}</div></details>
        </section>
        <section className="horizon-panel" aria-labelledby="horizon-supplier-title"><div className="horizon-panel__head"><h3 id="horizon-supplier-title">Compras y proveedores</h3><small>Movimientos simulados</small></div>
          <div className="horizon-mini-stats"><Stat label="Compras recibidas" value={number.format(data.purchase_count)} /><Stat label="Importe de compras" value={money.format(Number(data.purchase_spend))} /></div>
          <p>{number.format(data.purchased_products)} productos comprados a {number.format(data.supplier_count)} proveedores asignados por la simulación.</p>
          <p className="horizon-muted">Productos con cotizaciones comparables: {number.format(data.supplier_comparable_quotes)}. Sin comparaciones de precio no se estima ahorro.</p>
        </section>
      </div>

      <div className="horizon-panels">
        <section className="horizon-panel" aria-labelledby="horizon-basket-title"><div className="horizon-panel__head"><h3 id="horizon-basket-title">Compras conjuntas</h3><small>Soporte · confianza · lift</small></div>
          {data.basket_pairs.length ? data.basket_pairs.slice(0, 3).map(pair => <div key={`${pair.first_product}:${pair.second_product}`} className="horizon-pair"><strong>{pair.first_product} + {pair.second_product}</strong><span>{pair.joint_tickets} tickets · {percent.format(Number(pair.support) * 100)} % soporte · {percent.format(Number(pair.confidence) * 100)} % confianza · {number.format(Number(pair.lift))}× lift</span></div>) : <p className="horizon-muted">Ningún par supera los umbrales de muestra, confianza y lift.</p>}
          <p className="horizon-muted">El generador introdujo una asociación condicional. Ningún par prueba causalidad o demanda real.</p>
        </section>
        <section className="horizon-panel" aria-labelledby="horizon-anomaly-title"><div className="horizon-panel__head"><h3 id="horizon-anomaly-title">Variaciones atípicas</h3><small>Mediana y MAD</small></div>
          <strong className="horizon-anomaly-count">{data.anomalies.length} días señalados</strong>
          {data.anomalies.map(item => <p key={item.day}>{item.day}: {money.format(Number(item.revenue))} frente a mediana {money.format(Number(item.peer_median))} · z robusto {number.format(Number(item.robust_z))}</p>)}
          <p className="horizon-muted">{data.anomaly_methodology}</p>
        </section>
      </div>

      {more.length > 0 && <section className="horizon-section" aria-labelledby="horizon-more-title"><div className="horizon-section__title"><div><p className="horizon-eyebrow">EVIDENCIA ADICIONAL</p><h3 id="horizon-more-title">Más hallazgos</h3></div></div><div className="horizon-insight-list">{more.map(item => <InsightCard key={item.id} item={item} />)}</div></section>}
      <details className="horizon-limitations"><summary>Procedencia y límites del análisis</summary><ul>{data.limitations.map(note => <li key={note}>{note}</li>)}</ul></details>
    </>}
  </div>;
}
