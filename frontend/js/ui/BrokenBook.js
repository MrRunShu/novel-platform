import { BROKEN, COMMON } from "../labels/base.js";

// 打不开的书（太旧的版本、文件坏了）：书架上照样显示一行，写明原因，不让它悄悄消失。
// 默认插槽放能做的事（例：「打开文件夹」）。
export default {
  props: {
    name: { type: String, default: "" }, // 读得出书名就给；读不出给文件夹名
    reason: { type: String, required: true }, // 后端给的原因，例：这本书是第 22 版的格式，这一版软件打不开
  },
  setup: () => ({ BROKEN, COMMON }),
  template: `
    <div class="ui-broken" role="group" :aria-label="(name || COMMON.unnamed) + ' ' + BROKEN.title">
      <span class="ui-broken__spine" aria-hidden="true">!</span>
      <span class="ui-broken__text">
        <span class="ui-broken__name ui-one">{{ name || COMMON.unnamed }} · {{ BROKEN.title }}</span>
        <span class="ui-broken__why">{{ reason }}</span><span class="ui-broken__hint">{{ BROKEN.hint }}</span>
      </span>
      <slot />
    </div>`,
};
