"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { CommercialIntelligence, CommercialProduct } from "@/lib/types";
import { errorText } from "@/lib/format";
import { ReportCard } from "./pieces";
import { HorizonDecisionCenter } from "./HorizonDecisionCenter";

const money = new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 0 });
const number = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 1 });
const originalLocal = process.env.NEXT_PUBLIC_ORIGINAL_LOCAL_ENABLED === "true";
const today = new Date();
const realTo = today.toISOString().slice(0, 10);
const realFrom = new Date(today.getTime() - 365 * 86_400_000).toISOString().slice(0, 10);
const initialFrom = originalLocal ? realFrom : "2026-06-14";
const initialTo = originalLocal ? realTo : "2026-12-10";

export function IntelligenceTab() {
  if (process.env.NEXT_PUBLIC_MVP_SINGLE_STORE_ENABLED === "true") return <HorizonDecisionCenter />;
  const [scenario, setScenario] = useState<"loading" | "original" | "horizonte">(originalLocal ? "loading" : "original");
  useEffect(() => {
    if (!originalLocal) return;
    fetch("/api/scenario", { cache: "no-store" }).then(response => response.ok ? response.json() : null)
      .then(value => setScenario(value?.scenario === "horizonte" ? "horizonte" : "original"))
      .catch(() => setScenario("original"));
  }, []);
  if (scenario === "loading") return <p className="chart-empty">Cargando inteligencia…</p>;
  return scenario === "horizonte" ? <HorizonDecisionCenter /> : <OriginalIntelligenceTab />;
}

function OriginalIntelligenceTab() {
  const [from, setFrom] = useState(initialFrom);
  const [to, setTo] = useState(initialTo);
  const [data, setData] = useState<CommercialIntelligence | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function load(dateFrom: string, dateTo: string) {
    setLoading(true); setError("");
    try { setData(await api.commercialIntelligence(dateFrom, dateTo)); }
    catch (cause) { setError(errorText(cause, "No se pudieron cargar los indicadores")); }
    finally { setLoading(false); }
  }
  useEffect(() => { void load(initialFrom, initialTo); }, []);

  const maxWeek = Math.max(1, ...(data?.trends.map(week => Number(week.revenue)) ?? []));
  return <div className="ui-stack intelligence">
    <p className={`intelligence-banner${!data?.synthetic ? " intelligence-banner--real" : ""}`}>{data?.synthetic ? <><strong>Supermercado Horizonte · Simulación</strong> · Las transacciones de estos 60 días son sintéticas. El catálogo procede de la copia original y no demuestra actividad real.</>
      : <><strong>Comprefácil · Negocio original</strong> · Indicadores calculados desde el historial registrado.</>}</p>
    <form className="reports-month-picker" onSubmit={event => { event.preventDefault(); void load(from, to); }}>
      <label>Desde <input type="date" value={from} onChange={event => setFrom(event.target.value)} /></label>
      <label>Hasta <input type="date" value={to} min={from} onChange={event => setTo(event.target.value)} /></label>
      <button className="intelligence-button" type="submit" disabled={loading || !from || !to}>Actualizar</button>
    </form>
    {error && <p role="alert" className="intelligence-error">{error}</p>}
    {loading && !data && <p className="chart-empty">Calculando indicadores…</p>}
    {data && <>
      <div className="intelligence-kpis">
        <Kpi label="Ventas netas" value={money.format(Number(data.net_sales))} />
        <Kpi label="Ventas" value={number.format(data.sales)} />
        <Kpi label="Utilidad bruta" value={data.gross_profit === null ? "No verificable" : money.format(Number(data.gross_profit))} />
        <Kpi label="Margen bruto" value={data.gross_margin_percent === null ? "No verificable" : `${data.gross_margin_percent}%`} />
        <Kpi label="Ticket promedio" value={money.format(Number(data.average_ticket))} />
        <Kpi label="Productos vendidos" value={number.format(data.sold_products)} />
        <Kpi label="Ticket mediano" value={data.ticket_median === null ? "—" : money.format(Number(data.ticket_median))} />
        <Kpi label="Ticket P10 / P90" value={data.ticket_p10 === null || data.ticket_p90 === null ? "—" : `${money.format(Number(data.ticket_p10))} / ${money.format(Number(data.ticket_p90))}`} />
      </div>
      {data.synthetic && <>
        <div className="intelligence-kpis">
          <Kpi label="Top 10 · ingresos" value={data.revenue_top_10_share === null ? "—" : `${number.format(Number(data.revenue_top_10_share) * 100)}%`} />
          <Kpi label="Capital de baja rotación" value={data.capital_low_rotation === null ? "—" : money.format(Number(data.capital_low_rotation))} />
          <Kpi label="Unidades por ticket · mediana" value={data.units_per_ticket_median ?? "—"} />
        </div>
        <ReportCard title="Rentabilidad por categoría">
          <div className="intelligence-table-wrap"><table className="intelligence-table"><thead><tr><th>Categoría</th><th>Ingresos netos</th><th>Utilidad bruta</th><th>Margen</th></tr></thead>
          <tbody>{data.categories.map(item => <tr key={item.code}><td>{item.code.replaceAll("_", " ")}</td><td>{money.format(Number(item.revenue))}</td><td>{money.format(Number(item.gross_profit))}</td><td>{item.gross_margin_percent === null ? "—" : `${item.gross_margin_percent}%`}</td></tr>)}</tbody></table></div>
          <p className="intelligence-help">Ventas y costo de líneas menos devoluciones. No incluye gastos operativos.</p>
        </ReportCard>
        <ReportCard title="Hallazgos y acciones con evidencia">
          <div className="intelligence-insights">{data.insights.map(item => <article key={item.title} className="intelligence-insight">
            <h3>{item.title}</h3><p><strong>Evidencia:</strong> {item.evidence}</p>
            <p><strong>Período:</strong> {item.period}</p><p><strong>Método:</strong> {item.methodology}</p>
            <p><strong>Impacto económico:</strong> {item.impact_cop === null ? "No estimable con estos datos" : money.format(Number(item.impact_cop))}</p>
            <p><strong>Acción:</strong> {item.recommendation}</p><p className="intelligence-help"><strong>Límite:</strong> {item.limitations}</p>
          </article>)}</div>
        </ReportCard>
      </>}
      <ReportCard title="Cobertura del historial">
        <div className="intelligence-evidence">
          <span><strong>{number.format(data.evidence.active_sales_days)}</strong> días con ventas registradas</span>
          <span><strong>{number.format(data.evidence.sales_without_full_cost)}</strong> ventas sin costo completo</span>
          <span><strong>{number.format(data.evidence.active_products_with_stock_ledger)}/{number.format(data.evidence.active_products)}</strong> productos activos con movimientos</span>
          <span><strong>{number.format(data.evidence.max_pair_support)}</strong> compras conjuntas del par más repetido</span>
        </div>
        <p className="intelligence-help">Ventas registradas: {data.evidence.first_sale ?? "—"} a {data.evidence.last_sale ?? "—"}. {data.synthetic ? "El período completo es simulado y no representa evidencia nueva del negocio original." : "La actividad histórica no representa ventas continuas."}</p>
        <ul className="intelligence-limitations">{data.evidence.limitations.map(note => <li key={note}>{note}</li>)}</ul>
      </ReportCard>
      <ReportCard title="Acciones sugeridas esta semana">
        <ol className="intelligence-actions">
          {data.replenish.slice(0, 2).map(item => <li key={item.product_id}>Reponer <strong>{item.name}</strong>: {number.format(item.suggested_units ?? 0)} unidades sugeridas para 21 días; cobertura actual de {item.days_of_cover ?? "—"} días.</li>)}
          {data.basket_pairs[0] && <li>Probar exhibición conjunta de <strong>{data.basket_pairs[0].first}</strong> y <strong>{data.basket_pairs[0].second}</strong>: aparecen en {number.format(data.basket_pairs[0].baskets)} compras; afinidad {data.basket_pairs[0].lift}×.</li>}
          {!data.replenish.length && !data.basket_pairs.length && <li>No hay recomendaciones automáticas respaldadas por actividad reciente y suficiente repetición de compras conjuntas.</li>}
        </ol>
      </ReportCard>
      <div className="intelligence-columns">
        <ReportCard title="Análisis ABC por ingresos">
          <p className="intelligence-help">A reúne aproximadamente el primer 80% de ingresos; B, el siguiente 15%; C, el resto.</p>
          <div className="intelligence-abc">{(["A", "B", "C"] as const).map(group => <span key={group}><b>{group}</b>{number.format(data.abc_counts[group])} productos</span>)}</div>
        </ReportCard>
        <ReportCard title="Ventas semanales">
          <div className="intelligence-trend">{data.trends.slice(-12).map(week => <div key={week.week_start}>
            <time>{week.week_start.slice(5)}</time><span className="intelligence-track"><i style={{ width: `${Math.max(2, Number(week.revenue) / maxWeek * 100)}%` }} /></span>
            <b>{money.format(Number(week.revenue))}</b>
          </div>)}</div>
        </ReportCard>
      </div>
      <div className="intelligence-columns">
        <ReportCard title="Productos que más ingresos generan">
          <p className="intelligence-help">La utilidad de cada producto usa el costo registrado en sus líneas; no incluye ventas manuales sin costo.</p>
          <ProductTable items={data.top_revenue} mode="top" />
        </ReportCard>
        <ReportCard title="Reposición recomendada">
          <p className="intelligence-help">Meta determinista: 21 días de demanda observada, respetando el mínimo de inventario.</p>
          <ProductTable items={data.replenish} mode="replenish" />
        </ReportCard>
      </div>
      <div className="intelligence-columns">
        <ReportCard title="Inventario de baja rotación">
          <p className="intelligence-help">Sin ventas o con más de 90 días de cobertura; ordenado por valor inmovilizado.</p>
          <ProductTable items={data.low_rotation} mode="slow" />
        </ReportCard>
        <ReportCard title="Productos para promocionar juntos">
          <p className="intelligence-help">Se requieren al menos {data.evidence.pair_min_support} compras conjuntas para sugerir un par. En este período hubo {data.evidence.multi_product_baskets} tickets con varios productos.</p>
          <ul className="intelligence-pairs">{data.basket_pairs.map(pair => <li key={`${pair.first}-${pair.second}`}><span><strong>{pair.first}</strong> + {pair.second}<small>Soporte {number.format(Number(pair.support) * 100)}% · confianza {number.format(Number(pair.confidence) * 100)}%</small></span><b>{pair.lift}× <small>{number.format(pair.baskets)} compras</small></b></li>)}</ul>
          {!data.basket_pairs.length && <p className="intelligence-help">Aún no hay pares con repetición suficiente.</p>}
        </ReportCard>
      </div>
      <p className="intelligence-footnote">La utilidad es bruta: ventas netas menos costo de los productos vendidos. La rotación compara unidades vendidas con inventario promedio registrado; las sugerencias no generan pedidos automáticamente.</p>
    </>}
  </div>;
}

function Kpi({ label, value }: { label: string; value: string }) {
  return <div><small>{label}</small><strong>{value}</strong></div>;
}

function ProductTable({ items, mode }: { items: CommercialProduct[]; mode: "top" | "replenish" | "slow" }) {
  return <div className="intelligence-table-wrap"><table className="intelligence-table">
    <thead><tr><th>Producto</th><th>{mode === "top" ? "Ingresos" : mode === "replenish" ? "Cobertura" : "Existencias"}</th>{mode === "top" && <th>Utilidad</th>}<th>{mode === "top" ? "ABC" : mode === "replenish" ? "Comprar" : "Rotación"}</th></tr></thead>
    <tbody>{items.map(item => <tr key={item.product_id}><td>{item.name}</td><td>{mode === "top" ? money.format(Number(item.revenue)) : mode === "replenish" ? `${item.days_of_cover ?? "—"} días` : number.format(Number(item.stock))}</td>{mode === "top" && <td>{money.format(Number(item.gross_profit))}</td>}<td>{mode === "top" ? item.abc : mode === "replenish" ? number.format(item.suggested_units ?? 0) : item.turnover == null ? "Sin ventas" : `${item.turnover}×`}</td></tr>)}</tbody>
  </table>{!items.length && <p className="intelligence-help">No hay datos para este período.</p>}</div>;
}
