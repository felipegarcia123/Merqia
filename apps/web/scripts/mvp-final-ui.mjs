import { chromium } from '@playwright/test';
import { createHmac, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const origin = 'http://localhost:3001';
const env = readFileSync(resolve(import.meta.dirname, '../../../.env.original-local'), 'utf8');
const secret = env.split(/\r?\n/).find(line => line.startsWith('ORIGINAL_SESSION_SECRET='))?.split('=', 2)[1];
if (!secret || secret.length < 32) throw new Error('Sesión local no configurada');
const issued = Math.floor(Date.now() / 1000);
const nonce = randomBytes(24).toString('hex');
const payload = `local-start.${issued}.${nonce}`;
const ticket = `${issued}.${nonce}.${createHmac('sha256', secret).update(payload).digest('hex')}`;
const login = await fetch(`${origin}/api/local-session?ticket=${ticket}`, { redirect: 'manual' });
if (login.status !== 307) throw new Error(`Acceso local HTTP ${login.status}`);
const cookie = login.headers.get('set-cookie')?.split(';')[0].split('=');
if (!cookie || cookie.length !== 2) throw new Error('No se recibió sesión local');
const output = resolve(import.meta.dirname, '../../../demo/.runtime/mvp-ui');
mkdirSync(output, { recursive: true });
const browser = await chromium.launch({ headless: true,
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
const checks = [];
try {
  for (const [device, width, height] of [['mobile', 390, 844], ['desktop', 1440, 900]]) {
    const context = await browser.newContext({ viewport: { width, height },
      isMobile: device === 'mobile', hasTouch: device === 'mobile', serviceWorkers: 'block' });
    try {
      await context.addCookies([{ name: cookie[0], value: cookie[1], url: origin,
        httpOnly: true, sameSite: 'Strict' }]);
      const page = await context.newPage();
      for (const [name, path] of [['inicio', '/'], ['ventas', '/sales'], ['inventario', '/inventory'],
        ['compras', '/purchases'], ['caja', '/cash'], ['informes', '/reports'], ['ai', '/business-ai']]) {
        const response = await page.goto(`${origin}${path}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
        if (response?.status() !== 200) throw new Error(`${device}/${name}: HTTP ${response?.status()}`);
        await page.locator('main').waitFor({ timeout: 15000 });
        if (await page.getByLabel('Seleccionar negocio').count()) throw new Error(`${device}: selector presente`);
        if (await page.getByText('Supermercado Horizonte').count()) throw new Error(`${device}: marca antigua visible`);
        if (name === 'informes') await page.locator('.horizon-stats').waitFor({ timeout: 45000 });
        if (name === 'ai') await page.getByLabel('Escribe tu pregunta').waitFor({ timeout: 30000 });
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        if (overflow > 2) throw new Error(`${device}/${name}: ${overflow}px de desborde`);
        if (['inicio', 'ventas', 'informes', 'ai'].includes(name))
          await page.screenshot({ path: resolve(output, `${device}-${name}.png`) });
        checks.push(`${device}/${name}`);
        if (name === 'informes') {
          await page.getByRole('tab', { name: 'Jornadas' }).click();
          await page.locator('table tbody tr').first().waitFor({ timeout: 30000 });
          const rows = await page.locator('table tbody tr').count();
          if (rows !== 60) throw new Error(`${device}: ${rows} resúmenes en vez de 60`);
          const dates = await page.locator('table tbody tr td:first-child').allTextContents();
          if (new Set(dates).size !== 60) throw new Error(`${device}: fechas repetidas`);
          await page.screenshot({ path: resolve(output, `${device}-jornadas.png`) });
          checks.push(`${device}/jornadas:60`);
        }
      }
    } finally { await context.close(); }
  }
  console.log(JSON.stringify({ url: origin, checks, screenshots: output }));
} finally { await browser.close(); }
