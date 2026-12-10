import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import RuleList from "@/arches_abac_permissions/plugins/RulePermissions/components/RuleList/RuleList.vue";

import type { Rule } from "@/arches_abac_permissions/types";

vi.mock("vue3-gettext", () => ({
    useGettext: () => ({
        $gettext: (text: string, values: Record<string, string> = {}) =>
            text.replace(/%\{(\w+)\}/g, (_match, key: string) => values[key]),
    }),
}));

function rule(overrides: Partial<Rule>): Rule {
    return {
        id: "rule-1",
        name: "Castles",
        description: "",
        active: true,
        rule_type: "lifecycle_state",
        definition: {},
        group_permissions: [],
        index_sql: null,
        in_es_search: true,
        problem: null,
        ...overrides,
    };
}

function mountList(rules: Rule[]) {
    return mount(RuleList, {
        props: { rules, groups: [], ruleTypes: [], selectedId: null },
        global: { stubs: { Button: true, InputText: true } },
    });
}

describe("RuleList", () => {
    it("gives screen readers the reason a rule grants nothing", () => {
        const wrapper = mountList([
            rule({ problem: "The search no longer runs." }),
        ]);
        expect(wrapper.find("[role='note']").attributes("aria-label")).toBe(
            "Grants nothing: The search no longer runs.",
        );
    });

    it("gives screen readers the reason a rule isn't in Elasticsearch", () => {
        const wrapper = mountList([rule({ in_es_search: false })]);
        expect(
            wrapper.find("[role='note']").attributes("aria-label"),
        ).toContain(
            "Not in Elasticsearch: Elasticsearch search doesn't use this rule",
        );
    });

    it("shows neither badge for a rule search uses", () => {
        const wrapper = mountList([rule({})]);
        expect(wrapper.find("[role='note']").exists()).toBe(false);
    });
});
