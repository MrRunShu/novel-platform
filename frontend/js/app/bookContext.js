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
 * openForm(kind) 打开侧栏旁的新建框；nowCard() 是正开着的故事卡。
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
  const toWorld = (_, more, ref) => {
    wish.value = { ref };
    return at("/world");
  };
  // 步、阶段：多半就在正开着的这张卡上，不在再问后端是哪张
  async function onCard(ref, look) {
    const here = book.card(nowCard() || "").data?.route;
    const own = here && [...here.steps, ...here.stages].some((x) => x.id === refId(ref));
    return toCard(own ? nowCard() : (await book.get(`/card-of/${ref}`)).card_id, { chapterId: "", ...look });
  }
  const PAGES = {
    overview: () => at(),
    world: () => at("/world"),
    read: () => at("/read"),
    lines: (more) => toLines({ query: more?.person && book.world.data?.people.find((p) => p.id === more.person)?.name }),
  };
  const ways = {
    page: (id, more) => PAGES[id](more),
    new: (kind) => openForm(kind),
    inbox: (id) => toCard(id || nowCard(), { chapterId: "", stageId: "", route: "off", filter: "all" }),
    card: (id) => toCard(id),
    volume: (id) => at(`/volume/${id}`),
    stage: (id, _, ref) => onCard(ref, { stageId: id, route: "off" }),
    step: (id, _, ref) => onCard(ref, { stepId: id, route: "open" }),
    async chapter(id) {
      const { card_id: cardId, status } = await book.get(`/chapters/${id}`);
      return toCard(cardId, { chapterId: id, tab: status === "planned" ? "outline" : "text" });
    },
    read(id, more) {
      book.readAt.value = { key: id, no: 0 };
      seek.value = more?.quote ? { id, quote: more.quote } : null;
      return at("/read");
    },
    line: (id) => toLines({ view: { lineId: id } }),
    seed: (id) => toLines({ view: { tab: "seeds" }, flashId: id }),
    entry: toWorld,
    person: toWorld,
    system: toWorld,
    template: toWorld,
    blend: toWorld,
  };
  const goTo = (ref, more) => ways[refType(ref)](refId(ref), more, ref);
  return { goTo, cardView, lineView, wish, seek };
}
