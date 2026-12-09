import { describe, expect, it } from "vitest";
import { DROPS_PER_XRP, dropsToXrp, formatCurrency, looksLikeXrpl, truncateMiddle } from "@/lib/utils";

describe("formatCurrency", () => {
  it("renders a missing amount as an em dash, never zero", () => {
    expect(formatCurrency(undefined)).toBe("—");
    expect(formatCurrency(null)).toBe("—");
    expect(formatCurrency(Number.NaN)).toBe("—");
  });

  it("formats fiat with its own locale and symbol", () => {
    expect(formatCurrency(1234.5, "INR")).toContain("1,234.5");
    expect(formatCurrency(1234.5, "USD")).toContain("1,234.5");
  });

  it("renders crypto with a code, not a currency symbol", () => {
    expect(formatCurrency(12.5, "XRP")).toBe("XRP 12.5");
    expect(formatCurrency(0.5, "BTC")).toBe("BTC 0.5");
  });

  it("renders drops and optionally converts to XRP", () => {
    expect(formatCurrency(1500000, "DROPS")).toBe("1,500,000 drops");
    expect(formatCurrency(1500000, "DROPS", { showDropsConversion: true })).toContain("1.5");
  });

  it("never throws on an unknown currency code", () => {
    const rendered = formatCurrency(10, "ZZZ");
    expect(rendered).toContain("ZZZ");
    expect(rendered).toContain("10");
  });
});

describe("dropsToXrp", () => {
  it("converts using the XRPL base unit", () => {
    expect(dropsToXrp(DROPS_PER_XRP)).toBe(1);
    expect(dropsToXrp("2500000")).toBe(2.5);
    expect(dropsToXrp(null)).toBeNull();
  });
});

describe("truncateMiddle", () => {
  it("keeps short values intact and shortens long ones", () => {
    expect(truncateMiddle("short")).toBe("short");
    expect(truncateMiddle("ABCDEFGHIJKLMNOPQRSTUVWXYZ", 4, 4)).toBe("ABCD…WXYZ");
    expect(truncateMiddle(null)).toBe("—");
  });
});

describe("looksLikeXrpl", () => {
  it("detects classic addresses and 64-hex hashes", () => {
    expect(looksLikeXrpl("rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh")).toBe(true);
    expect(looksLikeXrpl("a".repeat(64))).toBe(true);
    expect(looksLikeXrpl("ACC_1025")).toBe(false);
    expect(looksLikeXrpl(undefined)).toBe(false);
  });
});
