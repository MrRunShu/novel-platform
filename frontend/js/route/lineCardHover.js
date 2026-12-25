import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { localPoint } from "../ui/zoom.js";

const PIN_AFTER = 1000; // 鼠标停这么久，线卡固定下来、能点
const HIDE_AFTER = 500; // 离开以后这么久消失
const CARD_WIDTH = 292; // 线卡的宽（css/ui/route.css 的 .rt-linecard）

// 线卡什么时候出现、固定、消失。大图和阶段卡上的细路共用这一份规矩：
// 鼠标停到一条线上马上出现（不能点）；停满 1 秒固定；固定以后不再跟着鼠标换位置；
// 离开线和卡 0.5 秒后消失；没固定就离开，立刻消失。
// 用法：
//   const hover = useLineCardHover();
//   线上：@pointerenter="hover.enter(key, 带给卡的东西, 放哪)"  @pointerleave="hover.leave()"
//   卡上：@pointerenter="hover.stay()"  @pointerleave="hover.leave()"
//   画卡：v-if="hover.card.value"，位置 card.x / card.y，card.placed 之前先藏着（要先量出卡的大小）
// 「放哪」是一个函数，卡画出来以后调用，返回 { x, y }。
export function useLineCardHover() {
  const card = ref(null); // { key, data, x, y, pinned, placed }
  let pinTimer = 0;
  let hideTimer = 0;
  function close() {
    clearTimeout(pinTimer);
    clearTimeout(hideTimer);
    card.value = null;
  }
  // 返回 true = 这次换了一张新卡
  async function enter(key, data, place) {
    clearTimeout(hideTimer);
    if (card.value && card.value.key === key) return false;
    close();
    const mine = { key, data, x: 0, y: 0, pinned: false, placed: false };
    card.value = mine;
    await nextTick();
    if (card.value?.key !== key) return false;
    Object.assign(card.value, place(), { placed: true });
    pinTimer = setTimeout(() => card.value && (card.value.pinned = true), PIN_AFTER);
    return true;
  }
  function leave() {
    if (!card.value) return;
    if (!card.value.pinned) return close();
    clearTimeout(hideTimer);
    hideTimer = setTimeout(close, HIDE_AFTER);
  }
  const stay = () => clearTimeout(hideTimer);
  onBeforeUnmount(close);
  return { card, enter, leave, stay, close };
}

// 一排格子顶上的细路用的（故事卡页的阶段卡、卷纲页的故事卡）：停在哪条线上、线卡放哪。
// root 是放线卡的定位容器，lineOf 是 Map（ui/linePalette.js 的 lineMap）。hot 是停着的那条线的 id，没有就是空。
export function useRoadCard(root, lineOf) {
  const { card, enter, leave, stay, close } = useLineCardHover();
  const hot = computed(() => card.value?.key || "");
  const line = computed(() => lineOf.value.get(hot.value) || null);
  // 停到一截上：线卡贴着它的下边，左右不出这一排
  function onRoad(lineId, e) {
    if (!lineId) return leave();
    const el = e.currentTarget;
    enter(lineId, lineId, () => {
      const box = el.getBoundingClientRect();
      const at = localPoint(root.value, { clientX: box.left, clientY: box.bottom });
      return { x: Math.max(8, Math.min(at.x, root.value.offsetWidth - CARD_WIDTH - 8)), y: at.y + 5 };
    });
  }
  const place = computed(() => card.value && { left: card.value.x + "px", top: card.value.y + "px", visibility: card.value.placed ? "visible" : "hidden" });
  return { card, hot, line, place, onRoad, leave, stay, close };
}

// 一排放不下、左右滑的格子：滚轮改成横滚
export function wheelSideways(e) {
  const el = e.currentTarget;
  if (el.scrollWidth <= el.clientWidth + 1 || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
  el.scrollLeft += e.deltaY;
  e.preventDefault();
}
