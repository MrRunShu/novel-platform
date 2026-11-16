import { computed, watch } from "vue";
import { volumeTitle } from "./format.js";
import { cardRoute } from "./nodes.js";
import { reportPosition } from "./position.js";

// 故事卡页的"上次停在这里"：名字要等卡和卷名到了才知道，所以自己上报。
// 用到的都是页面里的 ref：route、id、vol、cardId、isNew、card、volumes、viewId（当前看的章的 id 或 null）、viewPosition（它是第几章）、live（是否正在写这一章）。
export function useCardPosition({ route, id, vol, cardId, isNew, card, volumes, viewId, viewPosition, live }) {
  const label = computed(() => {
    // 卷列表到了才报：地址里的卷不存在时页面会回退，不该把它记成上次的位置
    if (!volumes.value) return "";
    if (isNew.value) return "正文创作 · 新故事卡";
    if (!card.value) return "";
    const v = volumes.value.find((x) => x.id === vol.value);
    return ["正文创作", volumeTitle(v), card.value.title, viewPosition.value != null && `第 ${viewPosition.value} 章`].filter(Boolean).join(" · ");
  });
  // 地址里的 chapter=new 会让重新打开的页面开始写章，所以正在写的那一章记成卡的纲页
  const path = computed(() => cardRoute(id.value, vol.value, isNew.value ? "new" : cardId.value) + (viewId.value != null && !live.value ? `?chapter=${viewId.value}` : ""));
  watch([label, path], () => label.value && reportPosition(route, label.value, path.value), { immediate: true });
}
