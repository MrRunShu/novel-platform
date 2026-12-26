import { computed, nextTick, ref, shallowReactive, shallowRef, watch } from "vue";
import { inboxAt, isTip } from "../book/inbox.js";
import { DESK } from "./labels.js";

const NOTES_MOST = 10; // 一句话最多带这么多条意见，和后端一样

/**
 * 右边的聊天栏里，作者面前摆着什么、下一步干什么。各页都往这里送东西：
 *   place 他在哪一页 { kind, id, scope, label, owner }（ref）；cardIds() 是这一卷里的卡
 *   cards      要他动手的几张：刚请他定的、AI 停下来问的、这一页的待处理。问题和建议先只列在左边，点了「选择」（pin）才拿过来
 *   offer(卡)  请他定一件（开推、升级……）；卡自己带 answer 的就用它，没带的和待处理同一种回答
 *   proceed()  照后端说的下一步走；whole 是「交给 AI」，一路做下去的先给确认卡
 *   notes      还没交给 AI 的意见（{ id, kind, where, text, link, at }，at 是正文哪一段），记在浏览器里
 */
export function openDesk(book, { chat, place, cardIds, goTo, notes, wake }) {
  const offered = shallowRef(null);
  const pinnedId = ref("");
  const aside = shallowReactive(new Set()); // 他说先放着的，这次打开软件里不再摆出来
  const quotes = shallowRef([]);
  const request = shallowRef(null); // 见 ChatPanel 的 request
  let count = Date.now();

  watch(() => place.value.scope, () => ((offered.value = null), (pinnedId.value = "")), { flush: "sync" });

  const all = computed(() => (book.inbox.data || []).filter((x) => !aside.has(x.id)));
  const here = computed(() => inboxAt(all.value, place.value, cardIds()));
  const cards = computed(() => [offered.value, chat.state.question, chat.confirm.value, ...here.value.filter((x) => x.id === pinnedId.value || !(isTip(x) || x.kind === "issue"))].filter(Boolean));

  function offer(card) {
    offered.value = card;
    request.value = { card: card.id };
    wake();
  }
  function pin(id) {
    pinnedId.value = id;
    request.value = { card: id };
    wake();
  }

  async function act(card, reply) {
    if (card.id === chat.state.question?.id) return chat.answer(card, reply);
    const mine = card.id === offered.value?.id;
    const asked = card.id === chat.confirm.value?.id;
    try {
      if (card.answer) await card.answer(reply);
      else await book.change("POST", `/inbox/${card.id}/act`, reply);
    } catch (e) {
      if (e.status === 409) book.refreshSoon(); // 别处刚答过、又变了：把现在的样子拿来
      throw e;
    }
    if (mine) offered.value = null;
    if (asked) chat.putAside();
    if (reply.key === "no" && book.inbox.data.some((x) => x.id === card.id)) aside.add(card.id);
  }
  const answer = (id, reply) => act(all.value.find((x) => x.id === id), reply);

  // ---- 下一步 ----

  const post = (cardId, path, body = {}) => book.change("POST", `/cards/${cardId}${path}`, body);
  const ways = {
    answer: () => {},
    busy: () => {},
    world: () => book.change("POST", "/opening/resume"),
    push: (step, whole) => offer((whole && step.relay) || step.card),
    plan: (step, whole, cardId) => (whole && step.relay ? offer(step.relay) : post(cardId, "/chapter-plan")),
    write: (step, whole, cardId) => (whole && step.relay ? offer(step.relay) : post(cardId, "/chapters/write", { items: [{ mode: "new" }] })),
  };
  async function proceed(whole, cardId = place.value.kind === "card" ? place.value.id : "") {
    const next = book.next(cardId);
    await next.load();
    if (next.error) throw new Error(next.error);
    const step = next.data;
    if (!ways[step.kind]) return goTo("new:card"); // 该写下一张故事卡了
    if (step.target) await goTo(step.target);
    await nextTick(); // 换了页，那一页的先摆好
    return ways[step.kind](step, whole, step.target.split(":")[1]);
  }

  // ---- 引用、意见 ----

  function quote(ref, label, text) {
    quotes.value = [...quotes.value.filter((q) => q.ref !== ref || q.text !== text), { id: String(++count), ref, label, text: text || label }];
    wake();
  }
  const note = (made) => ((notes.value = [...notes.value, { ...made, id: String(++count) }]), wake());
  const dropNotes = (done) => (notes.value = notes.value.filter((n) => !done.includes(n)));

  // 正文上的意见交给后台去改那几段；别处的写成一句话给 AI
  async function submitNotes() {
    const onText = Object.groupBy(notes.value.filter((n) => n.at), (n) => n.at.card_id);
    for (const [cardId, own] of Object.entries(onText)) {
      await book.change("POST", `/cards/${cardId}/rework`, { notes: own.map(({ at: { card_id: _, ...at }, text }) => ({ ...at, text })) });
      dropNotes(own);
    }
    const rest = notes.value.filter((n) => !n.at).slice(0, NOTES_MOST);
    if (!rest.length) return;
    await chat.say(DESK.asNotes, { notes: rest.map((n) => ({ label: `${n.kind} ${n.where}`, text: n.text })) });
    dropNotes(rest);
  }
  const handOver = () => (notes.value.length ? submitNotes() : proceed(true));

  async function say(text) {
    const [first, ...more] = quotes.value;
    const pushing = book.jobOf(place.value.owner);
    await chat.say(text, {
      quote: first && { ref: first.ref, text: first.text },
      notes: more.map((q) => ({ label: DESK.alsoQuoted(q.label), text: q.text })),
      queued: pushing?.kind === "push" && pushing.state === "running",
    });
    quotes.value = [];
  }

  return {
    cards, request, offer, pin, act, answer, proceed, quotes, notes, quote, note, submitNotes, handOver, say, inbox: all,
    dropQuote: (id) => (quotes.value = quotes.value.filter((q) => q.id !== id)),
    dropNote: (id) => (notes.value = notes.value.filter((n) => n.id !== id)),
    fill: (text) => ((request.value = { text }), wake()),
  };
}
