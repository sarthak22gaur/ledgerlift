import { describe, it, expect } from "vitest";
import { filterSchema } from "@/lib/schemas";

describe("filterSchema", () => {
  it("accepts empty object", () => {
    const result = filterSchema.safeParse({});
    expect(result.success).toBe(true);
  });

  it("accepts valid date strings", () => {
    const result = filterSchema.safeParse({
      startDate: "2025-01-01",
      endDate: "2025-12-31",
    });
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data.startDate).toBe("2025-01-01");
      expect(result.data.endDate).toBe("2025-12-31");
    }
  });

  it("accepts valid institution arrays", () => {
    const result = filterSchema.safeParse({
      institutions: ["chase", "capitalone"],
    });
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data.institutions).toEqual(["chase", "capitalone"]);
    }
  });

  it("accepts valid direction enum", () => {
    expect(filterSchema.safeParse({ direction: "debit" }).success).toBe(true);
    expect(filterSchema.safeParse({ direction: "credit" }).success).toBe(true);
  });

  it("rejects invalid direction", () => {
    const result = filterSchema.safeParse({ direction: "invalid" });
    expect(result.success).toBe(false);
  });

  it("coerces string amounts to numbers", () => {
    const result = filterSchema.safeParse({
      minAmount: "50",
      maxAmount: "1000",
    });
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data.minAmount).toBe(50);
      expect(result.data.maxAmount).toBe(1000);
    }
  });

  it("rejects negative amounts", () => {
    const result = filterSchema.safeParse({ minAmount: -10 });
    expect(result.success).toBe(false);
  });

  it("coerces boolean values", () => {
    const result = filterSchema.safeParse({
      uncategorizedOnly: true,
      transferCandidatesOnly: false,
    });
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data.uncategorizedOnly).toBe(true);
      expect(result.data.transferCandidatesOnly).toBe(false);
    }
  });
});
