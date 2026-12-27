import { computed, reactive, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { SayBar, dropDrafts, scaleOf, useDraft, useTask } from "../ui/index.js";
import { CHAPTER } from "./labels.js";

// 给一段提修改意见：选中的那几个字写在上面，下面一行意见，交上去 AI 只改这一段。打到一半的字留着。
const OpinionForm = {
  components: { SayBar },
  props: { keep: { type: String, required: true }, quote: { type: String, default: "" }, start: { type: String, default: "" }, send: { type: Function, required: true } },
  emits: ["close"],
  setup(props, { emit }) {
    const { draft, save, drop } = useDraft(() => props.keep, () => ({ text: "" }), { always: true });
    if (props.start && !draft.value.now.text) draft.value.now.text = props.start;
    const cancel = () => (drop(), emit("close"));
    const submit = async () => (await save(({ text }) => props.send(props.quote ? CHAPTER.quoted(props.quote, text.trim()) : text.trim()))) && emit("close");
    return { draft, cancel, submit, COMMON, CHAPTER };
  },
  template: `
    <div class="cp-op" @keydown.esc.stop="!$event.isComposing && cancel()">
      <div v-if="quote" class="cp-op__quote ui-serif ui-one" :title="quote">{{ quote }}</div>
      <SayBar v-model="draft.now.text" :hint="CHAPTER.opinion" :label="CHAPTER.pickEdit" :submit="CHAPTER.opinionTip" :busy="draft.busy" autofocus @submit="submit"><button type="button" class="cp-tb" @click="cancel">{{ COMMON.cancel }}</button></SayBar>
      <span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span>
    </div>`,
};

// 照意见改好的一段：改前、改后，要不要由他。重新修改是先不要这一版，把意见再写一句
const Revision = {
  props: { before: { type: String, required: true }, revision: { type: Object, required: true }, said: { type: String, default: "" }, answer: { type: Function, required: true }, again: { type: Function, required: true } },
  setup(props) {
    const { busy, error, run } = useTask();
    const take = (key) => run(() => props.answer(props.revision.id, key));
    // 不要了这一版，这一块就收走了：先拿住要做的下一件
    async function retry() {
      const { again } = props;
      if (await take("no")) again();
    }
    return { busy, error, take, retry, CHAPTER };
  },
  template: `
    <div class="cp-diff" role="group" :aria-label="CHAPTER.after">
      <div class="cp-diff__old ui-serif"><span>{{ CHAPTER.before }}</span>{{ before }}</div>
      <div class="cp-diff__new ui-serif"><span>{{ CHAPTER.after }}</span>{{ revision.after }}</div>
      <div class="cp-diff__acts"><span class="cp-diff__said ui-one" :title="said || revision.why">{{ said ? CHAPTER.said(said) : revision.why }}</span>
        <button type="button" class="cp-sb" :disabled="busy" @click="take('no')">{{ CHAPTER.keepOld }}</button><button type="button" class="cp-sb" :disabled="busy" @click="retry">{{ CHAPTER.again }}</button><button type="button" class="cp-pb" :disabled="busy" @click="take('yes')">{{ CHAPTER.take }}</button></div>
      <div v-if="revision.count > 1 || error" class="cp-diff__note"><span v-if="error" class="fm-warn" role="alert">{{ error }}</span><template v-else>{{ CHAPTER.together(revision.count) }}</template></div>
    </div>`,
};

// 一章的正文，一段一段排。平时：选中几个字浮出「修改这一段」，停在一段上右边也有「修改」。
// AI 改好的那一段下面摆着改前改后。editing 是整章一起改字（v-model 式的一组段落，由 ChapterPane 存）。
export default {
  components: { OpinionForm, Revision },
  directives: { autoGrow },
  props: {
    chapterId: { type: String, required: true },
    paras: { type: Array, required: true },
    writing: Boolean, // 正在逐字出来：末尾有闪的光标
    fixed: Boolean, // 现在不能提意见（正在写、断了、卡上正忙）
    editing: { type: Array, default: null }, // 正在改的每一段；没在改是 null
    waiting: { type: Array, default: () => [] }, // AI 正在改第几段
    revisions: { type: Map, required: true }, // model.js 的 revisionsOn
    send: { type: Function, required: true }, // (第几段, 意见) => Promise
    answer: { type: Function, required: true }, // (待处理的编号, "yes"｜"no") => Promise
  },
  setup(props) {
    const root = ref(null);
    const asking = ref(null); // 正在给哪一段写意见 { index, quote, start }
    const pick = ref(null); // 选中了几个字，「修改这一段」浮在哪 { index, quote, x, y }
    const said = reactive(new Map()); // 段的原文 → 刚才写的意见，改好了摆在旁边
    watch(() => props.chapterId, () => (asking.value = pick.value = null));
    watch(() => props.fixed, () => (pick.value = null));

    const ask = (index, more = {}) => {
      pick.value = null;
      asking.value = { index, quote: "", start: "", ...more };
    };
    const send = async (text) => {
      const { index } = asking.value;
      const before = props.paras[index];
      await props.send(index, text);
      said.set(before, text);
    };
    const again = (index) => ask(index, { start: said.get(props.paras[index]) || "" });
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
    return { root, asking, pick, said, ask, send, again, closeAsk, onSelect, canAsk, CHAPTER, COMMON };
  },
  template: `
    <div ref="root" class="cp-text" @mouseup="onSelect" @keyup.shift="onSelect">
      <template v-if="editing"><textarea v-for="(p, i) in editing" :key="i" v-auto-grow class="cp-para cp-para--edit" rows="1" :value="p" :aria-label="CHAPTER.paragraph" @input="editing[i] = $event.target.value"></textarea></template>
      <template v-for="(p, i) in paras" v-else :key="i">
        <p class="cp-para" :data-para="i">{{ p }}<span v-if="writing && i === paras.length - 1" class="cp-caret" aria-hidden="true"></span><button v-if="canAsk && !revisions.has(i) && !waiting.includes(i)" type="button" class="cp-para__op" @click="ask(i)">{{ COMMON.edit }}</button></p>
        <OpinionForm v-if="asking && asking.index === i" :key="i + asking.quote" :keep="'chapter:' + chapterId + '/op' + i" :quote="asking.quote" :start="asking.start" :send="send" @close="closeAsk" />
        <div v-if="waiting.includes(i)" class="cp-op cp-op--wait" role="status"><span class="ui-state__dots" aria-hidden="true"><i></i><i></i><i></i></span>{{ CHAPTER.revising }}</div>
        <Revision v-else-if="revisions.has(i)" :before="p" :revision="revisions.get(i)" :said="said.get(p) || ''" :answer="answer" :again="() => again(i)" />
      </template>
      <button v-if="pick" type="button" class="cp-pick" :style="{ left: pick.x + 'px', top: pick.y + 'px' }" @mousedown.prevent @mouseup.stop @click="ask(pick.index, { quote: pick.quote })">{{ CHAPTER.pickEdit }}</button>
    </div>`,
};
