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

function rule(
    id: string,
    name: string,
    ruleType: string,
    inEsSearch: boolean,
    definition: Rule["definition"] = {},
): Rule {
    return {
        id,
        name,
        rule_type: ruleType,
        in_es_search: inEsSearch,
        definition,
    } as Rule;
}

const RULES = [
    rule("lifecycle", "Active", "lifecycle_state", true),
    rule("set", "Castles set", "resource_set", false),
    rule("search", "Castles", "elasticsearch", true),
    rule("wrapper", "Wrapped search", "combined", true, {
        operator: "or",
        rule_ids: ["search"],
        exclude_rule_ids: [],
    }),
];

async function mountForm(ruleIds: string[] = []): Promise<VueWrapper> {
    api.fetchRules.mockResolvedValue(RULES);
    const wrapper = mount(CombinedRuleForm, {
        props: { modelValue: { rule_ids: ruleIds } },
        global: { stubs: { MultiSelect: MultiSelectStub, Select: true } },
    });
    await flushPromises();
    return wrapper;
}

function options(
    wrapper: VueWrapper,
    inputId: string,
): { id: string; disabled: boolean }[] {
    return wrapper
        .findAllComponents(MultiSelectStub)
        .find((select) => select.props("inputId") === inputId)
        ?.props("options");
}

function disabledIds(wrapper: VueWrapper, inputId: string): string[] {
    return options(wrapper, inputId)
        .filter((option) => option.disabled)
        .map((option) => option.id);
}

describe("CombinedRuleForm", () => {
    it("offers every rule to include", async () => {
        const wrapper = await mountForm();
        expect(options(wrapper, "abac-combined-rules")).toEqual([
            { id: "lifecycle", label: "Active", disabled: false },
            { id: "set", label: "Castles set", disabled: false },
            { id: "search", label: "Castles", disabled: false },
            { id: "wrapper", label: "Wrapped search", disabled: false },
        ]);
        expect(wrapper.text()).not.toContain("can only be combined");
    });

    it("leaves rules using Elasticsearch out of the exclusions", async () => {
        const wrapper = await mountForm();
        expect(
            options(wrapper, "abac-combined-exclude").map(
                (option) => option.id,
            ),
        ).toEqual(["lifecycle", "set"]);
    });

    it("blocks rules Elasticsearch can't use once an Elasticsearch rule is chosen", async () => {
        for (const chosen of ["search", "wrapper"]) {
            const wrapper = await mountForm([chosen]);
            expect(disabledIds(wrapper, "abac-combined-rules")).toEqual([
                "set",
            ]);
            expect(disabledIds(wrapper, "abac-combined-exclude")).toEqual([
                "set",
            ]);
            expect(wrapper.text()).toContain("can only be combined");
        }
    });

    it("blocks Elasticsearch rules once a rule Elasticsearch can't use is chosen", async () => {
        const wrapper = await mountForm(["set"]);
        expect(disabledIds(wrapper, "abac-combined-rules")).toEqual([
            "search",
            "wrapper",
        ]);
    });
});
