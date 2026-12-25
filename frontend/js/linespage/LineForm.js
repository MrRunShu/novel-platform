import { computed, nextTick, onMounted, ref } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import { FormActs, useForm } from "../ui/index.js";
import { FORM } from "./labels.js";
import LineColors from "./LineColors.js";

// 新建、编辑一条线的填写框：名称、简介必填，重名只提醒。save({ name, intro, color }) => Promise，失败时字还在、原因写在下面。
// keep：没存的字记在哪，切走再回来还在。
export default {
  components: { FormActs, LineColors },
  props: {
    keep: { type: String, required: true },
    title: { type: String, required: true },
    line: { type: Object, default: () => ({ name: "", intro: "" }) },
    names: { type: Array, required: true }, // 别的线的名字
    withColor: Boolean,
    submitText: { type: String, required: true },
    busyText: { type: String, required: true },
    save: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const { draft, form, save, cancel, onKey } = useForm(() => props.keep, () => ({ name: props.line.name, intro: props.line.intro, color: "" }), emit);
    const first = ref(null);
    const missing = computed(() => COMMON.missing(!form.value.name.trim() && LINE.name, !form.value.intro.trim() && LINE.intro));
    const duplicate = computed(() => props.names.includes(form.value.name.trim()));
    const submit = () => !missing.value && save(({ name, intro, color }) => props.save({ name: name.trim(), intro: intro.trim(), color }));
    onMounted(() => nextTick(() => first.value?.focus()));
    return { draft, form, first, missing, duplicate, submit, cancel, onKey, COMMON, FORM, LINE };
  },
  template: `
    <div class="lp-inline" role="group" :aria-label="title" @keydown="onKey($event, submit)">
      <div class="fm-h lp-inline__title">{{ title }}</div>
      <div class="lp-inline__row">
        <label class="fm-f lp-inline__name"><span class="fm-lb">{{ LINE.name }}<span class="fm-lb__req">{{ COMMON.required }}</span></span>
          <input ref="first" v-model="form.name" type="text" class="ui-in ui-in--work" maxlength="20" :aria-label="LINE.name" :disabled="draft.busy">
          <span v-if="duplicate" class="fm-warn">{{ COMMON.duplicate }}</span></label>
        <label class="fm-f lp-inline__grow"><span class="fm-lb">{{ LINE.intro }}<span class="fm-lb__req">{{ COMMON.required }}</span><span class="fm-lb__opt">{{ LINE.introHint }}</span></span>
          <input v-model="form.intro" type="text" class="ui-in ui-in--work" :aria-label="LINE.intro" :disabled="draft.busy"></label>
      </div>
      <div v-if="withColor" class="fm-f"><span class="fm-lb">{{ FORM.color }}<span class="fm-lb__opt">{{ FORM.colorHint }}</span></span><LineColors :value="form.color" @pick="form.color = $event" /></div>
      <FormActs :submit="submitText" :busy-text="busyText" :busy="draft.busy" :error="draft.error" :need="missing" @submit="submit" @cancel="cancel" />
    </div>`,
};
