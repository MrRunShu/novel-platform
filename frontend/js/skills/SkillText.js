import { computed, ref } from "vue";
import AiText from "../chatpanel/AiText.js";
import { SKILLS } from "../labels/skills.js";
import { useTask } from "../ui/index.js";

// 一个 Skill 的全文：什么时候用、正文、附带的文件。装好的和还没装的共用。
// readFile(文件名) => Promise<文字>。when 插槽换掉「什么时候用」那一句，category 插槽放在它右边。
export default {
  components: { AiText },
  props: { skill: { type: Object, required: true }, readFile: { type: Function, required: true } },
  setup(props) {
    const file = ref(""); // 正看着哪一份参考文件；空是正文
    const texts = ref({});
    const { busy, error, run, clear } = useTask();
    const hasMore = computed(() => props.skill.files.length + props.skill.programs.length > 0);
    const text = computed(() => (file.value ? texts.value[file.value] : props.skill.body));
    async function show(name) {
      if (busy.value) return;
      clear();
      if (name && texts.value[name] === undefined && !(await run(async () => (texts.value[name] = await props.readFile(name)) && true))) return;
      file.value = name;
    }
    const plain = computed(() => file.value.toLowerCase().endsWith(".txt"));
    return { file, busy, error, hasMore, text, show, plain, SKILLS };
  },
  template: `
    <div :class="{ 'sk-two': $slots.category }">
      <div class="sk-f"><span class="sk-f__label">{{ SKILLS.when }}</span><slot name="when"><div class="sk-when">{{ skill.when }}</div></slot></div>
      <slot name="category" /></div>
    <div class="sk-f">
      <div class="sk-f__label"><span>{{ SKILLS.body }}</span>
        <span v-if="hasMore" class="sk-files">
          <button type="button" class="sk-file" :class="{ 'sk-file--on': !file }" :aria-pressed="!file" @click="show('')">{{ SKILLS.mainText }}</button>
          <button v-for="f in skill.files" :key="f" type="button" class="sk-file ui-one" :class="{ 'sk-file--on': file === f }" :aria-pressed="file === f" :title="f" @click="show(f)">{{ f }}</button>
          <em v-for="p in skill.programs" :key="p" class="ui-one" :title="SKILLS.notRunTip + '：' + p">{{ p }}　{{ SKILLS.notRun }}</em></span></div>
      <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      <div class="sk-text" :aria-busy="!!busy"><div v-if="plain" class="sk-text__plain">{{ text }}</div><AiText v-else :key="file" :text="text" /></div></div>`,
};
