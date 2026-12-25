import { computed } from "vue";
import { Glyph, useDraft } from "../ui/index.js";
import { useWorld } from "./context.js";
import { BLUEPRINT, HEAD, NAV, PAGE, SHEET } from "./labels.js";
import RefInput from "./RefInput.js";
import RefText from "./RefText.js";
import TemplateLibrary from "./TemplateLibrary.js";
import TemplateMix from "./TemplateMix.js";

const SIDES = ["want", "no"];

// 蓝本：这个世界照什么建。三个标签：模板（正在用的那份和模板库）、融合（一类一类换）、我的要求（想要、不要）。
// 写了正文以后模板只能看，要求照常能写。
export default {
  components: { Glyph, RefInput, RefText, TemplateLibrary, TemplateMix },
  props: { shelf: { type: Object, required: true }, tab: { type: String, required: true }, libraryOpen: Boolean, seen: { type: String, default: "" }, justUsed: Boolean },
  emits: ["update:tab", "update:libraryOpen", "preview", "use", "blank", "say", "world"],
  setup() {
    const { book, actions, attempt, busyRef } = useWorld();
    const { draft: form } = useDraft(() => "world:requirements/both", () => ({ want: "", no: "" }), true);
    const draft = computed(() => form.value.now);
    const world = computed(() => book.value.world);
    const current = computed(() => world.value.blueprint);
    const cells = computed(() => [
      ...world.value.kinds.filter((k) => k.builtin).map((k) => ({ key: k.id, name: k.name, n: book.value.entriesOf(k.id).length })),
      { key: "systems", name: NAV.systems, n: world.value.systems.length },
    ]);
    const columns = computed(() => SIDES.map((side) => ({ side, title: BLUEPRINT[side], items: world.value.requirements[side], placeholder: BLUEPRINT[side + "Placeholder"] })));
    async function add(side) {
      const text = draft.value[side].trim();
      if (text && (await attempt("requirement:" + side, () => actions.addRequirement(side, text)))) draft.value[side] = "";
    }
    const drop = (item) => attempt("requirement:" + item.id, () => actions.removeRequirement(item.id));
    // 标签上的数：还没定的对不上的地方、写了几条要求
    const counts = computed(() => ({ mix: current.value.clashes.filter((c) => !c.answer).length, requirements: world.value.requirements.want.length + world.value.requirements.no.length }));
    return { draft, world, current, cells, columns, add, drop, counts, busyRef, BLUEPRINT, HEAD, PAGE, SHEET, NAV };
  },
  template: `
    <div class="wp-ph"><span class="wp-title wp-title--dark">{{ NAV.blueprint }}</span><span class="ui-pm ui-one">{{ current.name || HEAD.noTemplate }}</span></div>
    <div class="wp-tabs" role="tablist">
      <button v-for="(name, key) in BLUEPRINT.tabs" :key="key" type="button" class="wp-tab" :class="{ 'wp-on': tab === key }" role="tab" :aria-selected="tab === key"
              @click="$emit('update:tab', key)">{{ name }}<span v-if="counts[key]" class="wp-n">{{ counts[key] }}</span></button>
      <span class="ui-sp"></span><span class="wp-syncnote" :title="BLUEPRINT.syncTip"><i></i>{{ BLUEPRINT.sync }}</span></div>
    <div v-if="tab === 'templates'" class="wp-lb wt-room" data-scroll>
      <div v-if="world.has_written" class="wp-lock"><Glyph name="lock" :size="16" /><span><b>{{ BLUEPRINT.locked }}</b>{{ BLUEPRINT.lockedText }}</span></div>
      <div v-if="current.main" class="wp-set">
        <div class="wp-seth"><span class="wp-tc" aria-hidden="true">{{ shelf.byId(current.main)?.initial || current.name[0] }}</span>
          <div class="wp-grow"><div class="wp-setname"><span class="ui-one" :title="current.name">{{ current.name }}</span><span class="wp-badge">{{ BLUEPRINT.badge }}</span></div>
            <div class="wp-seto">{{ current.one }}</div></div></div>
        <div class="wp-cells"><div v-for="c in cells" :key="c.key" class="wp-cell"><span class="wp-a2">{{ c.name }}</span><span class="wp-b3">{{ c.n }}</span></div></div>
        <div v-if="!world.has_written" class="wp-next" :class="{ 'wp-just': justUsed }">
          <div class="wp-nt">{{ BLUEPRINT.next }}</div>
          <div class="wp-nxb">
            <button type="button" class="ui-b2" @click="$emit('update:tab', 'mix')">{{ BLUEPRINT.toMix }}</button>
            <button type="button" class="ui-b2" @click="$emit('update:tab', 'requirements')">{{ BLUEPRINT.writeRequirements }}</button>
            <button type="button" class="ui-b2" @click="$emit('world')">{{ BLUEPRINT.seeWorld }}</button><span class="wp-hint">{{ BLUEPRINT.nothing }}</span></div></div></div>
      <TemplateLibrary :shelf="shelf" :open="libraryOpen" :seen="seen" @update:open="$emit('update:libraryOpen', $event)"
                       @preview="$emit('preview', $event)" @use="$emit('use', $event)" @blank="$emit('blank')" @say="$emit('say', $event)" />
    </div>
    <div v-else-if="tab === 'mix'" class="wp-lb" data-scroll>
      <TemplateMix :shelf="shelf" @library="$emit('update:tab', 'templates')" @world="$emit('world')" />
    </div>
    <div v-else class="wp-lb" data-scroll>
      <div class="wp-hint">{{ BLUEPRINT.requirementsLead }}</div>
      <div class="wp-req"><div v-for="c in columns" :key="c.side" class="wp-reqc" :class="{ 'wp-no': c.side === 'no' }">
        <div class="wp-rq">{{ c.title }}</div>
        <div v-for="x in c.items" :key="x.id" class="wp-reqi"><span class="wp-grow"><RefText :text="x.text" /></span>
          <button type="button" class="ui-icon ui-icon--s" :disabled="busyRef" :title="SHEET.removeRule" :aria-label="SHEET.removeRule" @click="drop(x)"><Glyph name="close" /></button></div>
        <div v-if="!c.items.length" class="wp-hint">{{ PAGE.nothing }}</div>
        <div class="wp-erow wp-reqadd"><RefInput v-model="draft[c.side]" :label="c.title" :placeholder="c.placeholder" @enter="add(c.side)" />
          <button type="button" class="ui-b1" :disabled="busyRef || !draft[c.side].trim()" @click="add(c.side)">{{ PAGE.add }}</button></div></div></div>
    </div>`,
};
