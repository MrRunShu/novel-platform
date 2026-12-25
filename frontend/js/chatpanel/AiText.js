import { onBeforeUnmount, ref, watch } from "vue";
import { renderMarkdown } from "../markdown.js";

const THROTTLE = 80; // 逐字出现时最多这么久重画一次：每来一个字就整段重画，长回复会卡

// AI 说的话，按 Markdown 画（renderMarkdown 已经去掉不安全的内容）。渲染好以前先显示原文字。
export default {
  props: { text: { type: String, required: true }, streaming: Boolean },
  setup(props) {
    const html = ref("");
    let timer = null;
    async function render() {
      timer = null;
      const text = props.text;
      const out = await renderMarkdown(text);
      if (text === props.text || props.streaming) html.value = out;
    }
    watch(() => [props.text, props.streaming], () => {
      if (props.streaming) return (timer ??= setTimeout(render, THROTTLE));
      clearTimeout(timer);
      render();
    }, { immediate: true });
    onBeforeUnmount(() => clearTimeout(timer));
    return { html };
  },
  template: `<div v-if="html" class="ch-md" v-html="html"></div><div v-else class="ch-md ch-md--raw">{{ text }}</div>`,
};
