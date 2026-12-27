import { computed, nextTick, ref, shallowReactive, shallowRef, watch } from "vue";
import { inboxAt, toItem } from "../book/inbox.js";
import { create } from "../book/story.js";
import { batchItems } from "../chatpanel/cardQueue.js";
import { slotOf } from "../chatpanel/ideaEdits.js";
import { dropDrafts, peekDraft } from "../ui/drafts.js";
import { DESK } from "./labels.js";

const NOTES_MOST = 10; // 一句话最多带这么多条意见，和后端一样
const NEW_STORY = "new:card"; // 「新建故事卡」那张卡的编号

/**
 * 右边的聊天栏里，作者面前摆着什么、下一步干什么。各页都往这里送东西：
 *   place 他在哪一页 { kind, id, scope, label, owner }（ref）；cardIds() 是这一卷里的卡；nameOf(卡 id) 是现在怎么叫它；flash(id) 侧栏上那一行亮一下
 *   cards      要他动手的几张：刚请他定的、AI 停下来问的、这一页的待处理。能等的先只列在左边，点了「选择」（pin）才拿过来
 *   offer(卡)  请他定一件（升级……）；卡自己带 answer 的就用它，没带的和待处理同一种回答
 *   newStory({ volumeId, where, called, names })  在聊天栏里新建一张故事卡；typing 是正在新建的那张 { volumeId, text 打到一半的梗概 }，没在建是 null
 *   proceed(卡 id)  照后端说的下一步走
 *   notes      还没交给 AI 的意见（{ id, kind, where, text, link, at }，at 是正文哪一段），记在浏览器里
 *   say        出了事、旁边没有地方写原因时说一句
 */
export function openDesk(book, { chat, place, cardIds, nameOf, goTo, flash, notes, wake, say: tell }) {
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

  // 换了页，请他定的那件就不摆了。新建故事卡和在哪一页无关，留着
  watch(() => place.value.scope, () => {
    if (offered.value?.id !== NEW_STORY) offered.value = null;
    pinnedId.value = "";
    onward.value = false;
  }, { flush: "sync" });

  const stepNo = (cardId) => (stepId) => book.card(cardId).data?.route.steps.find((s) => s.id === stepId)?.n || 0;
  const lastStage = (cardId) => book.card(cardId).data?.route.stages.at(-1) || null;
  const all = computed(() => (book.inbox.data || []).filter((x) => !aside.has(x.id) && !beingRevised(x)).map((x) => toItem(x, { nameOf, stepNo: stepNo(x.card_id), lastStage: lastStage(x.card_id) })));
  // 定下了、丢掉了、别处答过了的：他在上面打到一半的字不要了。只是换到别的页看不见，字还留着
  watch(() => book.inbox.data?.map(slotOf), (now, before) => {
    if (now) for (const slot of before || []) if (!now.includes(slot)) dropDrafts(`inbox:${slot}`);
  });
  // 开书问到确认那一步才收这批新设定。刚答完一问的一瞬间后台会把它们先列出来，别闪给他看：点了也收不下
  const early = (x) => opening.value && x.kind === "new" && !x.card_id;
  const here = computed(() => inboxAt(all.value, place.value, cardIds()).filter((x) => !early(x)));
  const cards = computed(() => [offered.value, chat.state.question, chat.confirm.value, ...here.value.filter((x) => x.id === pinnedId.value || !x.canWait)].filter(Boolean));

  const jobState = computed(() => book.jobOf(place.value.owner)?.state);
  const running = computed(() => jobState.value === "running");
  watch(jobState, (now) => {
    if (["stopped", "failed"].includes(now)) onward.value = false;
  });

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
    if (reply.held?.length) return revise(card, reply);
    if (card.id === chat.state.question?.id) return chat.answer(card, reply);
    const asked = card.id === chat.confirm.value?.id;
    opening.value = card.id.startsWith("open:");
    let made = null;
    try {
      made = card.answer ? await card.answer(reply) : await book.change("POST", `/inbox/${card.id}/act`, reply);
    } catch (e) {
      if (e.status !== 409) throw e;
      await book.inbox.load(); // 别处刚答过、又变了：把现在的样子拿来
      book.refreshSoon();
      if (!book.inbox.data?.some((x) => x.id === card.id)) tell(e); // 卡已经收走了，写在它上面他看不到
      throw e;
    } finally {
      opening.value = false;
    }
    if (card.id === offered.value?.id) offered.value = null; // 等的时候他也许又请了别的一件
    if (asked) chat.putAside();
    if (reply.key === "no" && book.inbox.data.some((x) => x.id === card.id)) aside.add(card.id);
    if (made?.chapter_id && place.value.id === card.card_id) await goTo(`chapter:${made.chapter_id}`, { tab: "text" }); // 定下就开写：左边看着它写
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
  const draftIdea = (cardId, kind) => post(cardId, "/outline", { kind });
  const ways = {
    answer: () => cards.value[0] && pin(cards.value[0].id), // 他收起来的也展开
    busy: () => {},
    notes: () => submitNotes(),
    world: () => book.change("POST", "/opening/resume"),
    stage: (cardId) => draftIdea(cardId, "stage"),
    chapter: (cardId) => draftIdea(cardId, "chapter"),
    write: (cardId) => post(cardId, "/chapters/write", { items: [{ mode: "new" }] }),
  };
  async function proceed(cardId = place.value.kind === "card" ? place.value.id : "") {
    const next = book.next(cardId);
    await next.load();
    if (next.error) throw new Error(next.error);
    const step = next.data;
    if (!ways[step.kind]) return goTo(NEW_STORY); // 该写下一张故事卡了
    if (step.target) await goTo(step.target);
    await nextTick(); // 换了页，那一页的先摆好
    return ways[step.kind](step.target.split(":")[1]);
  }

  // ---- 新建故事卡 ----

  function newStory({ volumeId = null, ...shown }) {
    const think = async (given) => (await book.change("POST", "/card-ideas", { volume_id: volumeId, given })).ideas[0].text;
    async function answer({ key, ...filled }) {
      if (key !== "yes") return;
      const made = await create(book, { kind: "card", volumeId, ...filled });
      await goTo(`card:${made.id}`);
      flash(made.id);
    }
    offer({ id: NEW_STORY, type: "story", ...DESK.newStory, volumeId, ...shown, think, answer });
  }
  const typing = computed(() => (offered.value?.id === NEW_STORY ? { volumeId: offered.value.volumeId, text: peekDraft(`inbox:${NEW_STORY}/answer`)?.premise || "" } : null));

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
    if (!notes.value.length) return proceed();
    await submitNotes();
    onward.value = true;
  }
  // 意见改完了：没有活在跑、没有话在回、也没有等他定的，就接着往下
  const idle = computed(() => !running.value && !chat.state.reply && cards.value.every((x) => x.canWait));
  watch(() => onward.value && idle.value, (now) => {
    if (!now) return;
    onward.value = false;
    proceed().catch(tell);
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
    cards, request, offer, newStory, typing, pin, act, answer, proceed, quotes, notes, quote, note, submitNotes, handOver, say, inbox: all,
    dropQuote: (id) => (quotes.value = quotes.value.filter((q) => q.id !== id)),
    dropNote: (id) => (notes.value = notes.value.filter((n) => n.id !== id)),
    fill: (text) => ((request.value = { text }), wake()),
  };
}
