import { computed, nextTick, reactive, ref, watch } from "vue";
import { COMMON, NAV } from "../labels/base.js";
import EditInPlace from "../ui/EditInPlace.js";
import Glyph from "../ui/Glyph.js";

const PREMISE_HEAD = 14; // 没起名的卡显示梗概开头几个字

// 「故事」一组：故事卡和卷的树。只管长相和交互：点一行、展开卷、「⋯」改名删除、「＋」新建、虚线占位。
// 改名要等结果：rename 是 (那一行, 新名字) => Promise，失败就留在输入框里，原因写在下面，打的字不丢。
// 行用 id 认，不用名字（会有同名的卡，也有没起名的卡）。
export default {
  components: { EditInPlace, Glyph },
  props: {
    tree: { type: Array, required: true }, // [{ type: "card" | "volume", id, name, premise, ai_named, state, running, waiting, children }]
    currentId: { type: String, default: "" },
    draft: { type: Object, default: null }, // 正在填的新卡或新卷：{ volumeId: 放进哪一卷 | null, text: 现在打的字 }
    flashId: { type: String, default: "" }, // 刚建好的那一行亮一下
    rename: { type: Function, default: null }, // ({ type, id }, 新名字) => Promise；不给就没有「改名」
  },
  emits: ["open", "remove", "add"],
  setup(props, { emit }) {
    const shut = ref(false); // 整组收起
    const adding = ref(false); // 「＋」下面那两个按钮
    const opened = reactive(new Set()); // 展开的卷
    const menuId = ref("");
    const renameId = ref("");
    const list = ref(null);
    const volumeOf = (id) => props.tree.find((n) => n.type === "volume" && (n.children || []).some((c) => c.id === id));
    // 当前这张卡所在的卷自动展开，每换一张卡只管一次：作者自己收起以后，树刷新了也不替他再展开。
    // 树可能比 currentId 晚到，所以也盯着树，但展开过就记下来
    let openedFor = "";
    watch(
      () => [props.currentId, props.tree],
      () => {
        const home = props.currentId !== openedFor && volumeOf(props.currentId);
        if (!home) return;
        opened.add(home.id);
        openedFor = props.currentId;
      },
      { immediate: true },
    );
    // 要在卷里新建、刚在卷里建好：那一卷得开着
    watch(
      () => [props.draft?.volumeId, props.flashId],
      ([draftIn, flash]) => {
        if (draftIn) opened.add(draftIn);
        const home = flash && volumeOf(flash);
        if (home) opened.add(home.id);
      },
      { immediate: true },
    );
    // 当前卡、刚建好的一行、虚线占位：滚到看得见（只滚这个列表，不动外面）
    function reveal(selector) {
      const box = list.value;
      const el = box?.querySelector(selector);
      if (!el) return;
      const top = el.offsetTop; // .side-list 是定位的容器，offsetTop 就是在列表里的位置
      if (top < box.scrollTop) box.scrollTop = top;
      else if (top + el.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = top + el.offsetHeight - box.clientHeight;
    }
    watch(() => [props.currentId, props.tree.length], () => nextTick(() => reveal(".side-row--on")), { immediate: true, flush: "post" });
    watch(() => props.flashId, (id) => id && nextTick(() => reveal(".side-row--new")), { immediate: true, flush: "post" });
    watch(() => props.draft && (props.draft.volumeId || "end"), (on) => on && nextTick(() => reveal(".side-draft")), { immediate: true, flush: "post" });
    const rows = computed(() => {
      const out = [];
      const put = (node, inside) => {
        out.push({ kind: "row", node, inside });
        if (menuId.value === node.id) out.push({ kind: "menu", node, inside });
        if (renameId.value === node.id) out.push({ kind: "rename", node, inside });
      };
      for (const node of props.tree) {
        put(node, false);
        if (node.type !== "volume" || !opened.has(node.id)) continue;
        for (const child of node.children || []) put(child, true);
        if (props.draft && props.draft.volumeId === node.id) out.push({ kind: "draft", inside: true });
      }
      if (props.draft && !props.draft.volumeId) out.push({ kind: "draft", inside: false });
      return out;
    });
    const shown = (node) => node.name || (node.premise || "").slice(0, PREMISE_HEAD) || COMMON.unnamed;
    const tip = (node) => (node.name ? node.name : NAV.unnamedTip(node.premise || ""));
    const toggle = (id) => (opened.has(id) ? opened.delete(id) : opened.add(id));
    const toggleMenu = (id) => {
      renameId.value = "";
      menuId.value = menuId.value === id ? "" : id;
    };
    const startRename = (node) => {
      menuId.value = "";
      renameId.value = node.id;
    };
    const remove = (node) => {
      menuId.value = "";
      emit("remove", { type: node.type, id: node.id, name: node.name });
    };
    const add = (kind, volumeId = null) => {
      adding.value = false;
      emit("add", { kind, volumeId });
    };
    const saveName = (node) => (name) => props.rename({ type: node.type, id: node.id }, name);
    return { list, shut, adding, opened, menuId, renameId, rows, shown, tip, toggle, toggleMenu, startRename, remove, add, saveName, NAV };
  },
  template: `
    <div class="side-grp" :class="{ 'side-grp--shut': shut }" :aria-label="NAV.story">
      <div class="side-grp__head">
        <button type="button" class="side-grp__btn" :aria-expanded="!shut" :title="NAV.storyToggle" @click="shut = !shut">
          <Glyph name="story" /><span>{{ NAV.story }}</span><span class="side-chev" :class="{ 'side-chev--shut': shut }"><Glyph name="down" /></span>
        </button>
        <button type="button" class="side-plus" :class="{ 'side-plus--on': adding }" :aria-label="NAV.add" :title="NAV.add" :aria-expanded="adding" @click="adding = !adding">＋</button>
      </div>
      <div v-if="adding" class="side-menu">
        <button type="button" @click="add('card')">{{ NAV.newCard }}</button><button type="button" @click="add('volume')">{{ NAV.newVolume }}</button>
      </div>
      <div v-if="!shut" ref="list" class="side-list" data-scroll="list">
        <template v-for="(r, i) in rows" :key="r.kind + (r.node ? r.node.id : i)">
          <div v-if="r.kind === 'row'" class="side-row" :title="tip(r.node)"
               :class="{ 'side-row--on': r.node.id === currentId, 'side-row--in': r.inside, 'side-row--vol': r.node.type === 'volume', 'side-row--un': !r.node.name, 'side-row--new': r.node.id === flashId }">
            <button type="button" class="side-row__go" :aria-current="r.node.id === currentId ? 'page' : null" @click="$emit('open', { type: r.node.type, id: r.node.id })">
              <span class="side-row__name">{{ shown(r.node) }}</span>
              <span v-if="r.node.type === 'volume'" class="side-tag">{{ NAV.volume }}</span>
              <span v-if="r.node.ai_named" class="side-tag side-tag--ai" :title="NAV.aiNamedTip">{{ NAV.aiNamed }}</span>
            </button>
            <button v-if="r.node.type === 'volume'" type="button" class="side-row__fold" :aria-label="NAV.volumeToggle" :title="NAV.volumeToggle"
                    :aria-expanded="opened.has(r.node.id)" @click="toggle(r.node.id)">
              <span class="side-chev" :class="{ 'side-chev--shut': !opened.has(r.node.id) }"><Glyph name="down" /></span></button>
            <button type="button" class="side-row__more" :class="{ 'side-row__more--on': menuId === r.node.id }" :aria-label="NAV.more" :title="NAV.more"
                    :aria-expanded="menuId === r.node.id" @click="toggleMenu(r.node.id)"><Glyph name="more" /></button>
            <button v-if="r.node.type === 'volume'" type="button" class="side-plus" :aria-label="NAV.addInVolume" :title="NAV.addInVolume" @click="add('card', r.node.id)">＋</button>
            <span v-if="r.node.waiting" class="side-n ui-num" :title="NAV.waiting(r.node.waiting)">{{ r.node.waiting }}</span>
            <span v-if="r.node.type === 'card'" class="side-st" :class="'side-st--' + (r.node.running ? 'run' : r.node.state)" role="img"
                  :aria-label="r.node.running ? NAV.running : NAV.state[r.node.state]" :title="r.node.running ? NAV.running : NAV.state[r.node.state]"><i></i></span>
          </div>
          <div v-else-if="r.kind === 'menu'" class="side-menu" :class="{ 'side-menu--in': r.inside }">
            <button v-if="rename" type="button" @click="startRename(r.node)">{{ NAV.rename }}</button>
            <button type="button" class="side-menu__del" @click="remove(r.node)">{{ NAV.remove }}</button>
          </div>
          <div v-else-if="r.kind === 'rename'" class="side-ren" :class="{ 'side-ren--in': r.inside }">
            <EditInPlace :value="r.node.name" :label="NAV.name" :placeholder="NAV.name" :save="saveName(r.node)" buttons start-open work :max="40" @close="renameId = ''" />
          </div>
          <div v-else class="side-draft" :class="{ 'side-draft--in': r.inside }" :title="NAV.draftTip"><span class="ui-one">{{ draft.text || NAV.draftTip }}</span></div>
        </template>
      </div>
    </div>`,
};
