import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SearchRuleForm from "@/arches_abac_permissions/rule-types/search/SearchRuleForm/SearchRuleForm.vue";

import type { VueWrapper } from "@vue/test-utils";
import type {
    AdvancedSearchQuery,
    SavedSearch,
    SearchDefinition,
} from "@/arches_abac_permissions/rule-types/search/types";

const api = vi.hoisted(() => ({ fetchSavedSearches: vi.fn() }));
const toastAdd = vi.hoisted(() => vi.fn());
const confirmRequire = vi.hoisted(() => vi.fn());

vi.mock("@/arches_abac_permissions/rule-types/search/api.ts", () => api);
vi.mock("openvue/usetoast", () => ({ useToast: () => ({ add: toastAdd }) }));
vi.mock("openvue/useconfirm", () => ({
    useConfirm: () => ({ require: confirmRequire }),
}));

// The shared setup's $gettext returns the msgid as is; this one fills in
// %{...} and HTML-escapes the values unless asked not to, as vue3-gettext does.
vi.mock("vue3-gettext", () => ({
    useGettext: () => ({
        $gettext: (
            text: string,
            values: Record<string, string> = {},
            disableHtmlEscaping = false,
        ) =>
            text.replace(/%\{(\w+)\}/g, (_match, key: string) =>
                disableHtmlEscaping
                    ? values[key]
                    : values[key].replace(/&/g, "&amp;").replace(/</g, "&lt;"),
            ),
    }),
}));

const SelectStub = {
    name: "Select",
    props: [
        "modelValue",
        "options",
        "loading",
        "disabled",
        "placeholder",
        "emptyMessage",
    ],
    emits: ["update:modelValue"],
    template: "<div class='select-stub' />",
};

const stubs = {
    Select: SelectStub,
    Textarea: {
        props: ["modelValue"],
        emits: ["update:modelValue"],
        template:
            "<textarea :value='modelValue' @input=\"$emit('update:modelValue', $event.target.value)\" />",
    },
};

const QUERY: AdvancedSearchQuery = {
    graph_slug: "monument",
    scope: "RESOURCE",
    logic: "AND",
    clauses: [{ type: "LITERAL" }],
    groups: [],
};

function savedSearch(
    id: string,
    name: string,
    username: string,
    advancedQuery: AdvancedSearchQuery | null,
): SavedSearch {
    return {
        savedsearchid: id,
        name,
        description: "",
        creator: { id: 1, username },
        query_definition: {
            terms: advancedQuery ? [] : [{ id: "free-text" }],
            queries: advancedQuery ? { advancedQuery } : {},
            graphSlugs: ["monument"],
            mapFilter: null,
        },
    };
}

const CASTLES = savedSearch("own-1", "Castles", "admin", QUERY);
const FREE_TEXT = savedSearch("own-2", "Free text", "admin", null);
const SHARED = savedSearch("shared-1", "Abbeys", "colleague", {
    ...QUERY,
    graph_slug: "abbey",
});

function mountForm(
    definition: Partial<SearchDefinition>,
    attachTo?: HTMLElement,
): VueWrapper {
    const wrapper = mount(SearchRuleForm, {
        attachTo,
        props: {
            modelValue: definition,
            "onUpdate:modelValue": (value: Partial<SearchDefinition>) =>
                wrapper.setProps({ modelValue: value }),
        },
        global: { stubs },
    });
    return wrapper;
}

function textarea(wrapper: VueWrapper): HTMLTextAreaElement {
    return wrapper.find("#abac-search-query").element as HTMLTextAreaElement;
}

function select(wrapper: VueWrapper): VueWrapper {
    return wrapper.findComponent(SelectStub);
}

function lastDefinition(wrapper: VueWrapper): Partial<SearchDefinition> {
    return wrapper.props("modelValue") as Partial<SearchDefinition>;
}

describe("SearchRuleForm", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        api.fetchSavedSearches.mockResolvedValue({
            mine: [CASTLES, FREE_TEXT],
            shared: [SHARED],
        });
    });

    it("lists own and shared saved searches, disabling unusable ones", async () => {
        const wrapper = mountForm({});
        await flushPromises();
        expect(select(wrapper).props("options")).toEqual([
            {
                label: "Your saved searches",
                items: [
                    { id: "own-1", label: "Castles", disabled: false },
                    {
                        id: "own-2",
                        label: "Free text: can't be used for a rule",
                        disabled: true,
                    },
                ],
            },
            {
                label: "Shared with you",
                items: [
                    {
                        id: "shared-1",
                        label: "Abbeys (by colleague)",
                        disabled: false,
                    },
                ],
            },
        ]);
    });

    it("shows saved search names without HTML escaping", async () => {
        api.fetchSavedSearches.mockResolvedValue({
            mine: [savedSearch("own-3", "A & B", "admin", null)],
            shared: [savedSearch("shared-2", "C & D", "colleague", QUERY)],
        });
        const wrapper = mountForm({});
        await flushPromises();
        const labels = (
            select(wrapper).props("options") as { items: { label: string }[] }[]
        ).flatMap((group) => group.items.map((item) => item.label));
        expect(labels).toEqual([
            "A & B: can't be used for a rule",
            "C & D (by colleague)",
        ]);
    });

    it("fills the query from a chosen saved search", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({}, document.body);
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", "shared-1");
        await flushPromises();
        expect(textarea(wrapper).value).toBe("");
        expect(textarea(wrapper).disabled).toBe(true);
        expect(select(wrapper).props("modelValue")).toBe("shared-1");
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(lastDefinition(wrapper)).toEqual({
            advanced_search_query:
                SHARED.query_definition.queries.advancedQuery,
        });
        expect(JSON.parse(textarea(wrapper).value).graph_slug).toBe("abbey");
        expect(select(wrapper).props("modelValue")).toBeNull();
        expect(document.activeElement).toBe(textarea(wrapper));
        wrapper.unmount();
    });

    it("reports saved searches that fail to load", async () => {
        api.fetchSavedSearches.mockRejectedValue(new Error("offline"));
        const wrapper = mountForm({});
        await flushPromises();
        expect(toastAdd).toHaveBeenCalledWith(
            expect.objectContaining({
                summary: "Unable to load saved searches",
                detail: "offline",
            }),
        );
        // Disabled, the Select shows its placeholder, not its empty message.
        expect(select(wrapper).props("disabled")).toBe(true);
        expect(select(wrapper).props("placeholder")).toBe(
            "Saved searches couldn't be loaded",
        );
    });

    it("asks before a saved search replaces the query", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({ advanced_search_query: QUERY });
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", "shared-1");
        await flushPromises();
        expect(confirmRequire).toHaveBeenCalledOnce();
        expect(JSON.parse(textarea(wrapper).value)).toEqual(QUERY);
        confirmRequire.mock.calls[0][0].accept();
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(JSON.parse(textarea(wrapper).value).graph_slug).toBe("abbey");
    });

    it("keeps the query when replacing it is cancelled", async () => {
        const wrapper = mountForm({ advanced_search_query: QUERY });
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", "shared-1");
        await flushPromises();
        confirmRequire.mock.calls[0][0].reject();
        await flushPromises();
        expect(JSON.parse(textarea(wrapper).value)).toEqual(QUERY);
        expect(lastDefinition(wrapper)).toEqual({
            advanced_search_query: QUERY,
        });
        expect(select(wrapper).props("modelValue")).toBeNull();
    });

    it("drops a copy when another rule is opened while it waits", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({});
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", "shared-1");
        await flushPromises();
        await wrapper.setProps({
            modelValue: { advanced_search_query: QUERY },
        });
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(lastDefinition(wrapper)).toEqual({
            advanced_search_query: QUERY,
        });
        expect(JSON.parse(textarea(wrapper).value)).toEqual(QUERY);
        expect(textarea(wrapper).disabled).toBe(false);
    });

    it("shows a saved query as formatted JSON", () => {
        const wrapper = mountForm({ advanced_search_query: QUERY });
        expect(JSON.parse(textarea(wrapper).value)).toEqual(QUERY);
        expect(wrapper.text()).toContain("Resource model: monument");
    });

    it("stores a pasted query", async () => {
        const wrapper = mountForm({});
        await wrapper
            .find("#abac-search-query")
            .setValue(JSON.stringify(QUERY));
        expect(lastDefinition(wrapper)).toEqual({
            advanced_search_query: QUERY,
        });
        expect(wrapper.find("#abac-search-query-error").text()).toBe("");
    });

    it("reports text that isn't a JSON object and keeps it", async () => {
        for (const text of ["{ not json", "[1, 2]"]) {
            const wrapper = mountForm({ advanced_search_query: QUERY });
            await wrapper.find("#abac-search-query").setValue(text);
            expect(lastDefinition(wrapper)).toEqual({});
            expect(wrapper.find("#abac-search-query-error").text()).toContain(
                "Paste the query as JSON",
            );
            expect(textarea(wrapper).value).toBe(text);
        }
    });

    it("explains a query with no clauses", async () => {
        const wrapper = mountForm({});
        await wrapper
            .find("#abac-search-query")
            .setValue(
                '{"graph_slug": "monument", "clauses": [], "groups": []}',
            );
        expect(lastDefinition(wrapper)).toEqual({});
        expect(wrapper.find("#abac-search-query-error").text()).toContain(
            "at least one clause",
        );
    });

    it("clears the definition when the text is emptied", async () => {
        const wrapper = mountForm({ advanced_search_query: QUERY });
        await wrapper.find("#abac-search-query").setValue("  ");
        expect(lastDefinition(wrapper)).toEqual({});
        expect(wrapper.find("#abac-search-query-error").text()).toBe("");
    });

    it("reloads the text when another rule is selected", async () => {
        const wrapper = mountForm({});
        await wrapper.find("#abac-search-query").setValue("{ not json");
        const other = { ...QUERY, graph_slug: "place" };
        await wrapper.setProps({
            modelValue: { advanced_search_query: other },
        });
        expect(JSON.parse(textarea(wrapper).value)).toEqual(other);
        expect(wrapper.find("#abac-search-query-error").text()).toBe("");
    });
});
