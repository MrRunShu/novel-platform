import { onMounted, ref, watch } from "vue";

// 连成一段话里能直接改的一句：点进去就能打字，折行和旁边的字接着走，所以不用输入框。
// marks 是要标黄的几个词（AI 起的名字）。回车是写完了；整句删空了抛 empty。
export default {
  props: { modelValue: { type: String, required: true }, marks: { type: Array, default: () => [] }, label: { type: String, required: true }, busy: Boolean },
  emits: ["update:modelValue", "empty"],
  setup(props, { emit }) {
    const box = ref(null);
    // 字由自己排，不交给模板：他正打着字时重画，光标会跳、输入法会断
    function paint() {
      const words = [...props.marks].filter(Boolean);
      const parts = words.length ? props.modelValue.split(new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`)) : [props.modelValue];
      box.value.replaceChildren(...parts.filter(Boolean).map((text) => {
        if (!words.includes(text)) return document.createTextNode(text);
        const mark = document.createElement("mark");
        mark.textContent = text;
        return mark;
      }));
    }
    const typing = () => document.activeElement === box.value;
    onMounted(paint);
    watch(() => [props.modelValue, props.marks.join("|")], () => (!typing() || read() !== props.modelValue) && paint());
    const read = () => box.value.textContent.replace(/\n/g, "");
    const onInput = () => emit("update:modelValue", read());
    function leave() {
      if (!read().trim()) return emit("empty");
      paint();
    }
    const onEnter = (e) => !e.isComposing && e.keyCode !== 229 && (e.preventDefault(), box.value.blur());
    return { box, onInput, leave, onEnter };
  },
  template: `<span ref="box" class="ch-line" :contenteditable="busy ? 'false' : 'plaintext-only'" role="textbox" :aria-label="label" @input="onInput" @blur="leave" @keydown.enter="onEnter"></span>`,
};
