import { computed } from "vue";
import { SKILLS } from "../labels/skills.js";
import CategoryBar from "./CategoryBar.js";
import CategoryPick from "./CategoryPick.js";
import { choices, listed } from "./model.js";
import SkillRow from "./SkillRow.js";
import SkillSwitch from "./SkillSwitch.js";

// 装好的清单，上面能插一块。shown 是 { category, word } 正看着哪一类、搜什么，换到别的页再回来还是它
export default {
  components: { CategoryBar, CategoryPick, SkillRow, SkillSwitch },
  props: { shelf: { type: Object, required: true }, shown: { type: Object, required: true }, freshId: { type: String, default: "" }, saving: { type: Set, required: true } }, // saving 是正在存开关、分类的那几个的 id
  emits: ["open", "turn", "sort"],
  setup(props) {
    const rows = computed(() => listed(props.shelf.skills, props.shown));
    const options = computed(() => choices(props.shelf));
    return { rows, options, SKILLS };
  },
  template: `
    <div class="sk-body sk-body--list">
      <slot />
      <CategoryBar v-model="shown.category" :categories="shelf.categories" />
      <div class="sk-list" data-scroll="list">
        <SkillRow v-for="s in rows" :key="s.id" :skill="s" :off="!s.on" :fresh="s.id === freshId" @open="$emit('open', s.id)">
          <template #category><CategoryPick chip :name="s.name" :options="options" :model-value="s.category" :sorting="shelf.sorting.includes(s.id)" :busy="saving.has(s.id)" @update:model-value="$emit('sort', s, $event)" /></template>
          <SkillSwitch :skill="s" :busy="saving.has(s.id)" @turn="$emit('turn', s.id, $event)" /></SkillRow>
        <div v-if="!rows.length" class="sk-none">{{ SKILLS.none }}</div></div>
      <div class="sk-note">{{ SKILLS.foot }}</div>
    </div>`,
};
