import { COMMON } from "../labels/base.js";
import Glyph from "./Glyph.js";

// 页头：书名 / 页名，右边放这一页自己的按钮（默认插槽），最右可以有一个「×」收起内容区。
// paper：排版页（书架、总览、正文）的刊头，下面一条深线。title 插槽可以换成能改名的标题。
export default {
  components: { Glyph },
  props: {
    title: { type: String, default: "" },
    crumb: { type: String, default: "" }, // 书名
    meta: { type: String, default: "" }, // 标题右边一句灰字
    paper: Boolean,
    closable: Boolean,
    closeLabel: { type: String, default: COMMON.close },
  },
  emits: ["close"],
  template: `
    <header class="ui-head" :class="{ 'ui-head--paper': paper }">
      <div class="ui-head__titles">
        <span v-if="crumb" class="ui-head__crumb ui-one" :title="crumb">{{ crumb }}</span>
        <slot name="title"><h1 class="ui-head__title ui-one" :title="title">{{ title }}</h1></slot>
      </div>
      <span v-if="meta" class="ui-head__meta">{{ meta }}</span>
      <span class="ui-sp"></span>
      <slot />
      <button v-if="closable" type="button" class="ui-icon" :aria-label="closeLabel" :title="closeLabel" @click="$emit('close')"><Glyph name="close" /></button>
    </header>`,
};
