import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { COMMON, CREATE } from "../labels/base.js";
import { CreateForm, Glyph, emptyDraft, isKept, refOf, useDraft } from "../ui/index.js";
import { OVER, rowMeta } from "./labels.js";
import { storyCounts, storyRows } from "./model.js";

// 这本书的目录：故事卡和卷混着排，自己滚。末尾原地展开「新故事卡」「新卷」的填写框，不弹窗。
export default {
  components: { CreateForm, Glyph },
  props: {
    tree: { type: Array, required: true },
    flashId: { type: String, default: "" },
    create: { type: Function, required: true },
  },
  emits: ["go"],
  setup(props) {
    const list = ref(null);
    const folded = reactive(new Set());
    const keepOf = (what) => `new:${what}/form`;
    const kind = ref(["card", "volume"].find((what) => isKept(keepOf(what))) || ""); // 正在新建什么：card | volume；填到一半切走，回来还开着
    const { draft, open, save, drop } = useDraft(() => keepOf(kind.value), emptyDraft);
    const rows = computed(() => storyRows(props.tree, folded));
    const counts = computed(() => storyCounts(props.tree));
    const names = computed(() => props.tree.flatMap((n) => [n, ...(n.children || [])]).map((n) => n.name).filter(Boolean));
    const toggle = (id) => (folded.has(id) ? folded.delete(id) : folded.add(id));
    const start = async (what) => {
      kind.value = what;
      open();
      await nextTick();
      list.value.scrollTop = list.value.scrollHeight;
      list.value.querySelector("textarea")?.focus({ preventScroll: true });
    };
    const cancel = () => (drop(), (kind.value = ""));
    const submit = async (filled) => (await save(() => props.create({ kind: kind.value, ...filled }))) && (kind.value = "");
    const onKey = (e) => e.key === "Escape" && !e.isComposing && !draft.value?.busy && cancel();
    const reveal = async () => {
      if (!props.flashId) return;
      props.tree.forEach((n) => n.children?.some((c) => c.id === props.flashId) && folded.delete(n.id));
      await nextTick();
      list.value?.querySelector(".op-row--flash")?.scrollIntoView({ block: "nearest" });
    };
    onMounted(reveal);
    watch(() => props.flashId, reveal);
    return { list, folded, kind, draft, rows, counts, names, toggle, start, cancel, submit, onKey, refOf, rowMeta, CREATE, OVER, COMMON };
  },
  template: `
    <section class="op-story" :aria-label="OVER.story">
      <div class="op-story__head"><span class="ui-kick op-kick">{{ OVER.story }}</span><span class="ui-sp"></span><span v-if="counts.cards || counts.volumes" class="ui-pm">{{ OVER.storyMeta(counts.cards, counts.volumes) }}</span></div>
      <div ref="list" class="op-list" data-scroll="list">
        <div v-for="{ node, inside } in rows" :key="node.id" class="op-row" :class="{ 'op-row--in': inside, 'op-row--volume': node.type === 'volume', 'op-row--un': !node.name, 'op-row--current': node.is_current, 'op-row--flash': node.id === flashId }">
          <span class="side-st" :class="'side-st--' + node.state" :title="OVER.state[node.state]"><i></i></span>
          <button type="button" class="op-row__go" :title="node.name || node.premise" @click="$emit('go', refOf(node.type, node.id))">
            <span class="op-row__name ui-one">{{ node.name || node.premise }}</span><span v-if="node.type === 'volume'" class="side-tag">{{ OVER.volume }}</span>
            <span v-if="node.is_current" class="op-here">{{ COMMON.current }}</span><span class="op-row__dots" aria-hidden="true"></span><span class="op-row__meta">{{ rowMeta(node) }}</span></button>
          <button v-if="node.type === 'volume'" type="button" class="op-row__fold" :aria-label="OVER.fold" :title="OVER.fold" :aria-expanded="!folded.has(node.id)" @click="toggle(node.id)">
            <span :class="{ 'op-row__shut': folded.has(node.id) }"><Glyph name="down" /></span></button><span v-else class="op-row__fold"></span>
        </div>
        <div v-if="!tree.length" class="op-none">{{ OVER.empty }}</div>
        <div v-if="!draft" class="op-add"><button type="button" class="ui-lk" @click="start('card')">{{ OVER.addCard }}</button><button type="button" class="ui-lk" @click="start('volume')">{{ OVER.addVolume }}</button></div>
        <div v-else class="op-form" role="group" :aria-label="CREATE[kind].title" @keydown="onKey"><b>{{ CREATE[kind].title }}</b>
          <CreateForm v-model="draft.now" :kind="kind" :where="CREATE.whereEnd" :names="names" :busy="draft.busy" :error="draft.error" @submit="submit" @cancel="cancel" /></div>
      </div>
    </section>`,
};
