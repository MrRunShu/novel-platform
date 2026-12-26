import { computed } from "vue";
import { FormActs, ResultMark, refId, refOf } from "../ui/index.js";
import { itemText, itemsIn, statusLabel, tileOf } from "./book.js";
import { isEnter, useWorld } from "./context.js";
import GoodPick from "./GoodPick.js";
import { LATER, PAGE, PEDIT, PERSON, SHEET, STATUSES, TIERS } from "./labels.js";
import NumberBox from "./NumberBox.js";
import Picks from "./Picks.js";
import RefInput from "./RefInput.js";

let keys = 0;

export function personForm(p) {
  const copy = (column) =>
    itemsIn(p, column).map((x) => ({ key: ++keys, id: x.id, column, name: x.name, called: x.called, ref: x.ref, value: x.value ?? null, unit: x.unit || "", good: x.good ?? null, status: x.status || null }));
  return {
    name: p.name, tier: p.tier, one: p.one, way: p.way || "", later: p.later || "",
    main: p.main_affiliation || "", others: [...p.other_affiliations], tags: [...p.tags], tag: "",
    texts: p.texts.map((t) => ({ key: t.key, label: t.label, text: t.text || "" })), // 给了几栏就是几栏，全部原样交回去
    seen: p.items.map((x) => x.id), // 打开时见过的：不在里面的是别处刚加的，保存时不能当成删了
    items: [...copy("ability"), ...copy("state"), ...copy("resource")],
    ability: "", state: "", stateGood: false,
  };
}

// 修改一个人物：两列加下面通栏，整张一起滚。整份提交，修改不留变化记录；关系不在这里改（在关系的抽屉里）。
// edit 是外面开着的那份草稿（useDraft）。
export default {
  components: { FormActs, GoodPick, NumberBox, Picks, RefInput, ResultMark },
  props: { person: { type: Object, required: true }, edit: { type: Object, required: true } },
  setup(props) {
    const { book, actions, pickRef, flash } = useWorld();
    const { id } = props.person;
    const self = refOf("person", id);
    const form = computed(() => props.edit.draft.now);
    const column = (name) => form.value.items.filter((x) => x.column === name);
    const tile = (x) => tileOf(book.value, x, PERSON.tile);
    const missing = computed(() => PAGE.missing(!form.value.name.trim() && SHEET.name, !form.value.one.trim() && SHEET.one));
    const duplicate = computed(() => book.value.nameTaken(form.value.name.trim(), self));
    const nameOf = (entryId) => book.value.entryOf(entryId)?.name || PAGE.gone;

    const drop = (x) => form.value.items.splice(form.value.items.indexOf(x), 1);
    const add = (fields) => form.value.items.push({ key: ++keys, id: null, ref: "", value: null, unit: "", good: null, status: null, ...fields });
    const cycle = (x) => (x.status = STATUSES[(STATUSES.findIndex((s) => s.value === x.status) + 1) % STATUSES.length].value);
    // 三个「直接写」的小框：回车或点「添加」；保存时框里还有字也算
    function addWritten(field) {
      const text = form.value[field].trim();
      if (!text) return;
      form.value[field] = "";
      if (field === "tag") form.value.tags.push(text);
      else add({ column: field, name: text, ...(field === "state" && { good: form.value.stateGood }) });
    }
    async function pick(mode, e) {
      const { main, others, items } = form.value;
      const taken = mode === "affiliation" ? [main, ...others].map((x) => refOf("entry", x)) : items.map((x) => x.ref);
      const chosen = await pickRef({ mode, anchor: e.currentTarget.getBoundingClientRect(), exclude: taken });
      if (!chosen) return;
      if (mode === "affiliation") {
        const entryId = book.value.entryOf(refId(chosen.ref)).id;
        if (main) others.push(entryId);
        else form.value.main = entryId;
      } else if (mode === "resource") add({ column: "resource", name: chosen.name, ref: chosen.ref, status: "held" });
      else add({ column: "ability", name: chosen.name, ref: chosen.ref, value: chosen.range ? chosen.range[0] : null, unit: chosen.unit });
    }
    function setMain(entryId) {
      const { main, others } = form.value;
      form.value.others = [...others.filter((x) => x !== entryId), ...(main ? [main] : [])];
      form.value.main = entryId;
    }
    const dropMain = () => (form.value.main = form.value.others.shift() || "");
    async function save() {
      ["tag", "ability", "state"].forEach(addWritten);
      const name = form.value.name.trim();
      const ok = await props.edit.save((d) =>
        actions.savePerson(id, {
          name, tier: d.tier, one: d.one.trim(), way: d.way.trim(), later: d.later.trim(), tags: d.tags,
          main_affiliation: d.main || null, other_affiliations: d.others,
          texts: d.texts.map((t) => ({ key: t.key, text: t.text.trim() })),
          items: d.items.map(({ key, ...item }) => item), items_seen: d.seen,
        }),
      );
      if (ok) flash(self, name);
    }
    return { form, column, tile, itemText, missing, duplicate, nameOf, drop, cycle, addWritten, pick, setMain, dropMain, save, statusLabel, isEnter, LATER, PAGE, PEDIT, PERSON, SHEET, TIERS };
  },
  template: `
    <div class="wp-pe" data-scroll>
      <div class="wp-pcol">
        <label class="wp-el"><span class="wp-l">{{ SHEET.name }}<span>{{ PAGE.required }}</span></span>
          <input v-model="form.name" type="text" class="ui-in ui-in--work wp-nameinput" :disabled="edit.draft.busy" maxlength="40"><span v-if="duplicate" class="fm-warn">{{ PAGE.duplicate }}</span></label>
        <div class="wp-el"><span class="wp-l">{{ PEDIT.tier }}</span><Picks v-model="form.tier" :options="TIERS" :label="PEDIT.tier" :disabled="edit.draft.busy" /></div>
        <div class="wp-el"><span class="wp-l">{{ PERSON.affiliations }}<span>{{ PEDIT.affiliationsHint }}</span></span><div class="wp-caps">
          <span class="wp-cap">
            <span class="wp-ref wp-big wp-still"><span class="wp-c1">{{ PERSON.home }}</span><span class="wp-c2">{{ form.main ? nameOf(form.main) : PAGE.free }}</span></span>
            <button v-if="form.main" type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="dropMain">×</button></span>
          <span v-for="(id, i) in form.others" :key="id" class="wp-cap">
            <span class="wp-ref wp-big wp-still"><span class="wp-c1">{{ PERSON.other }}</span><span class="wp-c2">{{ nameOf(id) }}</span></span>
            <button type="button" class="wp-mk" :title="PEDIT.setMainTip" @click="setMain(id)">{{ PEDIT.setMain }}</button>
            <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="form.others.splice(i, 1)">×</button></span>
          <button type="button" class="wp-plus" @click="pick('affiliation', $event)">{{ PEDIT.addAffiliation }}</button></div></div>
        <div class="wp-el"><span class="wp-l">{{ SHEET.one }}<span>{{ PAGE.required }}</span></span>
          <RefInput v-model="form.one" :label="SHEET.one" :placeholder="PEDIT.onePlaceholder" :disabled="edit.draft.busy" /></div>
        <div class="wp-el"><span class="wp-l">{{ PERSON.character }}</span><div class="wp-chips">
          <span v-for="(t, i) in form.tags" :key="i + t" class="wp-chip wp-round"><span class="wp-tt">{{ t }}</span>
            <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="form.tags.splice(i, 1)">×</button></span>
          <span class="wp-addin"><input v-model="form.tag" type="text" class="ui-in ui-in--s" :placeholder="PEDIT.tagPlaceholder" :aria-label="PEDIT.addTag" maxlength="20" @keydown="isEnter($event) && addWritten('tag')">
            <button type="button" class="wp-plus" @click="addWritten('tag')">{{ PEDIT.addTag }}</button></span></div>
          <RefInput v-model="form.way" :label="PEDIT.wayPlaceholder" :placeholder="PEDIT.wayPlaceholder" :disabled="edit.draft.busy" /></div>
      </div>
      <div class="wp-pcol">
        <div v-for="t in form.texts" :key="t.key" class="wp-el"><span class="wp-l">{{ t.label }}<span>{{ PAGE.mayEmpty }}</span></span>
          <RefInput v-model="t.text" tall :label="t.label" :placeholder="t.label" :disabled="edit.draft.busy" /></div>
        <div class="wp-el"><span class="wp-l wp-brown">{{ LATER.title }}<span>{{ LATER.editHint }}</span></span>
          <RefInput v-model="form.later" tall later :label="LATER.title" :placeholder="LATER.placeholder" :disabled="edit.draft.busy" /></div>
        <span class="wp-hint">{{ PEDIT.refHint }}</span>
      </div>
      <div class="wp-two">
        <div class="wp-el"><span class="wp-l">{{ PERSON.abilities }}<span>{{ PEDIT.abilitiesHint }}</span></span>
          <div class="wp-caps wp-grid2">
            <span v-for="x in column('ability').filter((a) => a.ref)" :key="x.key" class="wp-cap">
              <span class="wp-ref wp-big wp-still" :title="tile(x).head + ' ' + tile(x).name"><span class="wp-c1">{{ tile(x).head }}</span><span class="wp-c2">{{ tile(x).called && tile(x).called + '：' }}{{ tile(x).name }}</span></span>
              <NumberBox v-if="x.value !== null" v-model="x.value" :unit="tile(x).unit" />
              <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="drop(x)">×</button></span>
            <button type="button" class="wp-plus" @click="pick('ability', $event)">{{ PEDIT.pickAbility }}</button></div>
          <div class="wp-chips">
            <span v-for="x in column('ability').filter((a) => !a.ref)" :key="x.key" class="wp-chip wp-round wp-abil"><span class="wp-tt">{{ itemText(x) }}</span>
              <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="drop(x)">×</button></span>
            <span class="wp-addin"><input v-model="form.ability" type="text" class="ui-in ui-in--s" :placeholder="PEDIT.abilityPlaceholder" :aria-label="PEDIT.abilityPlaceholder" maxlength="40" @keydown="isEnter($event) && addWritten('ability')">
              <button type="button" class="wp-plus" @click="addWritten('ability')">{{ PAGE.add }}</button></span></div></div>
        <div class="wp-el"><span class="wp-l">{{ PERSON.states }}<span>{{ PEDIT.statesHint }}</span></span><div class="wp-chips">
          <span v-for="x in column('state')" :key="x.key" class="wp-chip wp-round" :class="x.good ? 'wp-good' : 'wp-bad'">
            <button type="button" class="wp-tt" :title="PEDIT.flipTip" @click="x.good = !x.good"><ResultMark :kind="x.good ? 'up' : 'down'" /> {{ itemText(x) }}</button>
            <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="drop(x)">×</button></span>
          <span class="wp-addin"><input v-model="form.state" type="text" class="ui-in ui-in--s" :placeholder="PEDIT.statePlaceholder" :aria-label="PEDIT.statePlaceholder" maxlength="40" @keydown="isEnter($event) && addWritten('state')">
            <GoodPick v-model="form.stateGood" /><button type="button" class="wp-plus" @click="addWritten('state')">{{ PAGE.add }}</button></span></div></div>
        <div class="wp-el"><span class="wp-l">{{ PERSON.resources }}<span>{{ PEDIT.resourcesHint }}</span></span><div class="wp-caps wp-grid2">
          <span v-for="x in column('resource')" :key="x.key" class="wp-cap">
            <span class="wp-ref wp-big wp-still" :title="tile(x).name"><span class="wp-c1">{{ statusLabel(x.status) }}</span><span class="wp-c2">{{ tile(x).name }}</span></span>
            <NumberBox v-if="x.value !== null" v-model="x.value" :step="5" :unit="x.unit" />
            <button type="button" class="wp-mk" :title="PEDIT.cycleTip" @click="cycle(x)">{{ PEDIT.cycleStatus }}</button>
            <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="drop(x)">×</button></span>
          <button type="button" class="wp-plus" @click="pick('resource', $event)">{{ PEDIT.addResource }}</button></div></div>
      </div>
    </div>
    <div class="wp-oact wp-oact--form"><FormActs :busy="edit.draft.busy" :error="edit.draft.error" :need="missing" @submit="save" @cancel="edit.drop()"><span class="wp-hint wp-foot">{{ PEDIT.footer }}</span></FormActs></div>`,
};
