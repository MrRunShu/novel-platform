// 一件事是哪一种：阶段目标、成长、关系、麻烦、见闻、日常、他人视角。每一种一个颜色、一个记号，写给作者看的字能换（「苏清月视角」）。
const LOOK = { 阶段目标: "goal", 成长: "grow", 关系: "bond", 麻烦: "mess", 见闻: "see", 日常: "daily", 他人视角: "away" };

export default {
  props: { kind: { type: String, required: true }, text: { type: String, default: "" } },
  setup: () => ({ LOOK }),
  template: `<span class="ui-kindtag" :class="'ui-kindtag--' + LOOK[kind]"><i aria-hidden="true"></i>{{ text || kind }}</span>`,
};
