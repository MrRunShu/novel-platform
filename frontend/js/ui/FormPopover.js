import { onBeforeUnmount, onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";

// 从侧栏旁边伸出的填写框（新故事卡、新卷），左边一个尖角指着侧栏。
// 放在一个 position:relative 的容器里，left／top 由外面给（侧栏宽度、点的是哪一行）。
// 点框外面：没打字就关；打过字（dirty）不关。Esc 任何时候都关。一打开焦点就在第一个输入框里。
export default {
  props: {
    title: { type: String, required: true },
    left: { type: Number, required: true },
    top: { type: Number, required: true },
    dirty: Boolean,
  },
  emits: ["close"],
  setup(props, { emit }) {
    const box = ref(null);
    // 输入法选字时的 Esc 是取消选字，不关框
    const onKey = (e) => e.key === "Escape" && !e.isComposing && emit("close");
    onMounted(() => {
      document.addEventListener("keydown", onKey);
      box.value.querySelector("textarea, input")?.focus({ preventScroll: true });
    });
    onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
    return { box, COMMON };
  },
  template: `
    <button type="button" class="fm-veil" :aria-label="COMMON.close" tabindex="-1" @click="!dirty && $emit('close')"></button>
    <div ref="box" class="fm-pop" role="dialog" :aria-label="title" :style="{ left: left + 'px', top: top + 'px' }">
      <div class="fm-h">{{ title }}</div>
      <slot />
    </div>`,
};
