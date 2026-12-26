import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace } from "../ui/index.js";
import { CHAPTER } from "./labels.js";
import { paragraphs } from "./model.js";

// 一章的正文：一段一段排，最宽 700。鼠标移到一段上浮出「引用」「修改」「批注」；修改是原地变文字框，取消、保存。
// 正在写时末尾有闪的光标；中断、没写、AI 还在想各有一句说明。
// 改一段是 save(第几段, 新文字, 开始改时那一段的原文) => Promise；引用、批注发事件，带第几段和那段的字。
export default {
  components: { EditInPlace },
  props: {
    chapterId: { type: String, required: true },
    text: { type: String, default: "" },
    state: { type: String, default: "" }, // "" 平常｜writing 正在写｜locked AI 正在检查、修改，先不能改｜waiting AI 还在想｜interrupted 中断
    save: { type: Function, required: true },
  },
  emits: ["quote", "note"],
  setup(props) {
    const paras = computed(() => paragraphs(props.text));
    const foot = computed(() => {
      if (props.state === "interrupted") return CHAPTER.interrupted;
      if (props.state) return "";
      return paras.value.length ? CHAPTER.hoverHint : CHAPTER.unwritten;
    });
    return { paras, foot, COMMON, CHAPTER };
  },
  template: `
    <div class="cp-text">
      <p v-if="state === 'waiting'" class="cp-text__wait">{{ CHAPTER.waiting }}</p>
      <template v-for="(p, i) in paras" :key="i">
        <EditInPlace class="cp-text__edit" :keep="'chapter:' + chapterId + '/' + i" :value="p" :label="CHAPTER.paragraph" :save="(text, before) => save(i, text, before)" multiline buttons work><template #view="{ edit }">
        <p class="cp-para cp-hover" :data-para="i">{{ p }}<span v-if="state === 'writing' && i === paras.length - 1" class="cp-cursor" aria-hidden="true"></span>
          <span v-if="!state || state === 'interrupted'" class="cp-caps">
            <button type="button" class="cp-cap" data-needs="chat" @click="$emit('quote', { index: i, text: p })"><i>{{ COMMON.quote }}</i></button>
            <button type="button" class="cp-cap" @click="edit"><i>{{ COMMON.edit }}</i></button>
            <button type="button" class="cp-cap" data-needs="chat" @click="$emit('note', { index: i, text: p })"><i>{{ COMMON.note }}</i></button>
          </span></p></template></EditInPlace>
      </template>
      <span v-if="state === 'writing' && !paras.length" class="cp-cursor" aria-hidden="true"></span>
      <div v-if="foot" class="cp-text__foot">{{ foot }}</div>
    </div>`,
};
