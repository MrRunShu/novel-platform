import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, FormActs, useForm } from "../ui/index.js";
import { CHAPTER } from "./labels.js";
import { paragraphs } from "./model.js";

// 给一段写一句意见，稍后一起交给 AI
const NoteForm = {
  components: { FormActs },
  props: { keep: { type: String, required: true } },
  emits: ["cancel", "add"],
  setup(props, { emit }) {
    const { form, cancel, onKey, draft } = useForm(() => props.keep, () => ({ text: "" }), emit);
    const add = () => form.value.text.trim() && (emit("add", form.value.text.trim()), cancel());
    return { form, draft, cancel, onKey, add, COMMON, CHAPTER };
  },
  template: `
    <div class="cp-notebox" @keydown="onKey($event, add)"><input v-model="form.text" class="ui-in ui-in--s" type="text" :aria-label="COMMON.note" :placeholder="CHAPTER.noteHint" autofocus>
      <FormActs small :submit="CHAPTER.noteAdd" :need="form.text.trim() ? '' : COMMON.missing(COMMON.note)" @submit="add" @cancel="cancel" /></div>`,
};

// 一章的正文：一段一段排，最宽 700。鼠标移到一段上浮出「引用」「修改」「批注」；修改是原地变文字框，取消、保存；批注是在下面写一句意见。
// 正在写时末尾有闪的光标；中断、没写、AI 还在想各有一句说明。
// 改一段是 save(第几段, 新文字, 开始改时那一段的原文) => Promise；引用、批注发事件，带第几段和那段的字，批注另带写的意见 note。
export default {
  components: { EditInPlace, NoteForm },
  props: {
    chapterId: { type: String, required: true },
    text: { type: String, default: "" },
    state: { type: String, default: "" }, // "" 平常｜writing 正在写｜locked AI 正在检查、修改，先不能改｜waiting AI 还在想｜interrupted 中断
    notes: { type: Array, default: () => [] }, // 这一章里还没交给 AI 的意见：[{ index 第几段, text }]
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
    const notesOn = (i) => props.notes.filter((n) => n.index === i).map((n) => n.text).join("\n");
    const noting = ref(-1); // 正在给第几段写意见
    return { paras, foot, noting, notesOn, COMMON, CHAPTER };
  },
  template: `
    <div class="cp-text">
      <p v-if="state === 'waiting'" class="cp-text__wait">{{ CHAPTER.waiting }}</p>
      <template v-for="(p, i) in paras" :key="i">
        <EditInPlace class="cp-text__edit" :keep="'chapter:' + chapterId + '/' + i" :value="p" :label="CHAPTER.paragraph" :save="(text, before) => save(i, text, before)" multiline buttons work><template #view="{ edit }">
        <p class="cp-para cp-hover" :class="{ 'cp-para--noted': notesOn(i) }" :title="notesOn(i) ? CHAPTER.noted(notesOn(i)) : null" :data-para="i">{{ p }}<span v-if="state === 'writing' && i === paras.length - 1" class="cp-cursor" aria-hidden="true"></span>
          <span v-if="!state || state === 'interrupted'" class="cp-caps">
            <button type="button" class="cp-cap" @click="$emit('quote', { index: i, text: p })"><i>{{ COMMON.quote }}</i></button>
            <button type="button" class="cp-cap" @click="edit"><i>{{ COMMON.edit }}</i></button>
            <button type="button" class="cp-cap" @click="noting = i"><i>{{ COMMON.note }}</i></button>
          </span></p></template></EditInPlace>
        <NoteForm v-if="noting === i" :keep="'chapter:' + chapterId + '/note' + i" @cancel="noting = -1" @add="$emit('note', { index: i, text: p, note: $event })" />
      </template>
      <span v-if="state === 'writing' && !paras.length" class="cp-cursor" aria-hidden="true"></span>
      <div v-if="foot" class="cp-text__foot">{{ foot }}</div>
    </div>`,
};
