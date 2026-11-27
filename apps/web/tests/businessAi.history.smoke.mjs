import { chromium, expect } from "@playwright/test";

const code = process.env.DEMO_USER_CODE;
const executablePath = process.env.BUSINESS_AI_TEST_BROWSER;
if (!code || !executablePath) throw new Error("Demo code and browser are required");

const browser = await chromium.launch({ executablePath, headless: true,
  args: ["--disable-background-networking", "--disable-extensions", "--no-first-run"] });
try {
  const context = await browser.newContext({ locale: "es-CO" });
  const page = await context.newPage();
  await page.goto("http://localhost:3001/business-ai", { waitUntil: "domcontentloaded" });
  await page.getByLabel("Código de acceso").fill(code);
  await page.getByRole("button", { name: "Ingresar" }).click();
  await expect(page.getByRole("heading", { name: "Alertas y recordatorios" })).toBeVisible();
  await expect(page.getByText("No tienes recordatorios pendientes.")).toBeVisible();
  const chatBridge = await page.evaluate(async () => {
    const response = await fetch("/api/business-ai/chat", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: "x" }) });
    const data = await response.json();
    return { status: response.status, error: data.error };
  });
  if (chatBridge.status !== 400 || !chatBridge.error.includes("3 a 600"))
    throw new Error(`Chat bridge failed local validation: ${chatBridge.status}`);

  const tomorrow = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Bogota",
    year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(Date.now() + 86400000));
  await page.getByLabel("¿Qué quieres recordar?").fill("Validación de la demo histórica");
  await page.getByLabel("Fecha y hora · Bogotá").fill(`${tomorrow}T09:00`);
  await page.getByRole("button", { name: "Revisar y crear" }).click();
  await page.getByRole("dialog", { name: "Crear recordatorio" })
    .getByRole("button", { name: "Crear recordatorio" }).click();
  const reminder = page.getByRole("listitem").filter({ hasText: "Validación de la demo histórica" });
  await expect(reminder).toBeVisible();
  await reminder.getByRole("button", { name: "Cancelar" }).click();
  await page.getByRole("dialog", { name: "Cancelar recordatorio" })
    .getByRole("button", { name: "Cancelar recordatorio" }).click();
  await expect(page.getByText("No tienes recordatorios pendientes.")).toBeVisible();
  console.log("history_browser=pass personal_access=pass reminder_create_cancel=pass chat_bridge=pass model_calls=0");
} finally {
  await browser.close();
}
