import { computed, reactive, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, useDismiss, useDraft, useTask } from "../ui/index.js";
import { OUTLINE } from "./labels.js";

// 卡纲：一直在，平时一行。点「展开」在原处往下铺开看全文，盖在路线图上，不挤动别的；里面有想看的场景，写过的划掉。
// 没写过的场景能加、改、删。改卡纲是 save(新文字)、改场景是 saveScenes(全部的场景)，都返回 Promise；升级为卷只把意图交出去。
export default {
  components: { Glyph },
  props: {
    card: { type: Object, required: true }, // { id, premise, scenes: [{ text, used }], canPromote }
    save: { type: Function, required: true },
    saveScenes: { type: Function, required: true },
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
    // ---- 想看的场景：点一个没写过的就改它，-1 是新加一个；清空了交就是删掉 ----
    const scene = reactive({ at: null, text: "", ...useTask() });
    const editScene = (at) => (scene.clear(), Object.assign(scene, { at, text: at < 0 ? "" : props.card.scenes[at].text }));
    const sceneTwice = computed(() => props.card.scenes.some((s, i) => i !== scene.at && s.text === scene.text.trim()));
    const saveAll = (texts) => scene.run(() => props.saveScenes(texts));
    async function saveScene() {
      const text = scene.text.trim();
      const all = props.card.scenes.map((s) => s.text);
      if (sceneTwice.value || (scene.at < 0 && !text)) return;
      if (scene.at < 0) all.push(text);
      else all.splice(scene.at, 1, ...(text ? [text] : []));
      if (await saveAll(all)) scene.at = null;
    }
    const dropScene = (at) => saveAll(props.card.scenes.flatMap((s, i) => (i === at ? [] : [s.text])));
    function onSceneKey(e) {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Enter") (e.preventDefault(), saveScene());
      if (e.key === "Escape") (e.stopPropagation(), (scene.at = null));
    }
    // 正在改字时点外面不收：打的字还没存
    useDismiss(root, () => open.value && !draft.value && scene.at === null, () => (open.value = false));
    return { root, open, text, draft, edit, cancel, commit, onKey, scene, editScene, sceneTwice, saveScene, dropScene, onSceneKey, COMMON, OUTLINE };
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
        <div class="cp-kg__scenes"><span class="cp-kg__want">{{ OUTLINE.scenes }}</span>
          <template v-for="(s, i) in card.scenes" :key="i">
            <span v-if="s.used" class="cp-kg__scene cp-kg__scene--used ui-one" :title="OUTLINE.sceneUsed(s.text)">{{ s.text }}</span>
            <span v-else-if="scene.at !== i" class="cp-kg__scene cp-kg__scene--own"><button type="button" class="ui-one" :title="OUTLINE.sceneWaiting(s.text)" :disabled="!!scene.busy" @click="editScene(i)">{{ s.text }}</button><button type="button" class="cp-kg__drop" :aria-label="OUTLINE.dropScene(s.text)" :disabled="!!scene.busy" @click="dropScene(i)">×</button></span></template>
          <button v-if="scene.at === null" type="button" class="cp-tb cp-tb--line" @click="editScene(-1)">{{ OUTLINE.addScene }}</button></div>
        <div v-if="scene.at !== null" class="cp-kg__sceneedit">
          <input v-model="scene.text" type="text" class="ui-in" maxlength="200" :placeholder="OUTLINE.sceneHint" :aria-label="OUTLINE.scenes" :disabled="!!scene.busy" @vue:mounted="$event.el.focus()" @keydown="onSceneKey">
          <button type="button" class="cp-sb" :disabled="!!scene.busy" @click="scene.at = null">{{ COMMON.cancel }}</button><button type="button" class="cp-pb" :disabled="!!scene.busy || sceneTwice || (scene.at < 0 && !scene.text.trim())" @click="saveScene">{{ scene.busy ? COMMON.saving : COMMON.save }}</button></div>
        <span v-if="sceneTwice || scene.error" class="fm-warn" role="alert">{{ sceneTwice ? OUTLINE.sceneTwice : scene.error }}</span>
        <div v-if="draft" class="cp-kg__acts"><span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span><span class="ui-sp"></span>
          <button type="button" class="cp-sb" :disabled="draft.busy" @click="cancel">{{ COMMON.cancel }}</button><button type="button" class="cp-pb" :disabled="draft.busy || !draft.now.trim()" @click="commit">{{ draft.busy ? COMMON.saving : COMMON.save }}</button></div>
      </div>
    </section>`,
};
