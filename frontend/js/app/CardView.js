import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { cardActions } from "../book/cardActions.js";
import { toCardPage, toChapterDetail } from "../book/cardShapes.js";
import { inboxAt } from "../book/inbox.js";
import { use } from "../book/resource.js";
import { toLine } from "../book/shapes.js";
import CardPage from "../cardpage/CardPage.js";
import { COMMON, REMOVE } from "../labels/base.js";
import { dropDrafts } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { DESK, PROMOTE, REMOVING } from "./labels.js";
import { ask } from "./notice.js";

const WRITES = ["write-chapter", "resume-chapter", "rewrite-chapter"];

// 故事卡页。要作者定的都在右边的聊天栏里办（desk），这里只说要定哪一件。
export default {
  components: { CardPage },
  setup() {
    const route = useRoute();
    const { book, desk, goTo, cardView, cards: nodes, title, closable, closePage } = useBook();
    const cardId = computed(() => route.params.card);
    const source = use(() => cardId.value && book.card(cardId.value));
    const next = use(() => cardId.value && book.next(cardId.value));
    const lines = use(() => book.lines);
    const picking = ref(false); // 展开过卡纲才要：全部设定不小，平时不取
    const world = use(() => (picking.value ? book.world : null));
    const view = computed({ get: () => cardView(cardId.value).value, set: (now) => (cardView(cardId.value).value = now) });

    const job = computed(() => book.jobOf(cardId.value));
    const raw = computed(() => source.value?.data);
    const page = computed(() => raw.value && toCardPage(raw.value, { job: job.value, nodes: nodes.value, bookName: title.value || COMMON.unnamed }));
    const inbox = computed(() => inboxAt(desk.inbox.value, { kind: "card", id: cardId.value }));
    const settings = computed(() => {
      const { kinds = [], entries = [], people = [] } = world.value?.data || {};
      const kindName = new Map(kinds.map((k) => [k.id, k.name]));
      return [...people.map((p) => ({ ref: `person:${p.id}`, head: PROMOTE.person, name: p.name })), ...entries.map((e) => ({ ref: `entry:${e.id}`, head: kindName.get(e.kind_id), name: e.name }))];
    });

    // ---- 正在看的那一章 ----
    const chapterId = computed(() => view.value.chapterId);
    const reading = use(() => (chapterId.value ? book.chapter(chapterId.value) : null));
    const detail = computed(() => {
      const { data, error } = reading.value || {};
      if (!data) return error ? { chapterId: chapterId.value, error } : null;
      return toChapterDetail(data.chapter, data.material, job.value, job.value && book.live[job.value.id]);
    });
    const chapters = computed(() => page.value.chapters.map((c) => (c.id === detail.value?.chapterId ? { ...c, words: (detail.value.text || "").replace(/\s/g, "").length } : c)));

    const act = computed(() => cardActions(book, cardId.value, () => ({ ...raw.value, job: job.value })));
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
      if (action.type === "next") return desk.proceed(cardId.value);
      if (action.type === "inbox") return desk.answer(action.id, action.answer);
      const made = await act.value(action);
      if (WRITES.includes(action.type)) view.value = { ...view.value, chapterId: action.chapterId, tab: "text" }; // 开始写就看着它写
      return made;
    }

    // ---- 请他在右边定一件 ----
    async function askPromote() {
      const url = `/cards/${cardId.value}/promote`;
      const { name, changes, keeps } = await book.get(url);
      const answer = ({ key, text }) => key === "yes" && book.change("POST", url, { name: text });
      desk.offer({ id: `promote:${cardId.value}`, type: "confirm", title: PROMOTE.title(name || page.value.card.label), changes: changes.join("；"), keeps: keeps.join("、"), input: PROMOTE.input, yes: PROMOTE.yes, answer });
    }
    const partOf = ({ chapterId: id, index, text }) => {
      const label = DESK.paragraph(page.value.chapters.find((c) => c.id === id).no, index + 1);
      return { label, at: { card_id: cardId.value, chapter_id: id, index, before: text } };
    };
    const notes = computed(() => desk.notes.value.filter((n) => n.at?.chapter_id === chapterId.value).map((n) => ({ index: n.at.index, text: n.text })));
    const doing = {
      "new-card": () => goTo("new:card"),
      "promote-ask": askPromote,
      "open-outline": () => (picking.value = true),
      discuss: ({ id }) => desk.pin(id),
      "reload-chapter": () => reading.value.load(),
      quote: (a) => (a.what === "premise" ? desk.quote(`card:${cardId.value}`, DESK.premise, page.value.card.premise) : desk.quote(`chapter:${a.chapterId}`, partOf(a).label, a.text)),
      annotate: ({ note, ...a }) => desk.note({ kind: DESK.text, where: partOf(a).label, text: note, link: `chapter:${a.chapterId}`, at: partOf(a).at }),
    };
    const onAct = ({ type, ...more }) => doing[type](more);
    const error = computed(() => (raw.value ? "" : source.value?.error || ""));
    return { next, source, view, page, inbox, chapters, detail, notes, settings, lines: computed(() => (lines.value.data?.lines || []).map(toLine)), perform, onAct, goTo, error, closable, closePage };
  },
  template: `
    <CardPage v-if="page" v-model:view="view" v-bind="page" :next="next?.data" :chapters="chapters" :lines="lines" :inbox="inbox" :chapter-detail="detail" :notes="notes" :setting-options="settings" :perform="perform" :closable="closable"
              @go="goTo" @act="onAct" @close="closePage" />
    <CardPage v-else :error="error" loading :perform="perform" @retry="source.load" />`,
};
