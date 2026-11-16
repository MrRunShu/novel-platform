import Icon from "./Icon.js";

// 这一轮不做的功能占位：虚线框，不可点
export default {
  components: { Icon },
  props: { icon: String, title: String, sub: String },
  template: `
    <section class="aux__card soon">
      <div class="soon__top">
        <Icon :name="icon" :size="28" :stroke="1.6" />
        <span class="soon__badge">以后</span>
      </div>
      <div class="soon__text"><span class="soon__title">{{ title }}</span><span class="soon__sub">{{ sub }}</span></div>
    </section>`,
};
