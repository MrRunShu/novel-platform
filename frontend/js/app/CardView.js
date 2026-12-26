import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { cardActions } from "../book/cardActions.js";
import { toInbox, toPushCard } from "../book/cardInbox.js";
import { toCardPage, toChapterDetail } from "../book/cardShapes.js";
import { use } from "../book/resource.js";
import CardPage from "../cardpage/CardPage.js";
import { COMMON, REMOVE } from "../labels/base.js";
import { dropDrafts } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { REMOVING } from "./labels.js";
import { ask } from "./notice.js";
import WithDesk from "./WithDesk.js";

const WRITES = ["write-chapter", "resume-chapter", "rewrite-chapter"];

// 故事卡页。右边是要作者动手的那一张：开推前定起点终点、推演停下来问的、分章方案、出错停住的；别的问题列在「待处理」里，点了「选择」才拿到右边。
export default {
  components: { CardPage, WithDesk },
  setup() {
    const route = useRoute();
    const { book, goTo, cardView, cards: nodes, title } = useBook();
    const cardId = computed(() => route.params.card);
    const source = use(() => cardId.value && book.card(cardId.value));
    const lines = use(() => book.lines);
    const view = computed({ get: () => cardView(cardId.value).value, set: (now) => (cardView(cardId.value).value = now) });

    const job = computed(() => book.jobOf(cardId.value));
    const raw = computed(() => source.value?.data);
    const page = computed(() => raw.value && toCardPage(raw.value, { job: job.value, nodes: nodes.value, bookName: title.value || COMMON.unnamed }));
    const inbox = computed(() => (raw.value ? toInbox(raw.value, job.value) : []));

    // ---- 正在看的那一章 ----
    const chapterId = computed(() => view.value.chapterId);
    const reading = use(() => (chapterId.value ? book.chapter(chapterId.value) : null));
    const detail = computed(() => {
      const { data, error } = reading.value || {};
      if (!data) return error ? { chapterId: chapterId.value, error } : null;
      return toChapterDetail(data.chapter, data.material, job.value, job.value && book.live[job.value.id]);
    });
    const chapters = computed(() => page.value.chapters.map((c) => (c.id === detail.value?.chapterId ? { ...c, words: (detail.value.text || "").replace(/\s/g, "").length } : c)));

    // ---- 右边那一张 ----
    const starting = ref(false); // 点了「开始推演」：先定起点、终点
    const pinned = ref(null); // 从「待处理」里点名要处理的
    watch(cardId, () => ((starting.value = false), (pinned.value = null)));
    const desk = computed(() => [...(starting.value ? [toPushCard(raw.value.push)] : []), ...inbox.value.filter((x) => x.from !== "issue" || x.id === pinned.value?.id)]);

    const now = () => ({ ...raw.value, job: job.value, inbox: [...desk.value, ...inbox.value] });
    const act = computed(() => cardActions(book, cardId.value, now));
    // 删一章是真的删掉，先问
    async function removeChapter({ chapterId: id }) {
      const chapter = page.value.chapters.find((c) => c.id === id);
      const leave = () => (view.value = { ...view.value, chapterId: "" });
      const work = () => act.value({ type: "delete-chapter", chapterId: id, done: leave });
      const sure = await ask({ title: REMOVING.chapterTitle(chapter.no), gone: REMOVING.chapter(chapter.status !== "none"), note: REMOVE.final, action: REMOVE.action.chapter, work });
      if (sure) dropDrafts("chapter:" + id);
    }
    async function perform(action) {
      if (action.type === "remove-chapter") return removeChapter(action);
      const made = await act.value(action);
      if (WRITES.includes(action.type)) view.value = { ...view.value, chapterId: action.chapterId, tab: "text" }; // 开始写就看着它写
      return made;
    }
    async function answer(card, reply) {
      if (card.from === "start" && reply.key === "no") return (starting.value = false);
      await perform({ type: "inbox", id: card.id, answer: reply });
      if (card.from === "start") starting.value = false;
    }
    function onAct({ type, id }) {
      if (type === "new-card") return goTo("new:card");
      if (type === "push") return (starting.value = true);
      if (type === "discuss") return (pinned.value = { id });
      if (type === "reload-chapter") return reading.value.load();
    }
    const showInbox = () => (view.value = { ...view.value, chapterId: "", stageId: "", route: "off", filter: "all" });
    const error = computed(() => (raw.value ? "" : source.value?.error || ""));
    return { source, view, page, inbox, chapters, detail, desk, pinned, lines, perform, answer, onAct, showInbox, goTo, error };
  },
  template: `
    <WithDesk :cards="desk" :act="answer" :pinned="pinned" :go="goTo" @inbox="showInbox">
      <CardPage v-if="page" v-model:view="view" v-bind="page" :chapters="chapters" :lines="lines.data || []" :inbox="inbox" :chapter-detail="detail" :perform="perform" :composable="false"
                @go="goTo" @act="onAct" />
      <CardPage v-else :error="error" loading :perform="perform" @retry="source.load" />
    </WithDesk>`,
};
