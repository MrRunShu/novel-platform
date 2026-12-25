// 两段胶囊：左边是类别（head），右边是名字。给了 @click 就是按钮，否则只是标签。
export default {
  props: {
    head: { type: String, default: "" },
    name: { type: String, required: true },
    gone: Boolean, // 指的东西已经没了：划掉
    big: Boolean,
    onClick: Function,
  },
  template: `
    <component :is="onClick ? 'button' : 'span'" :type="onClick ? 'button' : null" class="ui-cap2" :class="{ 'ui-cap2--gone': gone, 'ui-cap2--big': big }"
               :title="name" @click="onClick?.($event)">
      <span v-if="head" class="ui-cap2__head">{{ head }}</span><span class="ui-cap2__name">{{ name }}</span>
    </component>`,
};
