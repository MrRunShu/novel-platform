import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardToc from "../components/CardToc.js";
import ChapterView from "../components/ChapterView.js";
import ChatPanel from "../components/ChatPanel.js";
import Console from "../components/Console.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import CrumbBar from "../components/CrumbBar.js";
import DirectionStart from "../components/directions/DirectionStart.js";
import ErrorNotice from "../components/ErrorNotice.js";
import FocusView from "../components/FocusView.js";
import ItemList from "../components/ItemList.js";
import TensionCurve from "../components/TensionCurve.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import PlanEmpty from "../components/PlanEmpty.js";
import WriteFooter from "../components/WriteFooter.js";
import WriteIdea from "../components/WriteIdea.js";
import { api, errorText } from "../api.js";
import { liveChapterProps, savedChapterProps } from "../chapterPage.js";
import { CHAPTER_STATUS, MAX_CHAPTERS, TONE_TAG, chapterHeading, chapterTally, nextToWrite, toneOf } from "../chapterInfo.js";
import { FILTERS } from "../cardFilter.js";
import { changeRow } from "../chatSession.js";
import { useContinuousWrite } from "../continuousWrite.js";
import { formatNumber, snippet, volumeTitle, wordCount } from "../format.js";
import { CHAT_SESSIONS, LABELS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { useLeaveGuard, withoutGuard } from "../leaveGuard.js";
import { IDEA_MAX, NO_PLANNED_TEXT, cardRoute, linesPath, nodePath, overviewRoute, volumePath } from "../nodes.js";
import { novels } from "../stores/novel.js";
import { backToDraft } from "../annotations.js";
import { markSending, postToChat, refreshSuggestions, removeNote } from "../stores/chat.js";
import { suggestionActions } from "../suggestionSession.js";
import { useWriteSession } from "../writeSession.js";
import { CLOSE_LINE } from "../components/lines/NodeMarks.js";

let greetedCard = ""; // 开场白说过的卡：进卡页的 seen 请求还没回来时再次加载，不能再说一遍

// 故事卡页：就是写章页。卡的纲、这张卡的各章、一章的正文和流式写章都在这一页；
// 路由是 card/<卷 id>/new（没有 :card 参数）时是新故事卡（只有聊天：聊出一张卡后换到那张卡的页面）。
// 地址里的 ?chapter= 决定中间显示什么：没有 = 卡的纲，<章 id> = 那一章，new = 正在写的新章（也是"开始写下一章"的指令）。
// 地址里的 ?focus=1 是聚焦模式（卡的章表摊开直接改），只在卡的纲视图里有效，离开这张卡自然就退出了。
// 章列表里有"待写章"（只有计划、没有正文）：它们没有章页，不能重写、续写、手改，也不是聊天选中的对象。
// 章 id 是后端给的随机串，只给程序用；界面上说的"第几章"是 position，删章后会前移。
export default {
  components: { CardToc, ChapterView, ChatPanel, Console, ConfirmDialog, CrumbBar, DirectionStart, ErrorNotice, FocusView, ItemList, OutlineBlock, TensionCurve, PageFrame, PlanEmpty, WriteFooter, WriteIdea },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const id = computed(() => route.params.id);
    const vol = computed(() => route.params.vol);
    const cardId = computed(() => route.params.card); // 新故事卡的路由没有这个参数
    const isNew = computed(() => !cardId.value);

    const volumes = ref(null);
    const card = ref(null);
    const chapters = ref(null);
    const error = ref("");
    const outlineOpen = ref(false);
    const libOpen = ref(false); // 左栏换成线库：控制台的"＋ 挂一条线"和目录最下面的"线库"都开它
    const asking = ref(false); // 正在问"本章要求"
    const editing = ref(false); // 正在手改本章：底部操作条收起
    const writeAsk = ref(null); // 正在问"要连续写章吗"：{position, resume, adopt, total, left}
    const rewriteAsk = ref(null); // 正在问"要按批注重写这几章吗"：{items: [{chapterId, idea, position, note}]}
    let writeAfterLoad = false; // 点了聊天里的"采纳"：等章表取到最新后直接开始连续写（不再弹确认）
    const deleting = ref(null); // 正在问"确定删除这一章吗"：要删的那一章 {id, position, title}
    const deleteBusy = ref(false);
    const deleteError = ref("");
    const actionError = ref(""); // 加章、写这一章被拒绝的原因
    const noPlanned = ref(false); // 要写下一章，但这张卡没有待写的章
    const bundle = ref(null); // 正在看的这一章的写章组件（只用来知道它由哪几段组成）
    const bottom = ref(null);
    const announce = ref(""); // 读屏软件用的状态提示（写作中正文区不逐段念）

    const volApi = () => `/novels/${encodeURIComponent(id.value)}/volumes/${encodeURIComponent(vol.value)}`;
    const cardApi = () => `${volApi()}/cards/${encodeURIComponent(cardId.value)}`;
    const cardApiPath = computed(cardApi);
    const chatScope = computed(() => (isNew.value ? `volume:${vol.value}` : `card:${cardId.value}`));
    // 页面自己换地址（开始写、写完换到那一章）不算离开，不问
    const here = (query = {}) => withoutGuard(() => router.replace({ path: route.path, query }));

    // ---- 数据 ----
    const beginLoad = latestOnly(); // 换卡后，慢的旧请求不能盖掉新的
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const v = await api("GET", `/novels/${encodeURIComponent(id.value)}/volumes`);
        if (!isLatest()) return;
        // 地址里的卷不存在（旧链接）：回总览，不显示错误
        if (!v.some((x) => x.id === vol.value)) return void ((writeAfterLoad = false), router.replace(overviewRoute(id.value)));
        volumes.value = v;
        if (isNew.value) return;
        const [c, ch] = await Promise.all([api("GET", cardApi()), api("GET", cardApi() + "/chapters")]);
        if (!isLatest()) return;
        [card.value, chapters.value] = [c, ch];
        if (writeAfterLoad) {
          writeAfterLoad = false;
          if (!busy.value && nextToWrite(ch)) run.start();
        }
        // 开场白只在"AI 创建、还没认可、没进过"的卡第一次进入时说一次；放进聊天面板的消息流，不进聊天历史（刷新后不会再有）
        if (c.pending === "new" && !c.entered && greetedCard !== c.id) {
          greetedCard = c.id;
          postToChat(id.value, chatScope.value, { kind: "ai", text: LABELS.cardOpening(c.title, ch.length > 0) });
        }
        // 打开页面就算看过这些章了（后端把当前写完的章都标上）；失败不打扰写作
        api("POST", cardApi() + "/seen").catch(() => {});
      } catch (e) {
        if (!isLatest()) return;
        writeAfterLoad = false; // 这次没取到章表，不开写；标记留着会让之后别的 load 突然开始写
        // 卡不存在（删掉了、旧链接）：回它所在的整卷页
        if (volumes.value && [400, 404].includes(e.status)) router.replace(volumePath(id.value, vol.value));
        else error.value = errorText(e);
      }
    }

    // ---- 流式写章 ----
    const write = useWriteSession(() => ({ novelId: id.value, vol: vol.value, card: cardId.value }), {
      // 地址里的 chapter=new 是"开始写"的指令：开始后立刻去掉（连同 idea），否则准备阶段刷新页面会再写一遍。
      // 正在写新章的事由 writeSession 持有，收到 start 事件章 id 定了再换成 chapter=<章 id>
      // 连续写章（follow 为假）时页面停在卡页，不换地址
      began: ({ mode, chapterId, follow }) => {
        asking.value = false;
        announce.value = "";
        if (follow) here(mode === "new" ? {} : { chapter: chapterId });
      },
      started: ({ chapterId, follow }) => {
        refreshSuggestions(); // 开始写就是认可：聊天里的建议卡跟着收起
        load();
        if (follow) return here({ chapter: chapterId });
      },
      ended: onWriteEnded,
    });

    // request：{mode, chapterId, idea?}；new 的是待写章，continue / rewrite 的是已有的章；第几章和已有的字从章列表里取
    function begin(request) {
      const chapter = request.chapterId ? chapters.value?.find((c) => c.id === request.chapterId) : null;
      const seed = request.mode === "continue" && chapter ? { title: chapter.title, body: chapter.body } : null;
      return write.start({ ...request, position: chapter?.position ?? null, seed });
    }

    // 连续写章：每一章（follow 为假）写完只刷新数据，不换地址；"下一步"由循环接着写、结束后聊天里的状态卡说结论
    const run = useContinuousWrite({ chapters: () => chapters.value, write, begin });
    // 正在写章（含连续写章章与章之间的空隙）：结构类操作都禁用
    const busy = computed(() => write.active.value || run.on.value);

    async function onWriteEnded(result) {
      const streamed = wordCount(write.state.text); // 页面重新取数据前，这一章的字数还在
      await load();
      // 超过 3000 字会被压缩，存盘的是压缩稿：以重新取到的正文为准，取不到才用流式收到的字数
      const savedBody = chapters.value?.find((c) => c.id === result.chapterId)?.body;
      const words = savedBody == null ? streamed : wordCount(savedBody);
      refreshSuggestions(); // 开始写已经认可了这张卡，写失败也一样
      if (result.follow) await here(result.chapterId == null ? {} : { chapter: result.chapterId });
      if (result.kind !== "done") return;
      announce.value = `已写完第 ${result.position} 章`;
      if (result.overLimit) postToChat(id.value, chatScope.value, { kind: "ai", text: LABELS.compress.over });
      if (result.follow && result.summary) postToChat(id.value, chatScope.value, { kind: "ai", text: result.summary });
      if (result.changeId) {
        postToChat(id.value, chatScope.value, changeRow(LABELS.run.wrote, `${LABELS.run.chapter(result.position)} · ${formatNumber(words)} 字`, result.changeId));
      }
    }

    // 换书、换卷、换卡：停掉正在写的，重新取数据
    watch(
      [id, vol, cardId],
      () => {
        run.cancel();
        write.abort();
        write.clearError();
        writeAfterLoad = false;
        volumes.value = card.value = chapters.value = null;
        outlineOpen.value = libOpen.value = asking.value = editing.value = noPlanned.value = false;
        actionError.value = "";
        deleting.value = writeAsk.value = rewriteAsk.value = null;
        load();
      },
      { immediate: true },
    );
    // "交给 AI"要开始连续写章：先问一句，确认了才写（写章会用掉一次生成，卡也跟着被采纳）
    function askWriteAll() {
      const next = nextToWrite(chapters.value ?? []);
      if (!next) return;
      const { total, done } = chapterTally(chapters.value);
      writeAsk.value = {
        position: next.position,
        resume: next.status === CHAPTER_STATUS.PARTIAL,
        adopt: ["new", "replan"].includes(card.value?.pending),
        total,
        left: total - done,
      };
    }
    // 点聊天里这张卡的建议卡"采纳"：先记下，等 changed 触发的 load() 取到最新章表再开写
    function startAfterAccept() {
      writeAfterLoad = true;
    }
    function confirmWriteAll() {
      writeAsk.value = null;
      run.start();
    }
    // 聚焦页写完的章批注了正文（chapter_body，只在前端用）并点了"发送给 AI"/"交给 AI"：先问一句，确认了才一章章重写（每章用掉一次生成）。
    // 这里按章当前的位置从小到大排；章已经被删掉的批注直接丢掉
    function askRewrite(notes) {
      const items = [];
      for (const note of notes) {
        const chapter = chapters.value?.find((c) => c.id === note.target.chapter_id);
        if (chapter) items.push({ chapterId: chapter.id, idea: note.text, position: chapter.position, note });
        else removeNote(note.id);
      }
      const say = (text) => postToChat(id.value, chatScope.value, { kind: "note", text });
      if (!items.length) return say(LABELS.anno.chapterGone);
      if (busy.value) return say(LABELS.anno.busyKeep);
      rewriteAsk.value = { items: items.sort((a, b) => a.position - b.position) };
    }
    async function confirmRewrite() {
      const { items } = rewriteAsk.value;
      rewriteAsk.value = null;
      const lines = items.map(({ note }) => ({ label: note.label, text: note.text }));
      postToChat(id.value, chatScope.value, { kind: "user", text: "", notes: lines });
      // 重写期间批注条标成 sending（输入框上方不显示）；某章没写完，剩下的批注放回去，写完的已经 removeNote
      const ids = items.map(({ note }) => note.id);
      markSending(ids, true);
      try {
        await run.startRewrite(items, (item) => removeNote(item.note.id));
      } finally {
        backToDraft(ids); // 写完的已经 removeNote；停止或出错时剩下的退回成草稿
      }
    }
    const rewritePositions = computed(() => (rewriteAsk.value?.items ?? []).map((i) => i.position));
    const rewriteTitle = computed(() => LABELS.anno.rewrite.title(rewritePositions.value));
    const rewriteMessage = computed(() => LABELS.anno.rewrite.message(rewritePositions.value));
    // 写下一个要写的章：第一个待写章；它前面有写到一半的章就接着写那一章。没有可写的章：回到卡页，说清怎么办
    function startNext(idea = "") {
      const next = nextToWrite(chapters.value ?? []);
      noPlanned.value = !next;
      if (!next) return here({});
      return begin({ mode: next.status === CHAPTER_STATUS.PARTIAL ? "continue" : "new", chapterId: next.id, idea });
    }
    // 地址里是 chapter=new：别处（确认卡、聊天的 open_write）要这一页开始写下一章。要等章列表取到才知道写哪一章
    watch(
      [() => route.query.chapter, chapters],
      ([chapter, list]) => {
        if (chapter === "new" && list && !isNew.value && !write.active.value) startNext(String(route.query.idea ?? "").slice(0, IDEA_MAX));
      },
      { immediate: true },
    );

    onBeforeUnmount(() => {
      run.cancel();
      write.abort();
    });

    // 确认离开后写作状态先收尾，正在写的那一章随之"不存在"：这时别把地址改回卡页，否则会顶掉正要去的那次导航
    let leaving = false;
    watch(() => route.fullPath, () => (leaving = false));
    const leave = (action) => async () => {
      leaving = true;
      try {
        await action();
      } catch (e) {
        leaving = false;
        throw e;
      }
    };

    const leaveText = () => (run.rewriting.value ? LABELS.run.leaveRewrite : LABELS.run.leave);
    // 离开前的确认：正在写（含准备中）。"保留"是照旧停写（后端把已写的存成写到一半），"丢弃"让后端停下并丢掉这次写的
    // 连续写章中：不再开下一章，当前这一章按选的处理；离开了循环也就结束了
    useLeaveGuard(() =>
      run.on.value
        ? {
            title: leaveText().title,
            message: leaveText().message,
            keepLabel: leaveText().keep,
            dropLabel: leaveText().drop,
            keep: leave(async () => (run.halt(), await write.abort(), run.cancel())),
            drop: leave(async () => (run.halt(), await write.discard(), run.cancel())),
          }
        : write.active.value
        ? {
            title: "这一章还没写完",
            message: `现在离开会中断它。已经写出来的 ${formatNumber(wordCount(write.state.text))} 字，你想怎么处理？`,
            keepLabel: "保留已写的内容并离开",
            dropLabel: "丢弃这一章已写的内容并离开",
            keep: leave(write.abort),
            drop: leave(write.discard),
          }
        : null,
    );

    // ---- 看哪一块 ----
    const written = computed(() => (chapters.value ?? []).filter((c) => c.status !== CHAPTER_STATUS.PLANNED)); // 有章页的章
    const livePosition = computed(() => write.state.position ?? nextToWrite(chapters.value ?? [])?.position ?? 1);
    // 聚焦页里的 chapter= 是要定位的那一章，不是要打开的章页
    const wantId = computed(() => {
      const q = route.query.chapter;
      return typeof q === "string" && q !== "new" && route.query.focus !== "1" ? q : null;
    });
    // 开写新章时地址里已经没有 chapter 了（见 began）：仍然看着准备清单；chapter=new 只在被换掉之前的一瞬间出现
    const preparingNew = computed(() => {
      const q = route.query.chapter;
      return write.active.value && !run.on.value && write.state.mode === "new" && (q === "new" || (q === undefined && write.state.phase === "prepare"));
    });
    const live = computed(() => write.active.value && (preparingNew.value || (wantId.value != null && wantId.value === write.state.chapterId)));
    // 待写章没有章页：地址指到它（旧链接）就当不存在，回到卡的纲
    const saved = computed(() => (live.value || wantId.value == null ? null : (written.value.find((c) => c.id === wantId.value) ?? null)));

    const viewId = computed(() => (live.value ? write.state.chapterId : (saved.value?.id ?? null)));
    const viewPosition = computed(() => (live.value ? livePosition.value : (saved.value?.position ?? null)));
    const onCard = computed(() => !live.value && !saved.value);
    const startEditing = ref(route.query.edit === "1" && !isNew.value); // 只在进页时用一次：展开卡纲的编辑态，然后从地址里去掉
    const onEditStarted = () => {
      startEditing.value = false;
      here({});
    };
    const focusOn = computed(() => !isNew.value && onCard.value && route.query.focus === "1");
    const focusTarget = computed(() => (focusOn.value && typeof route.query.chapter === "string" ? route.query.chapter : ""));
    // 地址指向不存在的章（删掉了、旧链接里是章号）：回到卡的纲
    const missing = computed(() => wantId.value != null && !live.value && !saved.value && !!chapters.value);
    const cardName = computed(() => card.value?.title ?? "");
    const target = computed(() => (live.value ? write.state.target : null) ?? card.value?.target_words ?? null);

    watch(missing, (gone) => gone && !leaving && here({}));
    // 进了某一章就算离开了展开的纲，回来时是卡的纲视图本身
    watch(onCard, (on) => on || (outlineOpen.value = false));

    // ---- 章页的内容 ----
    const cardTo = () => cardRoute(id.value, vol.value, cardId.value);
    const chapterTo = (chapterId) => `${cardTo()}?chapter=${chapterId}`;
    function openOutline() {
      outlineOpen.value = true;
      router.push(cardTo());
    }
    // "这一章的写章组件"：本章功能、写到哪里停、相关设定、前文。计划取自这一章的计划字段；
    // 写过的章再问一次写章组件接口，知道它开写时实际带了哪几段（旧章没有计划，退路是整张卡的卡纲）
    const viewChapter = computed(() => chapters.value?.find((c) => c.id === viewId.value) ?? null);
    const loadBundle = latestOnly();
    watch([viewId, () => saved.value?.status], async () => {
      const isLatest = loadBundle();
      bundle.value = null;
      if (!saved.value) return;
      try {
        const b = await api("GET", `${cardApi()}/chapters/${encodeURIComponent(saved.value.id)}/bundle`);
        if (isLatest()) bundle.value = b;
      } catch {
        // 这个功能之前写的章没有记录：用计划字段就够了
      }
    });
    // 这一章里线的标记（只有写完的章有）；正文改了、换章、写完时重取，改了范围后也重取
    const marks = ref([]);
    const loadMarks = latestOnly();
    async function refreshMarks() {
      const isLatest = loadMarks();
      const c = saved.value;
      if (c?.status !== CHAPTER_STATUS.DONE) return void (marks.value = []);
      try {
        const got = await api("GET", `${cardApi()}/chapters/${encodeURIComponent(c.id)}/marks`);
        if (isLatest()) marks.value = got;
      } catch {
        if (isLatest()) marks.value = []; // 标记只是附带的显示，取不到不打扰读章
      }
    }
    watch([viewId, () => saved.value?.status, () => saved.value?.body], refreshMarks);
    // 章页下方的待确认处理过了：采纳的记录出现在线标记里，卡上的新线候选（控制台）也少了
    const proposalsChanged = () => {
      refreshMarks();
      load();
    };
    async function setRange(recordId, start, end) {
      await api("PUT", `/novels/${encodeURIComponent(id.value)}/records/${encodeURIComponent(recordId)}/span`, { start, end });
      await refreshMarks();
    }
    // 章页选中文字自己标成线：新建一条已确认的记录（线库页读到的就是它），再重取这一章的标记；删标记同理
    const loadLines = () => api("GET", `/novels/${encodeURIComponent(id.value)}/lines`);
    const loadSeeds = () => api("GET", `/novels/${encodeURIComponent(id.value)}/seeds?status=planted`);
    // closes 是 null（不收）、CLOSE_LINE（收了这条线）或伏笔 id；埋下的和收的一次带上，后端一个事务建好
    async function addMark({ line_id, note, plants, closes, text, start, end }) {
      const marks = closes === CLOSE_LINE ? { closes_line: true } : closes ? { closes_seed_id: closes } : {};
      const body = { note, text, start, end, card_id: cardId.value, chapter_id: saved.value.id, plants, ...marks };
      await api("POST", `/novels/${encodeURIComponent(id.value)}/lines/${encodeURIComponent(line_id)}/records`, body);
      await refreshMarks();
    }
    async function removeMark(recordId, lineId) {
      await api("DELETE", `/novels/${encodeURIComponent(id.value)}/records/${encodeURIComponent(recordId)}?line=${encodeURIComponent(lineId)}`);
      await refreshMarks();
    }
    const goLine = (lineId) => router.push(linesPath(id.value, lineId));
    const hasSection = (key) => !bundle.value || bundle.value.sections.some((s) => s.key === key);
    const focusTo = (chapterId = "") => `${cardTo()}?focus=1${chapterId ? `&chapter=${chapterId}` : ""}`;
    const basis = computed(() => {
      const c = viewChapter.value;
      const prev = written.value.find((w) => w.position === viewPosition.value - 1);
      const items = [];
      if (c?.task) items.push({ text: `本章功能 · ${snippet(c.task, 16)}`, tip: "双击：在聚焦模式里看和改", go: () => router.push(focusTo()) });
      else if (bundle.value?.sections.some((s) => s.key === "card")) items.push({ text: "故事卡 · 卡纲（这一章没有计划）", tip: "双击：打开这张卡的纲", go: openOutline });
      if (c?.end_state) items.push({ text: `写到哪里停 · ${snippet(c.end_state, 16)}`, tip: "双击：在聚焦模式里看和改", go: () => router.push(focusTo()) });
      if (c?.needs.length) items.push({ text: `相关设定 · ${c.needs.map((n) => n.name).join("、")}`, tip: "双击：去世界观页", go: () => router.push(nodePath(id.value, "world")) });
      if (prev && hasSection("prior")) items.push({ text: `前文 · 本卡第 ${prev.position} 章`, tip: `双击：打开第 ${prev.position} 章`, go: () => router.push(chapterTo(prev.id)) });
      return items;
    });
    const onJump = (i) => basis.value[i].go();

    const base = () => ({
      kicker: `← 故事卡 · ${cardName.value}`,
      backTo: cardTo(),
      basis: basis.value,
      target: target.value,
      quote: { ref: `chapter:${viewId.value}`, lead: `第 ${viewPosition.value} 章` },
      busy: busy.value,
      novelId: id.value,
    });
    const chapterProps = computed(() => {
      if (live.value) return liveChapterProps(base(), viewPosition.value, write.state);
      const c = saved.value;
      if (!c) return null;
      // 改正文和改章名是同一个 PUT：没改的那一项原样带上，后端整章覆盖
      const putChapter = async (changes) => {
        await api("PUT", `${cardApi()}/chapters/${encodeURIComponent(c.id)}`, { title: c.title, body: c.body, ...changes });
        await load();
      };
      const save = (body) => putChapter({ body });
      const rename = (title) => putChapter({ title });
      return savedChapterProps(base(), c, { busy: busy.value, save, rename, marks: marks.value, setRange, goLine, loadLines, loadSeeds, addMark, removeMark, proposals: `${cardApi()}/chapters/${encodeURIComponent(c.id)}/proposals`, retryUpdate: `${cardApi()}/chapters/${encodeURIComponent(c.id)}/update/retry` });
    });

    // ---- 卡的纲视图 ----
    // 概况胶囊：进度、来源（自建卡没有；认可前淡桂花，认可后变灰但保留）、位置、章数、创建日期。进度的判断在后端，文字和列表筛选共用 cardFilter 的配置
    const tags = computed(() => {
      const c = card.value;
      return [
        { text: FILTERS[c.progress]?.label },
        c.source === "ai" && { text: LABELS.aiCreated, kind: c.pending === "new" ? "osm" : "" },
        { text: c.position || "不指定" },
        { text: LABELS.chapterCount(chapterTally(chapters.value ?? [])) },
        c.created && { text: LABELS.createdOn(c.created) },
      ].filter((t) => t?.text);
    });
    // 只有两种情况不能删：这一章正在写（后端也拒绝）、写章期间（自动存盘会把章再建出来）。已完成的卡可以直接删章，后端不要求重新打开
    const deleteBlock = (writing) => (writing ? "正在写，不能删除" : busy.value ? "正在写章，写完再删" : "");
    const deleteMenu = (chapter, writing) => [{ label: "删除这一章", warm: true, disabledReason: deleteBlock(writing), run: () => askDelete(chapter) }];
    const firstPlanned = computed(() => {
      const next = nextToWrite(chapters.value ?? []);
      return next?.status === CHAPTER_STATUS.PLANNED ? next : null; // 它前面有写到一半的章：那一章要先从它自己的页面接着写
    });
    const plannedCount = computed(() => (chapters.value ?? []).filter((c) => c.status === CHAPTER_STATUS.PLANNED).length);
    const chapterItems = computed(() =>
      (chapters.value ?? []).map((c) => {
        const tone = toneOf(c);
        const planned = c.status === CHAPTER_STATUS.PLANNED;
        const writing = write.active.value && write.state.chapterId === c.id;
        return {
          key: c.id,
          title: chapterHeading(c.position, c.title),
          tags: [writing ? { text: LABELS.run.live, kind: "ai" } : TONE_TAG[tone]],
          meta: planned && !writing ? "" : `${formatNumber(wordCount(writing ? write.state.text : c.body))} 字`,
          summary: planned && !writing ? snippet(c.task, 30) || "（本章功能还没填）" : snippet(writing ? write.state.text : c.body, 30),
          to: planned ? focusTo(c.id) : chapterTo(c.id),
          live: writing,
          paper: !planned || writing,
          planned: planned && !writing,
          muted: planned && !writing,
          lines: c.lines,
          tension: c.tension,
          menu: deleteMenu(c, writing),
          // 正在写的那一行已经有"写作中"标记，再给"写这一章"会误导（从准备到写完 state.chapterId 都是它）
          action: !writing && firstPlanned.value?.id === c.id ? { label: "写这一章", disabled: busy.value || !c.task, run: () => begin({ mode: "new", chapterId: c.id }) } : null,
        };
      }),
    );
    const canAdd = computed(() => !busy.value && (chapters.value?.length ?? 0) < MAX_CHAPTERS);
    // 有章且都还没写才能重新规划（后端也拒绝有写好或写到一半的章）
    const canReplan = computed(() => !!chapters.value?.length && chapters.value.every((c) => c.status === CHAPTER_STATUS.PLANNED));
    const replanBox = ref(null);
    const goReplan = () => replanBox.value?.focus();

    async function addChapter() {
      actionError.value = "";
      try {
        await api("POST", cardApi() + "/chapters", { task: "" });
        await load();
      } catch (e) {
        actionError.value = errorText(e);
      }
    }
    const enterFocus = () => withoutGuard(() => router.push(focusTo()));
    const exitFocus = () => withoutGuard(() => router.push(cardTo()));

    // 纲的展开页 = 正文 + 章表自动生成的"章节安排""结束时的状态"（只读）：这两节旁提示去聚焦模式改
    // 正文用后端去掉"为什么这样写"一节的版本：那一节在展开页里是独立的小块
    const outlineShown = computed(() => {
      const generated = (card.value.plan_text ?? "").replace(/^## .+$/gm, "$&\n\n*（在聚焦模式里修改）*");
      return [card.value.body_shown, generated].filter(Boolean).join("\n\n");
    });

    async function saveOutline(text) {
      await api("PUT", cardApi(), { position: card.value.position, body: text });
      await load();
    }
    // 控制台的大字是正文里的"核心"一段，终点是卡自己的一格
    const saveCore = async (text) => {
      await api("PUT", cardApi() + "/console", { core: text });
      await load();
    };
    async function saveEndpoint(text) {
      await api("PUT", cardApi() + "/endpoint", { text });
      await load();
    }
    const core = computed(() => card.value?.core ?? "");
    // 空卡：没有章、卡纲也没写内容。控制台里改放"让 AI 提几个方向"；点子卡（卷纲放出的）有一句话，不算空，仍走采纳时规划
    const emptyCard = computed(() => !isNew.value && !!chapters.value && !chapters.value.length && !core.value);
    // 并入正文：先查（只提示），作者看过再并；之后正文一变或加了章，后端自动退回施工中
    const reviewApi = () => `/novels/${encodeURIComponent(id.value)}/review`; // 审核开关全书一个
    const mergeActions = {
      check: () => api("POST", cardApi() + "/merge-check"),
      merge: async () => {
        await api("POST", cardApi() + "/merge");
        await load();
      },
      reviewOn: () => api("GET", reviewApi()),
      setReviewOn: (on) => api("PUT", reviewApi(), { on }),
      plantSeed: (body) => api("POST", cardApi() + "/review/seed", body),
      // 补出来的是一张建议卡，到它的页面去采纳或拒绝；等的时候人已经走开了就不拉回来
      insertCard: async (proposal) => {
        const from = cardId.value;
        const made = await api("POST", cardApi() + "/review/insert-card", proposal);
        refreshSuggestions();
        if (cardId.value === from) await router.push(cardRoute(id.value, vol.value, made.card_id));
      },
      goChapter: (chapterId) => router.push(chapterTo(chapterId)), // 地址里没有 focus=1，顺带退出聚焦
    };
    const startNew = startNext;
    const writeStatus = run.status;
    const stopWrite = () => (run.on.value ? run.stop() : write.stop());

    // ---- 目录、聊天、路径栏、位置 ----
    const tocChapters = computed(() =>
      (chapters.value ?? []).map((c) => ({
        id: c.id,
        position: c.position,
        title: c.title,
        hint: write.active.value && write.state.chapterId === c.id ? (write.state.phase === "prepare" ? "prepare" : "writing") : c.status === CHAPTER_STATUS.DONE ? "" : c.status,
      })),
    );
    const tocCard = computed(() => (isNew.value || !card.value ? null : { id: cardId.value, title: card.value.title }));

    const cardTarget = computed(() => `card:${cardId.value}`);
    const modifier = computed(() => {
      if (isNew.value || !card.value) return null;
      if (saved.value) {
        return { ref: `chapter:${saved.value.id}`, label: `${cardName.value} · 第 ${saved.value.position} 章` };
      }
      return { ref: cardTarget.value, label: cardName.value };
    });

    // 聊天在新故事卡页建出了卡：换到它的页面（replace：后退不该回到空的新卡页）
    const onCardCreated = (newId) => isNew.value && router.replace(cardRoute(id.value, vol.value, newId));

    const toVolume = () => router.push(volumePath(id.value, vol.value)); // 建议卡被拒绝、卡藏起来了
    // 聚焦页脚的采纳、拒绝和聊天里的建议卡是同一套
    const adopt = suggestionActions(() => ({ novelId: id.value, volume: vol.value, scope: chatScope.value }), { changed: load, leave: toVolume });

    const volCrumb = computed(() => ({
      text: volumeTitle(volumes.value.find((v) => v.id === vol.value)),
      to: volumePath(id.value, vol.value),
    }));
    const crumbs = computed(() => {
      if (!volumes.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      if (isNew.value) return [book, volCrumb.value, { text: "新故事卡" }];
      if (!card.value) return null;
      const label = `故事卡 · ${cardName.value}`;
      return onCard.value
        ? [book, volCrumb.value, { text: label }]
        : [book, volCrumb.value, { text: label, to: cardTo() }, { text: `第 ${viewPosition.value} 章` }];
    });

    // ---- 底部操作条 ----
    const footerMode = computed(() => {
      if (!card.value || error.value || editing.value) return "";
      if (live.value) return write.state.phase === "writing" ? "writing" : "preparing";
      const c = saved.value;
      if (!c) return "";
      return c.status === CHAPTER_STATUS.PARTIAL ? "partial" : "done";
    });
    const footerWords = computed(() => wordCount(live.value ? write.state.text : (saved.value?.body ?? "")));
    // 本章是最后一个写完的章，而且后面还有待写章、或者还能再加章
    const canNext = computed(() => {
      const c = saved.value;
      if (!c || c.status !== CHAPTER_STATUS.DONE || written.value.at(-1)?.id !== c.id) return false;
      return chapters.value.some((x) => x.status === CHAPTER_STATUS.PLANNED) || chapters.value.length < MAX_CHAPTERS;
    });

    async function confirmDelete() {
      const chapterId = deleting.value.id;
      deleteBusy.value = true;
      deleteError.value = "";
      try {
        await api("DELETE", `${cardApi()}/chapters/${encodeURIComponent(chapterId)}`);
        deleting.value = null;
        if (wantId.value === chapterId) await here({}); // 正停在这一章：回到卡页
        await load();
      } catch (e) {
        deleteError.value = errorText(e);
      } finally {
        deleteBusy.value = false;
      }
    }
    const askDelete = (chapter) => {
      deleteError.value = "";
      deleting.value = { id: chapter.id, position: chapter.position, title: chapter.title };
    };
    const askDeleteViewed = () => askDelete(saved.value);
    // 删到最后一章时说清：终点只存卡上，新的最后一章的章末就是它
    const deleteMessage = computed(() => {
      const d = deleting.value;
      if (!d) return "";
      const last = d.position === chapters.value.length && chapters.value.length > 1;
      return `「${chapterHeading(d.position, d.title)}」会被永久删除，后面的章会自动前移一位，不能恢复。${last ? LABELS.focus.deleteLast : ""}`;
    });

    // 换了一章：上一章的修改状态（和文本框里没存的字）不带过来
    watch(viewId, () => (editing.value = false));

    // 写作时正文往下长：人在底部附近就跟着滚，往上翻看时不拉他
    watch(
      () => write.state.text,
      async () => {
        await nextTick();
        const box = bottom.value?.closest(".frame__scroll");
        if (box && box.scrollHeight - box.scrollTop - box.clientHeight < 200) box.scrollTop = box.scrollHeight;
      },
    );

    return {
      id, vol, isNew, card, chapters, run, writeStatus, stopWrite, error, outlineOpen, asking, editing, bottom, announce, chatScope, write, busy, load, begin, startNew, emptyCard,
      hasContent: computed(() => !isNew.value), opener: computed(() => (isNew.value ? CHAT_SESSIONS.openingCard : "")), tocCard, tocChapters, viewId, viewPosition, onCard, modifier, crumbs,
      canReplan, replanBox, goReplan, proposalsChanged, chapterProps, onJump, tags, cardApiPath, chapterItems, plannedCount, outlineShown, canAdd, addChapter, actionError, noPlanned, focusOn, startEditing, onEditStarted, enterFocus, exitFocus, chapterTo, refresh: load, NO_PLANNED_TEXT, askDelete, saveOutline, saveCore, saveEndpoint, core, libOpen, mergeActions, adopt, focusTarget,
      LABELS, footerMode, footerWords, canNext, target, deleting, deleteBusy, deleteError, deleteMessage, askDeleteViewed, confirmDelete, writeAsk, askWriteAll, startAfterAccept, confirmWriteAll, rewriteAsk, rewriteTitle, rewriteMessage, askRewrite, confirmRewrite, ARW: LABELS.anno.rewrite, RUN: LABELS.run, onCardCreated, toVolume, cardTarget,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="card" :has-content="hasContent" :footer="!!footerMode" :no-toc="focusOn">
        <template #toc>
          <CardToc v-if="isNew || card" :novel-id="id" :vol="vol" :card="tocCard" :chapters="tocChapters" :current="viewId" :on-card="onCard" v-model:lib="libOpen" :attached-lines="card?.attached_lines ?? []" @open-card="outlineOpen = false" @lines-saved="load" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="chatScope" :new-card="isNew" :modifier="modifier" :opener="opener" :plan-base="isNew ? '' : cardApiPath" :suggest-volume="isNew ? '' : vol" :write-status="isNew ? null : writeStatus" :can-replan="canReplan && !busy" :questions="card?.questions ?? []"
                     @changed="load" @replan="goReplan" @card-created="onCardCreated" @leave="toVolume" @write-all="askWriteAll" @rewrite-chapters="askRewrite" @write-after-accept="startAfterAccept" @stop-write="stopWrite" @see-result="enterFocus" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!card" class="page__hint">加载中…</p>

        <template v-else>
          <p class="sr-only" role="status">{{ announce }}</p>
          <p v-if="write.state.compressing" class="page__hint" role="status">{{ LABELS.compress.running }}</p>
          <ErrorNotice v-if="actionError" :text="actionError" :on-discard="() => (actionError = '')" />
          <ErrorNotice v-if="write.state.error" :text="write.state.error.message" :on-retry="() => begin(write.state.error.retry)" :on-discard="write.clearError" />

          <ChapterView v-if="chapterProps" :key="viewPosition" v-bind="chapterProps" @jump="onJump" @editing="editing = $event" @marks="proposalsChanged" @continue="(idea) => begin({ mode: 'continue', chapterId: viewId, idea })" @rewrite="(idea) => begin({ mode: 'rewrite', chapterId: viewId, idea })" />

          <FocusView v-else-if="focusOn" :novel-id="id" :base="cardApiPath" :card="card" :chapters="chapters" :chapter-to="chapterTo" :busy="busy" :target="focusTarget"
                     :actions="adopt" :merge-actions="mergeActions" :refresh="refresh" @exit="exitFocus" @add="addChapter" @delete="askDelete" @write="(chapterId) => begin({ mode: 'new', chapterId })" />

          <div v-else class="cardview">
            <header v-if="!outlineOpen" class="doc-head">
              <div class="doc-head__text">
                <h1 class="doc-head__title doc-head__title--ui" :title="card.title">{{ card.title }}</h1>
                <div class="cardview__tags"><span v-for="t in tags" :key="t.text" class="pill-tag" :class="t.kind && 'pill-tag--' + t.kind">{{ t.text }}</span></div>
              </div>
            </header>

            <Console v-if="!outlineOpen && !startEditing" :key="'console-' + card.id" kind="card" :novel-id="id" accent="camel" :title="card.title" :target="cardTarget" :scope="chatScope"
                     :console-url="cardApiPath + '/console'" :plan-url="cardApiPath + '/plan'" :seeds-url="cardApiPath + '/seeds'" :big="core" :endpoint="card.endpoint" :idea="card.idea"
                     :lines="card.attached_lines" :pending-lines="card.pending_lines" :people="card.people" :chapters="chapters" :questions="card.questions" :story="card.story"
                     :save-big="saveCore" :save-endpoint="saveEndpoint" :on-focus-mode="enterFocus" :empty="emptyCard" :can-replan="canReplan && !busy" :plan-key="(chapters ?? []).map((c) => c.id).join()" @replan="goReplan" @saved="load" @open-lines="libOpen = true" @open-text="outlineOpen = true">
              <template #empty><DirectionStart variant="console" :novel-id="id" :volume="vol" :scope="chatScope" @changed="load" /></template>
            </Console>
            <OutlineBlock v-else v-model:expanded="outlineOpen" :key="card.id" class="card-outline" accent="camel" title="故事卡纲" note="这几章想讲什么问题" :kicker="card.title"
                          :text="card.body" :shown="outlineShown" :preview="card.preview" :second="card.story" :second-label="LABELS.story" :target="cardTarget" :save="saveOutline"
                          :on-focus-mode="enterFocus" :start-editing="startEditing" @edit-started="onEditStarted">
              <template #after>
                <section v-if="card.why" class="why" :aria-label="LABELS.aiWhy">
                  <svg class="why__icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/></svg>
                  <div class="why__body"><span class="why__title">{{ LABELS.aiWhy }}</span><p class="why__text">{{ card.why }}</p></div>
                </section>
              </template>
            </OutlineBlock>

            <template v-if="!outlineOpen">
              <p v-if="noPlanned && chapters.length" class="items__empty">{{ NO_PLANNED_TEXT }}</p>
              <PlanEmpty v-if="!chapters.length" :base="cardApiPath" :can-plan="!busy" @done="load" />
              <div v-if="chapters.length" class="card-chapters__head">
                <h2 class="card-chapters__title">章节安排</h2>
                <span class="card-chapters__count">待写 {{ plannedCount }} 章</span>
                <TensionCurve :chapters="chapters" />
              </div>
              <ItemList class="card-chapters" :items="chapterItems" :add-label="canAdd ? '＋ 加一章' : ''" :empty-text="chapters.length ? NO_PLANNED_TEXT : ''" :on-add="addChapter" />
              <PlanEmpty v-if="canReplan" ref="replanBox" replan :base="cardApiPath" :can-plan="!busy" @done="load" />
            </template>
          </div>

          <span ref="bottom"></span>
        </template>

        <template #footer>
          <WriteFooter v-if="footerMode" :mode="footerMode" :words="footerWords" :target="target" :can-next="canNext" :busy="busy" :asking="asking"
                       @stop="write.stop" @rewrite="(idea) => begin({ mode: 'rewrite', chapterId: viewId, idea })" @delete="askDeleteViewed" @ask="asking = true" @start-next="startNew" @cancel="asking = false" />
        </template>
      </PageFrame>

      <ConfirmDialog v-if="writeAsk" :title="RUN.askWrite.title(writeAsk)" :message="RUN.askWrite.message(writeAsk)"
                     :confirm-label="RUN.askWrite.confirm" @confirm="confirmWriteAll" @cancel="writeAsk = null" />
      <ConfirmDialog v-if="rewriteAsk" :title="rewriteTitle" :message="rewriteMessage" :confirm-label="ARW.confirm" @confirm="confirmRewrite" @cancel="rewriteAsk = null" />
      <ConfirmDialog v-if="deleting" title="确定删除这一章吗？" :message="deleteMessage" warm confirm-label="删除"
                     :busy="deleteBusy" :error="deleteError" @confirm="confirmDelete" @cancel="deleting = null" />
    </div>`,
};
