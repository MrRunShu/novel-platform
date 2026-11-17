import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useBookNaming } from "../bookNaming.js";
import { useChatSession } from "../chatSession.js";
import { chatItems } from "../flowRows.js";
import { useFlowSession } from "../flowSession.js";
import { latestOnly } from "../latest.js";
import { renderMarkdown } from "../markdown.js";
import { useGoto } from "../navigation.js";
import { chat } from "../stores/chat.js";
import ChatCard from "./ChatCard.js";
import Composer from "./Composer.js";
import ErrorNotice from "./ErrorNotice.js";
import FlowTrail from "./FlowTrail.js";

// AI 气泡里的文字按 Markdown 画（renderMarkdown 已净化）；用户自己的话仍是纯文本。
// 流式追加时每 THROTTLE 毫秒最多重渲染一次（长回复每个字都重渲染会卡），封口（streaming 变假）立刻渲染最后一次。
// 库还没加载好 / 第一次渲染前先按纯文本显示（插值，自动转义）；没闭合的标记（只来了 `**加`）marked 当字面处理，闭合后才变成加粗。
const THROTTLE = 80;
const AiText = {
  props: { text: { type: String, required: true }, streaming: Boolean },
  setup(props) {
    const html = ref("");
    let timer = null;
    async function render() {
      timer = null;
      const t = props.text;
      const out = await renderMarkdown(t);
      if (t === props.text) {
        html.value = out;
      }
    }
    watch(
      () => [props.text, props.streaming],
      () => {
        if (!props.streaming) {
          clearTimeout(timer);
          render();
        } else timer ??= setTimeout(render, THROTTLE);
      },
      { immediate: true },
    );
    onBeforeUnmount(() => clearTimeout(timer));
    return { html };
  },
  template: `<div class="ai-md md" :class="{ 'ai-md--live': streaming }"><div v-if="html" v-html="html"></div><template v-else>{{ text }}</template></div>`,
};

// 与 AI 聊：对话区 + 输入区。对话本身的逻辑在 chatSession.js，这里只管画出来和滚动。
// scope 决定是哪个对话（world、volume:<卷 id>、card:<卡 id>）；modifier 是当前页面的对象，随消息一起发。
// flow 为真时，这个对话里还有一条补完流程（scope 同名）：steps 是它的站 [{id,title,done}]。
// 一打开聊天放什么，由页面给的 ready / autoStart / offer 决定（见 flowSession.open）：ready 为真才决定（页面数据到了）；
// autoStart 为真自动开始；offer 是"现在补吗 / 继续吗"那张确认卡的文案。
// "交给 AI"三项的动作在这里处理，因为流程的暂停卡、状态都在这个对话的消息流里。
export default {
  components: { AiText, ChatCard, Composer, ErrorNotice, FlowTrail },
  props: {
    novelId: { type: String, required: true },
    scope: { type: String, required: true },
    modifier: { type: Object, default: null },
    flow: Boolean,
    steps: { type: Array, default: () => [] },
    ready: { type: Boolean, default: true },
    autoStart: Boolean,
    offer: { type: Object, default: null }, // {ask:{text,label}, resume:{text(title),label}|null}
    visit: { type: String, default: "" }, // 有值：每次进入都自动开始一次（见 flowSession.autoStart）
  },
  emits: ["changed", "flow-done"],
  setup(props, { emit }) {
    const { go } = useGoto();
    const session = useChatSession(
      () => ({ novelId: props.novelId, scope: props.scope }),
      { changed: () => emit("changed"), go, flow: (res) => flow.take(res) },
    );
    const naming = useBookNaming(session, () => props.novelId);
    const flow = useFlowSession(session, () => ({ novelId: props.novelId, scope: props.scope }), {
      changed: () => emit("changed"),
      done: (res) => {
        emit("flow-done", res);
        if (props.scope === "world" && !res.discarded) naming.askLast();
      },
      beforeAutoStart: () => (props.scope === "world" ? naming.askFirst() : undefined),
    });

    // 先还原聊天历史，再放流程相关的卡：load 会清空消息。
    // 没有流程的对话也要重置流程状态（上一个对话的忙碌、暂停、等待输入不能带过来）；连续换对话时只有最后一次能标记"还原完了"
    const settled = ref(false);
    let opened = false; // 每次打开（每个对话）只决定一次放什么；之后页面数据变了也不再提
    const beginRestore = latestOnly();
    watch(
      () => [props.novelId, props.scope],
      async () => {
        const isLatest = beginRestore();
        settled.value = false;
        opened = false;
        flow.reset();
        naming.reset();
        await session.load();
        if (isLatest()) settled.value = true;
      },
      { immediate: true },
    );
    onBeforeUnmount(session.stop); // 离开页面就中止发送，后端会保留已记录的内容

    const queueFrom = (i) => (i < 0 ? [] : props.steps.slice(i).map((s) => s.id));
    const nextIndex = computed(() => props.steps.findIndex((s) => !s.done));
    const handoverLabel = computed(() => props.steps[nextIndex.value]?.title ?? "");
    watch(
      [settled, () => props.ready],
      ([loaded, ready]) => {
        if (!props.flow || !loaded || !ready || opened) return;
        opened = true;
        flow.open({ auto: props.autoStart, queue: queueFrom(props.autoStart ? 0 : nextIndex.value), visit: props.visit, offer: props.offer });
      },
      { immediate: true },
    );

    // 页面放进信箱的消息：对话加载完才取（load 会清空消息），取走后从信箱删掉
    watch(
      [settled, () => chat.outbox.length],
      () => {
        if (!settled.value) return;
        const mine = (m) => m.novelId === props.novelId && m.scope === props.scope;
        chat.outbox.filter(mine).forEach((m) => session.add(m.message));
        chat.outbox = chat.outbox.filter((m) => !mine(m));
      },
      { immediate: true },
    );
    const onHandover = (kind) => ({ walk: () => flow.walk(queueFrom(nextIndex.value)), rest: flow.rest, self: flow.self })[kind]();
    const locked = computed(() => session.pending.value || flow.busy.value);
    const restDisabled = computed(() => !flow.paused.value || flow.paused.value.kind !== "question" || flow.paused.value.mustAsk);
    const replyTo = (m, v) => (m.payload.source === "flow" ? flow.answer(m, v) : session.answer(m, v));

    // 用户往上翻看旧消息时不强拉到底：离底部不到 40px 算"在底部"，跟随；往上滚过就不拉
    const list = ref(null);
    let stick = true;
    let lastTop = 0; // 上一次看到的 scrollTop 和 scrollHeight：滚动事件有时比内容变化晚到，
    let lastHeight = 0; // 靠它们在跟随前发现用户刚滚过（往上：不拉；滚到了旧内容的底：恢复跟随）
    const gapOf = (el) => el.scrollHeight - el.scrollTop - el.clientHeight;
    // 换页面时对话区会被拆掉，滚动事件和排队的滚动可能晚到一步：元素没了就算了
    const toBottom = () => {
      const el = list.value;
      if (!el) return;
      el.scrollTop = el.scrollHeight;
      remember(el);
    };
    const remember = (el) => {
      lastTop = el.scrollTop;
      lastHeight = el.scrollHeight;
    };
    const onScroll = () => {
      const el = list.value;
      if (!el) return;
      stick = gapOf(el) < 40;
      remember(el);
    };
    // 跟随滚动只在这一处：对话区里任何内容变化（新行、流式文字、Markdown 渲染完、折起展开）都在 stick 时滚到底
    let follow = null;
    function onChange() {
      const el = list.value;
      if (!el) return;
      if (Math.abs(el.scrollTop - lastTop) > 1 && el.scrollHeight >= lastHeight) stick = lastHeight - el.scrollTop - el.clientHeight < 40;
      if (stick) toBottom();
      else remember(el);
    }
    onMounted(() => {
      follow = new MutationObserver(onChange);
      follow.observe(list.value, { childList: true, subtree: true, characterData: true, attributes: true });
    });
    onBeforeUnmount(() => follow?.disconnect());
    function send(payload, restore) {
      stick = true;
      if (flow.waitingIdea.value) flow.sendIdea(payload.text);
      else {
        flow.fold();
        session.send(payload, restore);
      }
      nextTick(toBottom);
    }

    const { messages, busy, undo, retry, stop } = session;
    const items = computed(() => chatItems(messages.value));
    const flowing = computed(() => flow.busy.value || flow.paused.value?.kind === "question");
    return { messages, items, flowing, busy, undo, retry, stop, flow, list, onScroll, send, handoverLabel, onHandover, locked, restDisabled, replyTo };
  },
  template: `
    <section class="chat" aria-label="和 AI 对话">
      <div ref="list" class="chat__list" role="log" @scroll="onScroll">
        <p v-if="!messages.length" class="chat__empty">还没有对话。想改什么、想聊什么，直接在下面说。</p>
        <template v-for="it in items" :key="it.key">
          <FlowTrail v-if="it.kind === 'trail'" :rows="it.rows" />

          <div v-else-if="it.m.kind === 'user'" class="bubble bubble--me">
            <span v-if="it.m.quote" class="bubble__quote">引用 · {{ it.m.quote.text }}</span>{{ it.m.text }}
          </div>

          <div v-else-if="it.m.kind === 'ai' && it.m.wait" class="bubble bubble--ai" role="status">{{ it.m.wait }}<span class="trail__dots" aria-hidden="true"><i></i><i></i><i></i></span></div>

          <div v-else-if="it.m.kind === 'ai'" class="bubble bubble--ai bubble--md"><AiText :text="it.m.text" :streaming="!!it.m.streaming" /></div>

          <div v-else-if="it.m.kind === 'change'" class="row" :class="{ 'row--undone': it.m.state === 'undone' }">
            <div class="row__line">
              <span class="row__text">{{ it.m.state === 'undone' ? '已撤销' : it.m.verb }}：{{ it.m.what }}</span>
              <button v-if="it.m.state === 'applied'" type="button" class="row__undo" :disabled="it.m.busy" @click="undo(it.m)">撤销</button>
            </div>
            <p v-if="it.m.reason" class="row__reason">{{ it.m.reason }}</p>
          </div>

          <div v-else-if="it.m.kind === 'note'" class="row row--note"><div class="row__line"><span class="row__text">{{ it.m.text }}</span></div></div>

          <ErrorNotice v-else-if="it.m.kind === 'error'" :text="it.m.text" :on-retry="it.m.onRetry ?? (it.m.retryable ? () => retry(it.m) : undefined)" :on-discard="it.m.onDiscard" />

          <ChatCard v-else-if="it.m.kind === 'card'" :payload="it.m.payload" :novel-id="novelId" :on-reply="(v) => replyTo(it.m, v)" />
        </template>
      </div>
      <Composer :modifier="modifier" :handover-label="handoverLabel" :busy="busy" :locked="locked" :waiting="flow.busy.value" :allow-empty="!!flow.waitingIdea.value"
                :flowing="flowing" :rest-disabled="restDisabled" @send="send" @stop="stop" @handover="onHandover" />
    </section>`,
};
