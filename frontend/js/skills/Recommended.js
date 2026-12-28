import { computed } from "vue";
import { SKILLS } from "../labels/skills.js";
import CategoryBar from "./CategoryBar.js";
import SkillRow from "./SkillRow.js";

// 跟着软件放的推荐：按分类看，点名字先看全文，点「添加」就装。shown 是 { category }
export default {
  components: { CategoryBar, SkillRow },
  props: { shelf: { type: Object, required: true }, shown: { type: Object, required: true }, busy: Boolean },
  emits: ["open", "add"],
  setup(props) {
    const all = computed(() => props.shelf.recommended);
    const categories = computed(() => props.shelf.builtin_categories.filter((c) => all.value.some((x) => x.category === c)));
    const rows = computed(() => all.value.filter((x) => !props.shown.category || x.category === props.shown.category));
    return { categories, rows, SKILLS };
  },
  template: `
    <div class="sk-f"><span class="sk-f__label">{{ SKILLS.recommended }}</span>
      <CategoryBar v-model="shown.category" :categories="categories" />
      <div class="sk-list" data-scroll="list">
        <SkillRow v-for="r in rows" :key="r.id" :skill="r" :category="shown.category ? '' : r.category" @open="$emit('open', r)">
          <em v-if="r.added" class="sk-row__done">{{ SKILLS.added }}</em>
          <button v-else type="button" class="ui-lk ui-lk--s" :disabled="busy" :aria-label="SKILLS.add + r.name" @click="$emit('add', r)">{{ SKILLS.add }}</button></SkillRow></div></div>`,
};
