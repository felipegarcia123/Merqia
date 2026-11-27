import { chromium, expect } from "@playwright/test";

const code = process.env.DEMO_USER_CODE;
const executablePath = process.env.BUSINESS_AI_TEST_BROWSER;
if (!code || !executablePath) throw new Error("Demo code and local browser are required");

const browser = await chromium.launch({ executablePath, headless: true,
  args: ["--disable-background-networking", "--disable-extensions", "--no-first-run"] });
try {
  const context = await browser.newContext({ locale: "es-CO" });
  const page = await context.newPage();
  let modelRoutes = 0;
  await page.goto("http://localhost:3001/business-ai", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Acceso experimental" })).toBeVisible();
  await page.getByLabel("Código de acceso").fill(code);
  await page.getByRole("button", { name: "Ingresar" }).click();
  await expect(page.getByRole("heading", { name: "Alertas y recordatorios" })).toBeVisible();
  await expect(page.getByText("Stock bajo: Café colombiano 500 g")).toBeVisible();
  await expect(page.getByText("Revisar el pedido de bebidas")).toBeVisible();
  const chatBridgeStatus = await page.evaluate(async () => {
    const response = await fetch("/api/business-ai/chat", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: "a" }) });
    return response.status;
  });
  if (chatBridgeStatus !== 400) throw new Error(`Chat bridge rejected the personal session: ${chatBridgeStatus}`);
  await page.route("**/api/business-ai/chat", route => { modelRoutes += 1; return route.abort(); });
  await page.getByLabel("Escribe tu pregunta").fill("¿Qué situaciones requieren mi atención?");
  await page.getByRole("button", { name: "Enviar pregunta" }).click();
  await expect(page.getByText("Situaciones pendientes:")).toBeVisible();
  if (modelRoutes !== 0) throw new Error("The demo unexpectedly reached the LLM chat route");
  console.log("demo_browser=pass personal_session=pass chat_bridge=pass alerts=pass reminders=pass model_calls=0");
} finally {
  await browser.close();
}
