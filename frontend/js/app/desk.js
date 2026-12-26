import { computed, nextTick, ref, shallowReactive, shallowRef, watch } from "vue";
import { inboxAt, toItem } from "../book/inbox.js";
import { batchItems } from "../chatpanel/cardQueue.js";
import { DESK } from "./labels.js";

const NOTES_MOST = 10; // 一句话最多带这么多条意见，和后端一样

/**
 * 右边的聊天栏里，作者面前摆着什么、下一步干什么。各页都往这里送东西：
 *   place 他在哪一页 { kind, id, scope, label, owner }（ref）；cardIds() 是这一卷里的卡；nameOf(卡 id) 是现在怎么叫它
 *   cards      要他动手的几张：刚请他定的、AI 停下来问的、这一页的待处理。能等的先只列在左边，点了「选择」（pin）才拿过来
 *   offer(卡)  请他定一件（开推、升级……）；卡自己带 answer 的就用它，没带的和待处理同一种回答
 *   proceed()  照后端说的下一步走；whole 是「交给 AI」：一路做下去的先给确认卡
 *   notes      还没交给 AI 的意见（{ id, kind, where, text, link, at }，at 是正文哪一段），记在浏览器里
 *   say        出了事、旁边没有地方写原因时说一句
 */
export function openDesk(book, { chat, place, cardIds, nameOf, goTo, notes, wake, say: tell }) {
  const offered = shallowRef(null);
  const pinnedId = ref("");
  const onward = ref(false); // 意见改完、他也定了以后，接着往下做
  const aside = shallowReactive(new Set()); // 他说先放着的，这次打开软件里不再摆出来
  const opening = ref(false); // 他刚答了开书的一问，后台还没接着干起来
  const quotes = shallowRef([]);
  const revising = shallowRef([]); // 他写了意见、AI 正在改的那几样是谁身上的
  const ownerOf = (id) => id.split(".")[0]; // 剩一格时 id 只有人的那一截
  const beingRevised = (x) => x.type === "batch" && batchItems(x).every((it) => revising.value.some((id) => ownerOf(id) === ownerOf(it.id)));
  const request = shallowRef(null); // 见 ChatPanel 的 request
  let count = Date.now();

  watch(() => place.value.scope, () => ((offered.value = null), (pinnedId.value = ""), (onward.value = false)), { flush: "sync" });

  const stepNo = (cardId) => (stepId) => book.card(cardId).data?.route.steps.find((s) => s.id === stepId)?.n || 0;
  const all = computed(() => (book.inbox.data || []).filter((x) => !aside.has(x.id) && !beingRevised(x)).map((x) => toItem(x, { nameOf, stepNo: stepNo(x.card_id) })));
  // 开书问到确认那一步才收这批新设定。刚答完一问的一瞬间后台会把它们先列出来，别闪给他看：点了也收不下
  const early = (x) => opening.value && x.kind === "new" && !x.card_id;
  const here = computed(() => inboxAt(all.value, place.value, cardIds()).filter((x) => !early(x)));
  const cards = computed(() => [offered.value, chat.state.question, chat.confirm.value, ...here.value.filter((x) => x.id === pinnedId.value || !x.canWait)].filter(Boolean));

  // 已经推起来了（他在对话里让 AI 开推的）：还摆着的开推卡没用了
  const jobState = computed(() => book.jobOf(place.value.owner)?.state);
  const running = computed(() => jobState.value === "running");
  watch(jobState, (now) => {
    if (now === "running" && offered.value?.type === "push") offered.value = null;
    if (["stopped", "failed"].includes(now)) onward.value = false;
  });

  // 开推卡上空着的起点、终点、节奏由 AI 先想好填上，他改过、点了才开始推
  const filled = (card) => (card.type === "push" ? { ...card, fill: () => post(card.card_id, "/push/aims") } : card);
  function offer(card) {
    offered.value = filled(card);
    request.value = { card: card.id };
    wake();
  }
  function pin(id) {
    pinnedId.value = id;
    request.value = { card: id };
    wake();
  }

  async function act(card, reply) {
    if (reply.held?.length) return revise(card, reply);
    if (card.id === chat.state.question?.id) return chat.answer(card, reply);
    const asked = card.id === chat.confirm.value?.id;
    opening.value = card.id.startsWith("open:");
    try {
      if (card.answer) await card.answer(reply);
      else await book.change("POST", `/inbox/${card.id}/act`, reply);
    } catch (e) {
      if (e.status === 409) book.refreshSoon(); // 别处刚答过、又变了：把现在的样子拿来
      throw e;
    } finally {
      opening.value = false;
    }
    if (card.id === offered.value?.id) offered.value = null; // 等的时候他也许又请了别的一件
    if (asked) chat.putAside();
    if (reply.key === "no" && book.inbox.data.some((x) => x.id === card.id)) aside.add(card.id);
  }
  // 有几样他写了意见：先把别的定下来，再把意见一起说给 AI。AI 改的时候，那几样先不摆出来催他
  async function revise(card, { text, ...reply }) {
    if (batchItems(card).length > reply.held.length) await book.change("POST", `/inbox/${card.id}/act`, reply);
    revising.value = reply.held;
    try {
      await say(text);
    } catch (e) {
      revising.value = [];
      tell(e); // 卡可能已经换了一张，写在它上面他看不到
    }
  }
  watch(() => chat.state.reply, (now) => now || (revising.value = []));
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
    if (!ways[step.kind]) return goTo("new:card", { byAi: whole }); // 该写下一张故事卡了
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
  async function handOver() {
    if (!notes.value.length) return proceed(true);
    await submitNotes();
    onward.value = true;
  }
  // 意见改完了：没有活在跑、没有话在回、也没有等他定的，就接着往下
  const idle = computed(() => !running.value && !chat.state.reply && cards.value.every((x) => x.canWait));
  watch(() => onward.value && idle.value, (now) => {
    if (!now) return;
    onward.value = false;
    proceed(true).catch(tell);
  });

  async function say(text) {
    const [first, ...more] = quotes.value;
    await chat.say(text, {
      quote: first && { ref: first.ref, text: first.text },
      notes: more.map((q) => ({ label: DESK.alsoQuoted(q.label), text: q.text })),
      queued: running.value && book.jobOf(place.value.owner).kind === "push",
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
