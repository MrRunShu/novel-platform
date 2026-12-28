import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, watch } from "vue";
import { COMMON, EDITS } from "../labels/base.js";
import { EditMark, Reason, useDraft } from "../ui/index.js";
import { newDraft, queueCards } from "./cardQueue.js";
import { viewFor } from "./cards.js";
import { OWN, againNow, carryOver, modeOf, slotOf } from "./ideaEdits.js";
import { DOCK } from "./labels.js";
import Lines from "./Lines.js";
import { usePanel } from "./panelContext.js";

const REST = 12; // 底下还剩这么多没露出来，才说「下面还有」
const FLASH_MS = 1300;

// 摊开的一张。填到一半的内容、正在提交、没成的原因都按卡记着（ui/drafts.js）：收起、换到下一张再回来都还在。
// 要打不少字、要一处处挑的（AI 起草的几种、新建故事卡、改好的正文、新内容）另外记进浏览器，刷新也在
const SAVED = ["story", "newcomers"];
const Leaf = {
  components: { EditMark, Lines, Reason },
  props: { card: { type: Object, required: true }, act: { type: Function, required: true } },
  emits: ["fold"],
  setup(props) {
    const { card } = props;
    const writing = !!card.draft || !!card.edits || SAVED.includes(card.type);
    const { draft, save } = useDraft(() => `inbox:${slotOf(card)}/answer`, () => newDraft(card), { always: true, saved: writing });
    if (card.draft && draft.value.now.of !== card.draft.id) draft.value.now = carryOver(draft.value.now, card); // AI 换了一份，他改过的接上
    // 等的那件事做完了，「请等它完成」的红字不留着
    watch(() => [props.card.doing, props.card.busy], () => draft.value && (draft.value.error = ""));
    const leaf = ref(null);
    async function answer(reply) {
      // 重来、去问转折点怎么选，都要等 AI 想：想的时候、没想成时，他勾的、写的还在上面。定下了的，卡没了才清（app/desk.js）
      if (await save(() => props.act(props.card, reply), { keep: !!card.draft || reply.key === "redo" })) return;
      await nextTick();
      leaf.value?.lastElementChild.scrollIntoView({ block: "nearest" }); // 卡很长时原因在最下面
    }
    // 材料改过了：照现在的重写，他改过的照样带上。空框里没有 AI 写的，不用重写
    const stale = computed(() => (props.card.draft?.body.ideas?.length !== 0 && props.card.stale?.text) || "");
    function rewrite() {
      const reply = againNow(props.card.draft, draft.value.now);
      draft.value.now.asked = reply;
      answer(reply);
    }
    const byAi = computed(() => props.card.ai && !(props.card.draft?.kind === "chapter" && modeOf(props.card.draft, draft.value.now) === OWN));
    // 卡比地方长：标题和按钮不动，中间滚；底下还有没露出来的就说一声
    const more = ref(false);
    const look = () => leaf.value && (more.value = leaf.value.scrollHeight - leaf.value.scrollTop - leaf.value.clientHeight > REST);
    const sizes = new ResizeObserver(look);
    onMounted(() => [leaf.value, ...leaf.value.children].forEach((e) => sizes.observe(e)));
    onUpdated(look);
    onBeforeUnmount(() => sizes.disconnect());
    // 这张卡摆着的时候还有没读的：读完在上面说一声「已带上」。后来才摆出来的卡和那几处无关，不说
    const { edits, openEdits } = usePanel();
    const told = ref(false);
    watch(() => edits.value.unread, (n) => n && (told.value = true), { immediate: true });
    return { stale, rewrite, byAi, edits, openEdits, told, EDITS, draft, leaf, answer, more, look, view: viewFor(card), label: card.label || DOCK.kind[card.type], COMMON, DOCK };
  },
  template: `
    <div ref="leaf" data-scroll class="ch-leaf" :style="{ '--ch-more': JSON.stringify(DOCK.below) }" @scroll.passive="look" :class="{ 'ch-leaf--more': more, 'ch-leaf--err': card.type === 'error', 'ch-leaf--ai': byAi }" :data-card="card.type">
      <div class="ch-leaf__top"><div class="ch-leaf__head ui-mark-row">
        <span class="ch-tab"><svg v-if="card.type === 'error'" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M6 1.5 11 10.5H1L6 1.5zM6 5v2.6M6 9.1v.2" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" /></svg>{{ card.type === 'error' ? DOCK.errorTab : card.tab || (byAi ? DOCK.aiTab : DOCK.tab) }}</span>
        <span class="ch-leaf__kind ui-one" :title="card.from || null">{{ [label, card.from].filter(Boolean).join(' · ') }}</span><span v-if="card.progress" class="ch-leaf__kind">{{ DOCK.progress(card.progress.n, card.progress.of) }}</span>
        <span class="ui-sp"></span><EditMark :edits="edits" :say="EDITS.willCarry" :told="told" @open="openEdits" /><button type="button" class="ch-leaf__fold" @click="$emit('fold')">{{ COMMON.fold }}</button></div>
      <div v-if="card.title" class="ch-leaf__title" :class="{ 'ch-leaf__title--work': card.work }">{{ card.title }}</div></div>
      <Lines v-if="card.points" :rows="card.points" />
      <div v-else-if="card.body" class="ch-leaf__text"><Reason :text="card.body" /></div>
      <div v-if="card.busy && !card.can_revise" class="ch-dots" role="status">{{ DOCK.busy(card.busy) }}<i></i><i></i><i></i></div>
      <div v-if="stale" class="ch-stale" role="status"><span>{{ stale }}。</span><button type="button" class="ch-x ch-x--go" :disabled="draft.busy || !!card.busy" @click="rewrite">{{ DOCK.rewrite }}</button></div>
      <component :is="view" :card="card" :draft="draft.now" :busy="draft.busy" @answer="answer" />
      <div v-if="draft.error" class="ch-fail" role="alert"><Reason :text="draft.error" /></div>
    </div>`,
};

// 夹在记录和输入框之间的一页：现在要作者动手的那一件。只展开一张，其余写成「还有 N 件待处理 ›」。
// 处理完一张，下一张自己补上来；作者没理它、直接说话（foldTick 变了），它收成一行，不消失。
export default {
  components: { Leaf },
  props: {
    cards: { type: Array, required: true },
    act: { type: Function, required: true }, // (card, 回答) => Promise
    pinned: { type: Object, default: null }, // { id }：作者在别处点名要处理的那张。每点一次给一个新对象，同一张收起了也会再展开
    foldTick: { type: Number, default: 0 },
  },
  emits: ["inbox"],
  setup(props) {
    const queue = computed(() => queueCards(props.cards, props.pinned?.id));
    const card = computed(() => queue.value[0]);
    const rest = computed(() => Math.max(0, queue.value.length - 1));
    // 收起的是「这一张」：换了一张排到最前，自然是展开的
    const foldedId = ref("");
    const skipped = ref(false); // 他没理这张卡、直接说话了
    const fold = (byTalking = false) => ((foldedId.value = card.value?.id || ""), (skipped.value = byTalking));
    const unfold = () => (foldedId.value = "");
    watch(() => props.foldTick, () => fold(true));
    const slipText = computed(() => (skipped.value && (card.value.draft || card.value.type === "story") ? DOCK.skipped(card.value.label) : card.value.title || card.value.body));
    // 别处点名要他看的：展开，亮一下
    const flash = ref(false);
    let timer = null;
    watch(() => props.pinned, async () => {
      unfold();
      flash.value = false;
      clearTimeout(timer);
      await nextTick();
      flash.value = true;
      timer = setTimeout(() => (flash.value = false), FLASH_MS);
    });
    onBeforeUnmount(() => clearTimeout(timer));
    return { card, rest, flash, foldedId, fold, unfold, slipText, DOCK };
  },
  template: `
    <div v-if="card" class="ch-dock" :class="{ 'ch-dock--flash': flash }" role="region" :aria-label="DOCK.tab">
      <button v-if="card.id === foldedId" type="button" class="ch-slip" :class="{ 'ch-slip--err': card.type === 'error' }" aria-expanded="false" @click="unfold">
        <span class="ch-tab">{{ card.type === 'error' ? DOCK.errorTab : card.tab || DOCK.tab }}</span>
        <span class="ch-slip__text ui-one">{{ slipText }}</span><span class="ch-slip__go">{{ DOCK.unfold }}</span></button>
      <Leaf v-else :key="card.id" :card="card" :act="act" @fold="fold()" />
      <button v-if="rest" type="button" class="ch-more" @click="$emit('inbox')">{{ DOCK.more(rest) }}</button>
    </div>`,
};
