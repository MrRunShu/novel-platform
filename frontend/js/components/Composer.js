import { computed, nextTick, onMounted, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { ANNOTATION, draftsOf, hasIdeaDraft, isBodyNote } from "../annotations.js";
import { errorText } from "../api.js";
import { LABELS, SETTINGS } from "../labels.js";
import { addNote, chat, notesOf, quoteNow, removeNote, setQuote } from "../stores/chat.js";
import { changeSettings, loadSettings, settings, usableModels } from "../stores/settings.js";
import Icon from "./Icon.js";
import PopMenu from "./PopMenu.js";

const INPUT_MAX = 4000; // 一条消息的字数上限：再长既发不出去，也占满模型的上下文
const COUNT_FROM = 3600; // 接近上限才显示计数，平时不打扰
const NOTES_MAX = 10; // 一条消息最多带几条说明（后端同一个上限）
const STOP_AFTER_MS = 600; // 停止钮刚在发送钮的位置上出现时不认点击：双击发送的第二下会落在它上面

// 输入区：修饰器标签、引用条、补充说明条（scope 这个对话里待发的）、输入框、"交给 AI"、模型选择、发送/停止。
// 发送时把 {text, quote, modifier, notes} 和一个 restore 交给上层；busy 时发送钮变停止钮；locked（"交给 AI"在做事）时输入框禁用；AI 回复期间输入框可以打字，但不能发送。
// 输入框发送后立刻清空（等结果再清会让人以为没发出去）；请求被开流前拒绝时，上层调 restore 把字和引用放回来，不能让人白写。
export default {
  components: { Icon, PopMenu },
  directives: { autoGrow },
  props: {
    modifier: { type: Object, default: null }, // {ref, label}：这次说的话针对哪个对象
    scope: { type: String, default: "" }, // 这个对话；补充说明条按它取
    busy: Boolean,
    locked: Boolean,
    handover: Boolean, // 放不放"交给 AI"按钮：只有已有的故事卡页放
    handoverDisabled: Boolean, // 正在写章或规划，不能再点
  },
  emits: ["send", "stop", "handover"],
  setup(props, { emit }) {
    const text = ref("");
    const input = ref(null);
    const composing = ref(false); // 输入法组字中的回车是在选字，不是发送
    const modifierOn = ref(true);
    const quote = computed(quoteNow);
    watch(() => props.modifier?.ref, () => (modifierOn.value = true));
    onMounted(loadSettings); // 每次都重取：刚在设置里改过的要看得到
    // 别处请输入框里先放一句话（见 stores/chat.js 的 fill）：取走就清掉；框里已经写了字就不覆盖
    watch(
      () => (chat.fill?.novelId === chat.book && (chat.fill.anyPage || props.scope === "world") ? chat.fill : null),
      async (fill) => {
        if (!fill) return;
        chat.fill = null;
        if (!text.value.trim()) text.value = fill.text;
        else if (fill.anyPage && text.value !== fill.text) text.value += `\n${fill.text}`; // 那一句一定要放回来，已经打的字也不丢
        if (fill.quote && !quoteNow()) setQuote(fill.quote);
        await nextTick();
        input.value?.focus();
      },
      { immediate: true },
    );

    const canSend = computed(() => !!text.value.trim() && !props.busy && !props.locked && !tooMany.value);
    const placeholder = computed(() => {
      if (props.locked) return LABELS.composerBusy;
      return quote.value ? "想怎么改这一段？直接说" : "想改什么、想聊什么，直接说";
    });
    const using = computed(() => settings.data?.tasks.chat.using);
    const models = computed(() =>
      usableModels().map((m) => ({ ...m, on: m.provider === using.value?.provider && m.model === using.value?.model })),
    );
    const modelError = ref("");

    const nearLimit = computed(() => text.value.length >= COUNT_FROM);
    // 已经发给 AI、在等结果的批注（sending）聊天里已有那条消息，不再显示在输入框上方，也不随下一条消息发出
    const notes = computed(() => notesOf(props.scope).filter((n) => !n.sending));
    // 有批注条、保存过的批注草稿或没发的想法时"交给 AI"发金光：点它就是让 AI 按批注去改
    const flash = computed(() => notes.value.some((n) => n.kind === ANNOTATION) || draftsOf(props.scope).length > 0 || hasIdeaDraft(props.scope));

    // 聊天不会重写章：正文批注不随消息发出也不清，留在批注条里等"发送给 AI"
    const sendable = computed(() => notes.value.filter((n) => !isBodyNote(n)));
    const tooMany = computed(() => (sendable.value.length > NOTES_MAX ? LABELS.tooManyNotes(sendable.value.length, NOTES_MAX) : ""));

    function submit() {
      if (!canSend.value) return;
      const payload = {
        text: text.value.trim(),
        quote: quote.value,
        modifier: modifierOn.value ? props.modifier : null,
        notes: sendable.value,
      };
      const restore = () => {
        if (!text.value) text.value = payload.text; // 这期间已经写了新的，就不覆盖
        if (!quoteNow()) setQuote(payload.quote);
        payload.notes.forEach(addNote);
      };
      emit("send", payload, restore);
      text.value = "";
      if (payload.quote) setQuote(null); // 别的书里挂着的引用不动
      payload.notes.forEach((n) => removeNote(n.id));
    }
    function onEnter(e) {
      if (e.shiftKey || e.isComposing || composing.value || e.keyCode === 229) return;
      e.preventDefault();
      submit();
    }
    let busySince = 0;
    watch(
      () => props.busy,
      (busy) => busy && (busySince = Date.now()),
      { immediate: true, flush: "sync" },
    );
    function stopReply() {
      if (Date.now() - busySince >= STOP_AFTER_MS) emit("stop");
    }

    // AI 回复期间可以先打字（发送钮是停止钮、回车不发送）；"交给 AI"在做事（locked）时才禁用。回复结束后把光标还给输入框
    watch(
      () => props.busy,
      async (busy) => {
        if (busy) return;
        await nextTick();
        if (!props.locked) input.value?.focus();
      },
    );

    // 只换「对话」用的模型。成功才收起菜单；失败留着，原因就显示在菜单里
    async function pickModel({ provider, model }, close) {
      modelError.value = "";
      try {
        await changeSettings("PUT", "/tasks/chat", { provider, model, effort: "" });
        close();
      } catch (e) {
        modelError.value = errorText(e);
      }
    }

    return {
      chat, quote, tooMany, LABELS, notes, flash, removeNote, text, input, composing, modifierOn, nearLimit, canSend, placeholder, settings, using, models, modelError, SETTINGS, submit, stopReply, onEnter, setQuote, pickModel, INPUT_MAX,
    };
  },
  template: `
    <div class="composer-wrap">
      <div class="composer">
        <div v-if="quote" class="composer__quote">
          <span class="composer__quote-text">引用 · {{ quote.text }}</span>
          <button type="button" class="composer__x" aria-label="去掉引用" @click="setQuote(null)">×</button>
        </div>
        <div v-if="notes.length" class="composer__notes">
          <div v-for="n in notes" :key="n.id" class="composer__note">
            <span class="composer__quote-text">{{ LABELS.noteChip(n.label, n.text) }}</span>
            <button type="button" class="composer__x" :aria-label="LABELS.removeNote" @click="removeNote(n.id)">×</button>
          </div>
        </div>
        <p v-if="tooMany" class="form-error composer__over" role="alert">{{ tooMany }}</p>
        <div v-if="modifier && modifierOn" class="composer__chip-row">
          <span class="composer__chip"><span class="composer__chip-text" :title="modifier.label">{{ modifier.label }}</span><button type="button" class="composer__x" aria-label="去掉这个标签" @click="modifierOn = false">×</button></span>
        </div>
        <label for="chat-in" class="sr-only">对 AI 说</label>
        <textarea id="chat-in" ref="input" v-model="text" v-auto-grow class="composer__input" rows="1" :placeholder="placeholder" :maxlength="INPUT_MAX"
                  :disabled="locked" @keydown.enter="onEnter"
                  @compositionstart="composing = true" @compositionend="composing = false"></textarea>
        <p v-if="nearLimit" class="composer__count">{{ text.length }} / {{ INPUT_MAX }}<template v-if="text.length >= INPUT_MAX">，已到上限</template></p>
        <div class="composer__foot">
          <button v-if="handover" type="button" class="honey" :class="{ 'honey--flash': flash }" :disabled="handoverDisabled" @click="$emit('handover')"><Icon name="sparkle" :size="18" />交给 AI</button>

          <div class="composer__right">
            <PopMenu v-if="settings.data || settings.error" align="right" :width="300">
              <template #trigger="{ open, toggle }">
                <button type="button" class="model-btn" :aria-expanded="open" @click="toggle">{{ using?.model ?? SETTINGS.noModel }}<Icon name="down" :size="14" :stroke="2.4" /></button>
              </template>
              <template #default="{ close }">
                <p v-if="modelError || settings.error" class="pop__error" role="alert">
                  <Icon name="warn" :size="16" :stroke="1.8" /><span>{{ modelError || settings.error }}</span>
                </p>
                <button v-for="m in models" :key="m.key" type="button" class="pop__item lit" :class="{ 'pop__item--on': m.on }" @click="pickModel(m, close)">
                  <span>{{ m.label }}</span><span v-if="m.on" class="pop__check">✓</span>
                </button>
                <a class="pop__item lit" href="#/settings">{{ SETTINGS.open }}</a>
              </template>
            </PopMenu>
            <button v-if="busy" type="button" class="send-btn" aria-label="停止" @click="stopReply"><Icon name="stop" :size="18" /></button>
            <button v-else type="button" class="send-btn" aria-label="发送" :disabled="!canSend" @click="submit"><Icon name="send" :size="20" :stroke="2.2" /></button>
          </div>
        </div>
      </div>
    </div>`,
};
