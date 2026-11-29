import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { CONSOLE } from "../labels.js";

// 卡纲控制台的选人弹层：从全书人物里挑几个加到这张卡上。人多，所以默认不全摊开：
// 顶部搜索（名字或标签），已加上的不再列，"计划里提到的"在最上面，其余按派系分组，一个派系超过 FOLD 个只先露前 FOLD 个。
// 选中一个只发出 add，弹层不关（可连着加）；点弹层外（触发它的按钮除外，那个按钮自己管开关）或按 Esc 发出 close。
// 位置和最大高度由 .ppick 的样式管：贴在控制台里、宽度不超过控制台，人多了在 .ppick__body 里滚动。
const FOLD = 8;
const L = CONSOLE.picker;

export default {
  props: {
    people: { type: Array, required: true }, // 全书人物 [{id, name, tags, faction}]，顺序就是派系和人物的原顺序
    selected: { type: Array, default: () => [] }, // 已经加上的人物 id
    planned: { type: Array, default: () => [] }, // 各章计划点名的人物 id
  },
  emits: ["add", "close"],
  setup(props, { emit }) {
    const root = ref(null);
    const search = ref(null);
    const query = ref("");
    const expanded = reactive({});

    const groups = computed(() => {
      const q = query.value.trim().toLowerCase();
      const addable = props.people.filter((p) => !props.selected.includes(p.id) && (!q || p.name.toLowerCase().includes(q) || p.tags.some((t) => t.toLowerCase().includes(q))));
      const planned = new Set(props.planned);
      const out = [];
      const mention = addable.filter((p) => planned.has(p.id));
      if (mention.length) out.push({ key: "\0planned", title: L.planned, people: mention });
      for (const p of addable) {
        if (planned.has(p.id)) continue;
        let g = out.find((x) => x.key === p.faction);
        if (!g) out.push((g = { key: p.faction, title: p.faction, people: [] }));
        g.people.push(p);
      }
      // 搜索时不折叠：用户要的就是这几个
      return out.map((g) => {
        const fold = !q && g.key !== "\0planned" && !expanded[g.key] && g.people.length > FOLD;
        return { ...g, shown: fold ? g.people.slice(0, FOLD) : g.people, hidden: fold ? g.people.length - FOLD : 0 };
      });
    });
    const emptyText = computed(() => (query.value.trim() ? L.noMatch : L.none));

    const onPointer = (e) => {
      if (root.value && !root.value.contains(e.target) && !e.target.closest("[data-ppick-trigger]")) emit("close");
    };
    const onKey = (e) => e.key === "Escape" && emit("close");
    onMounted(() => {
      document.addEventListener("pointerdown", onPointer, true);
      document.addEventListener("keydown", onKey);
      root.value?.scrollIntoView({ block: "nearest" }); // 弹层盖在下面的章表上，贴着窗口底边时把页面滚到能看全
      search.value?.focus({ preventScroll: true });
    });
    onBeforeUnmount(() => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("keydown", onKey);
    });

    return { L, root, search, query, expanded, groups, emptyText };
  },
  template: `
    <div ref="root" class="ppick" role="dialog" :aria-label="L.title" @dblclick.stop>
      <input ref="search" v-model="query" type="search" class="ppick__search" :aria-label="L.search" :placeholder="L.search">
      <div class="ppick__body">
        <section v-for="g in groups" :key="g.key" class="ppick__group" :aria-label="g.title">
          <span class="block__label ppick__title">{{ g.title }}</span>
          <div class="ppick__chips">
            <button v-for="p in g.shown" :key="p.id" type="button" class="console__person" :title="p.name" @click="$emit('add', p.id)"><span class="console__person-name">{{ p.name }}</span></button>
            <button v-if="g.hidden" type="button" class="console__add" @click="expanded[g.key] = true">{{ L.more(g.hidden) }}</button>
          </div>
        </section>
        <span v-if="!groups.length" class="console__none">{{ emptyText }}</span>
      </div>
    </div>`,
};
