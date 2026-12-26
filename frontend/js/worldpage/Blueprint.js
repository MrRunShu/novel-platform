import { computed, ref } from "vue";
import { Glyph, isKept, useDraft } from "../ui/index.js";
import { OWN } from "../worldtemplates/labels.js";
import { useWorld } from "./context.js";
import { BLUEPRINT, NAV, PAGE, SHEET } from "./labels.js";
import { originOf } from "./book.js";
import { mixingOf } from "./mixing.js";
import RefInput from "./RefInput.js";
import RefText from "./RefText.js";
import TemplateLibrary from "./TemplateLibrary.js";
import TemplateMix from "./TemplateMix.js";
import TemplateSave, { SAVE_KEY } from "./TemplateSave.js";

const SIDES = ["want", "no"];

// 蓝本：这个世界照什么建。三个标签：模板（正在用的那份和模板库）、融合（一类一类换）、我的要求（想要、不要）。
// 写了正文以后模板只能看，写要求和另存为模板照常。
export default {
  components: { Glyph, RefInput, RefText, TemplateLibrary, TemplateMix, TemplateSave },
  props: { shelf: { type: Object, required: true }, tab: { type: String, required: true }, libraryOpen: Boolean, seen: { type: String, default: "" }, justUsed: Boolean },
  emits: ["update:tab", "update:libraryOpen", "preview", "use", "blank", "say", "world"],
  setup(props, { emit }) {
    const { book, actions, attempt, busyRef, flash } = useWorld();
    const { draft: form } = useDraft(() => "world:requirements/both", () => ({ want: "", no: "", editing: "", text: "" }), { always: true, saved: true });
    const draft = computed(() => form.value.now);
    const world = computed(() => book.value.world);
    const current = computed(() => world.value.blueprint);
    const mixing = computed(() => mixingOf(book.value));
    const canSave = computed(() => world.value.entries.length > 0 || world.value.systems.length > 0);
    const saving = ref(isKept(SAVE_KEY)); // 「另存为模板」的填写卡开着；填到一半去看别的，回来还开着
    // 存好了：打开模板库，停在「我的模板」里的这一份
    function saved(id, name) {
      saving.value = false;
      emit("update:tab", "templates");
      emit("update:libraryOpen", true);
      props.shelf.open(OWN);
      props.shelf.look(id);
      flash("template:" + id, name);
    }
    const columns = computed(() => SIDES.map((side) => ({ side, title: BLUEPRINT[side], items: world.value.requirements[side], placeholder: BLUEPRINT[side + "Placeholder"] })));
    async function add(side) {
      const text = draft.value[side].trim();
      if (text && (await attempt("requirement:" + side, () => actions.addRequirement(side, text)))) draft.value[side] = "";
    }
    // 改写好的一条：一次改一条
    const edit = (item) => Object.assign(draft.value, { editing: item.id, text: item.text });
    const cancel = () => Object.assign(draft.value, { editing: "", text: "" });
    async function save(item) {
      const text = draft.value.text.trim();
      if (!text) return;
      if (text === item.text || (await attempt("requirement:" + item.id, () => actions.editRequirement(item, text)))) cancel();
    }
    const drop = (item) => attempt("requirement:" + item.id, () => actions.removeRequirement(item.id));
    // 标签上的数：还没定的对不上的地方、写了几条要求
    const counts = computed(() => ({ mix: current.value.clashes.filter((c) => !c.answer).length, requirements: world.value.requirements.want.length + world.value.requirements.no.length }));
    return { draft, world, current, mixing, canSave, saving, saved, columns, add, edit, cancel, save, drop, counts, busyRef, originOf, BLUEPRINT, PAGE, SHEET, NAV };
  },
  template: `
    <div class="wp-ph"><span class="wp-title wp-title--dark">{{ NAV.blueprint }}</span><span class="ui-pm ui-one">{{ originOf(world) }}</span><span class="ui-sp"></span>
      <button v-if="canSave && !saving" type="button" class="ui-lk ui-lk--gray" :title="BLUEPRINT.saveTip" @click="saving = true">{{ BLUEPRINT.saveAs }}</button></div>
    <div class="wp-tabs" role="tablist">
      <button v-for="(name, key) in BLUEPRINT.tabs" :key="key" type="button" class="wp-tab" :class="{ 'wp-on': tab === key }" role="tab" :aria-selected="tab === key"
              @click="$emit('update:tab', key)">{{ name }}<span v-if="counts[key]" class="wp-n">{{ counts[key] }}</span></button>
      <span class="ui-sp"></span><span class="wp-syncnote" :title="BLUEPRINT.syncTip"><i></i>{{ BLUEPRINT.sync }}</span></div>
    <div :key="tab" class="wp-lb" :class="{ 'wt-room': tab === 'templates' }" data-scroll>
      <TemplateSave v-if="saving" :shelf="shelf" @saved="saved" @cancel="saving = false" />
      <template v-if="tab === 'templates'">
      <div v-if="world.has_written" class="wp-lock"><Glyph name="lock" :size="16" /><span><b>{{ BLUEPRINT.locked }}</b>{{ BLUEPRINT.lockedText }}</span></div>
      <div v-if="current.main" class="wp-set">
        <div class="wp-seth"><span class="wp-tc" aria-hidden="true">{{ shelf.byId(current.main)?.initial || current.name[0] }}</span>
          <div class="wp-grow"><div class="wp-setname"><span class="ui-one" :title="current.name">{{ current.name }}</span><span class="wp-badge">{{ BLUEPRINT.badge(Object.keys(current.mix).length) }}</span></div>
            <div class="wp-seto">{{ current.one }}</div></div></div>
        <div class="wp-cells"><div v-for="p in mixing.parts" :key="p.part" class="wp-cell" :class="mixing.toneOf(p.from.id)" :title="p.from.name"><span class="wp-a2">{{ p.name }}</span><span class="wp-b3">{{ p.items.length }}</span></div></div>
        <div v-if="!world.has_written" class="wp-next" :class="{ 'wp-just': justUsed }">
          <div class="wp-nt">{{ BLUEPRINT.next }}</div>
          <div class="wp-nxb">
            <button type="button" class="ui-b2" @click="$emit('update:tab', 'mix')">{{ BLUEPRINT.toMix }}</button>
            <button type="button" class="ui-b2" @click="$emit('update:tab', 'requirements')">{{ BLUEPRINT.writeRequirements }}</button>
            <button type="button" class="ui-b2" @click="$emit('world')">{{ BLUEPRINT.seeWorld }}</button><span class="wp-hint">{{ BLUEPRINT.nothing }}</span></div></div>
        <div class="wt-legend">{{ BLUEPRINT.sources }}<span v-for="x in mixing.sources" :key="x.id"><i :class="x.tone" aria-hidden="true"></i>{{ x.text }}</span></div></div>
      <TemplateLibrary :shelf="shelf" :open="libraryOpen" :seen="seen" @update:open="$emit('update:libraryOpen', $event)"
                       @preview="$emit('preview', $event)" @use="$emit('use', $event)" @blank="$emit('blank')" @say="$emit('say', $event)" />
      </template>
      <TemplateMix v-else-if="tab === 'mix'" :shelf="shelf" @library="$emit('update:tab', 'templates')" @world="$emit('world')" />
      <template v-else>
      <div class="wp-hint">{{ BLUEPRINT.requirementsLead }}</div>
      <div class="wp-req"><div v-for="c in columns" :key="c.side" class="wp-reqc" :class="{ 'wp-no': c.side === 'no' }">
        <div class="wp-rq">{{ c.title }}</div>
        <div class="wp-erow wp-reqadd"><RefInput v-model="draft[c.side]" :plain="!canSave" :label="c.title" :placeholder="c.placeholder" @enter="add(c.side)" />
          <button type="button" class="ui-b1" :disabled="busyRef || !draft[c.side].trim()" @click="add(c.side)">{{ PAGE.add }}</button></div>
        <div v-for="x in c.items" :key="x.id" class="wp-reqi">
          <div v-if="draft.editing === x.id" class="wp-grow wp-reqedit"><RefInput v-model="draft.text" :plain="!canSave" :label="PAGE.edit" @enter="save(x)" @escape="cancel" />
            <div class="wp-erow"><button type="button" class="ui-b1" :disabled="busyRef || !draft.text.trim()" @click="save(x)">{{ PAGE.save }}</button>
              <button type="button" class="ui-b2" @click="cancel">{{ PAGE.cancel }}</button></div></div>
          <template v-else><span class="wp-grow"><RefText :text="x.text" /></span>
          <button type="button" class="ui-icon ui-icon--s" :disabled="busyRef" :title="PAGE.edit" :aria-label="PAGE.edit" @click="edit(x)"><Glyph name="edit" /></button>
          <button type="button" class="ui-icon ui-icon--s" :disabled="busyRef" :title="SHEET.removeRule" :aria-label="SHEET.removeRule" @click="drop(x)"><Glyph name="close" /></button></template></div>
        <div v-if="!c.items.length" class="wp-hint">{{ PAGE.nothing }}</div></div></div>
      </template>
    </div>`,
};
