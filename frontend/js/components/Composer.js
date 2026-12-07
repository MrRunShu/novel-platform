import { computed, nextTick, onMounted, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { ANNOTATION, draftsOf, hasIdeaDraft, isBodyNote } from "../annotations.js";
import { LABELS } from "../labels.js";
import { addNote, chat, chooseModel, loadModel, notesOf, quoteNow, removeNote, setQuote } from "../stores/chat.js";
import Icon from "./Icon.js";
import PopMenu from "./PopMenu.js";

const INPUT_MAX = 4000; // 一条消息的字数上限：再长既发不出去，也占满模型的上下文
const COUNT_FROM = 3600; // 接近上限才显示计数，平时不打扰
const NOTES_MAX = 10; // 一条消息最多带几条说明（后端同一个上限）
const STOP_AFTER_MS = 600; // 停止钮刚在发送钮的位置上出现时不认点击：双击发送的第二下会落在它上面

// 输入区：修饰器标签、引用条、补充说明条（scope 这个对话里待发的）、输入框、"交给 AI"、模型选择、发送/停止。
// 发送时把 {text, quote, modifier, notes} 和一个 restore 交给上层；busy 时发送钮变停止钮；locked（补完流程在写）时输入框禁用。
// 输入框发送后立刻清空（等结果再清会让人以为没发出去）；请求被开流前拒绝时，上层调 restore 把字和引用放回来，不能让人白写。
export default {
  components: { Icon, PopMenu },
  directives: { autoGrow },
  props: {
    modifier: { type: Object, default: null }, // {ref, label}：这次说的话针对哪个对象
    scope: { type: String, default: "" }, // 这个对话；补充说明条按它取
    handoverLabel: { type: String, default: "" }, // "AI 带我走：从xxx开始"里的 xxx；没有就不显示这一项
    busy: Boolean,
    locked: Boolean,
    waiting: Boolean, // 等流程的回复：locked 的另一种原因，输入框提示不一样
    allowEmpty: Boolean, // "AI 带我走"在问"有什么想跟我说的吗"：空着发送也行
    flowing: Boolean, // 补完流程待答或进行中：平时的提示词改成"想到什么，直接说"
    restDisabled: Boolean, // 没有进行中的流程可以交给 AI 定时，"剩下的你来定"不可点
    handoverMode: { type: String, default: "menu" }, // menu：三项菜单（整卷页、世界观页、新建卡页）；single：已有的故事卡页上的单一动作，没有菜单、不变名不变色；none：这页没有可交给 AI 的事（线库页），不放按钮
    handoverDisabled: Boolean, // single 时：正在写章或规划，不能再点
  },
  emits: ["send", "stop", "handover"],
  setup(props, { emit }) {
    const text = ref("");
    const input = ref(null);
    const composing = ref(false); // 输入法组字中的回车是在选字，不是发送
    const modifierOn = ref(true);
    const quote = computed(quoteNow);
    watch(() => props.modifier?.ref, () => (modifierOn.value = true));
    onMounted(loadModel);
    // 别处请世界观聊天的输入框里先放一句话（见 stores/chat.js 的 fill）：取走就清掉；框里已经写了字就不覆盖
    watch(
      () => (props.scope === "world" && chat.fill?.novelId === chat.book ? chat.fill : null),
      async (fill) => {
        if (!fill) return;
        chat.fill = null;
        if (!text.value.trim()) text.value = fill.text;
        await nextTick();
        input.value?.focus();
      },
      { immediate: true },
    );

    const canSend = computed(() => (props.allowEmpty || !!text.value.trim()) && !props.busy && !props.locked && !tooMany.value);
    const placeholder = computed(() => {
      if (props.waiting) return LABELS.composerBusy;
      if (props.allowEmpty) return "说一句想法；没有就直接发送";
      if (quote.value) return "想怎么改这一段？直接说";
      return props.flowing ? "想到什么，直接说" : "想改什么、想聊什么，直接说";
    });
    const modelLabel = computed(
      () => chat.model.options.find((o) => o.id === chat.model.current?.provider)?.label ?? chat.model.current?.provider ?? "选择模型",
    );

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

    // 发送期间输入框是禁用的，结束后把光标还给它
    watch(
      () => props.busy,
      async (busy) => {
        if (busy) return;
        await nextTick();
        if (!props.locked) input.value?.focus();
      },
    );

    // 成功才收起菜单；失败留着，原因就显示在菜单里
    async function pickModel(option, close) {
      if (await chooseModel(option)) close();
    }

    return {
      chat, quote, tooMany, LABELS, notes, flash, removeNote, text, input, composing, modifierOn, nearLimit, canSend, placeholder, modelLabel, submit, stopReply, onEnter, setQuote, pickModel, loadModel, INPUT_MAX,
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
                  :disabled="busy || locked" @keydown.enter="onEnter"
                  @compositionstart="composing = true" @compositionend="composing = false"></textarea>
        <p v-if="nearLimit" class="composer__count">{{ text.length }} / {{ INPUT_MAX }}<template v-if="text.length >= INPUT_MAX">，已到上限</template></p>
        <div class="composer__foot">
          <button v-if="handoverMode === 'single'" type="button" class="honey" :class="{ 'honey--flash': flash }" :disabled="handoverDisabled" @click="$emit('handover', 'assign')"><Icon name="sparkle" :size="18" />交给 AI</button>
          <PopMenu v-else-if="handoverMode === 'menu'" :width="310">
            <template #trigger="{ open, toggle }">
              <button type="button" class="honey" :aria-expanded="open" @click="toggle"><Icon name="sparkle" :size="18" />交给 AI</button>
            </template>
            <template #default="{ close }">
              <button v-if="handoverLabel" type="button" class="pop__item pop__item--tall pop__item--honey" @click="close(); $emit('handover', 'walk')">AI 带我走：从「{{ handoverLabel }}」开始</button>
              <button type="button" class="pop__item pop__item--tall lit" :disabled="restDisabled" :title="restDisabled ? '要有一张等你回答的补完问题卡才能用' : ''" @click="close(); $emit('handover', 'rest')">剩下的你来定</button>
              <button type="button" class="pop__item pop__item--tall pop__item--muted lit" @click="close(); $emit('handover', 'self')">先自己来</button>
            </template>
          </PopMenu>

          <div class="composer__right">
            <PopMenu v-if="chat.model.options.length || chat.model.error" align="right" :width="200">
              <template #trigger="{ open, toggle }">
                <button type="button" class="model-btn" :aria-expanded="open" @click="toggle">{{ modelLabel }}<Icon name="down" :size="14" :stroke="2.4" /></button>
              </template>
              <template #default="{ close }">
                <p v-if="chat.model.error" class="pop__error" role="alert">
                  <Icon name="warn" :size="16" :stroke="1.8" /><span>{{ chat.model.error }}</span>
                  <button v-if="!chat.model.options.length" type="button" class="soft-btn" @click="loadModel">重试</button>
                </p>
                <button v-for="o in chat.model.options" :key="o.id" type="button" class="pop__item lit"
                        :class="{ 'pop__item--on': o.id === chat.model.current?.provider }" :disabled="!o.has_key"
                        :title="o.has_key ? '' : '未配置密钥'" @click="pickModel(o, close)">
                  <span>{{ o.label }}<span v-if="!o.has_key" class="pop__hint">未配置密钥</span></span>
                  <span v-if="o.id === chat.model.current?.provider" class="pop__check">✓</span>
                </button>
              </template>
            </PopMenu>
            <button v-if="busy" type="button" class="send-btn" aria-label="停止" @click="stopReply"><Icon name="stop" :size="18" /></button>
            <button v-else type="button" class="send-btn" aria-label="发送" :disabled="!canSend" @click="submit"><Icon name="send" :size="20" :stroke="2.2" /></button>
          </div>
        </div>
      </div>
    </div>`,
};
