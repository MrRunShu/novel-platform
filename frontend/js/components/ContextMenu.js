import { onBeforeUnmount, onMounted } from "vue";

// 右键小菜单：贴在鼠标位置，点外面、再右键、按 Esc 都收起。菜单项放默认插槽（.ctx__item）。
// 项的 mousedown 要 preventDefault，选中的文字才不会在点击前被取消。
export default {
  props: { x: { type: Number, required: true }, y: { type: Number, required: true } },
  emits: ["close"],
  setup(props, { emit }) {
    const onKey = (e) => e.key === "Escape" && emit("close");
    onMounted(() => document.addEventListener("keydown", onKey));
    onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
    // 菜单不能超出视口：左边至少 8、右边留 240（菜单宽），上边至少 8
    const left = () => Math.max(8, Math.min(props.x, window.innerWidth - 240));
    return { left, top: () => Math.max(8, props.y) };
  },
  template: `
    <div class="ctx__veil" @click="$emit('close')" @contextmenu.prevent="$emit('close')"></div>
    <div class="ctx" role="menu" aria-label="对选中文字的操作" :style="{ left: left() + 'px', top: top() + 'px' }" @mousedown.prevent><slot /></div>`,
};
