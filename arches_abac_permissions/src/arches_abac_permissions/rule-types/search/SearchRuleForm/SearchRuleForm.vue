<script setup lang="ts">
import {
    computed,
    nextTick,
    onBeforeUnmount,
    ref,
    toRaw,
    watch,
    watchEffect,
} from "vue";
import { useGettext } from "vue3-gettext";

import Select from "openvue/select";
import Textarea from "openvue/textarea";
import { useConfirm } from "openvue/useconfirm";
import { useToast } from "openvue/usetoast";

import {
    DEFAULT_ERROR_TOAST_LIFE,
    ERROR,
} from "@/arches_abac_permissions/constants.ts";
import { fetchSavedSearches } from "@/arches_abac_permissions/rule-types/search/api.ts";
import {
    isCompleteQuery,
    isObject,
} from "@/arches_abac_permissions/rule-types/search/query.ts";
import { getRuleQuery } from "@/arches_abac_permissions/rule-types/search/saved-search.ts";

import type {
    AdvancedSearchQuery,
    SavedSearch,
    SearchDefinition,
} from "@/arches_abac_permissions/rule-types/search/types";

const SAVED_SEARCH_HELP_ID = "abac-saved-search-help";
const QUERY_INPUT_ID = "abac-search-query";
const QUERY_HELP_ID = "abac-search-query-help";
const QUERY_ERROR_ID = "abac-search-query-error";
const COPY_DELAY_MS = 1000;

const definition = defineModel<Partial<SearchDefinition>>({
    required: true,
});

const { $gettext } = useGettext();
const toast = useToast();
const confirm = useConfirm();

const mySavedSearches = ref<SavedSearch[]>([]);
const sharedSavedSearches = ref<SavedSearch[]>([]);
const isLoadingSavedSearches = ref(true);
const savedSearchesError = ref(false);
const selectedSavedSearchId = ref<string | null>(null);
const queryText = ref("");
const queryError = ref("");
const isCopyingQuery = ref(false);
let emittedDefinition: Partial<SearchDefinition> | undefined;
// Bumped when the form moves to another rule, so a copy still waiting on its
// delay doesn't land in that rule.
let copyGeneration = 0;

const savedSearchGroups = computed(() =>
    [
        {
            label: $gettext("Your saved searches"),
            items: mySavedSearches.value.map((savedSearch) =>
                toOption(savedSearch, savedSearch.name),
            ),
        },
        {
            label: $gettext("Shared with you"),
            items: sharedSavedSearches.value.map((savedSearch) =>
                toOption(
                    savedSearch,
                    $gettext(
                        "%{name} (by %{username})",
                        {
                            name: savedSearch.name,
                            username: savedSearch.creator.username,
                        },
                        true,
                    ),
                ),
            ),
        },
    ].filter((group) => group.items.length > 0),
);

// A disabled Select shows its placeholder, never its empty message.
const savedSearchesPlaceholder = computed(() =>
    savedSearchesError.value
        ? $gettext("Saved searches couldn't be loaded")
        : $gettext("Select a saved search…"),
);

// The form is reused when another rule is selected, so reload the text
// whenever the definition is not one this form just emitted.
watch(
    () => definition.value,
    (current) => {
        if (toRaw(current) === emittedDefinition) {
            return;
        }
        cancelCopy();
        const query = current.advanced_search_query;
        queryText.value = query ? JSON.stringify(query, null, 2) : "";
        queryError.value = "";
    },
    { immediate: true },
);

watchEffect(loadSavedSearches);

onBeforeUnmount(cancelCopy);

async function loadSavedSearches(): Promise<void> {
    try {
        const { mine, shared } = await fetchSavedSearches();
        mySavedSearches.value = mine;
        sharedSavedSearches.value = shared;
    } catch (error) {
        savedSearchesError.value = true;
        toast.add({
            severity: ERROR,
            life: DEFAULT_ERROR_TOAST_LIFE,
            summary: $gettext("Unable to load saved searches"),
            detail: error instanceof Error ? error.message : undefined,
        });
    } finally {
        isLoadingSavedSearches.value = false;
    }
}

function toOption(
    savedSearch: SavedSearch,
    label: string,
): { id: string; label: string; disabled: boolean } {
    const isUsable = getRuleQuery(savedSearch) !== null;
    return {
        id: savedSearch.savedsearchid,
        label: isUsable
            ? label
            : $gettext("%{label}: can't be used for a rule", { label }, true),
        disabled: !isUsable,
    };
}

async function onSavedSearchChange(
    savedSearchId: string | null,
): Promise<void> {
    const savedSearch = [
        ...mySavedSearches.value,
        ...sharedSavedSearches.value,
    ].find((candidate) => candidate.savedsearchid === savedSearchId);
    const query = savedSearch ? getRuleQuery(savedSearch) : null;
    if (!query) {
        return;
    }
    selectedSavedSearchId.value = savedSearchId;
    if (!queryText.value.trim()) {
        await copySavedSearch(query);
        return;
    }
    confirm.require({
        header: $gettext("Replace the query?"),
        message: $gettext(
            "Copying this saved search replaces the query you have now.",
        ),
        icon: "fa fa-exclamation-triangle",
        acceptProps: { label: $gettext("Replace") },
        rejectProps: { label: $gettext("Cancel"), severity: "secondary" },
        accept: () => copySavedSearch(query),
        reject: clearUnusedSelection,
        onHide: clearUnusedSelection,
    });
}

function clearUnusedSelection(): void {
    if (!isCopyingQuery.value) {
        selectedSavedSearchId.value = null;
    }
}

function cancelCopy(): void {
    copyGeneration += 1;
    isCopyingQuery.value = false;
    selectedSavedSearchId.value = null;
}

async function copySavedSearch(query: AdvancedSearchQuery): Promise<void> {
    const generation = ++copyGeneration;
    queryText.value = "";
    isCopyingQuery.value = true;
    await new Promise((resolve) => setTimeout(resolve, COPY_DELAY_MS));
    if (generation !== copyGeneration) {
        return;
    }
    queryText.value = JSON.stringify(query, null, 2);
    queryError.value = "";
    emitDefinition({ advanced_search_query: query });
    selectedSavedSearchId.value = null;
    isCopyingQuery.value = false;
    await nextTick();
    document.getElementById(QUERY_INPUT_ID)?.focus();
}

function emitDefinition(value: Partial<SearchDefinition>): void {
    emittedDefinition = value;
    definition.value = value;
}

function onQueryInput(text: string | undefined): void {
    queryText.value = text ?? "";
    queryError.value = "";
    if (!queryText.value.trim()) {
        emitDefinition({});
        return;
    }
    let parsed: unknown;
    try {
        parsed = JSON.parse(queryText.value);
    } catch {
        parsed = undefined;
    }
    if (!isObject(parsed)) {
        queryError.value = $gettext(
            "Paste the query as JSON: one object with a graph_slug and clauses.",
        );
        emitDefinition({});
        return;
    }
    if (!isCompleteQuery(parsed)) {
        queryError.value = $gettext(
            "The query needs a graph_slug and at least one clause.",
        );
        emitDefinition({});
        return;
    }
    emitDefinition({ advanced_search_query: parsed });
}
</script>

<template>
    <div class="field search-rule-form">
        <label for="abac-saved-search">{{
            $gettext("Start from a saved search")
        }}</label>
        <Select
            input-id="abac-saved-search"
            option-group-label="label"
            option-group-children="items"
            option-label="label"
            option-value="id"
            option-disabled="disabled"
            :model-value="selectedSavedSearchId"
            :options="savedSearchGroups"
            :loading="isLoadingSavedSearches"
            :disabled="savedSearchesError"
            :filter="true"
            :placeholder="savedSearchesPlaceholder"
            :empty-message="$gettext('You have no saved searches')"
            :aria-describedby="SAVED_SEARCH_HELP_ID"
            @update:model-value="onSavedSearchChange"
        />
        <p
            :id="SAVED_SEARCH_HELP_ID"
            class="query-help"
        >
            {{
                $gettext(
                    "Lists your saved searches and those shared with you. Choosing one copies its query into the rule: the rule doesn't follow later changes to the search, and anyone who manages rules can see the query.",
                )
            }}
        </p>
    </div>
    <div class="field search-rule-form">
        <label :for="QUERY_INPUT_ID">{{
            $gettext("Advanced Search query")
        }}</label>
        <p
            :id="QUERY_HELP_ID"
            class="query-help"
        >
            {{
                $gettext(
                    "Or, in Advanced Search, build the search, open its Payload tab and paste the query here. The query is checked when you save.",
                )
            }}
        </p>
        <Textarea
            :id="QUERY_INPUT_ID"
            rows="12"
            spellcheck="false"
            :model-value="queryText"
            :disabled="isCopyingQuery"
            :placeholder="
                isCopyingQuery
                    ? $gettext('Copying the saved search…')
                    : undefined
            "
            :aria-busy="isCopyingQuery"
            :invalid="Boolean(queryError)"
            :aria-describedby="
                queryError
                    ? `${QUERY_HELP_ID} ${QUERY_ERROR_ID}`
                    : QUERY_HELP_ID
            "
            @update:model-value="onQueryInput"
        />
        <!-- Always present: screen readers miss a polite region that is added with its text. -->
        <p
            :id="QUERY_ERROR_ID"
            class="query-error"
            aria-live="polite"
        >
            {{ queryError }}
        </p>
        <p
            v-if="!queryError && definition.advanced_search_query?.graph_slug"
            class="query-help"
        >
            {{
                $gettext("Resource model: %{slug}", {
                    slug: definition.advanced_search_query.graph_slug,
                })
            }}
        </p>
    </div>
</template>

<style scoped>
.search-rule-form :deep(textarea) {
    inline-size: 100%;
    font-family: monospace;
    font-size: 1.15rem;
}

.search-rule-form .query-help {
    margin: 0;
    font-size: 1.15rem;
    color: var(--p-abac-text-secondary);
}

.search-rule-form .query-error {
    margin: 0;
    color: var(--p-abac-danger);
}
</style>
