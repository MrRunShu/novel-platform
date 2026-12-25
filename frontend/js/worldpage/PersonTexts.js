import { reactive } from "vue";
import { COMMON } from "../labels/base.js";
import ChangeMark from "./ChangeMark.js";
import { useWorld } from "./context.js";
import { PERSON } from "./labels.js";
import RefText from "./RefText.js";

const LONG = 96;

// 身份、秘密、底牌、立场这些文字栏，给了几栏就列几栏。fold：内容多的版，太长的先露三行。
export default {
  components: { ChangeMark, RefText },
  props: { texts: { type: Array, required: true }, fold: Boolean },
  setup(props) {
    const { book } = useWorld();
    const open = reactive({});
    const long = (t) => props.fold && book.value.plain(t.text).length > LONG;
    return { open, long, PERSON, COMMON };
  },
  template: `
    <div v-for="t in texts.filter((x) => x.text)" :key="t.key" class="wp-fld">
      <span class="wp-l">{{ t.label }}<ChangeMark :track="'text:' + t.key" :changes="t.changes" :last="t.last_chapter" /></span>
      <div class="wp-v" :class="{ 'wp-clamp': long(t) && !open[t.key] }"><RefText :text="t.text" /></div>
      <button v-if="long(t)" type="button" class="ui-lk ui-lk--s ui-lk--gray wp-more" @click="open[t.key] = !open[t.key]">{{ open[t.key] ? COMMON.fold : PERSON.expand }}</button></div>`,
};
