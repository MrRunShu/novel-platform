import { computed, shallowRef, watch } from "vue";
import { IDEAS } from "../book/labels.js";
import { BOX } from "./labels.js";

const FIELDS = ["own", "goal", "turn"]; // 空框里能写的几样

/**
 * 定这一章的空框：下一步是定一章时，由页面摆在聊天栏里，不问模型。长相和 AI 提好主意的那张是同一张卡，只是还没有主意。
 *   card        现在该摆的那一张；没请它出来过，或者正有草稿、有断了的等他处理，是 null
 *   show(卡 id)  请它出来，现在定不了就抛错写明原因；wait(卡 id) 是等到能定这一章了再自己出来；hide() 收掉
 * kept 是记在浏览器里的「哪张故事卡上摆着它」：刷新、换页回来还在。打到一半的字由卡自己记着。
 */
export function openChapterBox(book, { place, kept }) {
  const at = computed(() => (place.value.kind === "card" && kept.value === place.value.id ? place.value.id : ""));
  const taken = computed(() => (book.inbox.data || []).some((x) => x.card_id === at.value && (x.draft || (x.type === "error" && !x.review))));
  const isTime = computed(() => !!at.value && !taken.value && book.next(at.value).data?.kind === "chapter");
  // 每次出来都重新取：上一章的那一份不能闪出来，里面替他填好的字是另一章的
  const found = shallowRef(null);
  async function load(cardId) {
    const got = await book.get(`/cards/${cardId}/box`);
    if (at.value === cardId) found.value = { ...got, cardId };
  }
  watch([isTime, at], ([now, cardId]) => {
    found.value = null;
    if (now) load(cardId).catch(() => {});
  }, { immediate: true });
  watch(book.rev, () => isTime.value && load(at.value).catch(() => {})); // 阶段目标、转折点在左边改了

  const post = (path, body) => book.change("POST", path, body);
  function answerTo({ cardId, stage }) {
    const draft = (kind) => ({ body }) => post(`/cards/${cardId}/outline`, { kind, box: Object.fromEntries(FIELDS.filter((x) => body[x]).map((x) => [x, body[x]])) });
    const ways = { yes: draft("brief"), redo: draft("chapter"), end: () => post(`/stages/${stage.id}/end`, {}) };
    return (reply) => ways[reply.key](reply);
  }
  const card = computed(() => {
    if (!isTime.value || found.value?.cardId !== at.value) return null;
    const { cardId, no, stage, turn, own, goal, write_turn, from } = found.value;
    const body = { ideas: [], turn, own, goal, write_turn };
    return { id: `box:${cardId}`, type: "chapter_ideas", ...IDEAS.chapter_ideas({ no }), card_id: cardId, from: "", filled: BOX.from[from] || "", draft: { id: "box", kind: "chapter", no, said: [], stage, names: {}, body }, answer: answerTo(found.value) };
  });
  async function show(cardId) {
    kept.value = cardId;
    await load(cardId);
  }
  return { card, show, wait: (cardId) => (kept.value = cardId), hide: () => (kept.value = "") };
}
