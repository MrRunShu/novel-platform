import { computed, nextTick, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMPOSER } from "./labels.js";
import { Reason, reasonOf, useDraft } from "../ui/index.js";
import NotesTray from "./NotesTray.js";

const TEXT_MAX = 4000; // 一条消息的字数上限：再长既发不出去，也占满模型的上下文
const COUNT_FROM = 3600; // 快到上限才显示计数
const STOP_AFTER_MS = 600; // 停止钮刚在发送钮的位置上出现时不认点击：双击发送的第二下会落在它上面

// 输入框：标签、引用、要交给 AI 的清单、文字、下一步、发送或停止。
// 打到一半的话按对话记着，换到别的对话、刷新、关掉软件再回来都还在。AI 回复时照样能打字，只是不能发。发出去立刻清空；没发成（send 抛错）字放回来，原因写在下面。
export default {
  components: { NotesTray, Reason },
  directives: { autoGrow },
  props: {
    conversationId: { type: String, required: true }, // 空 = 新对话
    context: { type: Object, required: true }, // {place, quotes:[{id,label}], notes, handoff:{label, hint, disabled}|null}；handoff 是输入框左下角那个按钮：有意见时改完接着做，没有时是下一步
    replying: Boolean,
    stopping: Boolean,
    blocked: { type: String, default: "" }, // 下一步现在不能点的原因
    jobRunning: Boolean,
    send: { type: Function, required: true }, // (文字) => Promise，收下了才 resolve
  },
  emits: ["sent", "stop", "handoff", "only-notes", "drop-note", "drop-quote"],
  setup(props, { emit, expose }) {
    const { draft } = useDraft(() => `chat:${props.conversationId}/say`, () => "", { always: true, saved: true });
    const text = computed({ get: () => draft.value.now, set: (now) => (draft.value.now = now) });
    const input = ref(null);
    const error = ref("");
    const sending = ref(false);
    const trayOpen = ref(false);
    const notes = computed(() => props.context.notes || []);
    watch(() => notes.value.length, (n) => n || (trayOpen.value = false));

    const over = computed(() => text.value.length - TEXT_MAX);
    const canSend = computed(() => !!text.value.trim() && over.value <= 0 && !props.replying && !sending.value);
    const hint = computed(() => {
      if (over.value > 0) return COMPOSER.over(over.value);
      if (text.value.length >= COUNT_FROM) return `${text.value.length} / ${TEXT_MAX}`;
      if (props.replying) return text.value.trim() ? COMPOSER.wait : "";
      return props.blocked ? "" : props.context.handoff?.hint || "";
    });

    // 放一段字进来（退回、分叉、发送失败）：已经打的字不丢，接在后面
    async function fill(more) {
      text.value = text.value.trim() ? `${more}\n${text.value}` : more;
      await nextTick();
      input.value.focus();
    }
    expose({ fill });

    async function submit() {
      if (!canSend.value) return;
      const words = text.value.trim();
      sending.value = true;
      error.value = "";
      text.value = "";
      emit("sent");
      try {
        await props.send(words);
      } catch (e) {
        error.value = reasonOf(e);
        fill(words);
      } finally {
        sending.value = false;
      }
    }
    // 回车发送，Shift+回车换行；输入法选字的回车（有的浏览器只给 229）不算
    function onEnter(e) {
      if (e.shiftKey || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      submit();
    }

    let replyingSince = 0;
    watch(() => props.replying, (now) => now && (replyingSince = Date.now()), { immediate: true, flush: "sync" });
    const stop = () => Date.now() - replyingSince >= STOP_AFTER_MS && emit("stop");
    return { text, input, error, trayOpen, notes, over, canSend, hint, submit, onEnter, stop, COMPOSER };
  },
  template: `
    <div class="ch-in">
      <NotesTray v-if="trayOpen" :notes="notes" @drop="$emit('drop-note', $event)" />
      <div class="ch-tags">
        <span v-if="context.place" class="ch-tag" :title="context.place"><span class="ui-one">{{ context.place }}</span></span>
        <span v-for="q in context.quotes" :key="q.id" class="ch-tag ch-tag--quote" :title="q.label"><span class="ui-one">{{ q.label }}</span>
          <button type="button" :title="COMPOSER.dropQuote" :aria-label="COMPOSER.dropQuote" @click="$emit('drop-quote', q.id)">×</button></span>
        <template v-if="notes.length">
          <button type="button" class="ch-tag ch-tag--notes" :aria-expanded="trayOpen" @click="trayOpen = !trayOpen">{{ COMPOSER.notes(notes.length) }} {{ trayOpen ? '▾' : '▴' }}</button>
          <button type="button" class="ch-only" :title="COMPOSER.onlyNotesTip" :disabled="jobRunning" @click="$emit('only-notes')">{{ COMPOSER.onlyNotes(notes.length) }}</button>
        </template>
      </div>
      <textarea ref="input" v-model="text" v-auto-grow class="ch-ta" rows="1" :placeholder="COMPOSER.placeholder" :aria-label="COMPOSER.label" @keydown.enter="onEnter"></textarea>
      <div v-if="error" class="ch-fail" role="alert"><Reason :text="error" /></div>
      <div class="ch-send-row">
        <button v-if="context.handoff" type="button" class="ch-next" :class="notes.length ? 'ui-ai' : 'ui-b2'" :disabled="!!blocked || context.handoff.disabled" :title="blocked || context.handoff.hint" @click="$emit('handoff')">{{ notes.length ? COMPOSER.handoffNotes : context.handoff.label }}</button>
        <span class="ch-hint-text" :class="{ 'ch-hint-text--over': over > 0 }" :title="hint">{{ hint }}</span>
        <button v-if="replying" type="button" class="ch-send" :disabled="stopping" :title="COMPOSER.stop" :aria-label="COMPOSER.stop" @click="stop">
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><rect x="2" y="2" width="10" height="10" rx="2" fill="currentColor" /></svg></button>
        <button v-else type="button" class="ch-send" :disabled="!canSend" :title="COMPOSER.send" :aria-label="COMPOSER.send" @click="submit">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M4 7l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /></svg></button>
      </div>
    </div>`,
};
