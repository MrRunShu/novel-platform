import { onBeforeUnmount, shallowRef, watch } from "vue";
import { nextDots } from "./dotRow.js";
import { still } from "./land.js";

const MOST = 7;
const MOST_SMALL = 6;
const MOST_TIGHT = 4; // 聊天栏窄时顶框里只画这么多，见 css 的 .ui-dots--more4
const GONE_MS = 700; // 消失的动画放完了才拿掉

// 一处改动一个点，新的在右边。实心是新增、修改，空心是删除；深色 AI 未读，浅色 AI 已读或直接改好。
// items 新到旧；count 是一共几处（items 里可能不全）；news 是刚改的几处，只有它们有落下的动画。
export default {
  props: { items: { type: Array, required: true }, count: { type: Number, required: true }, news: { type: Array, default: () => [] }, small: Boolean },
  setup(props) {
    const most = props.small ? MOST_SMALL : MOST;
    const dots = shallowRef(nextDots([], props.items, { most, still: true }));
    let timer = 0;
    watch(() => props.items, (all) => {
      dots.value = nextDots(dots.value, all, { most, news: props.news, small: props.small, still: still() });
      clearTimeout(timer);
      timer = setTimeout(() => (dots.value = dots.value.filter((d) => !d.leaving)), GONE_MS);
    });
    onBeforeUnmount(() => clearTimeout(timer));
    return { dots, most, MOST_TIGHT };
  },
  template: `
    <span class="ui-dots" :class="{ 'ui-dots--small': small, 'ui-dots--more': count > most, 'ui-dots--more4': !small && count > MOST_TIGHT }" aria-hidden="true">
      <i v-for="d in dots" :key="d.id" class="ui-dot" :class="['ui-dot--' + d.kind, 'ui-dot--' + d.state, d.fx && 'ui-dot--' + d.fx, { 'ui-dot--sending': d.sending, 'ui-dot--leaving': d.leaving }]"
         :data-dot="d.id" :style="{ animationDelay: d.delay ? d.delay + 'ms' : null, transitionDelay: d.turn ? d.turn + 'ms' : null }"></i></span>`,
};
