import type { DecisionInsight, EvidenceMetric } from "@/lib/insightCenter";

export type AgentReply = {
  answer: string;
  tools_used: string[];
  periods: { date_from: string; date_to: string; timezone: string }[];
  limitations: string[];
  usage: { model_calls: number; input_tokens: number; output_tokens: number; total_tokens: number };
  duration_ms: number;
  scenario?: string | null;
  model_mode?: "local" | "local_fallback" | "gpt-5.4-mini" | null;
  indicators?: EvidenceMetric[];
  insights?: DecisionInsight[];
  suggested_questions?: string[];
};

export const TOOL_LABELS: Record<string, string> = {
  get_sales_summary: "Ventas",
  get_profit_summary: "Rentabilidad",
  get_top_products: "Productos más vendidos",
  get_low_stock_products: "Stock bajo",
  get_inventory_summary: "Inventario",
  get_supplier_commitments: "Obligaciones con proveedores",
  get_purchase_agenda: "Agenda de compras",
  get_daily_commercial_report: "Informe diario",
  get_commercial_intelligence: "Inteligencia comercial",
  get_decision_insights: "Insight Engine",
  get_synthetic_aggregate_insights: "Agregados sintéticos",
  get_horizon_local_diagnosis: "Diagnóstico local",
};

export function bogotaToday(now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Bogota", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(now);
}

export function suggestedQuestions(horizon = false) {
  if (horizon) return [
    { title: "Diagnóstico", question: "¿Cuál es el diagnóstico comercial de estos 60 días?" },
    { title: "Concentración", question: "¿Qué productos concentran las ventas?" },
    { title: "Categoría Super", question: "¿Cómo se comporta la rentabilidad de Super?" },
    { title: "Inventario", question: "¿Qué capital está en baja rotación?" },
    { title: "Proveedores", question: "¿Hay ahorros demostrables con proveedores?" },
  ];
  return [
    { title: "Mi negocio", question: "¿Cómo va mi negocio este mes?" },
    { title: "Más vendidos", question: "¿Cuáles son mis productos más vendidos este mes?" },
    { title: "Reposición", question: "¿Qué productos debería reponer?" },
    { title: "Recomendaciones", question: "¿Qué recomendaciones me darías para mejorar mi negocio este mes?" },
    { title: "Atención", question: "¿Qué situaciones requieren mi atención?" },
  ];
}

export function isAgentReply(value: unknown): value is AgentReply {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  const usage = item.usage as Record<string, unknown> | undefined;
  const indicators = item.indicators;
  const insights = item.insights;
  const suggested = item.suggested_questions;
  return typeof item.answer === "string" && item.answer.length <= 6000
    && Array.isArray(item.tools_used) && item.tools_used.length <= 8
    && item.tools_used.every(v => typeof v === "string" && v in TOOL_LABELS)
    && Array.isArray(item.periods) && item.periods.length <= 8 && item.periods.every(v => {
      if (!v || typeof v !== "object") return false;
      const p = v as Record<string, unknown>;
      return typeof p.date_from === "string" && /^\d{4}-\d{2}-\d{2}$/.test(p.date_from)
        && typeof p.date_to === "string" && /^\d{4}-\d{2}-\d{2}$/.test(p.date_to)
        && p.timezone === "America/Bogota";
    })
    && Array.isArray(item.limitations) && item.limitations.length <= 20
    && item.limitations.every(v => typeof v === "string" && v.length <= 500)
    && !!usage && ["model_calls", "input_tokens", "output_tokens", "total_tokens"].every(k =>
      Number.isSafeInteger(usage[k]) && (usage[k] as number) >= 0)
    && (item.scenario === undefined || item.scenario === null || typeof item.scenario === "string")
    && (item.model_mode === undefined || item.model_mode === null || ["local", "local_fallback", "gpt-5.4-mini"].includes(String(item.model_mode)))
    && (indicators === undefined || (Array.isArray(indicators) && indicators.length <= 8
      && indicators.every(v => v && typeof v.label === "string" && typeof v.value === "string" && typeof v.unit === "string")))
    && (insights === undefined || (Array.isArray(insights) && insights.length <= 3
      && insights.every(v => v && typeof v.id === "string" && typeof v.title === "string"
        && typeof v.recommendation === "string" && typeof v.limitations === "string"
        && typeof v.sample_size === "number" && Array.isArray(v.evidence))))
    && (suggested === undefined || (Array.isArray(suggested) && suggested.length <= 5
      && suggested.every(v => typeof v === "string" && v.length <= 160)))
    && typeof item.duration_ms === "number" && Number.isFinite(item.duration_ms) && item.duration_ms >= 0;
}
