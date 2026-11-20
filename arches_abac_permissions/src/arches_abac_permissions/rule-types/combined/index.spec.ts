import { describe, expect, it } from "vitest";

import combined from "@/arches_abac_permissions/rule-types/combined/index.ts";

describe("combined rule type", () => {
    it("needs an operator and at least one rule", () => {
        expect(combined.isComplete({})).toBe(false);
        expect(combined.isComplete({ operator: "or", rule_ids: [] })).toBe(
            false,
        );
        expect(
            combined.isComplete({ operator: "or", exclude_rule_ids: ["a"] }),
        ).toBe(false);
        expect(combined.isComplete({ rule_ids: ["a"] })).toBe(false);
        expect(combined.isComplete({ operator: "and", rule_ids: ["a"] })).toBe(
            true,
        );
    });
});
