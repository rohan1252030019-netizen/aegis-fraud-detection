import React from "react";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { RiskBadge } from "@/components/ui/RiskBadge";
import { SeverityBadge } from "@/components/ui/SeverityBadge";

describe("RiskBadge", () => {
  it("renders the tier label and an accessible name (not colour alone)", () => {
    render(<RiskBadge level="CRITICAL" />);
    const badge = screen.getByRole("status");
    expect(badge).toHaveAccessibleName(/critical/i);
    expect(badge.textContent).toMatch(/critical/i);
  });

  it("renders an explicit unknown state when the level is missing", () => {
    render(<RiskBadge level={undefined} />);
    expect(screen.getByRole("status").textContent).toMatch(/not reported|unknown/i);
  });
});

describe("SeverityBadge", () => {
  it("renders Medium for an alert severity of MEDIUM", () => {
    render(<SeverityBadge severity="MEDIUM" />);
    expect(screen.getByRole("status").textContent).toMatch(/medium/i);
  });

  it("does not imply low severity when absent", () => {
    render(<SeverityBadge severity={undefined} />);
    expect(screen.getByRole("status").textContent).toMatch(/not reported/i);
  });
});
