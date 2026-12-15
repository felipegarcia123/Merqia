"use client";

import { useEffect, useState } from "react";
import { useOperationalSession } from "@/components/OperationalSessionProvider";
import { ILLUSTRATIONS } from "@/components/illustrations";
import { InlineMessage, MODULE_ORDER, ModuleCard, StatusBadge, TouchButton, type ModuleId } from "@/components/ui";
import { api } from "@/lib/api";
import { cx } from "@/lib/cx";
import { publishSalesContexts, saleLabel } from "@/lib/workContexts";
import { formatMoney, formatNumber, money, percent } from "@/lib/format";
import { DEMO_PERIOD, type DecisionInsight, type EvidenceMetric } from "@/lib/insightCenter";
import Link from "next/link";
import { ArrowUpRight, Lightbulb, Sparkles } from "lucide-react";

type Counts = { sales?: number; purchases?: number };

/** "1,1 días", "31,3 %", "$ 375.720": evidence values arrive as plain decimals from the API. */
function evidenceText(metric: EvidenceMetric): string {
  if (metric.unit === "COP") return `${metric.label} ${money.format(Number(metric.value))}`;
  if (metric.unit === "%") return `${metric.label} ${percent(metric.value)}`;
  return `${metric.label} ${formatNumber(metric.value)} ${metric.unit}`;
}

/**
 * Operational Home: "what do I need to do now?". Pure navigation — six modules, no KPIs.
 * Secondary reads (open sales, draft purchases) only decorate the cards; if they fail, Home keeps working.
 */
export default function HomePage() {
  const { summary, loading, error, refresh } = useOperationalSession();
  const [counts, setCounts] = useState<Counts>({});
  const [decision, setDecision] = useState<DecisionInsight | null>(null);

  // The top recommendation of the decision center ("Cada venta, una decisión"). Optional: if it fails, Home is unchanged.
  useEffect(() => {
    let alive = true;
    api.insightCenter(DEMO_PERIOD.from, DEMO_PERIOD.to)
      .then(center => { if (alive) setDecision(center.insights.find(item => item.priority === "high") ?? center.insights[0] ?? null); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    let alive = true;
    void Promise.allSettled([api.openSales(), api.purchases("DRAFT")]).then(([sales, purchases]) => {
      if (!alive) return;
      if (sales.status === "fulfilled") publishSalesContexts(sales.value.map((sale, index) => ({ id: sale.id, label: saleLabel(index), sub: formatMoney(sale.total), module: "ventas" as const }))); // Home never has an "active" tab to report
      setCounts({
        sales: sales.status === "fulfilled" ? sales.value.length : undefined,
        purchases: purchases.status === "fulfilled" ? purchases.value.length : undefined,
      });
    });
    return () => { alive = false; };
  }, []);

  /** The single place Home shows the jornada state (the global bar omits it on Home). */
  const cajaStatus = loading ? <StatusBadge>Consultando…</StatusBadge>
    : error ? <StatusBadge tone="danger">Sin conexión</StatusBadge>
    : summary ? <StatusBadge tone="success">Abierta</StatusBadge>
    : <StatusBadge tone="warning">Cerrada</StatusBadge>;

  function card(id: ModuleId) {
    const Art = ILLUSTRATIONS[id];
    const common = { module: id, art: <Art />, className: cx("home__slot", `home__slot--${id}`), size: id === "ventas" ? ("feature" as const) : ("standard" as const) };
    if (id === "ventas") return <ModuleCard key={id} {...common} count={counts.sales} countLabel={counts.sales === 1 ? "abierta" : "abiertas"} />;
    if (id === "compras") return <ModuleCard key={id} {...common} count={counts.purchases} countLabel={counts.purchases === 1 ? "borrador" : "borradores"} />;
    if (id === "caja") return <ModuleCard key={id} {...common} meta={cajaStatus} cta={summary ? "Ver caja" : "Abrir caja"} />;
    return <ModuleCard key={id} {...common} />;
  }

  return (
    <main className="home">
      <div className="home__intro">
        <div>
          <p className="home__eyebrow">TU ESPACIO DE TRABAJO</p>
          <h1>Todo tu negocio, en un lugar.</h1>
          <p>Elige lo que necesitas hacer hoy.</p>
        </div>
        {decision && (
          <Link className="home__decision" href="/reports" title={`${decision.title}. ${decision.recommendation}`}>
            <span className="home__decision-icon"><Lightbulb size={24} aria-hidden="true" /></span>
            <span className="home__decision-text">
              <small>Decisión sugerida · datos de demostración</small>
              <strong>{decision.title}</strong>
              <span className="ui-num">
                {decision.evidence[0] ? evidenceText(decision.evidence[0]) : decision.recommendation}
                {decision.impact_cop && decision.impact_label ? ` · ${decision.impact_label} ${money.format(Number(decision.impact_cop))}` : ""}
              </span>
            </span>
            <ArrowUpRight size={18} aria-hidden="true" />
          </Link>
        )}
        <Link className="home__ai" href="/business-ai"><Sparkles size={20} aria-hidden="true" /> Merqia IA <ArrowUpRight size={18} aria-hidden="true" /></Link>
      </div>
      {error && (
        <InlineMessage tone="danger" title="Sin conexión con el servidor" actions={<TouchButton variant="secondary" onClick={() => void refresh()}>Reintentar</TouchButton>}>
          Puedes abrir los módulos, pero no registrar operaciones hasta que vuelva la conexión.
        </InlineMessage>
      )}
      <div className="home__grid">{MODULE_ORDER.map(card)}</div>
    </main>
  );
}
