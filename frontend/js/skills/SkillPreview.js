import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { useTask } from "../ui/index.js";
import { WHEN_MAX } from "./limits.js";
import SkillText from "./SkillText.js";

// 装之前先看全文：从哪来、会不会换掉同名的。「什么时候用」没写的、读得不清楚的，在这里补上才能装。
export default {
  components: { SkillText },
  props: {
    looked: { type: Object, required: true }, // 见 app/skills.js 的 look
    found: { type: Object, required: true }, // 其中的这一个
    replaces: Boolean,
    install: { type: Function, required: true }, // (什么时候用) => Promise
    readFile: { type: Function, required: true },
  },
  emits: ["back"],
  setup(props) {
    const { busy, error, run } = useTask();
    const unclear = !props.found.when || props.found.notes.length > 0;
    const when = ref(props.found.when);
    const note = computed(() => (props.replaces ? SKILLS.replaceNote : props.found.programs.length ? SKILLS.programsNote : ""));
    const put = () => run(() => props.install(when.value));
    return { busy, error, unclear, when, note, put, COMMON, SKILLS, WHEN_MAX };
  },
  template: `
    <div class="sk-body">
      <div class="sk-origin"><b class="ui-one" :title="found.name">{{ found.name }}</b><span class="ui-one" :title="looked.from_where">{{ SKILLS.from(looked.from_where) }}</span>
        <span v-if="found.from_file && found.from_file !== looked.from_where" class="ui-one" :title="found.from_file">{{ SKILLS.fromFile(found.from_file) }}</span></div>
      <div class="sk-scroll" data-scroll="text">
        <div v-for="n in found.notes" :key="n" class="sk-err">{{ n }}</div>
        <SkillText :skill="found" :read-file="readFile"><template v-if="unclear" #when><input v-model="when" type="text" class="sk-in" :maxlength="WHEN_MAX" :placeholder="SKILLS.whenHint" :aria-label="SKILLS.when" :disabled="!!busy"></template></SkillText></div>
      <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      <div class="sk-foot"><span class="sk-note">{{ note }}</span>
        <button type="button" class="ui-b2" :disabled="!!busy" @click="$emit('back')">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-b1" :disabled="!!busy || !when.trim()" @click="put">{{ busy ? COMMON.busy : replaces ? SKILLS.replace : SKILLS.add }}</button></div>
    </div>`,
};
