import { AxiosError, AxiosHeaders, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import { describe, expect, it } from "vitest";
import { formatApiDetail, getErrorMessage } from "@/lib/api";

function axiosErrorWithDetail(detail: unknown, status = 422): AxiosError {
  const config = { headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
  const response = {
    data: { detail },
    status,
    statusText: "Unprocessable Entity",
    headers: {},
    config,
  } as unknown as AxiosResponse;
  return new AxiosError("Request failed", "ERR_BAD_REQUEST", config, undefined, response);
}

describe("formatApiDetail", () => {
  it("passes string details through", () => {
    expect(formatApiDetail("ML scoring service is offline.")).toBe("ML scoring service is offline.");
  });

  it("flattens FastAPI validation arrays into one message", () => {
    const detail = [
      { type: "missing", loc: ["body", "record", "amount"], msg: "Field required" },
      { type: "float_parsing", loc: ["body", "record", "age"], msg: "Input should be a valid number" },
    ];
    expect(formatApiDetail(detail)).toBe(
      "record.amount: Field required; record.age: Input should be a valid number"
    );
  });

  it("summarises the ML batch schema object", () => {
    const detail = {
      message: "Missing required columns for 'paysim'.",
      missing_columns: ["step", "amount"],
      unknown_columns: ["foo"],
      expected_schema: { required_columns: ["step", "type", "amount"] },
    };
    expect(formatApiDetail(detail)).toBe(
      "Missing required columns for 'paysim'. (missing: step, amount; unknown: foo; expected: step, type, amount)"
    );
  });

  it("falls back to JSON for unstructured objects and null for empty details", () => {
    expect(formatApiDetail({ code: "SCHEMA_MISMATCH" })).toBe('{"code":"SCHEMA_MISMATCH"}');
    expect(formatApiDetail(null)).toBeNull();
    expect(formatApiDetail(undefined)).toBeNull();
    expect(formatApiDetail({})).toBeNull();
  });
});

describe("getErrorMessage", () => {
  it("always returns a string for string, array, and object details", () => {
    const cases: unknown[] = [
      "Plain detail",
      [{ loc: ["body", "dataset"], msg: "Input should be 'baf' or 'paysim'" }],
      { message: "Schema validation failed.", missing_columns: ["amount"] },
    ];
    for (const detail of cases) {
      const message = getErrorMessage(axiosErrorWithDetail(detail));
      expect(typeof message).toBe("string");
      expect(message.length).toBeGreaterThan(0);
    }
  });

  it("uses the axios message when no detail is present", () => {
    expect(getErrorMessage(axiosErrorWithDetail(undefined))).toBe("Request failed");
  });

  it("handles plain Error values", () => {
    expect(getErrorMessage(new Error("boom"))).toBe("boom");
  });
});
