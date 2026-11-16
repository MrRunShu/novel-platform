import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardToc from "../components/CardToc.js";
import ChapterView from "../components/ChapterView.js";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import ItemList from "../components/ItemList.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import WriteFooter from "../components/WriteFooter.js";
import WriteIdea from "../components/WriteIdea.js";
import { api, errorText } from "../api.js";
import { useCardPosition } from "../cardPosition.js";
import { liveChapterProps, savedChapterProps } from "../chapterPage.js";
import { TONE_TAG, chapterHeading, toneOf } from "../chapterInfo.js";
import { changeRow } from "../chatSession.js";
import { formatNumber, snippet, volumeLabel, wordCount } from "../format.js";
import { latestOnly } from "../latest.js";
import { IDEA_MAX, cardRoute, nodePath, volumePath } from "../nodes.js";
import { STATUS } from "../status.js";
import { novels } from "../stores/novel.js";
import { postToChat } from "../stores/chat.js";
import { useWriteSession } from "../writeSession.js";

const NEW_CARD_STEPS = [{ id: "card", title: "故事卡", done: false }];
let visitSeq = 0;

// 故事卡页：就是写章页。卡的纲、这张卡的各章、一章的正文和流式写章都在这一页；
// 路由是 card/<卷>/new（没有 :card 参数）时是新故事卡（只有聊天，先走卡的补完流程）。
// 地址里的 ?chapter= 决定中间显示什么：没有 = 卡的纲，<章号> = 那一章，new = 正在写的新章（也是"开始写下一章"的指令）。
export default {
  components: { CardToc, ChapterView, ChatPanel, CrumbBar, ErrorNotice, ItemList, OutlineBlock, PageFrame, WriteFooter, WriteIdea },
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
    const bottom = ref(null);
    const visit = ref("");
    const announce = ref(""); // 读屏软件用的状态提示（写作中正文区不逐段念）

    const volApi = () => `/novels/${encodeURIComponent(id.value)}/volumes/${encodeURIComponent(vol.value)}`;
    const cardApi = () => `${volApi()}/cards/${encodeURIComponent(cardId.value)}`;
    const chatScope = computed(() => (isNew.value ? `volume:${vol.value}` : `card:${vol.value}:${cardId.value}`));
    const here = (query = {}) => router.replace({ path: route.path, query });

    // ---- 数据 ----
    const beginLoad = latestOnly(); // 换卡后，慢的旧请求不能盖掉新的
    async function load() {
      if (isNew.value) return;
      const isLatest = beginLoad();
      error.value = "";
      try {
        const [v, c, ch] = await Promise.all([
          api("GET", `/novels/${encodeURIComponent(id.value)}/volumes`),
          api("GET", cardApi()),
          api("GET", cardApi() + "/chapters"),
        ]);
        if (!isLatest()) return;
        [volumes.value, card.value, chapters.value] = [v, c, ch];
        // 打开页面就算看过这些章了；失败不打扰写作
        api("POST", cardApi() + "/seen", { n: ch.filter((x) => !x.partial).length }).catch(() => {});
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }

    // ---- 流式写章 ----
    const write = useWriteSession(() => ({ novelId: id.value, vol: vol.value, card: cardId.value }), {
      // 地址里的 chapter=new 是"开始写"的指令：开始后立刻去掉（连同 idea），否则准备阶段刷新页面会再写一遍。
      // 正在写新章的事由 writeSession 持有，收到 start 事件章号定了再换成 chapter=<章号>
      began: ({ mode, no }) => {
        asking.value = false;
        announce.value = "";
        here(mode === "new" ? {} : { chapter: String(no) });
      },
      started: ({ no }) => here({ chapter: String(no) }),
      ended: onWriteEnded,
    });
    const busy = write.active;

    function begin(request) {
      const seed = request.mode === "continue" ? chapters.value?.find((c) => c.no === request.no) : null;
      return write.start({ ...request, seed: seed && { title: seed.title, body: seed.body } });
    }

    async function onWriteEnded(result) {
      await load();
      await here(result.no == null ? {} : { chapter: String(result.no) });
      if (result.kind !== "done") return;
      announce.value = `已写完第 ${result.no} 章`;
      if (result.summary) postToChat(id.value, chatScope.value, { kind: "ai", text: result.summary });
      if (result.changeId) {
        const verb = result.mode === "rewrite" ? "重写了" : "写了";
        postToChat(id.value, chatScope.value, changeRow("已改", `AI ${verb}第 ${result.no} 章`, result.changeId));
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
        outlineOpen.value = asking.value = editing.value = false;
        if (isNew.value) visit.value = String(++visitSeq);
        load();
      },
      { immediate: true },
    );
    // 地址里是 chapter=new：别处（确认卡、聊天的 open_write）要这一页开始写下一章
    watch(
      () => route.query.chapter,
      (chapter) => {
        if (chapter === "new" && !isNew.value && !write.active.value) begin({ mode: "new", idea: String(route.query.idea ?? "").slice(0, IDEA_MAX) });
      },
      { immediate: true },
    );

    onBeforeUnmount(write.abort);

    // ---- 看哪一块 ----
    const maxNo = computed(() => Math.max(0, ...(chapters.value ?? []).map((c) => c.no)));
    const liveNo = computed(() => write.state.no ?? maxNo.value + 1);
    const viewNo = computed(() => {
      const q = route.query.chapter;
      // 新章准备阶段地址里已经没有 chapter 了（见 began）：仍然看着准备清单；chapter=new 只在被换掉之前的一瞬间出现
      if (q === "new" || (q === undefined && write.state.phase === "prepare")) {
        return write.active.value && write.state.mode === "new" ? liveNo.value : null;
      }
      const n = Number(q);
      return Number.isInteger(n) && n > 0 ? n : null;
    });
    const live = computed(() => write.active.value && viewNo.value === liveNo.value);
    const saved = computed(() => (live.value ? null : chapters.value?.find((c) => c.no === viewNo.value) ?? null));
    const readonly = computed(() => card.value?.status !== STATUS.WIP);
    const cardName = computed(() => card.value?.title ?? "");
    const target = computed(() => (live.value ? write.state.target : null) ?? card.value?.target_words ?? null);

    // ---- 章页的内容 ----
    const chapterTo = (no) => `${cardRoute(id.value, vol.value, cardId.value)}?chapter=${no}`;
    function openOutline() {
      outlineOpen.value = true;
      router.push(cardRoute(id.value, vol.value, cardId.value));
    }
    const basis = computed(() => {
      const no = viewNo.value;
      const items = [{ text: "故事卡 · 概要与剧情点", tip: "双击：打开这张卡的纲", go: openOutline }];
      if (no > 1) items.push({ text: `前文 · 本卡第 ${no - 1} 章`, tip: `双击：打开第 ${no - 1} 章`, go: () => router.push(chapterTo(no - 1)) });
      items.push({ text: "人物 · 世界观里的设定", tip: "双击：去世界观页看人物", go: () => router.push(nodePath(id.value, "world")) });
      return items;
    });
    const onJump = (i) => basis.value[i].go();

    const base = () => ({
      kicker: `故事卡 · ${cardName.value}`,
      basis: basis.value,
      target: target.value,
      quote: { ref: `chapter:${vol.value}:${cardId.value}:${viewNo.value}`, lead: `第 ${viewNo.value} 章` },
      busy: busy.value,
    });
    const chapterProps = computed(() => {
      if (live.value) return liveChapterProps(base(), viewNo.value, write.state);
      const c = saved.value;
      if (!c) return null;
      const save = async (body) => {
        await api("PUT", `${cardApi()}/chapters/${c.no}`, { title: c.title, body });
        await load();
      };
      return savedChapterProps(base(), c, { readonly: readonly.value, busy: busy.value, save });
    });
    const missing = computed(() => viewNo.value != null && !live.value && !saved.value && !!chapters.value);

    // ---- 卡的纲视图 ----
    const tags = computed(() => [card.value.status, card.value.position || "不指定", card.value.created && `创建于 ${card.value.created.slice(5)}`].filter(Boolean));
    const chapterItems = computed(() => {
      const rows = (chapters.value ?? []).map((c) => {
        const tone = toneOf(c);
        const writing = write.active.value && write.state.no === c.no;
        return {
          key: c.no,
          title: chapterHeading(c.no, c.title),
          tags: [writing ? { text: "写作中", kind: "ai" } : TONE_TAG[tone]],
          meta: `${formatNumber(wordCount(c.body))} 字`,
          summary: snippet(c.body, 30),
          to: chapterTo(c.no),
          paper: true,
        };
      });
      if (write.active.value && write.state.mode === "new" && !rows.some((r) => r.key === liveNo.value)) {
        const { title, text, phase } = write.state;
        rows.push({
          key: liveNo.value,
          title: chapterHeading(liveNo.value, title),
          tags: [{ text: phase === "prepare" ? "准备中" : "写作中", kind: "ai" }],
          meta: phase === "prepare" ? "" : `${formatNumber(wordCount(text))} 字`,
          summary: phase === "prepare" ? "（还没开始写）" : snippet(text, 30),
          to: chapterTo(liveNo.value),
          paper: true,
        });
      }
      return rows;
    });
    const plan = computed(() => (card.value.chapter_plan ?? []).map((line, i) => ({ line, done: i < (chapters.value?.length ?? 0) })));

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
    const startNew = (idea) => begin({ mode: "new", idea });

    // ---- 目录、聊天、路径栏、位置 ----
    const tocChapters = computed(() => {
      const rows = (chapters.value ?? []).map((c) => ({
        no: c.no,
        title: c.title,
        hint: write.active.value && write.state.no === c.no ? (write.state.phase === "prepare" ? "prepare" : "writing") : c.partial ? "partial" : "",
      }));
      if (write.active.value && write.state.mode === "new" && !rows.some((r) => r.no === liveNo.value)) {
        rows.push({ no: liveNo.value, title: write.state.title, hint: write.state.phase === "prepare" ? "prepare" : "writing" });
      }
      return rows;
    });
    const tocCard = computed(() => (isNew.value || !card.value ? null : { id: cardId.value, title: card.value.title }));

    const modifier = computed(() => {
      if (isNew.value || !card.value) return null;
      if (saved.value) {
        return { ref: `chapter:${vol.value}:${cardId.value}:${saved.value.no}`, label: `${cardName.value} · 第 ${saved.value.no} 章` };
      }
      return { ref: `card:${vol.value}:${cardId.value}`, label: cardName.value };
    });

    function onFlowDone(res) {
      const made = res.results.find((r) => r.card_id);
      if (!made) return;
      postToChat(id.value, `card:${vol.value}:${made.card_id}`, { kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...res.next } });
      router.replace(cardRoute(id.value, vol.value, made.card_id));
    }

    const volCrumb = computed(() => ({
      text: volumes.value?.find((v) => v.id === vol.value)?.name || volumeLabel(vol.value),
      to: volumePath(id.value, vol.value),
    }));
    const crumbs = computed(() => {
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: `/n/${encodeURIComponent(id.value)}` };
      if (isNew.value) return [book, volCrumb.value, { text: "新故事卡" }];
      if (!card.value) return null;
      const label = `故事卡 · ${cardName.value}`;
      return viewNo.value == null
        ? [book, volCrumb.value, { text: label }]
        : [book, volCrumb.value, { text: label, to: cardRoute(id.value, vol.value, cardId.value) }, { text: `第 ${viewNo.value} 章` }];
    });
    useCardPosition({ route, id, vol, cardId, isNew, card, volumes, viewNo, live });

    // ---- 底部操作条 ----
    const footerMode = computed(() => {
      if (!card.value || error.value || editing.value) return "";
      if (live.value) return write.state.phase === "writing" ? "writing" : "preparing";
      const c = saved.value;
      return c && !c.partial && !readonly.value ? "done" : "";
    });
    const footerWords = computed(() => wordCount(live.value ? write.state.text : (saved.value?.body ?? "")));
    const canNext = computed(() => saved.value?.no === maxNo.value);

    // 换了一章：上一章的修改状态（和文本框里没存的字）不带过来
    watch(viewNo, () => (editing.value = false));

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
      id, vol, isNew, card, error, outlineOpen, asking, editing, bottom, visit, announce, chatScope, write, busy, load, begin, startNew,
      hasContent: computed(() => !isNew.value), steps: NEW_CARD_STEPS, tocCard, tocChapters, viewNo, modifier, crumbs,
      chapterProps, onJump, missing, readonly, tags, chapterItems, plan, saveOutline, reopen,
      footerMode, footerWords, canNext, target, onFlowDone, cardTarget: computed(() => `card:${vol.value}:${cardId.value}`),
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="card" :has-content="hasContent" :footer="!!footerMode">
        <template #toc>
          <CardToc v-if="isNew || card" :novel-id="id" :vol="vol" :card="tocCard" :chapters="tocChapters" :current="viewNo ?? 'card'" @open-card="outlineOpen = false" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="chatScope" :modifier="modifier" :flow="isNew" :steps="steps" :auto-start="isNew" :visit="visit"
                     @changed="load" @flow-done="onFlowDone" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!card" class="page__hint">加载中…</p>

        <template v-else>
          <p class="sr-only" role="status">{{ announce }}</p>
          <ErrorNotice v-if="write.state.error" :text="write.state.error.message" :on-retry="() => begin(write.state.error.retry)" :on-discard="write.clearError" />

          <ChapterView v-if="chapterProps" :key="viewNo" v-bind="chapterProps" @jump="onJump" @editing="editing = $event" @continue="begin({ mode: 'continue', no: viewNo })" @rewrite="begin({ mode: 'rewrite', no: viewNo })" />
          <p v-else-if="missing" class="page__hint">找不到第 {{ viewNo }} 章。</p>

          <div v-else class="cardview">
            <header v-if="!outlineOpen" class="doc-head">
              <div class="doc-head__text">
                <h1 class="doc-head__title doc-head__title--ui">{{ card.title }}</h1>
                <div class="cardview__tags"><span v-for="t in tags" :key="t" class="pill-tag">{{ t }}</span></div>
              </div>
              <button v-if="readonly" type="button" class="soft-btn soft-btn--bold" @click="reopen">重新打开</button>
            </header>

            <OutlineBlock v-model:expanded="outlineOpen" :key="card.id" class="card-outline" title="故事卡纲" note="这几章想讲什么问题" :kicker="card.title"
                          :text="card.body" :preview="card.preview" :target="cardTarget" :save="saveOutline" />

            <template v-if="!outlineOpen">
              <section v-if="plan.length" class="plan" aria-label="章节安排（AI 的建议）">
                <span class="plan__title">章节安排（AI 的建议）</span>
                <ol class="plan__list"><li v-for="p in plan" :key="p.line" :class="{ 'plan__item--done': p.done }">{{ p.line }}</li></ol>
              </section>

              <ItemList class="card-chapters" :items="chapterItems" :add-label="readonly || busy ? '' : '＋ 写下一章'" :adding="asking" :on-add="() => (asking = true)">
                <template #form><WriteIdea @start="startNew" @cancel="asking = false" /></template>
              </ItemList>
            </template>
          </div>

          <span ref="bottom"></span>
        </template>

        <template #footer>
          <WriteFooter v-if="footerMode" :mode="footerMode" :words="footerWords" :target="target" :can-next="canNext" :busy="busy" :asking="asking"
                       @stop="write.stop" @rewrite="begin({ mode: 'rewrite', no: viewNo })" @ask="asking = true" @start-next="startNew" @cancel="asking = false" />
        </template>
      </PageFrame>
    </div>`,
};
