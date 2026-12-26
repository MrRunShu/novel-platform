import { computed, onMounted, ref } from "vue";
import { optionsOf } from "../labels/base.js";
import { FormActs, Segmented, useForm, useTask } from "../ui/index.js";
import { isEnter, isEscape, useWorld } from "./context.js";
import Fields from "./Fields.js";
import { FORM, NEW, PAGE } from "./labels.js";
import { draftProblem, trimDraft } from "./newForms.js";

// 新建时的填写卡：虚线绿框，放在东西将来的位置。自己写，或者写一句话让 AI 先填好各栏；AI 填完还要作者点「创建」才建。
// spec 来自 newForms.js；save 是 (草稿) => Promise，抛错就留在这里写明原因。填到一半去看别的，字按 spec.keep 留着。
export default {
  components: { Fields, FormActs, Segmented },
  props: { spec: { type: Object, required: true }, save: { type: Function, required: true } },
  emits: ["cancel"],
  setup(props, { emit }) {
    const { actions } = useWorld();
    const { spec } = props;
    const root = ref(null);
    const { draft, form: now, save, cancel } = useForm(() => spec.keep, () => ({ fields: { ...spec.start }, mode: "self", say: "", aided: false }), emit);
    const byAi = computed(() => now.value.mode === "ai");
    const { busy: drafting, error: aiError, run } = useTask();
    const where = computed(() => (typeof spec.where === "function" ? spec.where(now.value.fields) : spec.where));
    const problem = computed(() => (byAi.value ? (now.value.say.trim() ? "" : PAGE.missing(NEW.one.label)) : draftProblem(spec.fields, now.value.fields)));
    const busy = computed(() => draft.value.busy || !!drafting.value);
    const askAi = () =>
      run(async () => {
        const filled = await actions.draft({ type: spec.type, say: now.value.say.trim(), draft: { ...now.value.fields } });
        // 只收这张卡有的栏，多出来的不要
        for (const key of Object.keys(spec.start)) if (filled[key] != null) now.value.fields[key] = filled[key];
        Object.assign(now.value, { mode: "self", aided: true });
      });
    const submit = () => !problem.value && (byAi.value ? askAi() : save(({ fields }) => props.save(trimDraft(fields))));
    onMounted(() => {
      root.value.scrollIntoView({ block: "nearest" });
      root.value.querySelector("input")?.focus({ preventScroll: true });
    });
    return { root, draft, now, byAi, drafting, aiError, where, problem, busy, submit, cancel, isEnter, isEscape, MODES: optionsOf(FORM.modes), FORM, PAGE };
  },
  template: `
    <div ref="root" class="wp-new" :class="{ 'wp-nar': spec.narrow }" role="group" :aria-label="spec.title" @keydown="isEscape($event) && !busy && cancel()">
      <div class="wp-newh"><span class="wp-t">{{ spec.title }}</span><span class="wp-w" :title="where">{{ where }}</span><span class="ui-sp"></span>
        <Segmented v-model="now.mode" data-needs="draft" :options="MODES" :label="FORM.modeLabel" :title="FORM.modeTip" small /></div>
      <label v-if="byAi" class="fm-f"><span class="fm-lb">{{ FORM.say }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
        <input v-model="now.say" type="text" class="ui-in ui-in--work" :placeholder="spec.say" :disabled="busy" @keydown="isEnter($event) && submit()">
        <span class="fm-hint">{{ FORM.sayHint(spec.submit || PAGE.create) }}</span></label>
      <Fields v-else :class="{ 'wp-aid': now.aided }" :fields="spec.fields" :now="now.fields" :busy="busy" @enter="submit" />
      <FormActs :submit="byAi ? FORM.modes.ai : spec.submit || PAGE.create" :busy-text="byAi ? FORM.drafting : PAGE.creating" :look="byAi ? 'ai' : 'b1'"
                :busy="busy" :error="byAi ? aiError : draft.error" :need="problem" @submit="submit" @cancel="cancel"><span v-if="now.aided && !byAi" class="wp-aidr">{{ FORM.drafted }}</span></FormActs>
    </div>`,
};
