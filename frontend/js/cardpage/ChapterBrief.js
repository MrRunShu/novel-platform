import { computed, ref, watch } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { KindTag, useDraft } from "../ui/index.js";
import { BRIEF, CHAPTERS } from "./labels.js";

// 正文上面的「这一章写什么」：平时一行，写着这一章的几件事；点开是交给写章 AI 的那段话，能直接改。
// 改了正文先不动；改过以后才出「按此重写正文」。save(新文字)、rewrite(新文字) 都返回 Promise。
export default {
  components: { KindTag },
  directives: { autoGrow },
  props: {
    chapterId: { type: String, required: true },
    story: { type: String, default: "" }, // 那段话；AI 动笔前才写，可能还是空的
    points: { type: Array, default: () => [] }, // model.js 的 pointsOf
    live: Boolean, // 正在写这一章：摊开给他看，不能改
    locked: Boolean, // 卡上正干着别的活：能看，先不能改
    written: Boolean, // 有正文了（写到一半断了的也算）
    save: { type: Function, required: true },
    rewrite: { type: Function, required: true },
  },
  setup(props) {
    const wanted = ref(false);
    const { draft, open: start, save: store, drop } = useDraft(() => `chapter:${props.chapterId}/story`, () => props.story);
    const editable = computed(() => !props.live && !props.locked);
    const open = computed(() => (props.live ? !!props.story : wanted.value || !!draft.value));
    const changed = computed(() => !!draft.value && draft.value.now.trim() !== props.story.trim());
    watch(() => props.chapterId, () => (wanted.value = false));
    function toggle() {
      if (props.live || changed.value) return; // 改到一半不收，字还没存
      drop();
      wanted.value = !wanted.value;
    }
    const type = (e) => (start(), (draft.value.now = e.target.value));
    const commit = (work) => store((now) => work(now.trim()));
    return { draft, editable, open, changed, toggle, type, commit, drop, BRIEF, CHAPTERS, COMMON };
  },
  template: `
    <section class="cp-brief" :aria-label="BRIEF.title">
      <button type="button" class="cp-brief__line" :aria-expanded="open" :disabled="live" @click="toggle"><b>{{ BRIEF.title }}</b>
        <span class="cp-brief__points ui-one"><template v-if="!open"><span v-for="(p, i) in points" :key="i" class="cp-brief__point"><em v-if="p.turning" class="cp-brief__turn"><i class="ui-turnmk ui-turnmk--s" aria-hidden="true"></i>{{ CHAPTERS.turn }}</em><KindTag v-for="t in p.tags" :key="t.kind" :kind="t.kind" :text="t.text" /><span class="ui-serif">{{ p.text }}</span></span></template></span>
        <span v-if="!live && !changed" class="cp-sub">{{ open ? COMMON.fold : editable ? BRIEF.open : BRIEF.see }}</span></button>
      <template v-if="open">
        <div v-if="!editable" class="cp-brief__text ui-serif" data-scroll="text">{{ story || BRIEF.empty }}</div>
        <template v-else>
          <textarea v-auto-grow class="cp-brief__text ui-serif" rows="4" :value="draft ? draft.now : story" :placeholder="BRIEF.empty" :aria-label="BRIEF.title" :disabled="draft && draft.busy" @input="type"></textarea>
          <div class="cp-brief__acts"><span v-if="draft && draft.error" class="fm-warn" role="alert">{{ draft.error }}</span><span v-else class="cp-sub">{{ written ? BRIEF.hint : BRIEF.hintNew }}</span><span class="ui-sp"></span>
            <template v-if="changed"><button type="button" class="cp-tb" :disabled="draft.busy" @click="drop">{{ COMMON.cancel }}</button>
              <button type="button" :class="written ? 'cp-sb' : 'cp-pb'" :disabled="draft.busy" @click="commit(save)">{{ draft.busy ? COMMON.busy : COMMON.save }}</button>
              <button v-if="written" type="button" class="cp-pb" :disabled="draft.busy || !draft.now.trim()" @click="commit(rewrite)">{{ BRIEF.rewrite }}</button></template></div>
        </template>
      </template>
    </section>`,
};
