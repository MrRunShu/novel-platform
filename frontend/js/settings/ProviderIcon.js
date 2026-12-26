// 画了图标的服务商；图形在 css/ui/providers.css。其余的（自定义、以后新加的）写名称首字
const DRAWN = new Set(["deepseek", "claude", "openai", "google", "qwen", "kimi", "zhipu", "openrouter", "local"]);

export default {
  props: { id: { type: String, required: true }, name: { type: String, required: true } },
  setup: () => ({ DRAWN }),
  template: `<i class="pv" :class="DRAWN.has(id) && ['pv--drawn', 'pv--' + id]" aria-hidden="true">{{ DRAWN.has(id) ? '' : [...name][0] }}</i>`,
};
