import { computed, nextTick, ref } from "vue";
import { Glyph } from "../ui/index.js";
import { TEMPLATES } from "../worldtemplates/labels.js";
import { useShelf } from "../worldtemplates/useShelf.js";
import BlendBox from "./BlendBox.js";
import Clashes from "./Clashes.js";
import { isEscape, useWorld } from "./context.js";
import { BLUEPRINT, PAGE } from "./labels.js";
import { mixingOf } from "./mixing.js";
import TemplateFinder from "./TemplateFinder.js";

// 融合，两种做法并存、能接着用：上面说一句话让 AI 融合，下面一类一类换成别的模板里的那一类。
// 一格一类，颜色就是它来自哪份；点开在下面用同一套找法挑。最下面是对不上的地方。
export default {
  components: { BlendBox, Clashes, Glyph, TemplateFinder },
  props: { shelf: { type: Object, required: true } }, // 模板库那一个：这里另开一处找，不动它在看的大类
  emits: ["library", "world"],
  setup(props) {
    const { book, actions, attempt, busyRef, flash } = useWorld();
    const root = ref(null);
    const finder = useShelf(() => props.shelf.library);
    const opened = ref(""); // 正在给哪一类挑
    const locked = computed(() => book.value.world.has_written);
    const main = computed(() => book.value.world.blueprint);
    const mixing = computed(() => mixingOf(book.value));
    const mainId = computed(() => main.value.chosen?.id || main.value.main);
    // 还没写进书的，格子里先给看那份模板里有什么
    const holds = (p) => (main.value.chosen ? finder.byId(p.from.id)?.parts[p.part] || { n: 0, names: [] } : { n: p.items.length, names: p.items.slice(0, 3).map((x) => x.name) });
    const slots = computed(() => mixing.value.parts.map((p) => ({ ...p, peek: BLUEPRINT.part(p.part, holds(p)) })));
    const close = () => (opened.value = "");
    async function toggle(part) {
      if (opened.value === part) return close();
      finder.open(finder.byId(mainId.value)?.groups[0]?.id);
      opened.value = part;
      await nextTick();
      root.value.querySelector(".wt-slot.wt-on").scrollIntoView({ block: "start" });
    }
    async function pick(slot, t) {
      if (t.id !== slot.from.id && !(await attempt("mix:" + t.id, () => actions.mixPart(slot.part, t.id)))) return;
      close();
      if (t.id !== slot.from.id) flash("mix:" + slot.part, slot.name);
    }
    return { root, finder, opened, locked, main, mainId, mixing, slots, toggle, close, pick, isEscape, busyRef, BLUEPRINT, PAGE, TEMPLATES };
  },
  template: `
    <BlendBox v-if="!locked" :shelf="shelf" @world="$emit('world')" />
    <template v-if="!mainId"><div class="wp-libh"><b>{{ BLUEPRINT.mixNone }}</b><span>{{ BLUEPRINT.mixNoneHint }}</span></div>
      <div class="wt-note"><span>{{ BLUEPRINT.mixNoneText }}</span><button v-if="!locked" type="button" class="ui-b2" @click="$emit('library')">{{ BLUEPRINT.toLibrary }}</button></div></template>
    <template v-else>
      <div class="wp-libh"><b>{{ BLUEPRINT.mixTitle }}</b><span>{{ locked ? BLUEPRINT.mixLocked : main.chosen ? BLUEPRINT.mixSoon(main.chosen.name) : BLUEPRINT.mixHint(main.name) }}</span></div>
      <div ref="root" class="wt-slots"><template v-for="s in slots" :key="s.part">
        <button type="button" class="wt-slot" :class="[mixing.toneOf(s.from.id), { 'wt-on': opened === s.part }]" :disabled="locked" :aria-expanded="opened === s.part" :data-card="'mix:' + s.part" @click="toggle(s.part)">
          <b class="ui-one">{{ s.name }}</b><span class="wt-from"><span class="ui-one" :title="s.from.name">{{ s.from.name }}</span><Glyph v-if="!locked" name="down" :size="10" /></span><span class="wt-peek ui-one" :title="s.peek">{{ s.peek }}</span></button>
        <div v-if="opened === s.part" class="wt-pick" role="group" :aria-label="BLUEPRINT.mixPick(s.name)" @keydown="isEscape($event) && close()">
          <TemplateFinder :shelf="finder" small>
            <template #lead><b>{{ BLUEPRINT.mixPick(s.name) }}</b></template>
            <template #acts><button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="close">{{ PAGE.fold }}</button></template>
            <template #row="{ t }"><button type="button" class="wt-opt" :class="{ 'wt-on': t.id === s.from.id }" :disabled="busyRef || !t.parts[s.part].n" :title="t.one" @click="pick(s, t)">
              <i :class="mixing.toneOf(t.id)" aria-hidden="true"></i><span><b class="ui-one">{{ t.name }}{{ t.id === mainId ? BLUEPRINT.isMain : '' }}</b><span class="ui-one">{{ busyRef === 'mix:' + t.id ? PAGE.busy : BLUEPRINT.part(s.part, t.parts[s.part]) }}</span></span>
              <span v-if="t.id === s.from.id" class="wt-mark">{{ BLUEPRINT.mixNow }}</span></button></template>
            <template #none><div class="wt-cap">{{ BLUEPRINT.mixNotFound(finder.at.q.trim()) }}</div></template>
          </TemplateFinder></div></template></div>
      <Clashes />
    </template>`,
};
