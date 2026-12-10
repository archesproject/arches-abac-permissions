import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import CombinedRuleForm from "@/arches_abac_permissions/rule-types/combined/CombinedRuleForm/CombinedRuleForm.vue";

import type { VueWrapper } from "@vue/test-utils";
import type { Rule } from "@/arches_abac_permissions/types";

const api = vi.hoisted(() => ({ fetchRules: vi.fn() }));

vi.mock("@/arches_abac_permissions/api.ts", () => api);
vi.mock("openvue/usetoast", () => ({ useToast: () => ({ add: vi.fn() }) }));

const MultiSelectStub = {
    name: "MultiSelect",
    props: ["inputId", "modelValue", "options"],
    template: "<div />",
};

function rule(id: string, name: string, ruleType: string): Rule {
    return { id, name, rule_type: ruleType } as Rule;
}

async function mountForm(): Promise<VueWrapper> {
    api.fetchRules.mockResolvedValue([
        rule("lifecycle", "Active", "lifecycle_state"),
        rule("search", "Castles", "elasticsearch"),
    ]);
    const wrapper = mount(CombinedRuleForm, {
        props: { modelValue: {} },
        global: { stubs: { MultiSelect: MultiSelectStub, Select: true } },
    });
    await flushPromises();
    return wrapper;
}

function options(wrapper: VueWrapper, inputId: string): unknown {
    return wrapper
        .findAllComponents(MultiSelectStub)
        .find((select) => select.props("inputId") === inputId)
        ?.props("options");
}

describe("CombinedRuleForm", () => {
    it("offers every rule to include", async () => {
        const wrapper = await mountForm();
        expect(options(wrapper, "abac-combined-rules")).toEqual([
            { id: "lifecycle", label: "Active" },
            { id: "search", label: "Castles" },
        ]);
    });

    it("leaves Elasticsearch rules out of the exclusions", async () => {
        const wrapper = await mountForm();
        expect(options(wrapper, "abac-combined-exclude")).toEqual([
            { id: "lifecycle", label: "Active" },
        ]);
    });
});
