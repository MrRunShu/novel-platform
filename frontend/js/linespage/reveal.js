import { nextTick, onMounted, watch } from "vue";

// 点名要看的那一行：滚到看得见。亮一下由样式做（.lp-flash）。box 是能滚的列表，行上要有 data-row="id"。
// attempt 在找不到那一行时先被叫一次（例：把它所在的分组展开）。
export function useReveal(box, id, attempt = () => {}) {
  const show = async () => {
    if (!id()) return;
    attempt(id());
    await nextTick();
    box.value?.querySelector(`[data-row="${CSS.escape(id())}"]`)?.scrollIntoView({ block: "center" });
  };
  onMounted(show);
  watch(id, show, { flush: "post" });
}
