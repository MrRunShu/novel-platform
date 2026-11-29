import { computed, ref } from "vue";
import NameForm from "./NameForm.js";
import PageToc from "./PageToc.js";
import { groupByCategory, nodePath, objectRef } from "../nodes.js";

// 世界观页的目录：分类 → 设定/派系 的树。派系下不再展开人物。
export default {
  components: { NameForm, PageToc },
  props: {
    novelId: { type: String, required: true },
    docs: { type: Array, required: true }, // GET /docs 的 [{id, kind, name, category, has_content}]
    factionCategory: { type: String, default: "" },
    current: { type: String, default: "" }, // 当前选中的设定或派系的 id
    worldActive: { type: Boolean, default: false },
    back: { type: String, default: "" },
    forward: { type: String, default: "" },
    addFaction: { type: Function, required: true }, // (name) => Promise
  },
  setup(props) {
    const adding = ref(false);
    const groups = computed(() => groupByCategory(props.docs));
    const docTo = (d) => nodePath(props.novelId, objectRef(d.kind, d.id));
    const worldTo = computed(() => nodePath(props.novelId, "world"));
    return { adding, groups, docTo, worldTo };
  },
  template: `
    <PageToc label="世界观目录" icon="globe" title="世界观设定" :to="worldTo" :active="worldActive" :back="back" :forward="forward">
      <template v-for="(g, i) in groups" :key="g.name">
        <span class="toc__cat toc__cat--sub" :class="{ 'toc__cat--first': i === 0 }">{{ g.name }}</span>
        <div class="toc__tree">
        <router-link v-for="d in g.items" :key="d.id" class="toc__row toc__row--forest lit" :class="{ 'toc__row--empty': !d.has_content }"
                     :to="docTo(d)" :aria-current="d.id === current ? 'page' : null">
          <span class="toc__dot" :class="{ 'toc__dot--empty': !d.has_content }"></span>
          <span class="toc__label" :title="d.name">{{ d.name }}</span>
          <span v-if="!d.has_content" class="sr-only">（还没有内容）</span>
        </router-link>
        <template v-if="g.name === factionCategory">
          <NameForm v-if="adding" name-placeholder="新派系的名字" :submit="addFaction" @done="adding = false" @cancel="adding = false" />
          <button v-else type="button" class="toc__add" @click="adding = true">＋ 新增派系</button>
        </template>
        </div>
      </template>
    </PageToc>`,
};
