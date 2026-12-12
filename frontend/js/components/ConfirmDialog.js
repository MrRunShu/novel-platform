import { onMounted, ref } from "vue";
import ErrorNotice from "./ErrorNotice.js";

// 统一的确认框：删除确认和改名都用它（改名把输入框放进默认插槽）。
// 给了 choices（[{value, label, tone: main | soft | warm}]）就换成竖排的几个全宽按钮（离开页面前的确认），点哪个发 choose(value)；
// 第一个按钮是默认焦点，Esc 和点遮罩都是 cancel。
// 用原生 <dialog>：焦点陷阱、Esc 关闭、背景遮罩都是浏览器自带的。
export default {
  components: { ErrorNotice },
  props: {
    title: { type: String, required: true },
    message: { type: String, default: "" },
    confirmLabel: { type: String, default: "确认" },
    cancelLabel: { type: String, default: "取消" },
    warm: { type: Boolean, default: false }, // 破坏性操作用暖灰褐，不用红（设计系统）
    busy: { type: Boolean, default: false },
    error: { type: String, default: "" },
    choices: { type: Array, default: null },
  },
  emits: ["confirm", "cancel", "choose"],
  setup() {
    const dialog = ref(null);
    onMounted(() => dialog.value.showModal());
    // 点遮罩（落在 dialog 本身而不是里面的表单）等于取消
    const onBackdrop = (e, emit) => e.target === dialog.value && emit("cancel");
    return { dialog, onBackdrop };
  },
  template: `
    <dialog ref="dialog" class="dialog" :class="{ 'dialog--stack': choices }" aria-labelledby="dialog-title"
            @cancel.prevent="$emit('cancel')" @click="onBackdrop($event, $emit)">
      <form class="dialog__form" @submit.prevent="$emit('confirm')">
        <h2 id="dialog-title" class="dialog__title" :title="title">{{ title }}</h2>
        <p v-if="message" class="dialog__text">{{ message }}</p>
        <slot />
        <ErrorNotice v-if="error" :text="error" />
        <div v-if="choices" class="dialog__stack">
          <button v-for="(c, i) in choices" :key="c.value" type="button" class="dialog__choice" :class="'dialog__choice--' + c.tone" :disabled="busy && i > 0"
                  :autofocus="i === 0" @click="$emit('choose', c.value)">{{ c.label }}</button>
        </div>
        <div v-else class="dialog__foot">
          <button v-if="cancelLabel" type="button" class="btn btn--quiet" @click="$emit('cancel')">{{ cancelLabel }}</button>
          <button type="submit" class="btn" :class="{ 'btn--warm': warm }" :disabled="busy">{{ confirmLabel }}</button>
        </div>
      </form>
    </dialog>`,
};
