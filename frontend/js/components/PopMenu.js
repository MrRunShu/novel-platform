import { onBeforeUnmount, onMounted, ref } from "vue";

// 小菜单（默认向上弹出，down 为向下）：点菜单外面或按 Esc 收起。trigger 插槽放触发按钮，默认插槽放菜单项。
export default {
  props: {
    align: { type: String, default: "left" }, // 菜单贴触发按钮的哪一边
    width: { type: Number, required: true },
    down: Boolean,
  },
  setup() {
    const open = ref(false);
    const root = ref(null);
    const close = () => (open.value = false);
    const toggle = () => (open.value = !open.value);
    const onOutside = (e) => {
      if (open.value && !root.value?.contains(e.target)) close();
    };
    onMounted(() => document.addEventListener("pointerdown", onOutside));
    onBeforeUnmount(() => document.removeEventListener("pointerdown", onOutside));
    return { open, root, close, toggle };
  },
  template: `
    <div ref="root" class="pop" @keydown.esc="close">
      <slot name="trigger" :open="open" :toggle="toggle" />
      <div v-if="open" class="pop__menu" :class="['pop__menu--' + align, { 'pop__menu--down': down }]" :style="{ width: width + 'px' }"><slot :close="close" /></div>
    </div>`,
};
