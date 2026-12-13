"use client";

import { useEffect, useState } from "react";

type Scenario = "original" | "horizonte";

export function ScenarioSelector() {
  const [scenario, setScenario] = useState<Scenario>("original");
  const [switching, setSwitching] = useState(false);
  useEffect(() => {
    fetch("/api/scenario", { cache: "no-store" }).then(response => response.ok ? response.json() : null)
      .then(value => { if (value?.scenario === "horizonte") setScenario("horizonte"); }).catch(() => {});
  }, []);

  async function change(next: Scenario) {
    if (next === scenario) return;
    setSwitching(true);
    try {
      const response = await fetch("/api/scenario", { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scenario: next }) });
      if (!response.ok) throw new Error("No se pudo cambiar el escenario");
      sessionStorage.removeItem("pos.sales.ui.v1");
      window.location.assign("/");
    } catch {
      setSwitching(false);
      alert("No se pudo cambiar el escenario. Intenta de nuevo.");
    }
  }

  return <label className={`ui-scenario ui-scenario--${scenario}`}>
    <span className="ui-scenario__caption">Negocio</span>
    <select aria-label="Seleccionar negocio" value={scenario} disabled={switching}
      onChange={event => void change(event.target.value as Scenario)}>
      <option value="original">Comprefácil · Original</option>
      <option value="horizonte">Horizonte · Simulado</option>
    </select>
  </label>;
}
