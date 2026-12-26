import { computed, ref } from "vue";
import { useDraft } from "../ui/index.js";
import { useShelf } from "../worldtemplates/useShelf.js";
import { isEnter, isEscape, useWorld } from "./context.js";
import { BLENDING, BLUEPRINT, PAGE } from "./labels.js";
import TemplateFinder from "./TemplateFinder.js";

// 融合前填的三样：主一份、辅可以几份也可以不选、一句话。上次停下或没要的那几样由后端记着，再打开还在。
export default {
  components: { TemplateFinder },
  props: { shelf: { type: Object, required: true } },
  setup(props) {
    const { book, actions } = useWorld();
    const blueprint = computed(() => book.value.world.blueprint);
    const { draft, save } = useDraft(() => "world:blend/form", () => {
      const last = blueprint.value.blend;
      if (!last || last.state === "done") return { main: "", aids: [], say: "" };
      return { main: last.main.id, aids: last.aids.map((t) => t.id), say: last.say };
    }, { always: true });
    const form = computed(() => draft.value.now);
    // 没另外挑，就是书正用着的；选了还没写进书的那份也算
    const mainId = computed(() => form.value.main || blueprint.value.main || blueprint.value.chosen?.id || "");
    const main = computed(() => props.shelf.byId(mainId.value));
    const aids = computed(() => form.value.aids.map(props.shelf.byId).filter(Boolean));
    const failed = computed(() => (blueprint.value.blend?.state === "failed" ? blueprint.value.blend.error : ""));
    const mainNote = computed(() => {
      if (!mainId.value) return "";
      if (mainId.value === blueprint.value.main) return BLENDING.inUse;
      if (!blueprint.value.main && mainId.value === blueprint.value.chosen?.id) return BLUEPRINT.chosenBadge;
      return blueprint.value.main ? BLENDING.willReplace : "";
    });
    const need = computed(() => (main.value ? (aids.value.length || form.value.say.trim() ? "" : BLENDING.needOne) : PAGE.missing(BLENDING.main)));
    const start = () => !need.value && save(({ say }) => actions.startBlend({ main: mainId.value, aids: aids.value.map((t) => t.id), say: say.trim() }));

    // ---- 挑主、挑辅 ----
    const finder = useShelf(() => props.shelf.library);
    const picking = ref(""); // main｜aids
    function open(what) {
      picking.value = picking.value === what ? "" : what;
      finder.open(main.value?.groups[0]?.id);
    }
    const drop = (id) => (form.value.aids = form.value.aids.filter((x) => x !== id));
    const markOf = (t) => (t.id === mainId.value ? BLENDING.main : form.value.aids.includes(t.id) ? BLENDING.aid : "");
    function pick(t) {
      const had = form.value.aids.includes(t.id);
      if (had) drop(t.id);
      if (picking.value === "aids") return had || form.value.aids.push(t.id);
      form.value.main = t.id;
      picking.value = "";
    }
    return { draft, form, main, mainId, aids, failed, mainNote, need, start, finder, picking, open, drop, markOf, pick, isEnter, isEscape, BLENDING, PAGE };
  },
  template: `
    <div class="wt-card" role="group" :aria-label="BLENDING.title">
      <div class="wt-field"><span class="wt-label"><b>{{ BLENDING.main }}</b>{{ BLENDING.mainRole }}</span><div class="wt-line">
        <span v-if="main" class="wt-tag wt-main"><span class="wp-tc" aria-hidden="true">{{ main.initial }}</span><b class="ui-one" :title="main.name">{{ main.name }}</b><span v-if="mainNote">{{ mainNote }}</span></span>
        <button type="button" class="ui-lk" :aria-expanded="picking === 'main'" @click="open('main')">{{ main ? BLENDING.change : BLENDING.choose }}</button></div></div>
      <div class="wt-field"><span class="wt-label"><b>{{ BLENDING.aid }}</b>{{ BLENDING.aidRole }}</span><div class="wt-line">
        <span v-for="t in aids" :key="t.id" class="wt-tag"><b class="ui-one" :title="t.name">{{ t.name }}</b><button type="button" @click="drop(t.id)">{{ BLENDING.takeOff }}</button></span>
        <button type="button" class="ui-lk" :aria-expanded="picking === 'aids'" @click="open('aids')">{{ aids.length ? BLENDING.moreAid : BLENDING.addAid }}</button><span v-if="!aids.length" class="wt-cap">{{ BLENDING.mayNone }}</span></div></div>
      <div v-if="picking" class="wt-pick" role="group" :aria-label="BLENDING.pick[picking]" @keydown="isEscape($event) && (picking = '')">
        <TemplateFinder :shelf="finder" small>
          <template #lead><b>{{ BLENDING.pick[picking] }}</b></template>
          <template #acts><button type="button" class="ui-b2 ui-b2--s" @click="picking = ''">{{ picking === 'aids' ? BLENDING.picked : PAGE.fold }}</button></template>
          <template #row="{ t }"><button type="button" class="wt-opt wt-plain" :class="{ 'wt-on': markOf(t) }" :disabled="picking === 'aids' && t.id === mainId" :aria-pressed="!!markOf(t)" :title="t.one" @click="pick(t)">
            <span><b class="ui-one">{{ t.name }}</b><span class="ui-one">{{ t.one }}</span></span><span v-if="markOf(t)" class="wt-mark">{{ markOf(t) }}</span></button></template>
          <template #none><div class="wt-cap">{{ BLENDING.notFound(finder.at.q.trim()) }}</div></template>
        </TemplateFinder></div>
      <div class="wt-field"><span class="wt-label"><b>{{ BLENDING.say }}</b>{{ BLENDING.sayRole }}</span>
        <input v-model="form.say" type="text" class="ui-in" :aria-label="BLENDING.sayLabel" :placeholder="BLENDING.sayHint" :disabled="draft.busy" @keydown="isEnter($event) && start()"></div>
      <div v-if="draft.error || failed" class="fm-warn" role="alert">{{ draft.error || failed }}</div>
      <div class="wt-line"><span v-if="need" class="fm-need">{{ need }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-ai" :disabled="draft.busy || !!need" @click="start">{{ draft.busy ? PAGE.busy : BLENDING.start }}</button></div>
    </div>`,
};
