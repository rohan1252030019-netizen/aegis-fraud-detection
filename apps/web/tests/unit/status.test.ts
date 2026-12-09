import { describe, expect, it } from "vitest";
import {
  auditChainStatus,
  formatDriftStatus,
  serviceStatus,
} from "@/lib/status";

describe("serviceStatus", () => {
  it("does not treat an absent status as healthy", () => {
    const status = serviceStatus(undefined);
    expect(status.tone).toBe("unknown");
    expect(status.label).toBe("not reported");
  });

  it("classifies known healthy and failing states", () => {
    expect(serviceStatus("OPERATIONAL").tone).toBe("ok");
    expect(serviceStatus("DEGRADED").tone).toBe("warn");
    expect(serviceStatus("UNHEALTHY").tone).toBe("bad");
  });
});

describe("auditChainStatus", () => {
  it("distinguishes VERIFIED, BROKEN, EMPTY and missing", () => {
    expect(auditChainStatus("VERIFIED").tone).toBe("ok");
    expect(auditChainStatus("VALID").tone).toBe("ok");
    expect(auditChainStatus("BROKEN").tone).toBe("bad");
    expect(auditChainStatus("EMPTY").tone).toBe("warn");
    expect(auditChainStatus(undefined).label).toBe("not reported");
  });
});

describe("formatDriftStatus", () => {
  it("reports NOT_REPORTED honestly", () => {
    expect(formatDriftStatus({ status: "NOT_REPORTED", alerts: [], features: {} } as any)).toBe(
      "not reported"
    );
  });

  it("includes the max PSI when reported", () => {
    expect(
      formatDriftStatus({ status: "DRIFT_DETECTED", max_psi: 0.42, alerts: [], features: {} } as any)
    ).toBe("DRIFT_DETECTED · max PSI 0.420");
  });
});
