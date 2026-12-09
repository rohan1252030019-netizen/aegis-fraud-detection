import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";
import { riskLevelToColor } from "./risk";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** Currencies rendered without an ISO symbol (Intl would throw or misformat). */
const CRYPTO_CURRENCIES: Record<string, { label: string; decimals: number }> = {
  XRP: { label: "XRP", decimals: 6 },
  BTC: { label: "BTC", decimals: 8 },
  ETH: { label: "ETH", decimals: 6 },
  SOL: { label: "SOL", decimals: 4 },
  USDT: { label: "USDT", decimals: 2 },
  USDC: { label: "USDC", decimals: 2 },
};

/** 1 XRP = 1,000,000 drops (XRPL base unit). */
export const DROPS_PER_XRP = 1_000_000;

export interface FormatAmountOptions {
  /** Fallback used when the amount is null/undefined/NaN. */
  fallback?: string;
  /** Maximum fraction digits for fiat. Defaults to 2. */
  maximumFractionDigits?: number;
}

function toNumber(amount: number | string | null | undefined): number | null {
  if (amount === null || amount === undefined || amount === "") return null;
  const num = typeof amount === "string" ? Number.parseFloat(amount) : amount;
  return Number.isFinite(num) ? num : null;
}

/**
 * Currency-aware amount formatter.
 *
 * - Fiat (`INR`, `USD`, `EUR`, …) uses `Intl.NumberFormat` with the correct locale.
 * - Crypto (`XRP`, `BTC`, `ETH`, …) is rendered as `XRP 12.5` rather than a
 *   currency symbol, because these are not ISO-4217 codes.
 * - `drops` is the XRPL base unit; it is rendered as raw drops with the XRP
 *   equivalent in parentheses only when `showDropsConversion` is requested.
 * - An unknown code never throws: it falls back to `<CODE> 1,234.56`.
 * - Missing data renders as an em dash, never as a zero amount.
 */
export function formatCurrency(
  amount: number | string | null | undefined,
  currency: string | null | undefined = "INR",
  options: FormatAmountOptions & { showDropsConversion?: boolean } = {}
): string {
  const { fallback = "—", maximumFractionDigits = 2, showDropsConversion = false } = options;
  const num = toNumber(amount);
  if (num === null) return fallback;

  const code = (currency || "INR").trim().toUpperCase();

  if (code === "DROPS") {
    const drops = Math.round(num).toLocaleString("en-US");
    if (!showDropsConversion) return `${drops} drops`;
    return `${drops} drops (${formatCurrency(num / DROPS_PER_XRP, "XRP")})`;
  }

  const crypto = CRYPTO_CURRENCIES[code];
  if (crypto) {
    const formatted = new Intl.NumberFormat("en-US", {
      minimumFractionDigits: 0,
      maximumFractionDigits: crypto.decimals,
    }).format(num);
    return `${crypto.label} ${formatted}`;
  }

  try {
    const locale = code === "INR" ? "en-IN" : "en-US";
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: code,
      maximumFractionDigits,
    }).format(num);
  } catch {
    // Unsupported / non-ISO code: keep the value and code visible, never throw.
    return `${code} ${new Intl.NumberFormat("en-US", {
      maximumFractionDigits,
    }).format(num)}`;
  }
}

/**
 * Convert XRPL drops to XRP. Returns null when the input is not numeric.
 */
export function dropsToXrp(drops: number | string | null | undefined): number | null {
  const num = toNumber(drops);
  return num === null ? null : num / DROPS_PER_XRP;
}

/** Truncate long identifiers (XRPL addresses, hashes) with a middle ellipsis. */
export function truncateMiddle(value: string | null | undefined, head = 8, tail = 6): string {
  if (!value) return "—";
  if (value.length <= head + tail + 1) return value;
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}

/** True when an identifier looks like an XRPL address / transaction hash. */
export function looksLikeXrpl(value: string | null | undefined): boolean {
  if (!value) return false;
  return /^r[1-9A-HJ-NP-Za-km-z]{24,34}$/.test(value) || /^[0-9A-Fa-f]{64}$/.test(value);
}

export { riskLevelToColor };
