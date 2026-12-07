import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useChatSession } from "../chatSession.js";
import { chatItems } from "../flowRows.js";
import { useFlowSession } from "../flowSession.js";
import { CHAT_SESSIONS, LABELS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { renderMarkdown } from "../markdown.js";
import { useGoto } from "../navigation.js";
import { useBookPitch } from "../pitchSession.js";
import { useAbilityProposal } from "../abilities/abilityProposal.js";
import { useSuggestionHistory, useSuggestions } from "../suggestionSession.js";
import { errorText } from "../api.js";
import { addNote, chat, refreshSuggestions, requestStation } from "../stores/chat.js";
import { chatSessions, createSession, loadSessions, markUsed, sessionOf } from "../stores/chatSessions.js";
import ChatCard from "./ChatCard.js";
import PitchCards from "./PitchCards.js";
import ChatSessions from "./ChatSessions.js";
import Composer from "./Composer.js";
import ErrorNotice from "./ErrorNotice.js";
import FlowTrail from "./FlowTrail.js";
import QuestionCard from "./QuestionCard.js";
import ResumeEntry from "./ResumeEntry.js";
import SuggestionCard from "./SuggestionCard.js";
import WriteStatus from "./WriteStatus.js";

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
// 对话（session）属于这本书，由顶上的对话列表选，换页面不变；scope 是作者此刻在哪个页面（world、volume:<卷 id>、card:<卡 id>），
// 随每条消息发给后端决定 AI 有哪些工具，页面的流程、建议卡、批注也都跟着它走；modifier 是当前页面的对象，随消息一起发。
// 没有对话时先显示空聊天，作者发第一句话时才建一个（所以列表里没有空对话）。
// flow 为真时，这个页面的聊天里还有一条补完流程（scope 同名）：steps 是它的站 [{id,title,done}]。
// 一打开聊天放什么，由页面给的 ready / autoStart / offer 决定（见 flowSession.open）：ready 为真才决定（页面数据到了）；
// autoStart 为真自动开始；offer 是"现在补吗 / 继续吗"那张确认卡的文案。
// "交给 AI"三项的动作在这里处理，因为流程的暂停卡、状态都在这个对话的消息流里。
export default {
  components: { AiText, ChatCard, ChatSessions, Composer, ErrorNotice, FlowTrail, PitchCards, QuestionCard, ResumeEntry, SuggestionCard, WriteStatus },
  props: {
    novelId: { type: String, required: true },
    scope: { type: String, required: true },
    modifier: { type: Object, default: null },
    flow: Boolean,
    steps: { type: Array, default: () => [] },
    ready: { type: Boolean, default: true },
    autoStart: Boolean,
    offer: { type: Object, default: null }, // {ask:{text,label}, resume: 停在半路时是否只给常驻入口}
    visit: { type: String, default: "" }, // 有值：每次进入都自动开始一次（见 flowSession.autoStart）
    newCard: Boolean, // "新故事卡"页：范围是整卷，但卡还没建出来
    planBase: { type: String, default: "" }, // 已有的故事卡页：这张卡的接口路径；有值时"交给 AI"是单一动作（见 flowSession.assign），没有三项菜单
    writeStatus: { type: Object, default: null }, // 写章状态（见 continuousWrite.status）：画在消息流末尾，写作期间一直在最后
    volumeName: { type: String, default: "" }, // 整卷页：这一卷在界面上的名字，卷纲落笔后聊天里"已改：<卷名> · 卷纲"用
    canReplan: Boolean, // 卡页：章表现在能重新规划；聊天里新线被采纳后的那一行才放"去重新规划"
    questions: { type: Array, default: () => [] }, // 卡页：这张卡"缺信息的问题" [{q, a}]，非空就在消息流里放问题卡（只用于有 planBase 的卡页）
    suggestVolume: { type: String, default: "" }, // 有值：消息流末尾放这一卷里待采纳的建议卡（卡页只放这张卡自己的）；空串不放
  },
  emits: ["changed", "flow-done", "leave", "write-all", "rewrite-chapters", "write-after-accept", "stop-write", "see-result", "replan"],
  setup(props, { emit }) {
    const { go } = useGoto();
    // 建议卡从库现算：进入页面、聊天规划了章表、补完流程做完、页面别处规划了章表、采纳拒绝之后都重取
    const suggest = useSuggestions(
      () => ({ novelId: props.novelId, volume: props.suggestVolume, scope: props.scope }),
      {
        changed: () => emit("changed"),
        leave: () => emit("leave"),
        // 只有这张卡自己的卡页（scope 是 card:…）采纳后才要接着写；整卷页上采纳不写
        accepted: () => props.scope.startsWith("card:") && emit("write-after-accept"),
      },
    );
    watch(() => [props.novelId, props.suggestVolume, props.scope, chat.suggestTick], suggest.refresh, { immediate: true });
    // 世界观的聊天里还有 AI 提的能力与规则修改（同一份也显示在能力与规则页顶部）
    const ability = useAbilityProposal(() => props.novelId, () => props.scope === "world", { changed: () => emit("changed") });
    const session = useChatSession(
      () => ({ novelId: props.novelId, scope: props.scope, sessionId: chatSessions.currentId, newCard: props.newCard, cardVisible: cardVisible || flow.cardShowing() }),
      {
        changed: () => {
          emit("changed");
          refreshSuggestions(); // 撤销、"已改"之后建议卡和能力与规则页也要重取
        },
        go,
        flow: (res) => flow.take(res),
        station: (step) => requestStation(props.novelId, step),
      },
    );
    let cardVisible = false; // 发话时问题卡马上会折起来，所以先记下发话那一刻它在不在
    const pitch = useBookPitch(session, () => props.novelId, () => emit("changed"));
    const flow = useFlowSession(session, () => ({ novelId: props.novelId, scope: props.scope, volumeName: props.volumeName, steps: props.steps }), {
      go,
      changed: () => {
        emit("changed");
        suggest.refresh();
        refreshPitch();
      },
      writeAll: () => emit("write-all"),
      rewriteChapters: (notes) => emit("rewrite-chapters", notes),
      done: (res) => {
        emit("flow-done", res);
        suggest.refresh();
      },
      afterCore: () => (props.scope === "world" ? pitch.run({ fromFlow: true }) : undefined),
    });
    // 卖点、书名只在带补完流程的世界观页挑
    const pitches = () => props.flow && props.scope === "world";
    const refreshPitch = () => pitches() && pitch.refresh();

    // 先还原聊天历史，再放流程相关的卡：load 会清空消息。
    // 流程的卡（"现在聊聊吗"、问题卡）只存在消息里，换对话会清掉消息，所以不管是换页面还是换对话，流程状态都重置、重新决定放什么；
    // 只有页面范围变了才重新取对话列表。连续切换时只有最后一次能标记"还原完了"
    const settled = ref(false);
    let opened = false; // 每次打开（每个页面）只决定一次放什么；之后页面数据变了也不再提
    const beginRestore = latestOnly();
    let loadedFor = ""; // 现在显示的消息是哪个对话的
    let settling = false; // 页面范围变了、正在取对话列表：这期间当前对话会被列表改写，不当成"用户换了对话"
    let listError = "";
    async function restore(pageChanged) {
      const isLatest = beginRestore();
      settled.value = false;
      opened = false;
      flow.reset();
      pitch.reset();
      if (pageChanged) {
        settling = true;
        listError = "";
        try {
          await loadSessions(props.novelId);
        } catch (e) {
          listError = errorText(e);
        }
        settling = false;
      }
      loadedFor = chatSessions.currentId;
      await session.load();
      if (listError) session.add({ kind: "error", text: listError, retryable: false });
      if (isLatest()) settled.value = true;
    }
    watch(() => [props.novelId, props.scope], () => restore(true), { immediate: true });
    watch(
      () => chatSessions.currentId,
      (id) => id !== loadedFor && !settling && !creating && restore(false),
    );

    // 还没有对话时作者发第一句话：先建一个（在哪个页面开始的取此刻的页面范围）。建出来的这个对话还没有历史，不要重新还原把刚放进去的那一句清掉
    let creating = false;
    async function ensureSession() {
      if (chatSessions.currentId) return true;
      creating = true;
      try {
        await createSession(props.novelId, { deduce: false, startedOn: props.scope });
        loadedFor = chatSessions.currentId;
        return true;
      } catch (e) {
        session.add({ kind: "error", text: errorText(e), retryable: false });
        return false;
      } finally {
        creating = false;
      }
    }
    // 说完话后取回列表：最近用过的排最前，后端异步起的名字也要等一会儿才有
    let gone = false;
    async function refreshSessions() {
      for (let tries = 0; tries < 6 && !gone; tries++) {
        await loadSessions(props.novelId).catch(() => {});
        if (sessionOf(chatSessions.currentId)?.title || gone) return;
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    }
    onBeforeUnmount(() => {
      gone = true;
      session.leave(); // 离开页面只是不再读这条流，后端照样跑完
    });

    const queueFrom = (i) => (i < 0 ? [] : props.steps.slice(i).map((s) => s.id));
    const nextIndex = computed(() => props.steps.findIndex((s) => !s.done));
    const handoverLabel = computed(() => props.steps[nextIndex.value]?.title ?? "");
    // 回复还在跑（离开过又回来）时先不放：流程可能正被这轮回复往下带，等它完了再看停在哪
    // "请开始补某一站"（AI 或确认卡提的）也在这里取走：回复结束、页面数据到了才开始
    const stationWanted = () => (pitches() && chat.stationRequest?.novelId === props.novelId ? chat.stationRequest : null);
    watch(
      [settled, () => props.ready, () => session.busy.value, stationWanted],
      ([loaded, ready, replying, wanted]) => {
        if (!props.flow || !loaded || !ready || replying) return;
        if (wanted) chat.stationRequest = null;
        if (!opened) {
          opened = true;
          const queue = queueFrom(props.autoStart ? 0 : nextIndex.value);
          const done = wanted
            ? flow.startStation(wanted.step, props.steps)
            : flow.open({ auto: props.autoStart, queue, visit: props.visit, offer: props.offer });
          done.then(refreshPitch);
        } else if (wanted) flow.startStation(wanted.step, props.steps);
      },
      { immediate: true },
    );

    // 页面的提问没有了（比如采纳了卷纲）：聊天里已经摆出来的那张"现在聊聊吗"跟着收起
    watch(
      () => props.offer,
      (offer) => offer || flow.dropAskOffer(),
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
    const onHandover = (kind) => ({ walk: () => flow.walk(queueFrom(nextIndex.value)), rest: flow.rest, self: flow.self, assign: () => flow.assign(props.planBase) })[kind]();
    const single = computed(() => !!props.planBase);
    // 正在写章（连续写或单章）、正在规划或分派时，"交给 AI"不能再点
    const writing = computed(() => props.writeStatus?.kind === "single" || props.writeStatus?.phase === "running");
    const handoverDisabled = computed(() => flow.busy.value || flow.assigning.value || writing.value);
    const locked = computed(() => flow.busy.value);
    // 聚焦页批注点"发送给 AI"：只有已有的故事卡页、且批注是这个对话的，才替作者点一下"交给 AI"（有批注条时 assign 只应用批注）。
    // 按钮点不了的时候（正在写章、规划、分派）不应用，批注条留在输入框上方，等作者之后再点
    // 聊天栏原来关着时，请求先到、面板后建：所以等对话还原完再取，取走就清掉
    watch(
      [() => chat.applyTick, () => settled.value],
      () => {
        if (!settled.value || chat.applyScope !== props.scope || !props.planBase) return;
        chat.applyScope = "";
        if (handoverDisabled.value) return session.add({ kind: "note", text: LABELS.anno.busyKeep });
        flow.assign(props.planBase);
      },
    );
    const restDisabled = computed(() => !flow.restable.value);
    // 页面替作者说的话（"让 AI 搭"）：等这个对话空下来再发
    watch([settled, () => chat.asks.length, locked, () => session.busy.value], () => {
      if (!settled.value || locked.value || session.busy.value) return;
      const i = chat.asks.findIndex((a) => a.novelId === props.novelId && a.scope === props.scope);
      if (i < 0) return;
      const [ask] = chat.asks.splice(i, 1);
      send({ text: ask.text, quote: null, modifier: props.modifier, notes: ask.notes }, ask.onRejected ?? undefined);
    });
    function replyTo(m, v) {
      const { primary } = m.payload;
      // "去补世界观"的确认卡：跳页由卡自己做，这里请那一页的聊天把这一站开起来
      if (v === "primary" && primary?.action === "start_worldbuild") requestStation(props.novelId, primary.target);
      return m.payload.source === "flow" ? flow.answer(m, v) : session.answer(m, v);
    }
    // 停在半路的事的常驻入口
    const R = LABELS.resume;
    const flowEntry = computed(() => {
      const title = flow.resumeTitle.value;
      if (!title || pitch.running.value) return null;
      return { text: R.flow(title), label: R.go };
    });
    const pitchEntry = computed(() => (pitches() && !flow.busy.value ? (R[pitch.owed.value] ?? null) : null));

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
    async function send(payload, restore) {
      stick = true;
      if (flow.waitingIdea.value) {
        payload.notes.forEach(addNote); // 这句话是流程的想法，不走聊天：说明条留着给下一条消息
        flow.sendIdea(payload.text);
      } else {
        const showing = flow.cardShowing();
        flow.fold();
        pitch.fold();
        if (!(await ensureSession())) return restore?.(CHAT_SESSIONS.createFailed);
        markUsed(chatSessions.currentId);
        cardVisible = showing;
        const sent = session.send(payload, restore); // 请求体在这一步同步拼好
        cardVisible = false;
        sent?.finally(refreshSessions);
      }
      nextTick(toBottom);
    }

    const { messages, busy, stopping, summarized, undo, retry, stop } = session;
    useSuggestionHistory(suggest.list, settled, messages, session.add);
    // 只有待采纳的画在消息流最末尾；采纳、拒绝过的已经变成上面的历史行
    const suggestions = computed(() => suggest.list.value.filter((s) => s.phase === "pending"));
    // "这张卡里我提了 N 条…"那一句排在消息之后、建议卡之前，和聊天里别的提示行是同一种行
    const items = computed(() => [...chatItems(messages.value), ...(suggest.proposed.value ? [{ key: "proposed", m: suggest.proposed.value }] : [])]);
    const flowing = computed(() => flow.busy.value || flow.paused.value?.kind === "question");
    const LA = LABELS.anno;
    // 还没人说过话的对话，顶上放一句开场白（说明上下文是干净的）；还没有对话时是原来的空白提示
    const emptyText = computed(() => {
      const now = sessionOf(chatSessions.currentId);
      if (!now) return "这里还没开对话。想改什么、想聊什么，直接在下面说。";
      return now.deduce ? CHAT_SESSIONS.openingDeduce : CHAT_SESSIONS.openingChat;
    });
    const untouched = computed(() => !messages.value.some((m) => m.kind === "user" || m.kind === "ai"));
    return { LA, stopping, stoppingText: LABELS.stopping, summarizedText: LABELS.summarized, summarized, flowEntry, pitchEntry, pitch, emptyText, untouched, chatSessionsCurrent: computed(() => !!sessionOf(chatSessions.currentId)), messages, items, suggestions, ability, single, handoverDisabled, suggest, flowing, busy, undo, retry, stop, flow, list, onScroll, send, handoverLabel, onHandover, locked, restDisabled, replyTo };
  },
  template: `
    <section class="chat" aria-label="和 AI 对话">
      <div class="chat__head"><ChatSessions :novel-id="novelId" :scope="scope" /></div>
      <div ref="list" class="chat__list" role="log" @scroll="onScroll">
        <div v-if="summarized" class="row row--note row--quiet"><div class="row__line"><span class="row__text">{{ summarizedText }}</span></div></div>
        <p v-if="chatSessionsCurrent ? untouched : !items.length && !suggestions.length && !ability.item.value && !questions.length" class="chat__empty">{{ emptyText }}</p>
        <template v-for="it in items" :key="it.key">
          <FlowTrail v-if="it.kind === 'trail'" :rows="it.rows" />

          <div v-else-if="it.m.kind === 'user'" class="bubble bubble--me">
            <span v-if="it.m.quote" class="bubble__quote">引用 · {{ it.m.quote.text }}</span>
            <span v-for="(n, i) in it.m.notes" :key="i" class="bubble__quote">{{ LA.line(n.label, n.text) }}</span>{{ it.m.text }}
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

          <div v-else-if="it.m.kind === 'note'" class="row row--note" :class="{ 'row--quiet': it.m.quiet }"><div class="row__line"><router-link v-if="it.m.to" class="row__text row__text--link" :to="it.m.to">{{ it.m.text }}</router-link><span v-else class="row__text">{{ it.m.text }}</span></div></div>

          <ErrorNotice v-else-if="it.m.kind === 'error'" :text="it.m.text" :on-retry="it.m.onRetry ?? (it.m.retryable ? () => retry(it.m) : undefined)" :on-discard="it.m.onDiscard" />

          <SuggestionCard v-else-if="it.m.kind === 'suggest'" :item="it.m.item" :undone="it.m.undone" :novel-id="novelId" :accept="suggest.accept" :reject="suggest.reject" :undo="suggest.undo" :can-replan="canReplan && !it.m.undone" @replan="$emit('replan')" />

          <PitchCards v-else-if="it.m.kind === 'card' && it.m.payload.type === 'pitch'" :payload="it.m.payload" :on-reply="(v) => replyTo(it.m, v)" />

          <ChatCard v-else-if="it.m.kind === 'card'" :payload="it.m.payload" :novel-id="novelId" :on-reply="(v) => replyTo(it.m, v)" />
        </template>
        <div v-if="stopping" class="row row--note row--quiet" role="status"><div class="row__line"><span class="row__text">{{ stoppingText }}</span></div></div>
        <ResumeEntry v-if="pitchEntry" :key="pitchEntry.text" :text="pitchEntry.text" :label="pitchEntry.label" @resume="pitch.run()" />
        <ResumeEntry v-if="flowEntry" :key="flowEntry.text" :text="flowEntry.text" :label="flowEntry.label" @resume="flow.resume()" />
        <QuestionCard v-if="questions.length && planBase && canReplan" :key="scope" :questions="questions" :console-url="planBase + '/console'" :plan-base="planBase" @saved="$emit('changed')" />
        <SuggestionCard v-for="s in suggestions" :key="s.kind + ':' + s.key" :item="s" :novel-id="novelId" :accept="suggest.accept" :reject="suggest.reject" :undo="suggest.undo" :pick="suggest.pick" :clear="suggest.clear" :can-replan="canReplan" @replan="$emit('replan')" />
        <SuggestionCard v-if="ability.item.value" :item="ability.item.value" :accept="ability.accept" :reject="ability.reject" :undo="ability.undo" />
        <WriteStatus v-if="writeStatus" :status="writeStatus" @stop="$emit('stop-write')" @result="$emit('see-result')" />
      </div>
      <Composer :modifier="modifier" :scope="scope" :handover-label="handoverLabel" :busy="busy" :locked="locked" :waiting="flow.busy.value" :allow-empty="!!flow.waitingIdea.value"
                :flowing="flowing" :rest-disabled="restDisabled" :handover-mode="single ? 'single' : $props.flow ? 'menu' : 'none'" :handover-disabled="handoverDisabled" @send="send" @stop="stop" @handover="onHandover" />
    </section>`,
};
