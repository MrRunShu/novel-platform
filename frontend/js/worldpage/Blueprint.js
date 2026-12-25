import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, useDraft } from "../ui/index.js";
import { useWorld } from "./context.js";
import { BLUEPRINT, HEAD, NAV, PAGE, SHEET } from "./labels.js";
import RefInput from "./RefInput.js";
import RefText from "./RefText.js";

const SIDES = ["want", "no"];

// 蓝本：这个世界照什么建。两个标签：模板（预览、使用）和我的要求（想要、不要）。
// 融合、另存为模板这一轮不做。写了正文以后模板能预览、不能换。
export default {
  components: { Glyph, RefInput, RefText },
  props: { templates: { type: Array, required: true }, tab: { type: String, required: true }, seen: { type: String, default: "" }, justUsed: Boolean },
  emits: ["update:tab", "preview", "use", "blank", "world"],
  setup(props) {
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
    const count = computed(() => world.value.requirements.want.length + world.value.requirements.no.length);
    // 一份模板右边那个按钮上写什么
    const useText = (t) => {
      if (busyRef.value === "use:" + t.id) return PAGE.busy;
      if (t.id === current.value.main) return BLUEPRINT.current;
      return current.value.main ? BLUEPRINT.swap : BLUEPRINT.use;
    };
    return { draft, world, current, cells, columns, add, drop, count, useText, busyRef, BLUEPRINT, HEAD, PAGE, COMMON, SHEET, NAV };
  },
  template: `
    <div class="wp-ph"><span class="wp-title wp-title--dark">{{ NAV.blueprint }}</span><span class="ui-pm ui-one">{{ current.name || HEAD.noTemplate }}</span></div>
    <div class="wp-tabs" role="tablist">
      <button v-for="(name, key) in BLUEPRINT.tabs" :key="key" type="button" class="wp-tab" :class="{ 'wp-on': tab === key }" role="tab" :aria-selected="tab === key"
              @click="$emit('update:tab', key)">{{ name }}<span v-if="key === 'requirements' && count" class="wp-n">{{ count }}</span></button>
      <span class="ui-sp"></span><span class="wp-syncnote" :title="BLUEPRINT.syncTip"><i></i>{{ BLUEPRINT.sync }}</span></div>
    <div v-if="tab === 'templates'" class="wp-lb" data-scroll>
      <div v-if="world.has_written" class="wp-lock"><Glyph name="lock" :size="16" /><span><b>{{ BLUEPRINT.locked }}</b>{{ BLUEPRINT.lockedText }}</span></div>
      <div v-if="current.main" class="wp-set">
        <div class="wp-seth"><span class="wp-tc" aria-hidden="true">{{ current.name[0] }}</span>
          <div class="wp-grow"><div class="wp-setname"><span class="ui-one" :title="current.name">{{ current.name }}</span><span class="wp-badge">{{ BLUEPRINT.badge }}</span></div>
            <div class="wp-seto">{{ current.one }}</div></div></div>
        <div class="wp-cells"><div v-for="c in cells" :key="c.key" class="wp-cell"><span class="wp-a2">{{ c.name }}</span><span class="wp-b3">{{ c.n }}</span></div></div>
        <div v-if="!world.has_written" class="wp-next" :class="{ 'wp-just': justUsed }">
          <div class="wp-nt">{{ BLUEPRINT.next }}</div>
          <div class="wp-nxb">
            <button type="button" class="ui-b2" @click="$emit('update:tab', 'requirements')">{{ BLUEPRINT.writeRequirements }}</button>
            <button type="button" class="ui-b2" @click="$emit('world')">{{ BLUEPRINT.seeWorld }}</button><span class="wp-hint">{{ BLUEPRINT.nothing }}</span></div></div></div>
      <div v-else class="wp-hero"><b>{{ BLUEPRINT.none }}</b><span>{{ BLUEPRINT.noneText }}</span></div>
      <div class="wp-libh"><b>{{ BLUEPRINT.library }}</b><span>{{ templates.length ? BLUEPRINT.libraryHint : BLUEPRINT.noTemplates }}</span></div>
      <div class="wp-lib">
        <div v-for="t in templates" :key="t.id" class="wp-tp" :class="{ 'wp-cur': t.id === current.main, 'wp-seen': t.id === seen }" :data-card="'template:' + t.id">
          <span class="wp-h2"><span class="wp-tc" aria-hidden="true">{{ t.name[0] }}</span><span class="wp-nm" :title="t.name">{{ t.name }}</span>
            <span v-if="t.id === current.main || t.id === seen" class="wp-badge wp-badge--soft">{{ t.id === current.main ? BLUEPRINT.current : BLUEPRINT.seen }}</span></span>
          <span class="wp-o" :title="t.one">{{ t.one }}</span><span class="wp-size">{{ BLUEPRINT.size(t.entry_count, t.system_count) }}</span>
          <span class="wp-tpa">
            <button type="button" class="ui-b2" :disabled="busyRef" :title="BLUEPRINT.previewTip" @click="$emit('preview', t.id)">{{ busyRef === 'preview:' + t.id ? PAGE.loading : BLUEPRINT.preview }}</button>
            <button v-if="!world.has_written" type="button" class="ui-b1" :disabled="busyRef || t.id === current.main" @click="$emit('use', t)">{{ useText(t) }}</button></span></div>
        <button v-if="!current.main && !world.has_written" type="button" class="wp-tp wp-blank" @click="$emit('blank')"><span class="wp-nm">{{ BLUEPRINT.blank }}</span><span class="wp-o">{{ BLUEPRINT.blankText }}</span></button>
      </div>
    </div>
    <div v-else class="wp-lb" data-scroll>
      <div class="wp-hint">{{ BLUEPRINT.requirementsLead }}</div>
      <div class="wp-req"><div v-for="c in columns" :key="c.side" class="wp-reqc" :class="{ 'wp-no': c.side === 'no' }">
        <div class="wp-rq">{{ c.title }}</div>
        <div v-for="x in c.items" :key="x.id" class="wp-reqi"><span class="wp-grow"><RefText :text="x.text" /></span>
          <button type="button" class="ui-icon ui-icon--s" :disabled="busyRef" :title="SHEET.removeRule" :aria-label="SHEET.removeRule" @click="drop(x)"><Glyph name="close" /></button></div>
        <div v-if="!c.items.length" class="wp-hint">{{ COMMON.nothing }}</div>
        <div class="wp-erow wp-reqadd"><RefInput v-model="draft[c.side]" :label="c.title" :placeholder="c.placeholder" @enter="add(c.side)" />
          <button type="button" class="ui-b1" :disabled="busyRef || !draft[c.side].trim()" @click="add(c.side)">{{ PAGE.add }}</button></div></div></div>
    </div>`,
};
