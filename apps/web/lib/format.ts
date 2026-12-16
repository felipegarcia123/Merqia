/** Centralised formatting helpers (es-CO). Import these instead of creating Intl formatters per page. */

/** COP without decimals. Kept as an Intl instance so `money.format(n)` stays a drop-in for legacy pages. */
export const money = new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 0 });
export const preciseMoney = new Intl.NumberFormat("es-CO", { style: "currency", currency: "COP", maximumFractionDigits: 2 });
export const dateTime = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeStyle: "short", timeZone: "America/Bogota" });
export const dateTimeShort = new Intl.DateTimeFormat("es-CO", { dateStyle: "short", timeStyle: "short", timeZone: "America/Bogota" });
export const dateMedium = new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeZone: "America/Bogota" });
export const dateFull = new Intl.DateTimeFormat("es-CO", { dateStyle: "full", timeZone: "America/Bogota" });
export const time = new Intl.DateTimeFormat("es-CO", { hour: "numeric", minute: "2-digit", timeZone: "America/Bogota" });

/** Money from an untyped value (API decimals arrive as strings). */
export const formatMoney = (value: unknown) => money.format(Number(value));
/** Plain number with up to 2 decimals. */
export const formatNumber = (value: unknown) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 }).format(Number(value));
/** Ledger quantities: up to 3 decimals (products can be sold/counted in fractional units). */
export const formatQuantity = (value: unknown) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: 3 }).format(Number(value));
/** "+12" / "-3" — always shows the sign for a signed movement/delta. */
/** Percentages always in es-CO ("12,5 %", non-breaking space): at most `digits` decimals, optional "+" for variations. */
export function percent(value: unknown, digits = 1, withSign = false): string {
  const number = Number(value);
  const text = new Intl.NumberFormat("es-CO", { maximumFractionDigits: digits }).format(number);
  return `${withSign && number > 0 ? "+" : ""}${text} %`;
}
export const signed = (value: number) => `${value > 0 ? "+" : ""}${new Intl.NumberFormat("es-CO", { maximumFractionDigits: 3 }).format(value)}`;

export const DEFAULT_ERROR = "Ocurrió un error";

/** User-facing message for a caught error. */
export function errorText(error: unknown, fallback: string = DEFAULT_ERROR): string {
  return error instanceof Error ? error.message : fallback;
}

/**
 * Money typed by a person in Colombia ("1.500", "$ 12.000", "1.500,50", "1500") → number, or null if it is not a
 * valid amount. A dot is a thousands separator when it groups exactly three digits ("1.500" = 1500); otherwise it is
 * a decimal point, so values prefilled from the API ("1500.00") keep working. A comma is always the decimal mark.
 * Needed because `<input type="number">` reads "1.500" as 1,5.
 */
export function parseMoneyInput(text: string): number | null {
  const clean = text.replace(/[$\s ]/g, "");
  if (!clean) return null;
  let normalized: string;
  if (clean.includes(",")) normalized = clean.replace(/\./g, "").replace(",", ".");
  else if (/^\d{1,3}(\.\d{3})+$/.test(clean)) normalized = clean.replace(/\./g, "");
  else normalized = clean;
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}
