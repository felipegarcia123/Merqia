"use client";

import { useState } from "react";
import { Toldo, TouchTabs } from "@/components/ui";
import { LatestTab } from "./_components/LatestTab";
import { MonthTab } from "./_components/MonthTab";
import { RangeTab } from "./_components/RangeTab";
import { SessionsTab } from "./_components/SessionsTab";
import { PatrimonyTab } from "./_components/PatrimonyTab";
import { AccountsTab } from "./_components/AccountsTab";
import { IntelligenceTab } from "./_components/IntelligenceTab";

type Tab = "intelligence" | "latest" | "sessions" | "month" | "range" | "patrimony" | "accounts";
const demo = process.env.NEXT_PUBLIC_DEMO_MODE_ENABLED === "true";
const originalLocal = process.env.NEXT_PUBLIC_ORIGINAL_LOCAL_ENABLED === "true";
const hasIntelligence = demo || originalLocal || process.env.NEXT_PUBLIC_MVP_SINGLE_STORE_ENABLED === "true";

export default function ReportsPage() {
  const [tab, setTab] = useState<Tab>(hasIntelligence ? "intelligence" : "latest");
  return (
    <main className="reports purchase" data-module="informes">
      <Toldo module="informes" />
      <div className="purchase__head">
        <div className="purchase__head-title"><h1>Informes</h1><p className="cash-open-since">Histórico y analítica por jornada</p></div>
      </div>
      <TouchTabs ariaLabel="Vista de informes" value={tab} onChange={id => setTab(id as Tab)}
        items={[
          ...(hasIntelligence ? [{ id: "intelligence", label: "Inteligencia", module: "informes" as const }] : []),
          { id: "latest", label: "Última jornada", module: "informes" },
          { id: "sessions", label: "Jornadas", module: "informes" },
          { id: "month", label: "Mes", module: "informes" },
          { id: "range", label: "Rango", module: "informes" },
          { id: "patrimony", label: "Patrimonio", module: "informes" },
          { id: "accounts", label: "Cuentas", module: "informes" },
        ]} />
      <div className="reports-body">
        {hasIntelligence && tab === "intelligence" && <IntelligenceTab />}
        {tab === "latest" && <LatestTab />}
        {tab === "sessions" && <SessionsTab />}
        {tab === "month" && <MonthTab />}
        {tab === "range" && <RangeTab />}
        {tab === "patrimony" && <PatrimonyTab />}
        {tab === "accounts" && <AccountsTab />}
      </div>
    </main>
  );
}
