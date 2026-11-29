import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

// 小菜单（默认向上弹出，down 为向下）：点菜单外面或按 Esc 收起。trigger 插槽放触发按钮，默认插槽放菜单项。
export default {
  props: {
    align: { type: String, default: "left" }, // 菜单贴触发按钮的哪一边
    width: { type: Number, required: true },
    down: Boolean,
    menu: Boolean, // 菜单项都是 role="menuitem" 时开：菜单容器才标 role="menu"
  },
  setup() {
    const open = ref(false);
    const root = ref(null);
    const close = () => (open.value = false);
    const toggle = () => (open.value = !open.value);
    // 向下弹的菜单：下面放不下（被窗口底边或外层滚动区裁掉）而上面放得下，就翻到上面
    const flipped = ref(false);
    const menuEl = ref(null);
    const clipBottom = () => {
      let limit = window.innerHeight;
      for (let el = root.value?.parentElement; el && el !== document.body; el = el.parentElement) {
        if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(el).overflowY)) limit = Math.min(limit, el.getBoundingClientRect().bottom);
      }
      return limit;
    };
    watch(open, async (now) => {
      flipped.value = false;
      if (!now) return;
      await nextTick();
      const box = menuEl.value?.getBoundingClientRect();
      if (!box || !root.value) return;
      const above = root.value.getBoundingClientRect().top - box.height >= 0;
      if (box.bottom > clipBottom() && above) flipped.value = true;
    });
    const onOutside = (e) => {
      if (open.value && !root.value?.contains(e.target)) close();
    };
    onMounted(() => document.addEventListener("pointerdown", onOutside));
    onBeforeUnmount(() => document.removeEventListener("pointerdown", onOutside));
    return { open, root, menuEl, flipped, close, toggle };
  },
  template: `
    <div ref="root" class="pop" @keydown.esc="close">
      <slot name="trigger" :open="open" :toggle="toggle" />
      <div v-if="open" ref="menuEl" class="pop__menu" :role="menu ? 'menu' : null" :class="['pop__menu--' + align, { 'pop__menu--down': down && !flipped, 'pop__menu--flip': down && flipped }]" :style="{ width: width + 'px' }"><slot :close="close" /></div>
    </div>`,
};
