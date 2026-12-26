import { computed, ref } from "vue";
import { useDraft, useTask } from "../ui/index.js";
import { bandsOf, sourceText } from "../worldtemplates/blend.js";
import { BLEND } from "../worldtemplates/labels.js";
import { isEnter, useWorld } from "./context.js";
import { BLENDING, BLUEPRINT, PAGE } from "./labels.js";

// AI 出的融合方案，还没写进书：先说融合以后是个什么世界，再说九类和力量体系各自怎么来，合写的写出大概内容。
// 能改某一类的来源、补一句话重来、不要了、采纳。
export default {
  props: { blend: { type: Object, required: true }, shelf: { type: Object, required: true } },
  setup(props) {
    const { book, actions } = useWorld();
    const { busy, error, run } = useTask();
    const { draft, save } = useDraft(() => "world:blend/redo", () => "", { always: true });
    const menu = ref(""); // 正在改来源的那一类
    const isLast = (list, i) => i === list.length - 1;
    const bands = computed(() => bandsOf(props.blend).map((b) => ({ ...b, hint: b.from === "both" ? BLENDING.bothHint : b.from === "main" ? BLENDING.mainHint : BLENDING.aidHint })));
    const brought = computed(() => props.blend.aids.filter((t) => props.blend.plan.gives[t.id])); // 每份辅给这个世界带来了什么
    const said = computed(() => [props.blend.say, ...props.blend.notes].filter(Boolean).join("；"));
    const options = computed(() => ["main", ...props.blend.aids.map((t) => t.id), "both"].map((from) => ({ from, text: sourceText(props.blend, from) })));
    // 整类照搬的，写那份模板里这一类有什么
    const peek = (p) => {
      const part = props.shelf.byId(p.from === "main" ? props.blend.main.id : p.from)?.parts[p.part];
      return part ? BLUEPRINT.part(p.part, part) : "";
    };
    const gives = (p) => {
      const { main, aids } = props.blend;
      return [{ who: BLENDING.mainGives, id: main.id }, ...aids.map((t) => ({ who: aids.length > 1 ? BLENDING.gives(t.name) : BLENDING.aidGives, id: t.id }))].map((g) => ({ ...g, text: p.gives[g.id] })).filter((g) => g.text);
    };
    const foot = computed(() => {
      const { main, kept, plan } = props.blend;
      const now = book.value.world.blueprint.main;
      return BLENDING.foot({ replace: now && now !== main.id ? main.name : "", kept, clashes: plan.clashes.length });
    });
    async function change(p, from) {
      if (from === p.from || (await run(() => actions.setBlendSource(p.part, from), p.part))) menu.value = "";
    }
    const redo = () => draft.value.now.trim() && !busy.value && save((text) => actions.redoBlend(text.trim()));
    return { busy, error, run, actions, draft, menu, isLast, bands, brought, said, options, peek, gives, foot, change, redo, isEnter, BLEND, BLENDING, PAGE };
  },
  template: `
    <div class="wt-card wt-plan">
      <div class="wt-line"><span class="wt-ai">{{ BLENDING.plan }}</span><b>{{ BLEND.unsaved }}</b><span>{{ BLENDING.recipe(blend.main, blend.aids) }}</span></div>
      <div v-if="said" class="wt-said">{{ BLENDING.said(said) }}</div>
      <div class="wt-kick">{{ BLENDING.worldHead }}</div>
      <div class="wt-world">{{ blend.plan.world }}</div>
      <div class="wt-two"><div v-if="blend.plan.bone"><b>{{ BLENDING.bone }}</b>{{ blend.plan.bone }}</div><div v-for="t in brought" :key="t.id" class="wt-aid"><b>{{ BLENDING.brings(t.name) }}</b>{{ blend.plan.gives[t.id] }}</div></div>
      <div class="wt-kick">{{ BLENDING.partsHead }}</div>
      <section v-for="b in bands" :key="b.from" class="wt-band" :class="{ 'wt-both': b.from === 'both' }" :aria-label="b.title">
        <div class="wt-bh"><b>{{ b.title }}</b><i>{{ BLENDING.parts(b.parts.length) }}</i><span>{{ b.hint }}</span></div>
        <div v-for="p in b.parts" :key="p.part" class="wt-part" :data-part="p.part">
          <div class="wt-line"><b>{{ p.name }}</b><span v-if="p.from !== p.auto" class="wt-changed">{{ BLENDING.changed }}</span><span v-if="b.from !== 'both'" class="wt-peek ui-one" :title="peek(p)">{{ peek(p) }}</span><span class="ui-sp"></span>
            <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" :aria-expanded="menu === p.part" @click="menu = menu === p.part ? '' : p.part">{{ BLENDING.changeSource }}</button></div>
          <div v-if="menu === p.part" class="wt-from-opts"><button v-for="o in options" :key="o.from" type="button" class="wt-chip" :class="{ 'wt-on': o.from === p.from }" :disabled="busy" @click="change(p, o.from)">
            {{ o.text }}{{ o.from === p.auto ? BLENDING.auto : '' }}</button></div>
          <template v-if="b.from === 'both'">
            <div v-if="gives(p).length" class="wt-gives"><span v-for="g in gives(p)" :key="g.id"><i>{{ g.who }}</i>{{ g.text }}</span></div>
            <div v-if="p.what" class="wt-what"><span class="wt-cap">{{ BLENDING.written }}</span>{{ p.what }}</div>
            <template v-if="p.ladder"><div class="wt-cap">{{ BLENDING.ladder(p.ladder.name) }}</div>
              <div class="wt-ladder"><div v-for="(x, i) in p.ladder.steps" :key="i" :class="{ 'wt-last': isLast(p.ladder.steps, i) }" :style="{ '--step': i }"><i>{{ i + 1 }}</i><b>{{ x.name }}</b><span>{{ x.text }}</span></div></div></template>
            <div v-if="p.items.length" class="wt-items"><div v-for="x in p.items" :key="x.name"><b>{{ x.name }}</b><span>{{ x.text }}</span></div></div>
            <div v-if="!p.what && !p.ladder && !p.items.length" class="wt-cap">{{ BLENDING.writeLater }}</div>
          </template>
        </div></section>
      <template v-if="blend.plan.clashes.length"><div class="wt-kick">{{ BLENDING.clashes }}</div><ul class="wt-list-clash"><li v-for="c in blend.plan.clashes" :key="c">{{ c }}</li></ul></template>
      <div class="wt-cap">{{ foot }}</div>
      <div class="wt-acts">
        <div class="wt-line"><input v-model="draft.now" type="text" class="ui-in" :placeholder="BLEND.redoHint" :aria-label="BLEND.redoHint" :disabled="draft.busy" @keydown="isEnter($event) && redo()">
          <button type="button" class="ui-b2" :disabled="busy || draft.busy || !draft.now.trim()" @click="redo">{{ draft.busy ? PAGE.busy : BLEND.redo }}</button></div>
        <div v-if="draft.error || error" class="fm-warn" role="alert">{{ draft.error || error }}</div>
        <div class="wt-line"><button type="button" class="ui-b2" :disabled="busy || draft.busy" @click="run(actions.dropBlend, 'drop')">{{ BLEND.drop }}</button><span class="ui-sp"></span>
          <button type="button" class="ui-b1" :disabled="busy || draft.busy" @click="run(actions.adoptBlend, 'adopt')">{{ busy === 'adopt' ? PAGE.busy : BLEND.adopt }}</button></div></div>
    </div>`,
};
