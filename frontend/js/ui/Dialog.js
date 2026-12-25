import { onMounted, ref } from "vue";

// 居中的对话框。用原生 <dialog>：焦点圈在里面、Esc 关、背景压暗都是浏览器自带的。
// 「打过字点外面不关」的规则在这里：dirty 为真时点遮罩没有反应，Esc 任何时候都关。
export default {
  props: {
    title: { type: String, required: true },
    width: { type: Number, default: 420 },
    work: Boolean, // 标题是作品里的名字（删除确认）：用宋体
    dirty: Boolean,
    alert: Boolean, // 确认危险操作的框
  },
  emits: ["close"],
  setup(props, { emit }) {
    const dialog = ref(null);
    onMounted(() => dialog.value.showModal());
    // 点遮罩时事件落在 dialog 本身，不在里面的内容上
    const onBackdrop = (e) => e.target === dialog.value && !props.dirty && emit("close");
    return { dialog, onBackdrop };
  },
  template: `
    <dialog ref="dialog" class="ui-root ui-on-card ui-dialog" :role="alert ? 'alertdialog' : null" :aria-label="title"
            :style="{ width: width + 'px' }" @cancel.prevent="$emit('close')" @click="onBackdrop">
      <div class="ui-dialog__box">
        <h2 class="ui-dialog__title" :class="{ 'ui-dialog__title--work': work }">{{ title }}</h2>
        <slot />
      </div>
    </dialog>`,
};
