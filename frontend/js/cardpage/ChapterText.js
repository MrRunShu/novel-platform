import { computed, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { isWanted, useFix } from "../chatpanel/fixes.js";
import { SayBar, dropDrafts, savedIn, scaleOf, useDraft } from "../ui/index.js";
import { CHAPTER } from "./labels.js";

// 给一段提修改意见：选中的那几个字写在上面，下面一行意见，交上去 AI 只改这一段。打到一半的字留着，刷新也在。
const OpinionForm = {
  components: { SayBar },
  props: { keep: { type: String, required: true }, quote: { type: String, default: "" }, send: { type: Function, required: true } },
  emits: ["close"],
  setup(props, { emit }) {
    const { draft, save, drop } = useDraft(() => props.keep, () => ({ text: "", quote: "" }), { always: true, saved: true });
    if (props.quote) draft.value.now.quote = props.quote;
    const quote = computed(() => draft.value.now.quote);
    const cancel = () => (drop(), emit("close"));
    const submit = async () => (await save(({ text }) => props.send(quote.value ? CHAPTER.quoted(quote.value, text.trim()) : text.trim()))) && emit("close");
    return { draft, quote, cancel, submit, COMMON, CHAPTER };
  },
  template: `
    <div class="cp-op" @keydown.esc.stop="!$event.isComposing && cancel()">
      <div v-if="quote" class="cp-op__quote ui-serif ui-one" :title="quote">{{ quote }}</div>
      <SayBar v-model="draft.now.text" :hint="CHAPTER.opinion" :label="CHAPTER.pickEdit" :submit="CHAPTER.opinionTip" :busy="draft.busy" autofocus @submit="submit"><button type="button" class="cp-tb" @click="cancel">{{ COMMON.cancel }}</button></SayBar>
      <span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span>
    </div>`,
};

// 照意见改好的一段，就地看改前、改后。这里去掉的一处，右边那张卡上的勾一起去掉；点那张卡的「采用」才写进正文
const Revision = {
  props: { revision: { type: Object, required: true } },
  setup(props) {
    const { draft } = useFix(() => props.revision.itemId);
    const on = computed(() => isWanted(draft.value.now, props.revision.edit));
    const toggle = () => (draft.value.now.off[props.revision.edit.id] = on.value);
    return { on, toggle, CHAPTER };
  },
  template: `
    <div class="cp-diff" :class="{ 'cp-diff--no': !on }" role="group" :aria-label="CHAPTER.after" data-fix>
      <div class="cp-diff__old ui-serif"><span>{{ CHAPTER.before }}</span>{{ revision.edit.before }}</div>
      <div class="cp-diff__new ui-serif"><span>{{ CHAPTER.after }}</span>{{ revision.edit.after || CHAPTER.cut }}</div>
      <div class="cp-diff__acts"><span class="cp-diff__said">{{ on ? CHAPTER.willSwap : CHAPTER.keepOld }}</span>
        <button type="button" class="cp-sb" @click="toggle">{{ on ? CHAPTER.refuse : CHAPTER.want }}</button></div>
    </div>`,
};

// 一章的正文，一段一段排。平时：选中几个字浮出「修改这一段」，停在一段上右边也有「修改」。
// AI 正在改的几段标着改到哪了，改好的那一段换成改前改后。editing 是整章一起改字（v-model 式的一组段落，由 ChapterPane 存）。
export default {
  components: { OpinionForm, Revision },
  directives: { autoGrow },
  props: {
    chapterId: { type: String, required: true },
    paras: { type: Array, required: true },
    writing: Boolean, // 正在逐字出来：末尾有闪的光标
    fixed: Boolean, // 现在不能提意见（正在写、断了、卡上正忙）
    editing: { type: Array, default: null }, // 正在改的每一段；没在改是 null
    waiting: { type: Map, required: true }, // AI 正在改的：第几段 → waiting｜doing｜done｜stuck
    revisions: { type: Map, required: true }, // model.js 的 revisionsOn
    send: { type: Function, required: true }, // (第几段, 意见) => Promise
  },
  setup(props) {
    const root = ref(null);
    const asking = ref(null); // 正在给哪一段写意见 { index, quote }
    const pick = ref(null); // 选中了几个字，「修改这一段」浮在哪 { index, quote, x, y }
    // 写到一半的那一句还在：换了页、刷新、改到一半停了，回来接着写
    const unsent = () => savedIn(`chapter:${props.chapterId}`).map((x) => /^op(\d+)$/.exec(x)?.[1]).find((n) => n && n < props.paras.length);
    watch(() => [props.chapterId, props.fixed], ([id, fixed], before) => {
      pick.value = null;
      if (id !== before?.[0]) asking.value = null;
      if (!fixed && !asking.value && unsent()) asking.value = { index: Number(unsent()), quote: "" };
    }, { immediate: true });

    const ask = (index, more = {}) => {
      pick.value = null;
      asking.value = { index, quote: "", ...more };
    };
    const send = (text) => props.send(asking.value.index, text);
    function closeAsk() {
      if (asking.value) dropDrafts(`chapter:${props.chapterId}/op${asking.value.index}`);
      asking.value = null;
    }
    // 选中了几个字：浮出按钮。跨了几段的，算开头那一段
    function onSelect() {
      pick.value = null;
      const sel = window.getSelection();
      const text = String(sel).trim();
      if (!text || props.fixed || props.editing) return;
      const range = sel.getRangeAt(0);
      const para = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement).closest("[data-para]");
      if (!para || !root.value.contains(para)) return;
      const index = Number(para.dataset.para);
      const box = range.getBoundingClientRect();
      const own = root.value.getBoundingClientRect();
      const k = scaleOf(root.value);
      pick.value = { index, quote: props.paras[index].includes(text) ? text : "", x: (box.left + box.width / 2 - own.left) / k, y: (box.top - own.top) / k - 6 };
    }
    const canAsk = computed(() => !props.fixed && !props.editing);
    return { root, asking, pick, ask, send, closeAsk, onSelect, canAsk, CHAPTER, COMMON };
  },
  template: `
    <div ref="root" class="cp-text" @mouseup="onSelect" @keyup.shift="onSelect">
      <template v-if="editing"><textarea v-for="(p, i) in editing" :key="i" v-auto-grow class="cp-para cp-para--edit" rows="1" :value="p" :aria-label="CHAPTER.paragraph" @input="editing[i] = $event.target.value"></textarea></template>
      <template v-for="(p, i) in paras" v-else :key="i">
        <Revision v-if="revisions.has(i) && !waiting.has(i)" :data-para="i" :revision="revisions.get(i)" />
        <p v-else class="cp-para" :class="waiting.has(i) && ['cp-para--wait', { 'cp-para--now': waiting.get(i) === 'doing' }]" :data-para="i">{{ p }}<span v-if="writing && i === paras.length - 1" class="cp-caret" aria-hidden="true"></span><span v-if="waiting.has(i)" class="cp-para__state" role="status">{{ CHAPTER.state[waiting.get(i)] }}</span><button v-else-if="canAsk" type="button" class="cp-para__op" @click="ask(i)">{{ COMMON.edit }}</button></p>
        <OpinionForm v-if="asking && asking.index === i && !waiting.has(i) && !revisions.has(i)" :key="i + asking.quote" :keep="'chapter:' + chapterId + '/op' + i" :quote="asking.quote" :send="send" @close="closeAsk" />
      </template>
      <button v-if="pick" type="button" class="cp-pick" :style="{ left: pick.x + 'px', top: pick.y + 'px' }" @mousedown.prevent @mouseup.stop @click="ask(pick.index, { quote: pick.quote })">{{ CHAPTER.pickEdit }}</button>
    </div>`,
};
