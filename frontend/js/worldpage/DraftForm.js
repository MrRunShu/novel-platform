import { computed, onMounted, ref } from "vue";
import { FormActs, useForm } from "../ui/index.js";
import { isEscape } from "./context.js";
import Fields from "./Fields.js";
import { PAGE } from "./labels.js";
import { draftProblem, trimDraft } from "./newForms.js";

// 新建时的填写卡：虚线绿框，放在东西将来的位置。想让 AI 起草就在右边说一句。
// spec 来自 newForms.js；save 是 (草稿) => Promise，抛错就留在这里写明原因。填到一半去看别的，字按 spec.keep 留着。
export default {
  components: { Fields, FormActs },
  props: { spec: { type: Object, required: true }, save: { type: Function, required: true } },
  emits: ["cancel"],
  setup(props, { emit }) {
    const { spec } = props;
    const root = ref(null);
    const { draft, form: now, save, cancel } = useForm(() => spec.keep, () => ({ fields: { ...spec.start } }), emit);
    const where = computed(() => (typeof spec.where === "function" ? spec.where(now.value.fields) : spec.where));
    const problem = computed(() => draftProblem(spec.fields, now.value.fields));
    const submit = () => !problem.value && save(({ fields }) => props.save(trimDraft(fields)));
    onMounted(() => {
      root.value.scrollIntoView({ block: "nearest" });
      root.value.querySelector("input")?.focus({ preventScroll: true });
    });
    return { root, draft, now, where, problem, submit, cancel, isEscape, PAGE };
  },
  template: `
    <div ref="root" class="wp-new" :class="{ 'wp-nar': spec.narrow }" role="group" :aria-label="spec.title" @keydown="isEscape($event) && !draft.busy && cancel()">
      <div class="wp-newh"><span class="wp-t">{{ spec.title }}</span><span class="wp-w" :title="where">{{ where }}</span></div>
      <Fields :fields="spec.fields" :now="now.fields" :busy="draft.busy" @enter="submit" />
      <FormActs :submit="spec.submit || PAGE.create" :busy-text="PAGE.creating" :busy="draft.busy" :error="draft.error" :need="problem" @submit="submit" @cancel="cancel" />
    </div>`,
};
