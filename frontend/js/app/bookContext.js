import { inject, provide, shallowRef } from "vue";
import { refId, refType } from "../ui/refs.js";
import { emptyView as emptyCard } from "../cardpage/CardPage.js";
import { emptyView as emptyLines } from "../linespage/LinesPage.js";

const KEY = Symbol("book");
export const provideBook = (context) => provide(KEY, context);
// 每一页都从这里拿：{ book, chat, desk, place, goTo, cardView, … }，见 BookFrame.js
export const useBook = () => inject(KEY);

/**
 * 去看某样东西只有这一处：goTo(引用, 多带的)。引用的种类见 ui/refs.js。
 * openForm(kind) 新建（故事卡在聊天栏里填，别的在侧栏旁的框里）；nowCard() 是正开着的故事卡。
 * 多带 para 是正文第几段，从 0 数（chapter）。
 * 多带 review 是翻到哪一次审核（inbox）。
 * 多带 fresh 是从头看它：那张卡里正开着的一章先收起来，路线图回到大图（聊天里的「查看 ›」、点了「去做」）。
 * 各页「正在看什么」也放在这里，换到别的页再回来还在：
 *   cardView(卡 id) 是一个 ref｜lineView { view, flashId, query }
 *   wish 要世界观页翻开哪一样（{ ref }），seek 要正文页找哪一句（{ id, quote }）：到了就办，办完清空
 */
export function useGoTo({ router, book, openForm, nowCard }) {
  const views = new Map();
  const cardView = (id) => views.get(id) || views.set(id, shallowRef(emptyCard())).get(id);
  const lineView = shallowRef({ view: emptyLines(), flashId: "", query: "" });
  const wish = shallowRef(null);
  const seek = shallowRef(null);
  const at = (path = "") => router.push(`/n/${book.id}${path}`);

  const toCard = (id, look = {}) => {
    const view = cardView(id);
    view.value = { ...view.value, ...look };
    return at(`/card/${id}`);
  };
  const toLines = (look = {}) => {
    lineView.value = { view: { ...emptyLines(), ...look.view }, flashId: look.flashId || "", query: look.query || "" };
    return at("/lines");
  };
  const whole = { chapterId: "", tab: "chapters", size: "big" };
  const toWorld = (_, more, ref) => {
    wish.value = { ref };
    return at("/world");
  };
  // 步、阶段：多半就在正开着的这张卡上，不在再问后端是哪张
  async function onCard(ref, look) {
    const here = book.card(nowCard() || "").data?.route;
    const own = here && [...here.steps, ...here.stages].some((x) => x.id === refId(ref));
    return toCard(own ? nowCard() : (await book.get(`/card-of/${ref}`)).card_id, { chapterId: "", look });
  }
  const PAGES = {
    overview: () => at(),
    world: () => at("/world"),
    read: () => at("/read"),
    lines: (more) => toLines({ query: more?.person && book.world.data?.people.find((p) => p.id === more.person)?.name }),
  };
  const ways = {
    page: (id, more) => PAGES[id](more),
    new: (kind, more) => openForm(kind, more),
    inbox: (id, more) => toCard(id || nowCard(), { chapterId: "", tab: "inbox", filter: "all", stage: "", review: more?.review || "" }),
    card: (id, more) => toCard(id, more?.fresh ? whole : {}),
    volume: (id) => at(`/volume/${id}`),
    stage: (id, _, ref) => onCard(ref, { type: "stage", id }),
    step: (id, _, ref) => onCard(ref, { type: "step", id }), // 图也许已经被他拖到别处：每次都走过去、闪几下
    chapter: async (id, more) => toCard((await book.get(`/chapters/${id}`)).card_id, { tab: "chapters", chapterId: id, readSize: "low", para: more?.para == null ? null : { index: more.para } }),
    read(id, more) {
      book.readAt.value = { key: id, no: 0 };
      seek.value = more?.quote ? { id, quote: more.quote } : null;
      return at("/read");
    },
    line: (id) => toLines({ view: { lineId: id } }),
    seed: (id) => toLines({ view: { tab: "seeds" }, flashId: id }),
    kind: toWorld,
    entry: toWorld,
    requirement: toWorld,
    person: toWorld,
    system: toWorld,
    template: toWorld,
    blend: toWorld,
  };
  const goTo = (ref, more) => ways[refType(ref)](refId(ref), more, ref);
  return { goTo, cardView, lineView, wish, seek };
}
