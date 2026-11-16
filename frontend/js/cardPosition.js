import { computed, watch } from "vue";
import { volumeLabel } from "./format.js";
import { cardRoute } from "./nodes.js";
import { reportPosition } from "./position.js";

// 故事卡页的"上次停在这里"：名字要等卡和卷名到了才知道，所以自己上报。
// 用到的都是页面里的 ref：route、id、vol、cardId、isNew、card、volumes、viewNo（当前看的章号或 null）、live（是否正在写这一章）。
export function useCardPosition({ route, id, vol, cardId, isNew, card, volumes, viewNo, live }) {
  const label = computed(() => {
    if (isNew.value) return "正文创作 · 新故事卡";
    if (!card.value || !volumes.value) return "";
    const v = volumes.value.find((x) => x.id === vol.value);
    return ["正文创作", v?.name || volumeLabel(vol.value), card.value.title, viewNo.value != null && `第 ${viewNo.value} 章`].filter(Boolean).join(" · ");
  });
  // 地址里的 chapter=new 会让重新打开的页面开始写章，所以正在写的那一章记成卡的纲页
  const path = computed(() => cardRoute(id.value, vol.value, isNew.value ? "new" : cardId.value) + (viewNo.value != null && !live.value ? `?chapter=${viewNo.value}` : ""));
  watch([label, path], () => label.value && reportPosition(route, label.value, path.value), { immediate: true });
}
