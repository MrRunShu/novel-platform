import { onBeforeUnmount, reactive } from "vue";
import { scaleOf } from "../ui/index.js";

const SHOW_AFTER = 380;
const EDGE = 6;

// 鼠标停在带 data-tip 的东西上，过一会儿出一句深色的说明。放不下就换到上面。
// 用法：外层 @mouseover="over" @mouseleave="hide" @pointerdown="hide"；tip.text 不空时画出来，画好后交给 place(元素)。
export function useStageTip() {
  const tip = reactive({ text: "", x: 0, y: 0, placed: false });
  let timer = 0;
  let from = null;
  function hide() {
    clearTimeout(timer);
    from = null;
    tip.text = "";
  }
  function over(e) {
    const el = e.target.closest("[data-tip]");
    if (el === from) return;
    hide();
    if (!el) return;
    from = el;
    timer = setTimeout(() => el.isConnected && Object.assign(tip, { text: el.dataset.tip, placed: false }), SHOW_AFTER);
  }
  // 位置是窗口里的数，写回样式前换成缩放前的
  function place(el) {
    if (!el || tip.placed || !from) return;
    const k = scaleOf(el);
    const target = from.getBoundingClientRect();
    const own = el.getBoundingClientRect();
    const x = Math.max(EDGE, Math.min(window.innerWidth - own.width - EDGE, target.left + target.width / 2 - own.width / 2));
    const y = target.bottom + own.height + 10 > window.innerHeight ? target.top - own.height - EDGE : target.bottom + EDGE;
    Object.assign(tip, { x: x / k, y: y / k, placed: true });
  }
  onBeforeUnmount(hide);
  return { tip, over, hide, place };
}
