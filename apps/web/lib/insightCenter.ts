/** Period covered by the demo scenario (synthetic sales, 12 Oct – 10 Dec 2026). */
export const DEMO_PERIOD: { from: string; to: string } = { from: "2026-10-12", to: "2026-12-10" };

export type EvidenceMetric = { label: string; value: string; unit: string };
export type DecisionInsight = {
  id: string; category: "inventory" | "margin" | "supplier" | "basket" | "concentration" | "anomaly";
  priority: "high" | "medium" | "low"; title: string; summary: string;
  evidence: EvidenceMetric[]; date_from: string; date_to: string;
  sample_size: number; sample_unit: string; methodology: string;
  impact_cop: string | null; impact_label: string | null;
  recommendation: string; limitations: string; provenance: string;
  provenance_kind: "simulation_derived" | "simulator_seeded" | "assumed_inventory" | "simulator_supplier_mapping";
  simulator_influenced: boolean;
};
export type CenterProduct = {
  product_id: string; alias: string; name: string; category_code: string; supplier_name: string | null;
  revenue: string; gross_profit: string; margin_percent: string | null;
  net_units: string; baskets: number; closing_stock: string;
  days_of_cover: string | null; turnover: string | null; stock_capital: string;
  abc: "A" | "B" | "C" | null;
};
export type CenterCategory = {
  code: string; name: string; eligible_products: number; sold_products: number;
  revenue: string; gross_profit: string; margin_percent: string | null;
  stock_capital: string;
};
export type TimeBucket = { label: string; tickets: number; revenue: string };
export type BasketAssociation = {
  first_product: string; second_product: string; joint_tickets: number;
  first_tickets: number; second_tickets: number;
  support: string; confidence: string; lift: string; simulator_influenced: boolean;
};
export type InsightCenter = {
  source: "supermercado_horizonte"; synthetic: true;
  date_from: string; date_to: string; category_code: string | null;
  available_categories: CenterCategory[];
  summary: {
    tickets: number; sale_lines: number; active_days: number;
    eligible_products: number; analyzed_products: number; sold_products: number;
    gross_revenue: string; refunds: string; net_revenue: string;
    cost_of_goods: string; gross_profit: string; gross_margin_percent: string | null;
    average_ticket: string | null; median_ticket: string | null;
    top_10_share: string | null; stock_capital: string; low_rotation_capital: string;
    abc_counts: Record<"A" | "B" | "C" | "no_sales", number>;
    weekend_daily_average: string | null; weekday_daily_average: string | null;
  };
  insights: DecisionInsight[]; top_products: CenterProduct[]; top_profit_products: CenterProduct[];
  high_rotation: CenterProduct[]; low_rotation: CenterProduct[];
  category_performance: CenterCategory[]; basket_pairs: BasketAssociation[];
  daily: TimeBucket[]; hourly: TimeBucket[]; weekday: TimeBucket[];
  weekly: TimeBucket[];
  anomalies: { day: string; revenue: string; peer_median: string; robust_z: string; peer_days: number }[];
  anomaly_methodology: string; supplier_comparable_quotes: number;
  supplier_count: number; purchase_count: number; purchase_spend: string;
  purchased_products: number; limitations: string[];
};
