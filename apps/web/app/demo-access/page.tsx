"use client";

import { FormEvent, useState } from "react";
import "./demo-access.css";

export default function DemoAccessPage() {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const originalLocal = process.env.NEXT_PUBLIC_ORIGINAL_LOCAL_ENABLED === "true";

  async function enter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/demo-access", { method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }) });
      if (!response.ok) throw new Error(response.status === 401 ? "Código incorrecto." : "No fue posible abrir Compre Fácil.");
      window.location.replace("/");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "No fue posible abrir Compre Fácil.");
      setBusy(false);
    }
  }

  return <main className="demo-access">
    <section className="demo-access__card">
    <img src="/icons/icon-192.png" width="64" height="64" alt="" />
    <h1>Compre Fácil</h1>
    {originalLocal ? <p>Ejecuta <code>.\scripts\start-original-local.ps1</code> para abrir tu sesión local automáticamente.</p> : <>
    <p>Ingresa el código de acceso para abrir Compre Fácil.</p>
    <form onSubmit={enter}>
      <label htmlFor="demo-code">Código de acceso</label>
      <input id="demo-code" type="password" autoComplete="current-password" required value={code}
        onChange={event => setCode(event.target.value)} />
      <button type="submit" disabled={busy}>
        {busy ? "Abriendo…" : "Entrar"}
      </button>
    </form>
    {error && <p role="alert">{error}</p>}
    </>}
    </section>
  </main>;
}
