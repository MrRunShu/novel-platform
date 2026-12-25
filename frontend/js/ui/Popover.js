import { nextTick, ref, watch } from "vue";
import { useDismiss } from "./dismiss.js";

// 小窗：贴着触发它的按钮弹出，点外面或按 Esc 收起。开关由外面管（open + @close）。
// trigger 插槽放按钮，默认插槽放内容。side：down（默认，放不下翻到上面）｜up｜right（从右边伸出，侧栏用）。
export default {
  props: {
    open: Boolean,
    side: { type: String, default: "down" },
    alignRight: Boolean,
    width: { type: Number, default: 0 },
    maxHeight: { type: Number, default: 0 },
    menu: Boolean, // 细边框的菜单样子
    label: { type: String, default: "" },
  },
  emits: ["close"],
  setup(props, { emit }) {
    const root = ref(null);
    const panel = ref(null);
    const flipped = ref(false);
    useDismiss(root, () => props.open, () => emit("close"));
    watch(
      () => props.open,
      async (now) => {
        flipped.value = false;
        if (!now || props.side !== "down") return;
        await nextTick();
        const box = panel.value.getBoundingClientRect();
        if (box.bottom > window.innerHeight && root.value.getBoundingClientRect().top - box.height >= 0) flipped.value = true;
      },
    );
    return { root, panel, flipped };
  },
  template: `
    <span ref="root" class="ui-popwrap">
      <slot name="trigger" />
      <div v-if="open" ref="panel" class="ui-pop" role="dialog" :aria-label="label || null"
           :class="[{ 'ui-pop--menu': menu, 'ui-pop--right-edge': alignRight }, 'ui-pop--' + (flipped ? 'up' : side)]"
           :style="{ width: width ? width + 'px' : null, maxHeight: maxHeight ? maxHeight + 'px' : null }"><slot /></div>
    </span>`,
};
