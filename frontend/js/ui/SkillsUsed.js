import { COMMON } from "../labels/base.js";

// 用上了作者装的哪几个 Skill：一行灰色小字，只看不点。没用就不画
export default {
  props: { names: { type: Array, default: () => [] } },
  setup: () => ({ COMMON }),
  template: `<div v-if="names.length" class="ui-skills ui-one" :title="COMMON.usedSkills(names)">{{ COMMON.usedSkills(names) }}</div>`,
};
