import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useChatSession } from "../chatSession.js";
import { useCardHandover } from "../cardHandover.js";
import { chatItems, recordOf, stillLive } from "../flowRows.js";
import { CHAT_SESSIONS, LABELS, REQUESTS, REWIND } from "../labels.js";
import { volumePath, worldRoute } from "../nodes.js";
import { latestOnly } from "../latest.js";
import { setPassed, shownCards, track } from "../passedCards.js";
import { renderMarkdown } from "../markdown.js";
import { useGoto } from "../navigation.js";
import { useAbilityProposal } from "../abilities/abilityProposal.js";
import { useSuggestionHistory, useSuggestions } from "../suggestionSession.js";
import { errorText } from "../api.js";
import { chat, fillWorldChat, redrawPage, refillComposer, refreshSuggestions } from "../stores/chat.js";
import { loadNovels } from "../stores/novel.js";
import { mayDiscard } from "../leaveGuard.js";
import { adoptSession, chatSessions, createSession, loadSessions, markUsed, renameSession, sessionOf } from "../stores/chatSessions.js";
import ChatCard from "./ChatCard.js";
import ChatSessions, { displayName } from "./ChatSessions.js";
import ConfirmDialog from "./ConfirmDialog.js";
import RequestView from "./RequestView.js";
import Composer from "./Composer.js";
import ErrorNotice from "./ErrorNotice.js";
import FlowBar from "./FlowBar.js";
import FlowTrail from "./FlowTrail.js";
import QuestionCard from "./QuestionCard.js";
import SuggestionCard from "./SuggestionCard.js";
import WriteStatus from "./WriteStatus.js";

// AI 气泡里的文字按 Markdown 画（renderMarkdown 已净化）；用户自己的话仍是纯文本。
// 流式追加时每 THROTTLE 毫秒最多重渲染一次（长回复每个字都重渲染会卡），封口（streaming 变假）立刻渲染最后一次。
// 库还没加载好 / 第一次渲染前先按纯文本显示（插值，自动转义）；没闭合的标记（只来了 `**加`）marked 当字面处理，闭合后才变成加粗。
const THROTTLE = 80;
const TITLE_MAX = 40; // 对话名的字数上限（同改名框）
const FOUND_MS = 2500; // 搜索跳到的那一句亮这么久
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

// 专门起草的一稿、固定流程的一版稿：全文先展开给作者看，超过 FOLDABLE 个字的可以收起。
// version 有值时标题带「第 N 版」；startFolded：一开始就收起（固定流程里被新版替下的旧稿），收起的总能再展开；tag 是标题后的小标签（已存下）
const FOLDABLE = 300;

// 聊天里一版稿只留一行：稿名，加上稿里写了哪几项（人物稿里「某某」下一行是「标签：…」的就是一项）
function docBrief(doc) {
  const lines = doc.text.split("\n").map((l) => l.trim());
  const items = lines.filter((l, i) => l && lines[i + 1]?.startsWith("标签：")).map((l) => l.replace(/（[^）]*）$/, ""));
  return items.length ? `${doc.name}（${items.join("、")}）` : doc.name;
}
const DraftBubble = {
  components: { AiText },
  props: { title: { type: String, required: true }, text: { type: String, required: true }, version: { type: Number, default: null }, startFolded: Boolean, tag: { type: String, default: "" } },
  setup(props) {
    const folded = ref(props.startFolded);
    const heading = computed(() => (props.version ? CHAT_SESSIONS.draftVersion(props.title, props.version) : CHAT_SESSIONS.draftTitle(props.title)));
    return { folded, heading, foldable: computed(() => props.startFolded || props.text.length > FOLDABLE), L: CHAT_SESSIONS };
  },
  template: `
    <div class="bubble bubble--ai bubble--md bubble--draft">
      <div class="draft__head"><span>{{ heading }}<span v-if="tag" class="pill-tag draft__tag">{{ tag }}</span></span><button v-if="foldable" type="button" class="draft__fold" :aria-expanded="!folded" @click="folded = !folded">{{ folded ? L.draftOpen : L.draftFold }}</button></div>
      <div :class="{ 'draft__body--folded': folded }"><AiText :text="text" /></div>
    </div>`,
};

// 与 AI 聊：对话区 + 输入区。对话本身的逻辑在 chatSession.js，这里只管画出来和滚动。
// 对话（session）属于这本书，由顶上的对话列表选，换页面不变；scope 是作者此刻在哪个页面（world、volume:<卷 id>、card:<卡 id>），
// 随每条消息发给后端决定 AI 有哪些工具和聊法，建议卡、批注也都跟着它走；modifier 是当前页面的对象，随消息一起发。
// 没有对话时先显示空聊天，作者发第一句话时才建一个（所以列表里没有空对话）。
// 开书、聊整卷、聊故事卡都是普通聊天。开场白两种：世界观页 opening 为真时空对话里放一句；
// 整卷页（还没卷纲，或固定步骤主线、卷纲的第一句）、新故事卡页给 opener：对话全书共用，所以每次进页面都接在历史后面放一句。
// 固定步骤条（FlowBar）只在流程自己的页面出现：世界观页（开书，opening 为真）和整卷页（主线、卷纲）；线库页范围也是 world，但没有步骤条。
// banner 插槽放在步骤条下面，给页面放一行提示（整卷页"先把世界观开完书"）。
// 固定流程的每一版稿都是消息流里的一行（flow_draft）：每一版只在聊天里留一行通知（不贴正文）；作者看稿时说话（讨论）不会再出一版，
// 文字稿的「存下，下一步」钉在输入框上面（流程自己的页面、停在这一步看稿时才有），在别的页面换成稿子下面一行"去…存下 ›"的链接。
// 卷页主线的稿是一张建议卡：点"看这条线"emit open-draft，由卷页把中间那张卡换成这条线的线页面；稿有变化就 emit draft（preview 或 null），
// 卷页的"采纳"调这里的 acceptDraft（和卡上的采纳同一条路）。世界观、卷纲的稿是文字气泡。
// 已有的故事卡页上"交给 AI"的动作在这里处理，因为它的状态行都在这个对话的消息流里。
export default {
  components: { AiText, ChatCard, ChatSessions, Composer, ConfirmDialog, RequestView, DraftBubble, ErrorNotice, FlowBar, FlowTrail, QuestionCard, SuggestionCard, WriteStatus },
  props: {
    novelId: { type: String, required: true },
    scope: { type: String, required: true },
    modifier: { type: Object, default: null },
    opening: Boolean, // 世界观页：这本书还在开书（后端判定，见总览的 world.opening）
    flow: { type: Object, default: null }, // 世界观页：总览的 world.flow；整卷页：卷纲接口的 flow（刷新后恢复固定步骤用；本页收到过 step 事件后以事件为准）
    openingQuestion: { type: Object, default: null }, // 流程还没启动时顶替步骤条的第一步：世界观页是总览的 world.opening_question（空对话先问它）；整卷页是卷纲接口的 flow_opening（问题走 opener）
    opener: { type: String, default: "" }, // 进页面时 AI 说的一句（只在界面里，不进模型记忆）；页面数据到了、确实该说才给
    newCard: Boolean, // "新故事卡"页：范围是整卷，但卡还没建出来
    planBase: { type: String, default: "" }, // 已有的故事卡页：这张卡的接口路径；有值时才有"交给 AI"按钮（见 cardHandover.js）
    writeStatus: { type: Object, default: null }, // 写章状态（见 continuousWrite.status）：画在消息流末尾，写作期间一直在最后；停下后和别的末尾卡一样，发话就过去
    canReplan: Boolean, // 卡页：章表现在能重新规划；聊天里新线被采纳后的那一行才放"去重新规划"
    questions: { type: Array, default: () => [] }, // 卡页：这张卡"缺信息的问题" [{q, a}]，非空就在消息流里放问题卡（只用于有 planBase 的卡页）
    suggestVolume: { type: String, default: "" }, // 有值：消息流末尾放这一卷里待采纳的建议卡（卡页只放这张卡自己的）；空串不放
  },
  emits: ["changed", "card-created", "leave", "write-all", "rewrite-chapters", "write-after-accept", "stop-write", "see-result", "replan", "draft", "open-draft"],
  setup(props, { emit }) {
    const { go } = useGoto();
    // 建议卡从库现算：进入页面、聊天规划了章表、页面别处规划了章表、采纳拒绝之后都重取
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
      () => ({ novelId: props.novelId, scope: props.scope, sessionId: chatSessions.currentId, newCard: props.newCard }),
      {
        changed: () => {
          emit("changed");
          refreshSuggestions(); // 撤销、"已改"之后建议卡和能力与规则页也要重取
        },
        go,
        cardCreated: (made) => emit("card-created", made.card_id),
        station: (title) => fillWorldChat(props.novelId, CHAT_SESSIONS.keepTalking(title)),
      },
    );
    const handover = useCardHandover(session, () => ({ novelId: props.novelId, scope: props.scope }), {
      changed: () => {
        emit("changed");
        suggest.refresh();
      },
      writeAll: () => emit("write-all"),
      rewriteChapters: (notes) => emit("rewrite-chapters", notes),
    });

    // 不管是换页面还是换对话，"交给 AI"的状态都重置（它的行只在消息里，load 会清空）；
    // 只有页面范围变了才重新取对话列表。连续切换时只有最后一次能标记"还原完了"
    const settled = ref(false);
    // 放过的 opener：同一句在一个对话的消息流里只放一次；换了一句（整卷页点了"现在开始"，开场白换成固定步骤的第一问）再放新的那句。
    // 每次还原（换页面、换对话、点"新对话"）都清空：load 会清掉消息，放过的那句也跟着没了
    const greeted = new Set();
    const beginRestore = latestOnly();
    let loadedFor = ""; // 现在显示的消息是哪个对话的
    let settling = false; // 页面范围变了、正在取对话列表：这期间当前对话会被列表改写，不当成"用户换了对话"
    let listError = "";
    async function restore(pageChanged) {
      const isLatest = beginRestore();
      settled.value = false;
      handover.reset();
      greeted.clear();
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
      // 刚还原的对话停在最新处。建卡后从宽聊天栏换成窄的，重排引起的滚动会被当成作者往上翻过
      stick = true;
      if (chat.jump) stick = false; // 搜索点过来的：停在那一句
      else nextTick(toBottom);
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

    // 历史还原完才放：load 会清空消息。进页面时上一轮回复还在跑：新故事卡页等它跑完再放
    // （常是整卷页那一轮的收尾）；整卷页说明已经聊上了，不放
    watch(
      [settled, () => props.opener, () => session.busy.value],
      ([loaded, opener, replying]) => {
        if (!loaded || !opener || greeted.has(opener) || (replying && props.newCard)) return;
        greeted.add(opener);
        // 这句已经在对话里了（流程停在某一问时，开场白就是这一问）：不再接一遍
        const said = (m) => m.kind === "ai" && (m.text === opener || m.text.endsWith("\n\n" + opener)); // 问题常接在回应后面
        if (!replying && !session.messages.value.some(said)) session.add({ kind: "ai", text: opener });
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
    const onHandover = () => handover.assign(props.planBase);
    const single = computed(() => !!props.planBase);
    // 正在写章（连续写或单章）、正在规划或分派时，"交给 AI"不能再点
    const writing = computed(() => props.writeStatus?.kind === "single" || props.writeStatus?.phase === "running");
    const handoverDisabled = computed(() => handover.busy.value || handover.assigning.value || writing.value);
    const locked = computed(() => handover.busy.value);
    // 聚焦页批注点"发送给 AI"：只有已有的故事卡页、且批注是这个对话的，才替作者点一下"交给 AI"（有批注条时 assign 只应用批注）。
    // 按钮点不了的时候（正在写章、规划、分派）不应用，批注条留在输入框上方，等作者之后再点
    // 聊天栏原来关着时，请求先到、面板后建：所以等对话还原完再取，取走就清掉
    watch(
      [() => chat.applyTick, () => settled.value],
      () => {
        if (!settled.value || chat.applyScope !== props.scope || !props.planBase) return;
        chat.applyScope = "";
        if (handoverDisabled.value) return session.add({ kind: "note", text: LABELS.anno.busyKeep });
        handover.assign(props.planBase);
      },
    );
    // 页面替作者说的话（"让 AI 搭"）：等这个对话空下来再发
    watch([settled, () => chat.asks.length, locked, () => session.busy.value], () => {
      if (!settled.value || locked.value || session.busy.value) return;
      const i = chat.asks.findIndex((a) => a.novelId === props.novelId && a.scope === props.scope);
      if (i < 0) return;
      const [ask] = chat.asks.splice(i, 1);
      send({ text: ask.text, quote: null, modifier: props.modifier, notes: ask.notes }, ask.onRejected ?? undefined);
    });
    // ---- 退回、分叉、看发给模型的内容 ----
    // 固定步骤里点按钮记下的那一句不是作者打的话，不放回输入框
    const giveBack = (m) => /^（点了「.*」）$/.test(m.text) || refillComposer(m.text, m.quote ?? null);
    const rewinding = ref(null); // 正在问"退回到这一句之前吗"：{row, busy, error}
    const askRewind = (row) => (rewinding.value = { row, busy: false, error: "" });
    async function confirmRewind() {
      const asked = rewinding.value;
      if (asked.busy || !(await mayDiscard())) return;
      asked.busy = true;
      let kept;
      try {
        kept = await session.rewind(asked.row.uuid);
      } catch (e) {
        Object.assign(asked, { busy: false, error: errorText(e) });
        return;
      }
      rewinding.value = null;
      chat.rewound = kept.length ? { novelId: props.novelId, kept } : null;
      loadNovels(); // 书名也可能退回了
      await redrawPage(); // 这个面板也随页面重画，之后的事由新的面板接着做
      giveBack(asked.row);
    }
    let forking = false;
    async function fork(row) {
      if (forking) return;
      forking = true;
      const from = sessionOf(chatSessions.currentId);
      try {
        const made = await session.fork(row.uuid);
        adoptSession(made);
        giveBack(row);
        // 起个名：没名字的空对话会被"新对话"当成可复用的那一个
        const suffix = REWIND.forkSuffix;
        await renameSession(props.novelId, made.id, displayName(from).slice(0, TITLE_MAX - suffix.length) + suffix);
      } catch (e) {
        session.add({ kind: "error", text: errorText(e), retryable: false });
      } finally {
        forking = false;
      }
    }
    // 没退的清单：同样的话并成一行
    const keptLines = computed(() => {
      if (chat.rewound?.novelId !== props.novelId) return [];
      const counts = new Map();
      for (const k of chat.rewound.kept) {
        const column = k.column && (REWIND.columns[k.column] ?? REWIND.otherColumn);
        const line = REWIND.line(REWIND.tables[k.table] ?? REWIND.otherTable, k.name, column, k.reason);
        counts.set(line, (counts.get(line) ?? 0) + 1);
      }
      return [...counts].map(([line, n]) => (n > 1 ? REWIND.times(line, n) : line));
    });
    const closeKept = () => (chat.rewound = null);
    const viewing = ref(null); // 正在看哪条回复发给模型的内容：{requestId, turn}
    const look = (row) => {
      const before = session.messages.value.slice(0, session.messages.value.indexOf(row));
      viewing.value = { requestId: row.uuid, turn: before.findLast((m) => m.kind === "user" && m.uuid)?.uuid ?? "" };
    };

    function replyTo(m, v) {
      const { primary } = m.payload;
      // "去世界观接着聊"的确认卡：跳页由卡自己做，这里把话填进那一页的输入框
      if (v === "primary" && primary?.action === "start_worldbuild" && primary.title) fillWorldChat(props.novelId, CHAT_SESSIONS.keepTalking(primary.title));
      return session.answer(m, v);
    }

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
    // 点开长内容是为了从头读：暂停跟随，不然展开后直接滚到它后面去了
    const hold = () => (stick = false);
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
    // 搜索点中的那一句：对话还原完后滚过去亮一下
    const found = ref("");
    watch(
      [settled, () => chat.jump],
      async () => {
        const jump = chat.jump;
        if (!settled.value || !jump || jump.sessionId !== chatSessions.currentId) return;
        chat.jump = null;
        stick = false;
        found.value = jump.uuid;
        const show = () => list.value?.querySelector(`[data-uuid="${CSS.escape(jump.uuid)}"]`)?.scrollIntoView({ block: "center" });
        await nextTick();
        show();
        setTimeout(show, THROTTLE * 4); // Markdown 画完高度会变
        setTimeout(() => (found.value = ""), FOUND_MS);
      },
      { immediate: true },
    );
    // 发话和开书里点按钮的共同开头：跟随到底、确保有对话。没建成返回 false（原因已经放进消息流）
    async function begin() {
      stick = true;
      if (!(await ensureSession())) return false;
      markUsed(chatSessions.currentId);
      return true;
    }
    async function send(payload, restore) {
      const passed = passing();
      if (!(await begin())) return restore?.(CHAT_SESSIONS.createFailed);
      const novelId = props.novelId;
      setPassed(novelId, passed);
      const rejected = (why) => {
        setPassed(novelId, passed, false);
        restore?.(why);
      };
      session.send({ ...payload, passed }, rejected)?.finally(refreshSessions);
      nextTick(toBottom);
    }

    async function press(move) {
      if (!(await begin())) return;
      session.step(move)?.finally(refreshSessions);
      nextTick(toBottom);
    }

    const { messages, busy, stopping, summarized, undo, retry, stop } = session;
    // 固定步骤：收到过 step 事件以事件为准，否则用页面给的（刷新后）。世界观页（开书）和整卷页（主线、卷纲）有，新故事卡页、卡页没有
    // 流程还没启动时用页面给的第一问顶替：步骤条和"跳过这一步"从空对话起就在。
    // 整卷页走完（phase 为 done）步骤条消失，回到普通卷页聊天；世界观页走完换成"进入整卷"的链接
    const volumePage = computed(() => props.scope.startsWith("volume:") && !props.newCard);
    // 这一页是不是这个范围的固定流程自己的页面：只看范围不够，线库页范围也是 world。
    // 世界观页刚走完最后一步时 opening 还没跟着变：留着步骤条上"进入整卷"的链接
    const flowHome = computed(() => (props.scope === "world" ? props.opening || session.flow.value?.phase === "done" : volumePage.value));
    const stepNow = computed(() => {
      if (!flowHome.value) return null;
      if (props.scope === "world") return session.flow.value ?? props.flow ?? props.openingQuestion;
      if (!volumePage.value) return null;
      const now = session.flow.value ?? props.flow ?? props.openingQuestion;
      return now?.phase === "done" ? null : now;
    });
    const flowAria = computed(() => (volumePage.value ? CHAT_SESSIONS.volumeFlowBarAria : CHAT_SESSIONS.flowBarAria));
    // 卷页主线的稿带 preview（给"看这条线"的线页面）：讨论时回复在跑也不收，卷页中间的线页面不会被关掉
    const draftPreview = computed(() => (stepNow.value?.phase === "review" ? (stepNow.value.preview ?? null) : null));
    // 这一版稿现在能不能在这里存：是最新那一版、在流程自己的页面、步骤条正停在这一步看稿（回复在跑时按钮在、但点不了）
    const actionable = (m) => m.live && m.scope === props.scope && flowHome.value && stepNow.value?.phase === "review" && stepNow.value.step_id === m.task;
    const homeLink = (m) => (m.scope === "world" ? worldRoute(props.novelId) : volumePath(props.novelId, m.scope.slice("volume:".length)));
    // 卷页主线的一版稿画成建议卡：最新那一版待采纳，采纳了的标「已采纳」，别的旧版标「旧版」，后两种收起
    const mainlineItem = (m) => ({ kind: "mainline", key: "mainline:" + m.id, name: m.preview.name, one_line: m.preview.role, points: m.preview.nodes.map((n) => n.goal), phase: m.saved ? "accepted" : m.live ? "pending" : "old", canRevise: stepNow.value?.can_revise ?? false });
    // 采纳了、跳过了、正在重新起草：稿没了（null），卷页据此切回卷纲内容
    watch(draftPreview, (p) => emit("draft", p), { immediate: true });
    const acceptDraft = () => press("save");
    // 文字稿（世界观、卷纲）的「存下，下一步」钉在输入框上面：作者讨论了几句、稿子被推上去之后按钮也还在，稿子不用重发。
    // 只看步骤现状，所以刷新后同样在；主线稿（有 preview）的采纳在它自己的建议卡上
    const saveBar = computed(() => flowHome.value && stepNow.value?.phase === "review" && !draftPreview.value);
    useSuggestionHistory(suggest.list, settled, messages, session.add);
    // 写章状态分两种：进行中的一直画；已经停下的（写完、出错）算末尾的卡
    const runEnded = computed(() => ["done", "error"].includes(props.writeStatus?.phase));
    // 消息流最末尾的待处理卡：只画还在等作者的（见 flowRows.js）；采纳、拒绝过的已经变成上面的历史行。
    // 对话还原完才画：记录在历史里，还没取到时会把收起过的卡又画出来
    const live = computed(() => stillLive(messages.value, props.novelId));
    const waiting = computed(() => {
      if (!settled.value) return [];
      const asked = props.questions.length && props.planBase && props.canReplan;
      return [
        ...suggest.list.value.filter((s) => s.phase === "pending"),
        ability.item.value,
        asked ? { kind: "questions", card_id: props.scope, questions: props.questions } : null,
        runEnded.value ? props.writeStatus : null,
      ].filter(Boolean).filter((card) => live.value(recordOf(card).key));
    });
    watch(
      () => waiting.value.map(recordOf),
      (now, before) => settled.value && track(props.novelId, now, before),
    );
    // 这句话要带走的记录：别的页面上摆出来过的卡、这一页末尾的卡、采纳拒绝后还以卡的样子留着的那几张
    function passing() {
      const handled = messages.value.filter((m) => m.kind === "suggest" && !m.undone).map((m) => m.item);
      const records = [...shownCards(props.novelId), ...[...waiting.value, ...handled].map(recordOf)];
      return [...new Map(records.filter((r) => live.value(r.key)).map((r) => [r.key, r])).values()].slice(0, 30);
    }
    const suggestions = computed(() => waiting.value.filter((c) => !["abilities", "questions", "run"].includes(c.kind)));
    const abilityShown = computed(() => waiting.value.find((c) => c.kind === "abilities"));
    const questionsShown = computed(() => waiting.value.some((c) => c.kind === "questions"));
    const writeShown = computed(() => (runEnded.value ? waiting.value.find((c) => c.kind === "run") : props.writeStatus));
    // "这张卡里我提了 N 条…"那一句排在消息之后、建议卡之前，和聊天里别的提示行是同一种行
    const items = computed(() => [...chatItems(messages.value, live.value), ...(suggest.proposed.value ? [{ key: "proposed", m: suggest.proposed.value }] : [])]);
    const LA = LABELS.anno;
    // 还没人说过话的对话，顶上放一句开场白（说明上下文是干净的）；还没有对话时是原来的空白提示
    const emptyText = computed(() => {
      const now = sessionOf(chatSessions.currentId);
      if (!now) return "这里还没开对话。想改什么、想聊什么，直接在下面说。";
      return now.deduce ? CHAT_SESSIONS.openingDeduce : CHAT_SESSIONS.openingChat;
    });
    const untouched = computed(() => !messages.value.some((m) => m.kind === "user" || m.kind === "ai"));
    const deducing = computed(() => !!sessionOf(chatSessions.currentId)?.deduce);
    const greet = computed(() => props.opening && settled.value && untouched.value && !deducing.value);
    // 空对话的第一句：当前步的固定问题（流程已启动用流程的，没启动用总览给的第一问）
    const greeting = computed(() => (props.flow ? props.flow.question : props.openingQuestion?.question) || CHAT_SESSIONS.openingBook);
    return { R: REQUESTS, W: REWIND, rewinding, askRewind, confirmRewind, fork, keptLines, closeKept, viewing, look, found, chatSessions, flowAria, LA, stopping, stoppingText: LABELS.stopping, summarizedText: LABELS.summarized, summarized, emptyText, untouched, greet, deducing, greeting, stepNow, actionable, homeLink, docBrief, mainlineItem, acceptDraft, saveBar, noop: () => {}, press, L: CHAT_SESSIONS, chatSessionsCurrent: computed(() => !!sessionOf(chatSessions.currentId)), messages, items, suggestions, ability, abilityShown, questionsShown, writeShown, waiting, single, handoverDisabled, suggest, busy, undo, retry, stop, list, onScroll, hold, send, onHandover, locked, replyTo };
  },
  template: `
    <section class="chat" aria-label="和 AI 对话">
      <div class="chat__head"><ChatSessions :novel-id="novelId" :scope="scope" /></div>
      <FlowBar v-if="stepNow" :flow="stepNow" :novel-id="novelId" :busy="busy" :aria="flowAria" @skip="press('skip_step')" />
      <slot name="banner" />
      <div ref="list" class="chat__list" role="log" @scroll="onScroll">
        <div v-if="summarized" class="row row--note row--quiet"><div class="row__line"><span class="row__text">{{ summarizedText }}</span></div></div>
        <div v-if="greet" class="bubble bubble--ai">{{ greeting }}</div>
        <p v-else-if="(!opening || deducing) && (chatSessionsCurrent ? untouched : !items.length && !waiting.length)" class="chat__empty">{{ emptyText }}</p>
        <template v-for="it in items" :key="it.key">
          <FlowTrail v-if="it.kind === 'trail'" :rows="it.rows" />

          <div v-else-if="it.m.kind === 'user'" class="turn" :class="{ 'turn--found': it.m.uuid && found === it.m.uuid }" :data-uuid="it.m.uuid">
            <div class="bubble bubble--me">
              <span v-if="it.m.quote" class="bubble__quote">引用 · {{ it.m.quote.text }}</span>
              <span v-for="(n, i) in it.m.notes" :key="i" class="bubble__quote">{{ LA.line(n.label, n.text) }}</span>{{ it.m.text }}
            </div>
            <span v-if="it.m.uuid && !busy" class="turn__acts turn__acts--me">
              <button v-if="it.m.rewindable !== false" type="button" class="turn__act" @click="askRewind(it.m)">{{ W.rewind }}</button>
              <button type="button" class="turn__act" @click="fork(it.m)">{{ W.fork }}</button>
            </span>
          </div>

          <div v-else-if="it.m.kind === 'ai' && it.m.wait" class="bubble bubble--ai" role="status">{{ it.m.wait }}<span class="trail__dots" aria-hidden="true"><i></i><i></i><i></i></span></div>

          <div v-else-if="it.m.kind === 'ai'" class="turn" :class="{ 'turn--found': it.m.uuid && found === it.m.uuid }" :data-uuid="it.m.uuid">
            <div class="bubble bubble--ai bubble--md"><AiText :text="it.m.text" :streaming="!!it.m.streaming" /></div>
            <span v-if="it.m.uuid" class="turn__acts"><button type="button" class="turn__act" @click="look(it.m)">{{ R.look }}</button></span>
          </div>

          <DraftBubble v-else-if="it.m.kind === 'draft'" :title="it.m.title" :text="it.m.text" />

          <div v-else-if="it.m.kind === 'flow_draft'" :key="it.m.id + ':' + it.m.live + ':' + it.m.saved" class="flowdraft">
            <SuggestionCard v-if="it.m.preview" :item="mainlineItem(it.m)" :actionable="actionable(it.m)" :locked="busy" :accept="acceptDraft" :reject="noop" :undo="noop" @open="$emit('open-draft')" />
            <div v-else class="row row--note"><div class="row__line"><span class="row__text">{{ L.draftVersion(it.m.docs.map(docBrief).join('；'), it.m.version) }}{{ it.m.saved ? '（' + L.flowSaved + '）' : '' }}</span></div></div>
            <div v-if="it.m.live && !actionable(it.m) && !busy" class="row row--note"><div class="row__line"><router-link class="row__text row__text--link" :to="homeLink(it.m)">{{ it.m.scope === 'world' ? L.flowGoWorld : L.flowGoVolume }}</router-link></div></div>
          </div>

          <details v-else-if="it.m.kind === 'thought'" class="thought">
            <summary class="thought__head" @click="hold">{{ it.m.title }}</summary>
            <div class="bubble bubble--ai bubble--md thought__body"><AiText :text="it.m.text" /></div>
          </details>

          <div v-else-if="it.m.kind === 'change'" class="row" :class="{ 'row--undone': it.m.state === 'undone' }">
            <div class="row__line">
              <router-link v-if="it.m.to && it.m.state !== 'undone'" class="row__text row__text--link" :to="it.m.to">{{ it.m.verb }}：{{ it.m.what }}</router-link>
              <span v-else class="row__text">{{ it.m.state === 'undone' ? '已撤销' : it.m.verb }}：{{ it.m.what }}</span>
              <button v-if="it.m.state === 'applied'" type="button" class="row__undo" :disabled="it.m.busy" @click="undo(it.m)">撤销</button>
            </div>
            <p v-if="it.m.reason" class="row__reason">{{ it.m.reason }}</p>
          </div>

          <div v-else-if="it.m.kind === 'note'" class="row row--note" :class="{ 'row--quiet': it.m.quiet }"><div class="row__line"><router-link v-if="it.m.to" class="row__text row__text--link" :to="it.m.to">{{ it.m.text }}</router-link><span v-else class="row__text">{{ it.m.text }}</span></div></div>

          <ErrorNotice v-else-if="it.m.kind === 'error'" :text="it.m.text" :on-retry="it.m.onRetry ?? (it.m.retryable ? () => retry(it.m) : undefined)" />

          <SuggestionCard v-else-if="it.m.kind === 'suggest'" :item="it.m.item" :undone="it.m.undone" :novel-id="novelId" :accept="suggest.accept" :reject="suggest.reject" :undo="suggest.undo" :can-replan="canReplan && !it.m.undone" @replan="$emit('replan')" />

          <ChatCard v-else-if="it.m.kind === 'card'" :payload="it.m.payload" :novel-id="novelId" :on-reply="(v) => replyTo(it.m, v)" />
        </template>
        <div v-if="stopping" class="row row--note row--quiet" role="status"><div class="row__line"><span class="row__text">{{ stoppingText }}</span></div></div>
        <QuestionCard v-if="questionsShown" :key="scope" :questions="questions" :console-url="planBase + '/console'" :plan-base="planBase" @saved="$emit('changed')" />
        <SuggestionCard v-for="s in suggestions" :key="s.kind + ':' + s.key" :item="s" :novel-id="novelId" :accept="suggest.accept" :reject="suggest.reject" :undo="suggest.undo" :pick="suggest.pick" :clear="suggest.clear" :can-replan="canReplan" @replan="$emit('replan')" />
        <SuggestionCard v-if="abilityShown" :item="abilityShown" :accept="ability.accept" :reject="ability.reject" :undo="ability.undo" />
        <WriteStatus v-if="writeShown" :status="writeShown" @stop="$emit('stop-write')" @result="$emit('see-result')" />
      </div>
      <div v-if="saveBar" class="flowsave flowsave--pinned">
        <button type="button" class="btn flowsave__go" :disabled="busy" @click="press('save')">{{ L.flowSave }}</button>
        <span v-if="stepNow.can_revise" class="flowsave__hint">{{ L.flowReviseHint }}</span>
      </div>
      <Composer :modifier="modifier" :scope="scope" :busy="busy" :locked="locked" :handover="single" :handover-disabled="handoverDisabled" @send="send" @stop="stop" @handover="onHandover" />
      <ConfirmDialog v-if="rewinding" :title="W.askTitle" :message="W.askText" :confirm-label="W.confirm" warm :busy="rewinding.busy" :error="rewinding.error" @confirm="confirmRewind" @cancel="rewinding = null" />
      <ConfirmDialog v-if="keptLines.length" :title="W.keptTitle" :message="W.keptText" :confirm-label="W.ok" cancel-label="" @confirm="closeKept" @cancel="closeKept">
        <ul class="kept-list"><li v-for="line in keptLines" :key="line">{{ line }}</li></ul>
      </ConfirmDialog>
      <RequestView v-if="viewing" :novel-id="novelId" :session="chatSessions.currentId" :request-id="viewing.requestId" :turn="viewing.turn" @close="viewing = null" />
    </section>`,
};
