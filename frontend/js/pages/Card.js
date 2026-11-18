import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardToc from "../components/CardToc.js";
import ChapterView from "../components/ChapterView.js";
import ChatPanel from "../components/ChatPanel.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import FocusView from "../components/FocusView.js";
import ItemList from "../components/ItemList.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import WriteFooter from "../components/WriteFooter.js";
import WriteIdea from "../components/WriteIdea.js";
import { api, errorText } from "../api.js";
import { liveChapterProps, savedChapterProps } from "../chapterPage.js";
import { CHAPTER_STATUS, MAX_CHAPTERS, TONE_TAG, chapterHeading, nextToWrite, toneOf } from "../chapterInfo.js";
import { changeRow } from "../chatSession.js";
import { formatNumber, snippet, volumeTitle, wordCount } from "../format.js";
import { latestOnly } from "../latest.js";
import { useLeaveGuard, withoutGuard } from "../leaveGuard.js";
import { IDEA_MAX, NO_PLANNED_TEXT, cardRoute, nodePath, overviewRoute, volumePath } from "../nodes.js";
import { STATUS } from "../status.js";
import { novels } from "../stores/novel.js";
import { postToChat } from "../stores/chat.js";
import { useWriteSession } from "../writeSession.js";

const NEW_CARD_STEPS = [{ id: "card", title: "故事卡", done: false }];
let visitSeq = 0;

// 故事卡页：就是写章页。卡的纲、这张卡的各章、一章的正文和流式写章都在这一页；
// 路由是 card/<卷 id>/new（没有 :card 参数）时是新故事卡（只有聊天，先走卡的补完流程）。
// 地址里的 ?chapter= 决定中间显示什么：没有 = 卡的纲，<章 id> = 那一章，new = 正在写的新章（也是"开始写下一章"的指令）。
// 地址里的 ?focus=1 是聚焦模式（卡的章表摊开直接改），只在卡的纲视图里有效，离开这张卡自然就退出了。
// 章列表里有"待写章"（只有计划、没有正文）：它们没有章页，不能重写、续写、手改，也不是聊天选中的对象。
// 章 id 是后端给的随机串，只给程序用；界面上说的"第几章"是 position，删章后会前移。
export default {
  components: { CardToc, ChapterView, ChatPanel, ConfirmDialog, CrumbBar, ErrorNotice, FocusView, ItemList, OutlineBlock, PageFrame, WriteFooter, WriteIdea },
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
    const asking = ref(false); // 正在问"本章要求"
    const editing = ref(false); // 正在手改本章：底部操作条收起
    const deleting = ref(null); // 正在问"确定删除这一章吗"：要删的那一章 {id, position, title}
    const deleteBusy = ref(false);
    const deleteError = ref("");
    const actionError = ref(""); // 加章、写这一章被拒绝的原因
    const noPlanned = ref(false); // 要写下一章，但这张卡没有待写的章
    const bundle = ref(null); // 正在看的这一章的写章组件（只用来知道它由哪几段组成）
    const bottom = ref(null);
    const visit = ref("");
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
        if (!v.some((x) => x.id === vol.value)) return void router.replace(overviewRoute(id.value));
        volumes.value = v;
        if (isNew.value) return;
        const [c, ch] = await Promise.all([api("GET", cardApi()), api("GET", cardApi() + "/chapters")]);
        if (!isLatest()) return;
        [card.value, chapters.value] = [c, ch];
        // 打开页面就算看过这些章了（后端把当前写完的章都标上）；失败不打扰写作
        api("POST", cardApi() + "/seen").catch(() => {});
      } catch (e) {
        if (!isLatest()) return;
        // 卡不存在（删掉了、旧链接）：回它所在的整卷页
        if (volumes.value && [400, 404].includes(e.status)) router.replace(volumePath(id.value, vol.value));
        else error.value = errorText(e);
      }
    }

    // ---- 流式写章 ----
    const write = useWriteSession(() => ({ novelId: id.value, vol: vol.value, card: cardId.value }), {
      // 地址里的 chapter=new 是"开始写"的指令：开始后立刻去掉（连同 idea），否则准备阶段刷新页面会再写一遍。
      // 正在写新章的事由 writeSession 持有，收到 start 事件章 id 定了再换成 chapter=<章 id>
      began: ({ mode, chapterId }) => {
        asking.value = false;
        announce.value = "";
        here(mode === "new" ? {} : { chapter: chapterId });
      },
      started: ({ chapterId }) => here({ chapter: chapterId }),
      ended: onWriteEnded,
    });
    const busy = write.active;

    // request：{mode, chapterId, idea?}；new 的是待写章，continue / rewrite 的是已有的章；第几章和已有的字从章列表里取
    function begin(request) {
      const chapter = request.chapterId ? chapters.value?.find((c) => c.id === request.chapterId) : null;
      const seed = request.mode === "continue" && chapter ? { title: chapter.title, body: chapter.body } : null;
      return write.start({ ...request, position: chapter?.position ?? null, seed });
    }

    async function onWriteEnded(result) {
      await load();
      await here(result.chapterId == null ? {} : { chapter: result.chapterId });
      if (result.kind !== "done") return;
      announce.value = `已写完第 ${result.position} 章`;
      if (result.summary) postToChat(id.value, chatScope.value, { kind: "ai", text: result.summary });
      if (result.changeId) {
        const verb = result.mode === "rewrite" ? "重写了" : "写了";
        postToChat(id.value, chatScope.value, changeRow("已改", `AI ${verb}第 ${result.position} 章`, result.changeId));
      }
      postToChat(id.value, chatScope.value, { kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...result.next } });
    }

    // 换书、换卷、换卡：停掉正在写的，重新取数据；进入新故事卡页算新的一次拜访
    watch(
      [id, vol, cardId],
      () => {
        write.abort();
        write.clearError();
        volumes.value = card.value = chapters.value = null;
        outlineOpen.value = asking.value = editing.value = noPlanned.value = false;
        actionError.value = "";
        deleting.value = null;
        if (isNew.value) visit.value = String(++visitSeq);
        load();
      },
      { immediate: true },
    );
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

    onBeforeUnmount(write.abort);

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

    // 离开前的确认：正在写（含准备中）。"保留"是照旧停写（后端把已写的存成写到一半），"丢弃"让后端停下并丢掉这次写的
    useLeaveGuard(() =>
      write.active.value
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
    const wantId = computed(() => {
      const q = route.query.chapter;
      return typeof q === "string" && q !== "new" ? q : null;
    });
    // 开写新章时地址里已经没有 chapter 了（见 began）：仍然看着准备清单；chapter=new 只在被换掉之前的一瞬间出现
    const preparingNew = computed(() => {
      const q = route.query.chapter;
      return write.active.value && write.state.mode === "new" && (q === "new" || (q === undefined && write.state.phase === "prepare"));
    });
    const live = computed(() => write.active.value && (preparingNew.value || (wantId.value != null && wantId.value === write.state.chapterId)));
    // 待写章没有章页：地址指到它（旧链接）就当不存在，回到卡的纲
    const saved = computed(() => (live.value || wantId.value == null ? null : (written.value.find((c) => c.id === wantId.value) ?? null)));

    const viewId = computed(() => (live.value ? write.state.chapterId : (saved.value?.id ?? null)));
    const viewPosition = computed(() => (live.value ? livePosition.value : (saved.value?.position ?? null)));
    const onCard = computed(() => !live.value && !saved.value);
    const focusOn = computed(() => !isNew.value && onCard.value && route.query.focus === "1");
    // 地址指向不存在的章（删掉了、旧链接里是章号）：回到卡的纲
    const missing = computed(() => wantId.value != null && !live.value && !saved.value && !!chapters.value);
    const readonly = computed(() => card.value?.status !== STATUS.WIP);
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
    // "这一章的写章组件"：本章任务、写到哪里停、相关设定、前文。计划取自这一章的计划字段；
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
    const hasSection = (key) => !bundle.value || bundle.value.sections.some((s) => s.key === key);
    const focusTo = () => `${cardTo()}?focus=1`;
    const basis = computed(() => {
      const c = viewChapter.value;
      const prev = written.value.find((w) => w.position === viewPosition.value - 1);
      const items = [];
      if (c?.task) items.push({ text: `本章任务 · ${snippet(c.task, 16)}`, tip: "双击：在聚焦模式里看和改", go: () => router.push(focusTo()) });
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
    });
    const chapterProps = computed(() => {
      if (live.value) return liveChapterProps(base(), viewPosition.value, write.state);
      const c = saved.value;
      if (!c) return null;
      const save = async (body) => {
        await api("PUT", `${cardApi()}/chapters/${encodeURIComponent(c.id)}`, { title: c.title, body });
        await load();
      };
      return savedChapterProps(base(), c, { readonly: readonly.value, busy: busy.value, save });
    });

    // ---- 卡的纲视图 ----
    const tags = computed(() => [card.value.status, card.value.position || "不指定", card.value.created && `创建于 ${card.value.created.slice(5)}`].filter(Boolean));
    // 只有两种情况不能删：这一章正在写（后端也拒绝）、写章期间（自动存盘会把章再建出来）。已完成的卡可以直接删章，后端不要求重新打开
    const deleteBlock = (writing) => (writing ? "正在写，不能删除" : busy.value ? "正在写章，写完再删" : "");
    const deleteMenu = (chapter, writing) => [{ label: "删除这一章", warm: true, disabledReason: deleteBlock(writing), run: () => askDelete(chapter) }];
    const firstPlanned = computed(() => {
      const next = nextToWrite(chapters.value ?? []);
      return next?.status === CHAPTER_STATUS.PLANNED ? next : null; // 它前面有写到一半的章：那一章要先从它自己的页面接着写
    });
    const chapterItems = computed(() =>
      (chapters.value ?? []).map((c) => {
        const tone = toneOf(c);
        const planned = c.status === CHAPTER_STATUS.PLANNED;
        const writing = write.active.value && write.state.chapterId === c.id;
        return {
          key: c.id,
          title: chapterHeading(c.position, c.title),
          tags: [writing ? { text: "写作中", kind: "ai" } : TONE_TAG[tone]],
          meta: planned && !writing ? "" : `${formatNumber(wordCount(writing ? write.state.text : c.body))} 字`,
          summary: planned && !writing ? snippet(c.task, 30) || "（本章任务还没填）" : snippet(writing ? write.state.text : c.body, 30),
          to: planned ? focusTo() : chapterTo(c.id),
          paper: !planned || writing,
          planned: planned && !writing,
          muted: planned && !writing,
          menu: deleteMenu(c, writing),
          action: firstPlanned.value?.id === c.id && !readonly.value ? { label: "写这一章", disabled: busy.value || !c.task, run: () => begin({ mode: "new", chapterId: c.id }) } : null,
        };
      }),
    );
    const canAdd = computed(() => !readonly.value && !busy.value && (chapters.value?.length ?? 0) < MAX_CHAPTERS);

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
    const outlineShown = computed(() => {
      const generated = (card.value.plan_text ?? "").replace(/^## .+$/gm, "$&\n\n*（在聚焦模式里修改）*");
      return [card.value.body, generated].filter(Boolean).join("\n\n");
    });

    async function saveOutline(text) {
      await api("PUT", cardApi(), { position: card.value.position, body: text });
      await load();
    }
    async function reopen() {
      try {
        await api("PUT", cardApi() + "/status", { status: STATUS.WIP });
        await load();
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const startNew = startNext;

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

    function onFlowDone(res) {
      const made = res.results.find((r) => r.card_id);
      if (!made) return;
      postToChat(id.value, `card:${made.card_id}`, { kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...res.next } });
      router.replace(cardRoute(id.value, vol.value, made.card_id));
    }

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
      // 已完成的卡里不能重写、不能接着写，但后端允许删章，所以仍显示操作条，只剩"删除这一章"和字数
      if (readonly.value) return "locked";
      return c.status === CHAPTER_STATUS.PARTIAL ? "partial" : "done";
    });
    const footerWords = computed(() => wordCount(live.value ? write.state.text : (saved.value?.body ?? "")));
    // 本章是最后一个写完的章，而且后面还有待写章、或者还能再加章
    const canNext = computed(() => {
      const c = saved.value;
      if (!c || readonly.value || c.status !== CHAPTER_STATUS.DONE || written.value.at(-1)?.id !== c.id) return false;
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
    const deleteMessage = computed(() => (deleting.value ? `「${chapterHeading(deleting.value.position, deleting.value.title)}」会被永久删除，后面的章会自动前移一位，不能恢复。` : ""));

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
      id, vol, isNew, card, chapters, error, outlineOpen, asking, editing, bottom, visit, announce, chatScope, write, busy, load, begin, startNew,
      hasContent: computed(() => !isNew.value), steps: NEW_CARD_STEPS, tocCard, tocChapters, viewId, viewPosition, onCard, modifier, crumbs,
      chapterProps, onJump, readonly, tags, cardApiPath, chapterItems, outlineShown, canAdd, addChapter, actionError, noPlanned, focusOn, enterFocus, exitFocus, chapterTo, refresh: load, NO_PLANNED_TEXT, askDelete, saveOutline, reopen,
      footerMode, footerWords, canNext, target, deleting, deleteBusy, deleteError, deleteMessage, askDeleteViewed, confirmDelete, onFlowDone, cardTarget,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="card" :has-content="hasContent" :footer="!!footerMode" :no-toc="focusOn">
        <template #toc>
          <CardToc v-if="isNew || card" :novel-id="id" :vol="vol" :card="tocCard" :chapters="tocChapters" :current="viewId" :on-card="onCard" @open-card="outlineOpen = false" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="chatScope" :modifier="modifier" :flow="isNew" :steps="steps" :auto-start="isNew" :visit="visit"
                     @changed="load" @flow-done="onFlowDone" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!card" class="page__hint">加载中…</p>

        <template v-else>
          <p class="sr-only" role="status">{{ announce }}</p>
          <ErrorNotice v-if="actionError" :text="actionError" :on-discard="() => (actionError = '')" />
          <ErrorNotice v-if="write.state.error" :text="write.state.error.message" :on-retry="() => begin(write.state.error.retry)" :on-discard="write.clearError" />

          <ChapterView v-if="chapterProps" :key="viewPosition" v-bind="chapterProps" @jump="onJump" @editing="editing = $event" @continue="begin({ mode: 'continue', chapterId: viewId })" @rewrite="begin({ mode: 'rewrite', chapterId: viewId })" />

          <FocusView v-else-if="focusOn" :novel-id="id" :base="cardApiPath" :card-name="card.title" :chapters="chapters" :chapter-to="chapterTo" :busy="busy" :readonly="readonly"
                     :refresh="refresh" @exit="exitFocus" @add="addChapter" @delete="askDelete" @write="(chapterId) => begin({ mode: 'new', chapterId })" />

          <div v-else class="cardview">
            <header v-if="!outlineOpen" class="doc-head">
              <div class="doc-head__text">
                <h1 class="doc-head__title doc-head__title--ui">{{ card.title }}</h1>
                <div class="cardview__tags"><span v-for="t in tags" :key="t" class="pill-tag">{{ t }}</span></div>
              </div>
              <button v-if="readonly" type="button" class="soft-btn soft-btn--bold" @click="reopen">重新打开</button>
            </header>

            <OutlineBlock v-model:expanded="outlineOpen" :key="card.id" class="card-outline" accent="camel" title="故事卡纲" note="这几章想讲什么问题" :kicker="card.title"
                          :text="card.body" :shown="outlineShown" :preview="card.preview" :target="cardTarget" :save="saveOutline" :on-focus-mode="enterFocus" />

            <template v-if="!outlineOpen">
              <p v-if="noPlanned && chapters.length" class="items__empty">{{ NO_PLANNED_TEXT }}</p>
              <ItemList class="card-chapters" :items="chapterItems" :add-label="canAdd ? '＋ 加一章' : ''" :empty-text="NO_PLANNED_TEXT" :on-add="addChapter" />
            </template>
          </div>

          <span ref="bottom"></span>
        </template>

        <template #footer>
          <WriteFooter v-if="footerMode" :mode="footerMode" :words="footerWords" :target="target" :can-next="canNext" :busy="busy" :asking="asking"
                       @stop="write.stop" @rewrite="begin({ mode: 'rewrite', chapterId: viewId })" @delete="askDeleteViewed" @ask="asking = true" @start-next="startNew" @cancel="asking = false" />
        </template>
      </PageFrame>

      <ConfirmDialog v-if="deleting" title="确定删除这一章吗？" :message="deleteMessage" warm confirm-label="删除"
                     :busy="deleteBusy" :error="deleteError" @confirm="confirmDelete" @cancel="deleting = null" />
    </div>`,
};
