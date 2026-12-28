import { SKILLS } from "../labels/skills.js";
import { Glyph, useTask } from "../ui/index.js";

// 开着的这本书在用哪几个：名字、用在哪，能去掉。用不了的写明为什么。
export default {
  components: { Glyph },
  props: { rows: { type: Array, required: true }, drop: { type: Function, required: true } }, // rows 见 app/skills.js 的 bookSkills；drop(id) => Promise
  setup(props) {
    const { busy, error, run } = useTask();
    return { busy, error, remove: (id) => run(() => props.drop(id)), SKILLS };
  },
  template: `
    <div class="sk-f sk-f--fixed sk-using"><span class="sk-f__label">{{ SKILLS.using }}</span>
      <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      <div v-if="!rows.length" class="sk-note">{{ SKILLS.usingNone }}</div>
      <ul v-else class="sk-using__list" data-scroll="list">
        <li v-for="s in rows" :key="s.id" class="sk-using__one" :class="{ 'sk-using__one--off': s.why }" :title="SKILLS.usingBy[s.by]">
          <b class="ui-one">{{ s.name }}</b><span>{{ s.why || s.use }}</span>
          <button type="button" class="ui-icon ui-icon--s" :disabled="!!busy" :aria-label="SKILLS.usingDrop(s.name)" :title="SKILLS.usingDrop(s.name)" @click="remove(s.id)"><Glyph name="close" :size="11" /></button></li></ul></div>`,
};
