// 准备中：AI 读了哪些东西，一条一条出现；最后一条出现时前面的都打上 ✓，当前这条是金色圈。
export default {
  props: {
    steps: { type: Array, required: true }, // 文字
    index: { type: Number, required: true }, // 当前这一条的下标；它后面的还没出现
  },
  template: `
    <div class="prep">
      <div v-for="(text, i) in steps.slice(0, index + 1)" :key="i" class="prep__row">
        <span class="prep__mark" :class="i < index ? 'prep__mark--done' : 'prep__mark--now'">{{ i < index ? '✓' : '' }}</span>
        <span :class="i < index ? 'prep__text' : 'prep__text prep__text--now'">{{ text }}</span>
      </div>
      <span class="prep__note">读完就开始写，正文会一段一段出现在这里。</span>
    </div>`,
};
