import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, useDismiss, useDraft } from "../ui/index.js";
import { OUTLINE } from "./labels.js";

// 卡纲：一直在，平时一行。点「展开」在原处往下铺开看全文，盖在路线图上，不挤动别的；里面有想看的场景，写过的划掉。
// 改卡纲是 save(新文字) => Promise；升级为卷只把意图交出去。
export default {
  components: { Glyph },
  props: {
    card: { type: Object, required: true }, // { id, premise, scenes: [{ text, used }], canPromote }
    save: { type: Function, required: true },
  },
  emits: ["promote"],
  setup(props) {
    const root = ref(null);
    const open = ref(false);
    const text = computed(() => (props.card.premise || "").trim());
    const { draft, open: start, save: store, drop } = useDraft(() => `card:${props.card.id}/premise`, () => props.card.premise || "");
    function edit() {
      open.value = true;
      start();
    }
    const cancel = () => (drop(), text.value || (open.value = false));
    const commit = () => store((now) => props.save(now.trim()));
    function onKey(e) {
      if (e.key !== "Escape" || e.isComposing) return;
      e.stopPropagation();
      cancel();
    }
    // 正在改字时点外面不收：打的字还没存
    useDismiss(root, () => open.value && !draft.value, () => (open.value = false));
    return { root, open, text, draft, edit, cancel, commit, onKey, COMMON, OUTLINE };
  },
  template: `
    <section ref="root" class="cp-kg" :aria-label="OUTLINE.title">
      <div class="cp-kg__line">
        <b class="cp-kg__title">{{ OUTLINE.title }}</b>
        <button type="button" class="cp-kg__text ui-one" :class="{ 'cp-kg__text--empty': !text }" :aria-expanded="open" @click="text ? (open = true) : edit()">{{ text || OUTLINE.empty }}</button>
        <button v-if="text" type="button" class="cp-tb cp-tb--go" @click="open = true">{{ OUTLINE.expand }}</button>
        <button type="button" class="cp-tb" @click="edit">{{ COMMON.edit }}</button>
        <button v-if="card.canPromote" type="button" class="cp-tb" :title="OUTLINE.promoteTip" @click="$emit('promote')">{{ OUTLINE.promote }}</button>
      </div>
      <div v-if="open" class="cp-kg__full">
        <div class="cp-kg__head"><b class="cp-kg__title">{{ OUTLINE.title }}</b><span class="cp-sub">{{ OUTLINE.hint }}</span><span class="ui-sp"></span>
          <template v-if="!draft"><button type="button" class="cp-tb" @click="edit">{{ COMMON.edit }}</button>
            <button v-if="card.canPromote" type="button" class="cp-tb" :title="OUTLINE.promoteTip" @click="$emit('promote'); open = false">{{ OUTLINE.promote }}</button>
            <button type="button" class="cp-ib" :aria-label="OUTLINE.fold" :title="OUTLINE.fold" @click="open = false"><Glyph name="close" /></button></template></div>
        <textarea v-if="draft" v-model="draft.now" class="cp-kg__edit" :aria-label="OUTLINE.title" :disabled="draft.busy" autofocus @vue:mounted="$event.el.focus()" @keydown="onKey"></textarea>
        <div v-else class="cp-kg__body" data-scroll="text">{{ text }}</div>
        <div v-if="card.scenes.length" class="cp-kg__scenes"><span class="cp-kg__want">{{ OUTLINE.scenes }}</span>
          <span v-for="(s, i) in card.scenes" :key="i" class="cp-kg__scene ui-one" :class="{ 'cp-kg__scene--used': s.used }" :title="s.used ? OUTLINE.sceneUsed(s.text) : OUTLINE.sceneWaiting(s.text)">{{ s.text }}</span></div>
        <div v-if="draft" class="cp-kg__acts"><span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span><span class="ui-sp"></span>
          <button type="button" class="cp-sb" :disabled="draft.busy" @click="cancel">{{ COMMON.cancel }}</button><button type="button" class="cp-pb" :disabled="draft.busy || !draft.now.trim()" @click="commit">{{ draft.busy ? COMMON.saving : COMMON.save }}</button></div>
      </div>
    </section>`,
};
