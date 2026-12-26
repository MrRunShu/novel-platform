import { onBeforeUnmount, reactive, watch } from "vue";
import { reasonOf } from "../ui/useTask.js";

const KEEP = 8; // 记着最近翻过的几章，来回翻不用重读

// 按章取正文：现在这一章马上取，下一章提前取好。load(章的 id) => Promise<正文>。
// wanted() 给 { id, nextId }。refresh() 是书变了重取一遍。返回的 state：{ text: 正文 | null（还没到）, error }。翻得快时先发后到的旧结果不会盖住新的。
export function useChapterText(load, wanted) {
  const texts = new Map(); // id → Promise<正文>
  const state = reactive({ text: null, error: "" });
  let turn = 0;

  function fetchText(id) {
    const kept = texts.get(id) || Promise.resolve(load(id));
    texts.delete(id); // 重新放到最后：最久没用的排在最前面
    texts.set(id, kept);
    kept.catch(() => texts.get(id) === kept && texts.delete(id)); // 失败的不留，下次重取
    if (texts.size > KEEP) texts.delete(texts.keys().next().value);
    return kept;
  }
  async function show() {
    const mine = ++turn;
    const { id, nextId } = wanted();
    Object.assign(state, { text: null, error: "" });
    if (!id) return;
    try {
      const text = await fetchText(id);
      if (mine !== turn) return;
      state.text = text;
      if (nextId) fetchText(nextId).catch(() => {}); // 提前取的失败了不说，翻到那一章再报
    } catch (e) {
      if (mine === turn) state.error = reasonOf(e);
    }
  }
  // 书在别处变了：记着的都作废，现在这一章悄悄换成新的，不闪「正在读取」
  async function refresh() {
    texts.clear();
    const { id } = wanted();
    const mine = ++turn;
    if (!id) return;
    const text = await fetchText(id).catch(() => null); // 没读到就留着原来的，下次再说
    if (mine === turn && text !== null) Object.assign(state, { text, error: "" });
  }
  watch(() => wanted().id, show, { immediate: true });
  onBeforeUnmount(() => turn++);
  return { state, retry: show, refresh };
}
