<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, toRaw, watch, watchEffect } from "vue";
import { useGettext } from "vue3-gettext";

import Select from "openvue/select";
import Textarea from "openvue/textarea";
import { useConfirm } from "openvue/useconfirm";
import { useToast } from "openvue/usetoast";

import {
    DEFAULT_ERROR_TOAST_LIFE,
    ERROR,
} from "@/arches_abac_permissions/constants.ts";
import { fetchSavedSearches } from "@/arches_abac_permissions/rule-types/elasticsearch/api.ts";

import type {
    ElasticsearchDefinition,
    SavedSearch,
} from "@/arches_abac_permissions/rule-types/elasticsearch/types";

const QUERY_INPUT_ID = "abac-elasticsearch-query";
const COPY_DELAY_MS = 1000;

const definition = defineModel<Partial<ElasticsearchDefinition>>({
    required: true,
});

const { $gettext } = useGettext();
const toast = useToast();
const confirm = useConfirm();

const savedSearches = ref<SavedSearch[]>([]);
const isLoading = ref(true);
const selectedSavedSearchUrl = ref<string | null>(null);
const queryText = ref("");
const isCopyingQuery = ref(false);
let emittedDefinition: Partial<ElasticsearchDefinition> | undefined;
// Bumped when the form moves to another rule, so a copy still waiting on its
// delay doesn't land in that rule.
let copyGeneration = 0;

// The form is reused when another rule is selected, so reload the text
// whenever the definition is not one this form just emitted.
watch(
    () => definition.value,
    (current) => {
        if (toRaw(current) === emittedDefinition) {
            return;
        }
        cancelCopy();
        queryText.value = current.query_string ?? "";
    },
    { immediate: true },
);

watchEffect(loadSavedSearches);

onBeforeUnmount(cancelCopy);

async function loadSavedSearches(): Promise<void> {
    try {
        savedSearches.value = await fetchSavedSearches();
    } catch (error) {
        toast.add({
            severity: ERROR,
            life: DEFAULT_ERROR_TOAST_LIFE,
            summary: $gettext("Unable to load saved searches"),
            detail: error instanceof Error ? error.message : undefined,
        });
    } finally {
        isLoading.value = false;
    }
}

async function onSavedSearchChange(
    savedSearchUrl: string | null,
): Promise<void> {
    if (!savedSearchUrl) {
        return;
    }
    selectedSavedSearchUrl.value = savedSearchUrl;
    if (!queryText.value.trim()) {
        await copySavedSearch(savedSearchUrl);
        return;
    }
    confirm.require({
        header: $gettext("Replace the search?"),
        message: $gettext(
            "Copying this saved search replaces the search you have now.",
        ),
        icon: "fa fa-exclamation-triangle",
        acceptProps: { label: $gettext("Replace") },
        rejectProps: { label: $gettext("Cancel"), severity: "secondary" },
        accept: () => copySavedSearch(savedSearchUrl),
        reject: clearUnusedSelection,
        onHide: clearUnusedSelection,
    });
}

function clearUnusedSelection(): void {
    if (!isCopyingQuery.value) {
        selectedSavedSearchUrl.value = null;
    }
}

function cancelCopy(): void {
    copyGeneration += 1;
    isCopyingQuery.value = false;
    selectedSavedSearchUrl.value = null;
}

async function copySavedSearch(savedSearchUrl: string): Promise<void> {
    const generation = ++copyGeneration;
    queryText.value = "";
    isCopyingQuery.value = true;
    await new Promise((resolve) => setTimeout(resolve, COPY_DELAY_MS));
    if (generation !== copyGeneration) {
        return;
    }
    queryText.value = savedSearchUrl;
    emitDefinition({ query_string: savedSearchUrl });
    selectedSavedSearchUrl.value = null;
    isCopyingQuery.value = false;
    await nextTick();
    document.getElementById(QUERY_INPUT_ID)?.focus();
}

function emitDefinition(value: Partial<ElasticsearchDefinition>): void {
    emittedDefinition = value;
    definition.value = value;
}

function onQueryInput(text: string | undefined): void {
    queryText.value = text ?? "";
    emitDefinition({ query_string: queryText.value });
}
</script>

<template>
    <div class="field">
        <label for="abac-elasticsearch-saved-search">{{
            $gettext("Saved Search")
        }}</label>
        <Select
            input-id="abac-elasticsearch-saved-search"
            option-label="name"
            option-value="url"
            :model-value="selectedSavedSearchUrl"
            :options="savedSearches"
            :loading="isLoading"
            :placeholder="$gettext('Copy a saved search…')"
            :empty-message="$gettext('There are no saved searches')"
            @update:model-value="onSavedSearchChange"
        />
    </div>
    <div class="field">
        <label :for="QUERY_INPUT_ID">{{ $gettext("Search") }}</label>
        <Textarea
            :id="QUERY_INPUT_ID"
            rows="3"
            :auto-resize="true"
            :model-value="queryText"
            :disabled="isCopyingQuery"
            :placeholder="
                isCopyingQuery
                    ? $gettext('Copying the saved search…')
                    : $gettext(
                          'Paste the address of a search from the search page…',
                      )
            "
            :aria-busy="isCopyingQuery"
            @update:model-value="onQueryInput"
        />
        <small>{{
            $gettext(
                "Uses the search's filters. Paging and sorting are ignored. A saved search is copied, so later changes to it don't change the rule.",
            )
        }}</small>
    </div>
</template>
