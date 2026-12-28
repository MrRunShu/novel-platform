import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { cardActions } from "../book/cardActions.js";
import { toCardPage, toChapterDetail } from "../book/cardShapes.js";
import { countInbox, inboxAt, ownInbox } from "../book/inbox.js";
import { use } from "../book/resource.js";
import { toLine } from "../book/shapes.js";
import CardPage from "../cardpage/CardPage.js";
import { COMMON, REMOVE } from "../labels/base.js";
import { reviewOwner } from "../review/model.js";
import { dropDrafts, refOf } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { DESK, PROMOTE, REMOVING } from "./labels.js";
import { ask, say } from "./notice.js";

const WRITES = ["write-chapter", "resume-chapter", "rewrite-chapter"];

// 故事卡页。要作者定的都在右边的聊天栏里办（desk），这里只说要定哪一件。
export default {
  components: { CardPage },
  setup() {
    const route = useRoute();
    const { book, desk, goTo, cardView, cards: nodes, title, closable, closePage, removeNode, nameOf } = useBook();
    const cardId = computed(() => route.params.card);
    const source = use(() => cardId.value && book.card(cardId.value));
    const lines = use(() => book.lines);
    const picking = ref(false); // 看过「人物与伏笔」才要：全部设定不小，平时不取
    const world = use(() => (picking.value ? book.world : null));
    const view = computed({ get: () => cardView(cardId.value).value, set: (now) => (cardView(cardId.value).value = now) });

    const job = computed(() => book.jobOf(cardId.value));
    const raw = computed(() => source.value?.data);
    // whole 是整本书的（没归到哪张卡的新人物、新线）：列在这里给他看到，不算这张卡的件数
    const inbox = computed(() => inboxAt(desk.inbox.value, { kind: "card", id: cardId.value }).map((x) => ({ ...x, whole: !x.card_id })));
    const todoCount = computed(() => countInbox(ownInbox(desk.inbox.value, { type: "card", id: cardId.value }))); // 和侧栏上那个数同一种算法
    const page = computed(() => raw.value && toCardPage(raw.value, { job: job.value, nodes: nodes.value, bookName: title.value || COMMON.unnamed, inbox: inbox.value, boxed: desk.boxed.value }));
    const people = computed(() => picking.value && { world: world.value?.data || null, seeds: lines.value?.data?.seeds || null, error: (!world.value?.data && world.value?.error) || (!lines.value?.data && lines.value?.error) || "" });

    // ---- 正在看的那一章 ----
    const chapterId = computed(() => view.value.chapterId);
    const reading = use(() => (chapterId.value ? book.chapter(chapterId.value) : null));
    const detail = computed(() => {
      const { data, error } = reading.value || {};
      if (!data) return error ? { chapterId: chapterId.value, error } : null;
      return toChapterDetail(data.chapter, data.material, job.value, job.value && book.live[job.value.id]);
    });
    const chapterOf = (id) => raw.value.route.chapters.find((c) => c.id === id);

    // ---- 审过的每一次：图上要画正在审、审过的记号，一直读着 ----
    let kept = null; // 上次打开这张卡时读的：图不能拿它当「现在」，不然离开时错过的会从头放一遍
    watch(cardId, (id) => (kept = id ? book.reviews(id).data : null), { immediate: true, flush: "sync" });
    const reviewed = use(() => cardId.value && book.reviews(cardId.value));
    const reviews = computed(() => ({ data: reviewed.value?.data || null, error: reviewed.value?.error || "", stale: !!kept && reviewed.value?.data === kept, slot: book.jobOf(reviewOwner(cardId.value)) }));

    // 照意见改好了：他正开着那一章的话，翻到头一处
    watch(() => inbox.value.filter((x) => x.edits && !x.busy).map((x) => x.id), (now, before) => {
      const made = inbox.value.find((x) => now.includes(x.id) && x.edits && !before.includes(x.id))?.edits.find((x) => x.chapter_id === chapterId.value);
      if (made) view.value = { ...view.value, para: { index: made.index, quiet: true } };
    });

    const act = computed(() => cardActions(book, cardId.value, () => ({ ...raw.value, job: job.value })));
    // 删一章是真的删掉，先问
    async function removeChapter({ chapterId: id }) {
      const { no, status } = chapterOf(id);
      const leave = () => (view.value = { ...view.value, chapterId: "" });
      const work = () => act.value({ type: "delete-chapter", chapterId: id, done: leave });
      const sure = await ask({ title: REMOVING.chapterTitle(no), gone: REMOVING.chapter(status !== "planned"), note: REMOVE.final, action: REMOVE.action.chapter, work });
      if (sure) dropDrafts("chapter:" + id);
    }
    // 重写是把这一章现在的字换掉：有他亲手改过的，先问一句；写完再说在哪能撤
    const rewriting = ref("");
    async function rewrite(action) {
      const { no } = chapterOf(action.chapterId);
      const work = () => act.value(action);
      const { hand_edited: edited } = await book.get(`/chapters/${action.chapterId}`);
      if (!edited) await work();
      const sure = !edited || await ask({ title: DESK.rewriteTitle(no), gone: DESK.rewriteGone, kept: DESK.rewriteKept, note: DESK.rewriteNote, action: DESK.rewrite, plain: true, work });
      if (!sure) throw Object.assign(new Error("取消"), { quiet: true }); // 没重写：改过的那段话还留着
      rewriting.value = action.chapterId;
      return true;
    }
    watch(() => job.value?.state, (now) => {
      if (!rewriting.value || now === "running") return;
      if (now === "done" && chapterOf(rewriting.value)) say(DESK.rewritten(chapterOf(rewriting.value).no));
      rewriting.value = "";
    });
    async function perform(action) {
      if (action.type === "remove-chapter") return removeChapter(action);
      if (action.type === "next") return desk.proceed(cardId.value);
      if (action.type === "inbox") return desk.answer(action.id, action.answer);
      const made = await (action.type === "rewrite-chapter" && chapterOf(action.chapterId).status === "done" ? rewrite(action) : act.value(action));
      if (WRITES.includes(action.type)) view.value = { ...view.value, tab: "chapters", chapterId: action.chapterId, readSize: "low" }; // 开始写就看着它写
      return made;
    }

    // ---- 请他在右边定一件，或者说给 AI ----
    async function askPromote() {
      const url = `/cards/${cardId.value}/promote`;
      const { name, changes, keeps } = await book.get(url);
      const answer = ({ key, text }) => key === "yes" && book.change("POST", url, { name: text });
      desk.offer({ id: `promote:${cardId.value}`, type: "confirm", title: PROMOTE.title(name || page.value.card.label), changes: changes.join("；"), keeps: keeps.join("、"), input: PROMOTE.input, yes: PROMOTE.yes, answer });
    }
    // 路线图旁边那一小块说的一章、一条插曲，引到聊天里
    const quote = ({ chapterId: id, text }) => desk.quote(`chapter:${id}`, DESK.chapter(chapterOf(id).no, chapterOf(id).title), text);
    async function revise({ text, ...about }) {
      quote({ ...about, text: about.asideId ? stepText(about.asideId) : chapterText(about.chapterId) });
      await desk.say(text).catch((e) => (desk.fill(text), say(e.message))); // 没发出去：话放进输入框，不丢
    }
    const stepText = (id) => raw.value.route.steps.find((s) => s.id === id).event;
    const chapterText = (id) => chapterOf(id).step_ids.map(stepText).filter(Boolean).join("\n") || chapterOf(id).title;
    const doing = {
      "new-card": () => goTo("new:card"),
      "remove-card": () => removeNode({ ref: refOf("card", cardId.value), name: nameOf(cardId.value) }),
      "promote-ask": () => askPromote().catch((e) => say(e.message)),
      "need-people": () => (picking.value = true),
      "discuss-item": ({ id }) => desk.pin(id),
      "reload-chapter": () => reading.value.load(),
      "reload-reviews": () => reviewed.value.load(),
      "reload-people": () => [world.value, lines.value].forEach((r) => r.load()),
      failed: ({ reason }) => say(reason),
      discuss: quote,
      revise,
    };
    const onAct = ({ type, ...more }) => doing[type](more);
    const error = computed(() => (raw.value ? "" : source.value?.error || ""));
    return { source, view, page, inbox, todoCount, detail, people, reviews, lines: computed(() => (lines.value?.data?.lines || []).map(toLine)), perform, onAct, goTo, error, closable, closePage };
  },
  template: `
    <CardPage v-if="page" v-model:view="view" v-bind="page" :lines="lines" :inbox="inbox" :todo-count="todoCount" :chapter-detail="detail" :people="people || null" :reviews="reviews" :perform="perform" :closable="closable"
              @go="goTo" @act="onAct" @close="closePage" />
    <CardPage v-else :error="error" loading :perform="perform" @retry="source.load" />`,
};
