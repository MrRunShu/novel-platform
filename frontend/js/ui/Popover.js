import { computed, nextTick, ref, watch } from "vue";
import { useDismiss } from "./dismiss.js";
import { roomAround } from "./room.js";

// 小窗：贴着触发它的按钮弹出，点外面或按 Esc 收起。开关由外面管（open + @close）。
// trigger 插槽放按钮，默认插槽放内容。side：down（默认，放不下翻到上面，两边都不够高就压矮自己滚）｜up｜right（从右边伸出，侧栏用）。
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
    const room = ref(0); // 两边都放不下时压到多高；0 = 不用压
    useDismiss(root, () => props.open, () => emit("close"));
    watch(() => props.open, async (now) => {
      flipped.value = false;
      room.value = 0;
      if (!now || props.side !== "down") return;
      await nextTick();
      const { above, below } = roomAround(root.value);
      const height = panel.value.offsetHeight;
      if (height <= below) return;
      flipped.value = above > below;
      if (height > Math.max(above, below)) room.value = Math.max(above, below);
    });
    const limit = computed(() => room.value || props.maxHeight);
    return { root, panel, flipped, room, limit };
  },
  template: `
    <span ref="root" class="ui-popwrap">
      <slot name="trigger" />
      <div v-if="open" ref="panel" class="ui-pop" role="dialog" :aria-label="label || null"
           :class="[{ 'ui-pop--menu': menu, 'ui-pop--right-edge': alignRight }, 'ui-pop--' + (flipped ? 'up' : side)]"
           :style="{ width: width ? width + 'px' : null, maxHeight: limit ? limit + 'px' : null, overflowY: room ? 'auto' : null }"><slot /></div>
    </span>`,
};
