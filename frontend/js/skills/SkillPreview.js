import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { useTask } from "../ui/index.js";
import { NAME_MAX, WHEN_MAX } from "./limits.js";
import { named } from "./model.js";
import SkillText from "./SkillText.js";

// 装之前先看全文：从哪来、会不会换掉同名的。「什么时候用」没写的、开头写得不标准的，在这里补上、改好再装。
// 推荐里已经装过的只看，不能再装一次。
export default {
  components: { SkillText },
  props: {
    looked: { type: Object, required: true }, // 见 app/skills.js 的 look
    found: { type: Object, required: true }, // 其中的这一个
    skills: { type: Array, required: true },
    install: { type: Function, required: true }, // ({ name, when }) => Promise
    readFile: { type: Function, required: true },
  },
  emits: ["back"],
  setup(props) {
    const { busy, error, run } = useTask();
    const unclear = props.found.notes.length > 0;
    const name = ref(props.found.name);
    const when = ref(props.found.when);
    const same = computed(() => !!named(props.skills, name.value));
    const added = computed(() => !!props.looked.origin && same.value);
    const from = computed(() => (props.looked.origin ? SKILLS.fromPack(added.value) : SKILLS.from(props.looked.from_where)));
    const note = computed(() => (added.value ? "" : same.value ? SKILLS.replaceNote : props.found.programs.length ? SKILLS.programsNote : ""));
    const put = () => run(() => props.install({ name: name.value, when: when.value }));
    return { busy, error, unclear, name, when, same, added, from, note, put, COMMON, SKILLS, NAME_MAX, WHEN_MAX };
  },
  template: `
    <div class="sk-body">
      <div class="sk-origin"><b class="ui-one" :title="name">{{ name }}</b><span class="ui-one" :title="looked.from_where">{{ from }}</span>
        <span v-if="looked.origin">{{ SKILLS.origin(looked.origin) }}<a v-if="looked.origin.url" :href="looked.origin.url" target="_blank" rel="noopener noreferrer">{{ SKILLS.original }}</a></span>
        <span v-if="found.from_file && found.from_file !== looked.from_where" class="ui-one" :title="found.from_file">{{ SKILLS.fromFile(found.from_file) }}</span></div>
      <div class="sk-scroll" data-scroll="text">
        <div v-for="n in found.notes" :key="n" class="sk-err">{{ n }}</div>
        <label v-if="unclear" class="sk-f"><span class="sk-f__label">{{ SKILLS.name }}</span><input v-model="name" type="text" class="sk-in" :maxlength="NAME_MAX" :disabled="!!busy"></label>
        <SkillText :skill="found" :read-file="readFile"><template v-if="unclear || !found.when" #when><input v-model="when" type="text" class="sk-in" :maxlength="WHEN_MAX" :placeholder="SKILLS.whenHint" :aria-label="SKILLS.when" :disabled="!!busy"></template></SkillText></div>
      <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      <div v-if="added" class="sk-foot"><button type="button" class="ui-b2" @click="$emit('back')">{{ SKILLS.goBack }}</button></div>
      <div v-else class="sk-foot"><span class="sk-note">{{ note }}</span>
        <button type="button" class="ui-b2" :disabled="!!busy" @click="$emit('back')">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-b1" :disabled="!!busy || !name.trim() || !when.trim()" @click="put">{{ busy ? COMMON.busy : same ? SKILLS.replace : SKILLS.add }}</button></div>
    </div>`,
};
