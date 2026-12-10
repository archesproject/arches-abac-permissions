<script setup lang="ts">
import { computed, ref, watchEffect } from "vue";
import { useGettext } from "vue3-gettext";

import MultiSelect from "openvue/multiselect";
import Select from "openvue/select";
import { useToast } from "openvue/usetoast";

import { fetchRules } from "@/arches_abac_permissions/api.ts";
import {
    DEFAULT_ERROR_TOAST_LIFE,
    ERROR,
} from "@/arches_abac_permissions/constants.ts";
import {
    cannotJoin,
    usesElasticsearchRule,
} from "@/arches_abac_permissions/rule-types/combined/rule-combinations.ts";

import type {
    CombinedDefinition,
    CombinedOperator,
    RuleOption,
} from "@/arches_abac_permissions/rule-types/combined/types";
import type { Rule } from "@/arches_abac_permissions/types";

const DEFAULT_OPERATOR: CombinedOperator = "or";
const INPUT_ID = "abac-combined";
const RULE_COMBINATIONS_HELP_ID = "abac-combined-rule-combinations-help";

const { $gettext } = useGettext();
const toast = useToast();

const definition = defineModel<Partial<CombinedDefinition>>({
    required: true,
});
const rules = ref<Rule[]>([]);
const isLoading = ref(true);

const combination = computed(
    (): CombinedDefinition => ({
        operator: definition.value.operator ?? DEFAULT_OPERATOR,
        rule_ids: definition.value.rule_ids ?? [],
        exclude_rule_ids: definition.value.exclude_rule_ids ?? [],
    }),
);
const rulesById = computed(
    () => new Map(rules.value.map((rule) => [rule.id, rule])),
);
const chosenRules = computed((): Rule[] =>
    [...combination.value.rule_ids, ...combination.value.exclude_rule_ids]
        .map((ruleId) => rulesById.value.get(ruleId))
        .filter((rule): rule is Rule => rule !== undefined),
);
const ruleOptions = computed((): RuleOption[] => rules.value.map(toOption));
const excludeOptions = computed((): RuleOption[] =>
    rules.value
        .filter((rule) => !usesElasticsearchRule(rule, rulesById.value))
        .map(toOption),
);
const hasUnjoinableRules = computed(() =>
    ruleOptions.value.some((option) => option.disabled),
);
const operatorOptions = computed(
    (): { value: CombinedOperator; label: string }[] => [
        {
            value: "or",
            label: $gettext("Display resources that match any of the rules"),
        },
        {
            value: "and",
            label: $gettext("Display resources that only match every rule"),
        },
    ],
);

watchEffect(loadRules);

function toOption(rule: Rule): RuleOption {
    return {
        id: rule.id,
        label: rule.name,
        disabled: cannotJoin(rule, chosenRules.value, rulesById.value),
    };
}

function update(changes: Partial<CombinedDefinition>): void {
    definition.value = { ...combination.value, ...changes };
}

async function loadRules(): Promise<void> {
    try {
        rules.value = await fetchRules();
    } catch (error) {
        toast.add({
            severity: ERROR,
            life: DEFAULT_ERROR_TOAST_LIFE,
            summary: $gettext("Unable to load rules"),
            detail: error instanceof Error ? error.message : undefined,
        });
    } finally {
        isLoading.value = false;
    }
}
</script>

<template>
    <div class="combined-rule-form">
        <div class="field">
            <label :for="`${INPUT_ID}-operator`">{{ $gettext("Match") }}</label>
            <Select
                option-label="label"
                option-value="value"
                :input-id="`${INPUT_ID}-operator`"
                :model-value="combination.operator"
                :options="operatorOptions"
                @update:model-value="
                    (operator: CombinedOperator) => update({ operator })
                "
            />
        </div>
        <div class="field">
            <label :for="`${INPUT_ID}-rules`">{{ $gettext("Rules") }}</label>
            <MultiSelect
                display="chip"
                option-label="label"
                option-value="id"
                option-disabled="disabled"
                :input-id="`${INPUT_ID}-rules`"
                :model-value="combination.rule_ids"
                :options="ruleOptions"
                :loading="isLoading"
                :filter="true"
                :placeholder="$gettext('Select rules…')"
                :aria-describedby="
                    hasUnjoinableRules ? RULE_COMBINATIONS_HELP_ID : undefined
                "
                @update:model-value="
                    (ruleIds: string[] | null) =>
                        update({ rule_ids: ruleIds ?? [] })
                "
            />
            <small
                v-if="hasUnjoinableRules"
                :id="RULE_COMBINATIONS_HELP_ID"
            >
                {{
                    $gettext(
                        "Elasticsearch rules can only be combined with rules Elasticsearch can use, so some rules can't be chosen.",
                    )
                }}
            </small>
        </div>
        <div class="field">
            <label :for="`${INPUT_ID}-exclude`">{{
                $gettext("Except resources matched by")
            }}</label>
            <MultiSelect
                display="chip"
                option-label="label"
                option-value="id"
                option-disabled="disabled"
                :input-id="`${INPUT_ID}-exclude`"
                :model-value="combination.exclude_rule_ids"
                :options="excludeOptions"
                :loading="isLoading"
                :filter="true"
                :placeholder="$gettext('Optional')"
                @update:model-value="
                    (ruleIds: string[] | null) =>
                        update({ exclude_rule_ids: ruleIds ?? [] })
                "
            />
        </div>
    </div>
</template>

<style scoped>
.combined-rule-form {
    display: flex;
    flex-direction: column;
    gap: 1rem;
}
</style>
