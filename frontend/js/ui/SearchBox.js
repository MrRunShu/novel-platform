import { COMMON } from "../labels/base.js";
import Glyph from "./Glyph.js";

// 圆角的搜索框，有字时右边出「×」清空
export default {
  components: { Glyph },
  props: { modelValue: { type: String, required: true }, label: { type: String, required: true }, small: Boolean },
  emits: ["update:modelValue"],
  setup: () => ({ COMMON }),
  template: `
    <label class="ui-search" :class="{ 'ui-search--s': small }">
      <Glyph name="search" :size="16" />
      <input type="text" :value="modelValue" :placeholder="label" :aria-label="label" @input="$emit('update:modelValue', $event.target.value)">
      <button v-if="modelValue" type="button" :aria-label="COMMON.clear" :title="COMMON.clear" @click="$emit('update:modelValue', '')"><Glyph name="close" :size="12" /></button>
    </label>`,
};
