import Icon from "./Icon.js";

// 出错提示：图标 + 文字，不只靠颜色；有 retry / discard 监听时显示"重试" / "放弃本次"
export default {
  components: { Icon },
  props: { text: { type: String, required: true }, onRetry: Function, onDiscard: Function },
  template: `
    <div class="notice" role="alert">
      <Icon name="warn" :size="22" :stroke="1.8" />
      <span class="notice__text">{{ text }}</span>
      <button v-if="onRetry" type="button" class="notice__retry" @click="onRetry">重试</button>
      <button v-if="onDiscard" type="button" class="notice__retry" @click="onDiscard">放弃本次</button>
    </div>`,
};
