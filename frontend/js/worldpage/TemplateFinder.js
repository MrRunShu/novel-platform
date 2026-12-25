import { computed } from "vue";
import { SearchBox } from "../ui/index.js";
import { TEMPLATES } from "../worldtemplates/labels.js";

// 找模板的那一套：搜索、一排大类、按大类分段的名单。模板库和融合里挑一类都用它，只是每一份的样子（row 插槽）不同。
// 插槽：lead、acts 在搜索框前后｜row { t, at } 一份，at 是它所在那一段的大类 id（搜索时为空）｜none 搜不到｜默认的放在名单右边
export default {
  components: { SearchBox },
  props: { shelf: { type: Object, required: true }, label: { type: String, default: TEMPLATES.search }, small: Boolean },
  setup(props) {
    const sections = computed(() => {
      const { hits, group, groups } = props.shelf;
      if (hits) return [{ id: "", items: hits }];
      return group ? [group] : groups.map((g) => ({ ...g, head: true }));
    });
    const chips = computed(() => [{ id: "", name: TEMPLATES.all, items: props.shelf.all }, ...props.shelf.groups]);
    const isOn = (chip) => !props.shelf.hits && chip.id === (props.shelf.group?.id || "");
    return { sections, chips, isOn, TEMPLATES };
  },
  template: `
    <div class="wt-find">
      <div class="wt-top"><slot name="lead" /><SearchBox :model-value="shelf.at.q" :label="label" :small="small" @update:model-value="shelf.find" /><slot name="acts" /></div>
      <div class="wt-chips"><button v-for="c in chips" :key="c.id" type="button" class="wt-chip" :class="{ 'wt-on': isOn(c) }" :aria-pressed="isOn(c)" :title="c.name" @click="shelf.open(c.id)">
        <span class="ui-one">{{ c.name }}</span><i>{{ c.items.length }}</i></button></div>
      <slot v-if="shelf.hits && !shelf.hits.length" name="none" />
      <div v-else class="wt-body">
        <div class="wt-list"><template v-for="s in sections" :key="s.id">
          <div v-if="s.head" class="wt-head"><b class="ui-one" :title="s.name">{{ s.name }}</b><span>{{ TEMPLATES.count(s.items.length) }}</span></div>
          <div class="wt-rows"><template v-for="t in s.items" :key="t.id"><slot name="row" :t="t" :at="s.id" /></template></div></template></div>
        <slot />
      </div>
    </div>`,
};
