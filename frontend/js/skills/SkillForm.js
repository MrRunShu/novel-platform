import { computed, onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { useDraft } from "../ui/index.js";
import { NAME_MAX, WHEN_MAX } from "./limits.js";
import { named } from "./model.js";

const NEW = { name: "", when: "", body: "" };

// 自己写一个，或改一个装好的：同一张表。写到一半去了别处，回来字还在；点「取消」才不要。
export default {
  props: {
    skill: { type: Object, default: null }, // 要改的那一个；自己写新的是空
    skills: { type: Array, required: true },
    work: { type: Function, required: true }, // 存下 { name, when, body }，返回 Promise
  },
  emits: ["back"],
  setup(props, { emit }) {
    const first = ref(null);
    const start = () => (props.skill ? { name: props.skill.name, when: props.skill.when, body: props.skill.body } : NEW);
    const { draft, save, drop } = useDraft(() => `skill:${props.skill?.id || "new"}/form`, start, { always: true });
    const form = computed(() => draft.value.now);
    const ready = computed(() => Object.values(form.value).every((x) => x.trim()));
    const replaces = computed(() => !props.skill && !!named(props.skills, form.value.name));
    onMounted(() => first.value.focus());
    const store = () => save(props.work);
    const cancel = () => (drop(), emit("back"));
    return { first, draft, form, ready, replaces, store, cancel, COMMON, SKILLS, NAME_MAX, WHEN_MAX };
  },
  template: `
    <div class="sk-body">
      <div class="sk-title"><b>{{ skill ? COMMON.edit : SKILLS.write }}</b></div>
      <label class="sk-f"><span class="sk-f__label">{{ SKILLS.name }}</span><input ref="first" v-model="form.name" type="text" class="sk-in" :maxlength="NAME_MAX" :disabled="draft.busy"></label>
      <label class="sk-f"><span class="sk-f__label">{{ SKILLS.when }}</span><input v-model="form.when" type="text" class="sk-in" :maxlength="WHEN_MAX" :placeholder="SKILLS.whenHint" :disabled="draft.busy"></label>
      <label class="sk-f sk-f--grow"><span class="sk-f__label">{{ SKILLS.body }}</span><textarea v-model="form.body" class="sk-area" :placeholder="SKILLS.bodyHint" :disabled="draft.busy"></textarea></label>
      <div v-if="draft.error" class="sk-err" role="alert">{{ draft.error }}</div>
      <div class="sk-foot"><span class="sk-note">{{ replaces ? SKILLS.replaceNote : '' }}</span>
        <button type="button" class="ui-b2" :disabled="draft.busy" @click="cancel">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-b1" :disabled="draft.busy || !ready" @click="store">{{ draft.busy ? COMMON.saving : replaces ? SKILLS.replace : COMMON.save }}</button></div>
    </div>`,
};
