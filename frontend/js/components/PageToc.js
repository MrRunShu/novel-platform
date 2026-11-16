import Icon from "./Icon.js";

// 页内目录的外壳：顶部是图标、页面名和一对前后箭头，目录内容放默认插槽。
// back / forward 是目标路径，没有就画成淡灰的无效箭头。
export default {
  components: { Icon },
  props: {
    label: { type: String, required: true }, // 目录的无障碍名
    icon: { type: String, required: true },
    title: { type: String, required: true },
    to: { type: String, required: true }, // 页面名指向的路径
    active: { type: Boolean, default: false }, // 已经在这个页面上：不画 ›
    back: { type: String, default: "" },
    forward: { type: String, default: "" },
  },
  template: `
    <nav class="toc" :aria-label="label">
      <div class="toc__top">
        <router-link class="toc__title lit" :to="to" :aria-current="active ? 'page' : null">
          <Icon :name="icon" :size="24" :stroke="1.8" /><span class="toc__name">{{ title }}<span v-if="!active" class="toc__chev"> ›</span></span>
        </router-link>
        <span class="toc__arrows">
          <router-link v-if="back" class="toc__arrow" :to="back" aria-label="上一个"><Icon name="back" :size="20" :stroke="2.2" /></router-link>
          <span v-else class="toc__arrow toc__arrow--off" aria-hidden="true"><Icon name="back" :size="20" :stroke="2.2" /></span>
          <router-link v-if="forward" class="toc__arrow" :to="forward" aria-label="下一个"><Icon name="forward" :size="20" :stroke="2.2" /></router-link>
          <span v-else class="toc__arrow toc__arrow--off" aria-hidden="true"><Icon name="forward" :size="20" :stroke="2.2" /></span>
        </span>
      </div>
      <slot />
    </nav>`,
};
