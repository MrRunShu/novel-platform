import { COMMON } from "../labels/base.js";

// 一块内容的三种非正常状态：空、等待、出错。出错时给了 @retry 才有「重试」。
// 空状态的默认插槽放下一步的按钮（例：「＋ 新建故事线」）。
export default {
  props: {
    kind: { type: String, required: true }, // empty | loading | error
    text: { type: String, default: "" },
    inline: Boolean, // 放在一行里（列表末尾、弹层里），不占一大块
    onRetry: Function,
  },
  setup: () => ({ COMMON }),
  template: `
    <div v-if="kind === 'error'" class="ui-state ui-state--error" role="alert">
      <div class="ui-state__error"><span class="ui-state__text">{{ text }}</span>
        <button v-if="onRetry" type="button" class="ui-lk ui-lk--s" @click="onRetry">{{ COMMON.retry }}</button></div>
    </div>
    <div v-else class="ui-state" :class="{ 'ui-state--inline': inline, 'ui-state--loading': kind === 'loading' }" :role="kind === 'loading' ? 'status' : null">
      <span v-if="kind === 'loading'" class="ui-state__dots" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="ui-state__text">{{ text || (kind === 'loading' ? COMMON.loading : '') }}</span>
      <slot />
    </div>`,
};
