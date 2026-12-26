import { computed, nextTick, ref } from "vue";
import { OWN, TEMPLATES } from "../worldtemplates/labels.js";
import { hasWorld } from "./book.js";
import { useWorld } from "./context.js";
import { BLUEPRINT, PAGE } from "./labels.js";
import TemplateFinder from "./TemplateFinder.js";
import TemplateGuide from "./TemplateGuide.js";
import TemplateIntro from "./TemplateIntro.js";

// 模板库：左边一行一份，右边固定一栏放简介。每一份上一步就能「使用」。
// 书里已经有模板时平时收成一行；写了正文以后只剩看简介和预览。
export default {
  components: { TemplateFinder, TemplateGuide, TemplateIntro },
  props: { shelf: { type: Object, required: true }, open: Boolean, seen: { type: String, default: "" } },
  emits: ["update:open", "preview", "use", "blank", "say"],
  setup(props, { emit }) {
    const { book, actions, attempt, busyRef } = useWorld();
    const top = ref(null);
    const main = computed(() => book.value.world.blueprint.main);
    const chosen = computed(() => book.value.world.blueprint.chosen);
    const settled = computed(() => hasWorld(book.value.world)); // 换一份要先说清换掉什么
    const locked = computed(() => book.value.world.has_written);
    const folded = computed(() => !!main.value && !props.open);
    const shown = computed(() => props.shelf.picked || props.shelf.hits?.[0] || null); // 搜到了就先放第一份的简介
    const words = computed(() => {
      if (locked.value) return { hint: BLUEPRINT.libraryLocked, unfold: BLUEPRINT.lookOthers, guide: BLUEPRINT.library };
      if (main.value) return { hint: BLUEPRINT.librarySwap, unfold: BLUEPRINT.swapOther, guide: BLUEPRINT.swapTitle };
      return settled.value ? { hint: BLUEPRINT.librarySwap, unfold: "", guide: BLUEPRINT.scratch } : { hint: BLUEPRINT.libraryHint, unfold: "", guide: chosen.value ? BLUEPRINT.chosen(chosen.value.name) : BLUEPRINT.none };
    });
    const isChosen = (t) => t.id === chosen.value?.id;
    // 选了还没写进书的那一份，再点就是不要了
    const press = (t) => (isChosen(t) ? attempt("use:" + t.id, () => actions.unuseTemplate()) : emit("use", t));
    function badgeOf(t) {
      if (t.id === main.value) return { text: BLUEPRINT.current, look: "wt-now" };
      if (isChosen(t)) return { text: BLUEPRINT.chosenBadge, look: "wt-now" };
      if (t.id === props.seen) return { text: BLUEPRINT.seen, look: "wt-seen" };
      const own = t.groups.find((g) => g.id === OWN);
      return own ? { text: own.name, look: "" } : null;
    }
    function useText(t) {
      if (busyRef.value === "use:" + t.id) return PAGE.busy;
      if (t.id === main.value) return BLUEPRINT.current;
      if (isChosen(t)) return BLUEPRINT.unuse;
      return settled.value ? BLUEPRINT.swap : TEMPLATES.use;
    }
    // 看着一个大类时写它还在哪几类，搜索时写它在哪几类
    function placeOf(t, at) {
      const others = t.groups.filter((g) => g.id !== at).map((g) => g.name);
      return at && others.length ? BLUEPRINT.alsoIn(others) : others.join(" · ");
    }
    async function unfold() {
      emit("update:open", true);
      await nextTick();
      top.value.scrollIntoView({ block: "start" });
    }
    return { top, main, settled, locked, folded, shown, words, badgeOf, isChosen, press, useText, placeOf, unfold, busyRef, BLUEPRINT, PAGE, TEMPLATES };
  },
  template: `
    <button v-if="folded" type="button" class="wt-fold" @click="unfold"><b>{{ BLUEPRINT.library }}</b><span class="ui-one">{{ BLUEPRINT.librarySum(shelf.all.length, shelf.groups.length) }}</span><span class="ui-sp"></span><b>{{ words.unfold }}</b></button>
    <template v-else>
      <div ref="top" class="wp-libh"><b>{{ BLUEPRINT.library }}</b><span v-if="shelf.all.length">{{ words.hint }}</span><span class="ui-sp"></span>
        <button v-if="main" type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="$emit('update:open', false)">{{ PAGE.fold }}</button></div>
      <div v-if="!shelf.all.length" class="wt-none"><b>{{ BLUEPRINT.empty }}</b><span>{{ BLUEPRINT.emptyText }}</span>
        <div v-if="!settled && !locked"><button type="button" class="ui-b2" @click="$emit('blank')">{{ TEMPLATES.blank }}</button></div></div>
      <TemplateFinder v-else :shelf="shelf" :class="{ 'wt-held': main }">
        <template #acts><button v-if="!settled && !locked" type="button" class="ui-lk" :title="BLUEPRINT.blankText" @click="$emit('blank')">{{ TEMPLATES.blank }}</button></template>
        <template #row="{ t, at }">
          <div class="wt-row" :class="{ 'wt-on': shown?.id === t.id }" :data-card="'template:' + t.id">
            <button type="button" class="wt-rm" :aria-pressed="shown?.id === t.id" :title="BLUEPRINT.lookAt(t.name)" @click="shelf.look(t.id)"><span class="wp-tc" aria-hidden="true">{{ t.initial }}</span>
              <span class="wt-rx"><span class="wt-rn"><span class="ui-one">{{ t.name }}</span><span v-if="badgeOf(t)" class="wt-badge" :class="badgeOf(t).look">{{ badgeOf(t).text }}</span></span>
                <span class="wt-ro">{{ t.one }}</span><span v-if="placeOf(t, at)" class="wt-rp">{{ placeOf(t, at) }}</span></span></button>
            <button v-if="!locked && t.id !== main" type="button" class="ui-lk ui-lk--s" :disabled="busyRef" :title="isChosen(t) ? BLUEPRINT.unuseTip : settled ? BLUEPRINT.librarySwap : TEMPLATES.useTip" @click="press(t)">{{ useText(t) }}</button></div></template>
        <template #none><div class="wt-none"><b>{{ TEMPLATES.notFound(shelf.at.q.trim()) }}</b><span>{{ BLUEPRINT.notFoundText(shelf.all.length, shelf.groups.length, locked) }}</span>
          <div><button type="button" class="ui-b2" @click="shelf.find('')">{{ BLUEPRINT.clearSearch }}</button>
            <template v-if="!settled && !locked"><button type="button" class="ui-b2" @click="$emit('blank')">{{ TEMPLATES.blank }}</button>
              <button type="button" class="ui-b2" @click="$emit('say', BLUEPRINT.wish(shelf.at.q.trim()))">{{ BLUEPRINT.tellAi }}</button></template></div></div></template>
        <aside class="wt-aside" :key="shown?.id" :aria-label="BLUEPRINT.intro" data-scroll>
          <TemplateIntro v-if="shown" :template="shown" :badge="badgeOf(shown)" :use-text="useText(shown)" :in-use="shown.id === main" :chosen="isChosen(shown)" :locked="locked"
                         @preview="$emit('preview', shown.id)" @use="press(shown)" @group="shelf.open" />
          <TemplateGuide v-else :shelf="shelf" :title="words.guide" :locked="locked" /></aside>
      </TemplateFinder>
    </template>`,
};
