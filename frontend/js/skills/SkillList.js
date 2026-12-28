import { computed } from "vue";
import { SKILLS } from "../labels/skills.js";
import CategoryBar from "./CategoryBar.js";
import { listed } from "./model.js";
import SkillRow from "./SkillRow.js";
import SkillSwitch from "./SkillSwitch.js";

// 装好的清单。shown 是 { category, word } 正看着哪一类、搜什么，换到别的页再回来还是它
export default {
  components: { CategoryBar, SkillRow, SkillSwitch },
  props: { shelf: { type: Object, required: true }, shown: { type: Object, required: true }, freshId: { type: String, default: "" }, turning: { type: Set, required: true } }, // turning 是正在存开关的那几个的 id
  emits: ["open", "turn"],
  setup(props) {
    const rows = computed(() => listed(props.shelf.skills, props.shown));
    // 分类只有一种，或正看着某一类，行上就不用再写
    const categoryOf = (skill) => (props.shelf.categories.length > 1 && !props.shown.category && skill.category !== SKILLS.noCategory ? skill.category : "");
    return { rows, categoryOf, SKILLS };
  },
  template: `
    <div class="sk-body sk-body--list">
      <CategoryBar v-model="shown.category" :categories="shelf.categories" />
      <div class="sk-list" data-scroll="list">
        <SkillRow v-for="s in rows" :key="s.id" :skill="s" :category="categoryOf(s)" :off="!s.on" :fresh="s.id === freshId" @open="$emit('open', s.id)"><SkillSwitch :skill="s" :busy="turning.has(s.id)" @turn="$emit('turn', s.id, $event)" /></SkillRow>
        <div v-if="!rows.length" class="sk-none">{{ SKILLS.none }}</div></div>
      <div class="sk-note">{{ SKILLS.foot }}</div>
    </div>`,
};
