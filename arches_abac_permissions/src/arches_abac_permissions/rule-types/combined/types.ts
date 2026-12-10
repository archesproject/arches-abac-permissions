export type CombinedOperator = "and" | "or";

export interface CombinedDefinition {
    operator: CombinedOperator;
    rule_ids: string[];
    exclude_rule_ids: string[];
}

export interface RuleOption {
    id: string;
    label: string;
    disabled: boolean;
}
