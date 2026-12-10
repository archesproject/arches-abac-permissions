import type { CombinedDefinition } from "@/arches_abac_permissions/rule-types/combined/types";
import type { Rule } from "@/arches_abac_permissions/types";

const COMBINED_RULE_TYPE = "combined";
const ELASTICSEARCH_RULE_TYPE = "elasticsearch";

function isElasticsearchRule(rule: Rule): boolean {
    return rule.rule_type === ELASTICSEARCH_RULE_TYPE;
}

export function usesElasticsearchRule(
    rule: Rule,
    rulesById: Map<string, Rule>,
    seen: Set<string> = new Set(),
): boolean {
    if (isElasticsearchRule(rule)) {
        return true;
    }
    if (rule.rule_type !== COMBINED_RULE_TYPE || seen.has(rule.id)) {
        return false;
    }
    seen.add(rule.id);
    const { rule_ids = [], exclude_rule_ids = [] } =
        rule.definition as Partial<CombinedDefinition>;
    return [...rule_ids, ...exclude_rule_ids].some((partId) => {
        const part = rulesById.get(partId);
        return (
            part !== undefined && usesElasticsearchRule(part, rulesById, seen)
        );
    });
}

// An Elasticsearch rule beside a rule Elasticsearch can't use applies in
// neither search, so once one kind is chosen the other can't be.
export function cannotJoin(
    candidate: Rule,
    chosen: Rule[],
    rulesById: Map<string, Rule>,
): boolean {
    if (chosen.some((rule) => rule.id === candidate.id)) {
        return false;
    }
    const chosenUsesElasticsearch = chosen.some((rule) =>
        usesElasticsearchRule(rule, rulesById),
    );
    const chosenOutsideElasticsearch = chosen.some(
        (rule) => rule.in_es_search === false,
    );
    return (
        (chosenUsesElasticsearch && candidate.in_es_search === false) ||
        (chosenOutsideElasticsearch &&
            usesElasticsearchRule(candidate, rulesById))
    );
}
