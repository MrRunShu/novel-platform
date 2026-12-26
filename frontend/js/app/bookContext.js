import { inject, provide, shallowRef } from "vue";
import { refId, refType } from "../ui/refs.js";
import { emptyView } from "../cardpage/CardPage.js";
import { APP } from "./labels.js";
import { say } from "./notice.js";

const KEY = Symbol("book");
export const provideBook = (context) => provide(KEY, context);
// 每一页都从这里拿：{ book, goTo, cardView, wish, nameOf }
export const useBook = () => inject(KEY);

/**
 * 去看某样东西只有这一处：goTo(引用, 多带的)。引用的种类见 ui/refs.js。
 * openForm(kind) 打开侧栏旁的新建框；nowCard() 是正开着的故事卡。
 * cardView(卡 id) 是那张卡「正在看什么」（一个 ref），换到别的页再回来还在；
 * wish 是要世界观页翻开哪一样（{ ref }），它到了就办、办完清空。
 */
export function useGoTo({ router, book, openForm, nowCard }) {
  const views = new Map();
  const cardView = (id) => views.get(id) || views.set(id, shallowRef(emptyView())).get(id);
  const wish = shallowRef(null);
  const at = (path = "") => router.push(`/n/${book.id}${path}`);
  const toCard = (id, look = {}) => {
    const view = cardView(id);
    view.value = { ...view.value, ...look };
    return at(`/card/${id}`);
  };
  const toWorld = (_, more, ref) => {
    wish.value = { ref };
    return at("/world");
  };
  const PAGES = { overview: () => at(), world: () => at("/world"), read: () => at("/read"), lines: () => say(APP.noLinePage) };
  const noLines = () => say(APP.noLinePage);

  const ways = {
    page: (id) => PAGES[id](),
    new: (kind) => openForm(kind),
    card: (id) => toCard(id),
    volume: () => say(APP.noVolumePage),
    // 阶段、步都是正开着的这张卡的：别处还没有指过来的
    stage: (id) => toCard(nowCard(), { chapterId: "", stageId: id, route: "off" }),
    step: (id) => toCard(nowCard(), { chapterId: "", stepId: id, route: "open" }),
    async chapter(id) {
      const { card_id: cardId, status } = await book.get(`/chapters/${id}`);
      return toCard(cardId, { chapterId: id, tab: status === "planned" ? "outline" : "text" });
    },
    read(id) {
      book.readAt.value = { key: id, no: 0 };
      return at("/read");
    },
    line: noLines,
    seed: noLines,
    entry: toWorld,
    person: toWorld,
    system: toWorld,
    template: toWorld,
    blend: toWorld,
  };
  const goTo = (ref, more) => ways[refType(ref)](refId(ref), more, ref);
  return { goTo, cardView, wish };
}
