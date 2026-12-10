import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ElasticsearchRuleForm from "@/arches_abac_permissions/rule-types/elasticsearch/ElasticsearchRuleForm/ElasticsearchRuleForm.vue";

import type { VueWrapper } from "@vue/test-utils";
import type {
    ElasticsearchDefinition,
    SavedSearch,
} from "@/arches_abac_permissions/rule-types/elasticsearch/types";

const api = vi.hoisted(() => ({ fetchSavedSearches: vi.fn() }));
const toastAdd = vi.hoisted(() => vi.fn());
const confirmRequire = vi.hoisted(() => vi.fn());

vi.mock("@/arches_abac_permissions/rule-types/elasticsearch/api.ts", () => api);
vi.mock("openvue/usetoast", () => ({ useToast: () => ({ add: toastAdd }) }));
vi.mock("openvue/useconfirm", () => ({
    useConfirm: () => ({ require: confirmRequire }),
}));

const SelectStub = {
    name: "Select",
    props: ["modelValue", "options", "loading", "placeholder", "emptyMessage"],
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

const QUERY = "?term-filter=castle";
const SAVED: SavedSearch = { name: "Abbeys", url: "?term-filter=abbey" };

function mountForm(
    definition: Partial<ElasticsearchDefinition>,
    attachTo?: HTMLElement,
): VueWrapper {
    const wrapper = mount(ElasticsearchRuleForm, {
        attachTo,
        props: {
            modelValue: definition,
            "onUpdate:modelValue": (value: Partial<ElasticsearchDefinition>) =>
                wrapper.setProps({ modelValue: value }),
        },
        global: { stubs },
    });
    return wrapper;
}

function textarea(wrapper: VueWrapper): HTMLTextAreaElement {
    return wrapper.find("#abac-elasticsearch-query")
        .element as HTMLTextAreaElement;
}

function select(wrapper: VueWrapper): VueWrapper {
    return wrapper.findComponent(SelectStub);
}

function lastDefinition(wrapper: VueWrapper): Partial<ElasticsearchDefinition> {
    return wrapper.props("modelValue") as Partial<ElasticsearchDefinition>;
}

describe("ElasticsearchRuleForm", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        api.fetchSavedSearches.mockResolvedValue([SAVED]);
    });

    it("fills the search from a chosen saved search", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({}, document.body);
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", SAVED.url);
        await flushPromises();
        expect(textarea(wrapper).value).toBe("");
        expect(textarea(wrapper).disabled).toBe(true);
        expect(select(wrapper).props("modelValue")).toBe(SAVED.url);
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(lastDefinition(wrapper)).toEqual({ query_string: SAVED.url });
        expect(textarea(wrapper).value).toBe(SAVED.url);
        expect(select(wrapper).props("modelValue")).toBeNull();
        expect(document.activeElement).toBe(textarea(wrapper));
        wrapper.unmount();
    });

    it("asks before a saved search replaces the search", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({ query_string: QUERY });
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", SAVED.url);
        await flushPromises();
        expect(confirmRequire).toHaveBeenCalledOnce();
        expect(textarea(wrapper).value).toBe(QUERY);
        confirmRequire.mock.calls[0][0].accept();
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(textarea(wrapper).value).toBe(SAVED.url);
    });

    it("keeps the search when replacing it is cancelled", async () => {
        const wrapper = mountForm({ query_string: QUERY });
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", SAVED.url);
        await flushPromises();
        confirmRequire.mock.calls[0][0].reject();
        await flushPromises();
        expect(textarea(wrapper).value).toBe(QUERY);
        expect(lastDefinition(wrapper)).toEqual({ query_string: QUERY });
        expect(select(wrapper).props("modelValue")).toBeNull();
    });

    it("drops a copy when another rule is opened while it waits", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout"] });
        const wrapper = mountForm({});
        await flushPromises();
        select(wrapper).vm.$emit("update:modelValue", SAVED.url);
        await flushPromises();
        await wrapper.setProps({ modelValue: { query_string: QUERY } });
        await vi.advanceTimersByTimeAsync(1000);
        vi.useRealTimers();
        await flushPromises();
        expect(lastDefinition(wrapper)).toEqual({ query_string: QUERY });
        expect(textarea(wrapper).value).toBe(QUERY);
        expect(textarea(wrapper).disabled).toBe(false);
    });

    it("keeps a typed search in the rule", async () => {
        const wrapper = mountForm({});
        await flushPromises();
        await wrapper.find("#abac-elasticsearch-query").setValue(QUERY);
        expect(lastDefinition(wrapper)).toEqual({ query_string: QUERY });
    });
});
