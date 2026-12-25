import { computed } from "vue";
import { LINE } from "../labels/base.js";
import { lineInk } from "./linePalette.js";

// 一条故事线的颜色和名字。线色会重复，所以颜色总和名字一起出现。
// look：dot 小方块加名字（默认）｜bar 短横条加名字（菜单里）｜pill 带框的按钮（选线）｜tag 线色底白字的小签（图上）。
// 不给 line 就是「无故事线」。给了 @click 就是按钮。
export default {
  props: {
    line: { type: Object, default: null }, // { name, color }
    look: { type: String, default: "dot" },
    on: Boolean,
    onClick: Function,
  },
  setup(props) {
    const style = computed(() => (props.line ? { "--ui-line-color": props.line.color, "--ui-line-ink": lineInk(props.line.color) } : null));
    return { style, LINE };
  },
  template: `
    <component :is="onClick ? 'button' : 'span'" :type="onClick ? 'button' : null" class="ui-linechip"
               :class="['ui-linechip--' + look, { 'ui-linechip--on': on }]" :style="style" :title="line ? line.name : LINE.none" @click="onClick?.($event)">
      <i class="ui-linechip__sw" aria-hidden="true"></i><span class="ui-linechip__name">{{ line ? line.name : LINE.none }}</span>
    </component>`,
};
