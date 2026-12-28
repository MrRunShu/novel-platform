import { computed, shallowRef, watch } from "vue";
import { freshOf, sentOf, toEdits } from "./edits.js";

// 作者改过的几处，给聊天栏用：toEdits 的样子，多一格 news（刚改的几处的 id；每来一批换一个新的数组）。
// 一打开就有的、换页回来已有的不算刚改的。source() 是 { data, error }，replying() 是 AI 正在回话。
export function useEdits(source, replying) {
  const sent = shallowRef(new Set());
  const news = shallowRef([]);
  watch(() => source().data, (now, was) => {
    const fresh = now && was ? freshOf(was.items, now.items) : [];
    if (fresh.length) news.value = fresh.map((x) => x.id);
  }, { flush: "sync" });
  // 发出去以后才改的，AI 这一次读不到
  watch(replying, (now) => (sent.value = now ? sentOf(source().data) : new Set()), { immediate: true, flush: "sync" });
  return computed(() => ({ ...toEdits(source(), sent.value), news: news.value }));
}
