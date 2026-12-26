import { computed } from "vue";
import { FormActs, refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import { LATER, PAGE, PEDIT, SHEET } from "./labels.js";
import RefChip from "./RefChip.js";
import RefInput from "./RefInput.js";
import RefText from "./RefText.js";

let keys = 0; // 新加的小规则还没有 id，列表要有自己的键

export const entryForm = (entry) => ({
  name: entry.name,
  when: entry.when || "",
  one: entry.one,
  rules: entry.rules.filter((r) => !r.pending).map((r) => ({ key: "r" + ++keys, id: r.id, text: r.text })),
  seen: entry.rules.filter((r) => !r.pending).map((r) => r.id), // 打开时见过的：不在里面的是待确认的、别处刚加的，保存时不能当成删了
  tags: [...entry.tags],
  tag: "",
  relations: [...entry.relations],
  later: entry.later || "",
});

// 修改一条设定：还是那张卡，每一样变成可改的。整份提交；修改不留变化记录。edit 是外面开着的那份草稿（useDraft）。
export default {
  components: { FormActs, RefChip, RefInput, RefText },
  props: { entry: { type: Object, required: true }, kind: { type: Object, required: true }, edit: { type: Object, required: true } },
  setup(props) {
    const { book, actions, pickRef, flash } = useWorld();
    const self = refOf("entry", props.entry.id);
    const form = computed(() => props.edit.draft.now);
    const isFaction = computed(() => props.kind.builtin === "factions");
    const missing = computed(() => PAGE.missing(!form.value.name.trim() && SHEET.name, !form.value.one.trim() && SHEET.one));
    const duplicate = computed(() => book.value.nameTaken(form.value.name.trim(), self));
    const addRule = () => form.value.rules.push({ key: "r" + ++keys, id: null, text: "" });
    function addTag() {
      if (!form.value.tag.trim()) return;
      form.value.tags.push(form.value.tag.trim());
      form.value.tag = "";
    }
    async function addRelation(e) {
      const chosen = await pickRef({ mode: "relation", anchor: e.currentTarget.getBoundingClientRect(), exclude: [self, ...form.value.relations] });
      if (chosen) form.value.relations.push(chosen.ref);
    }
    async function save() {
      addTag(); // 打了字还没点「添加」的标签也算
      const { id } = props.entry;
      const name = form.value.name.trim();
      const ok = await props.edit.save((d) =>
        actions.saveEntry(id, {
          name, when: d.when.trim(), one: d.one.trim(), later: d.later.trim(),
          rules: d.rules.filter((r) => r.text.trim()).map((r) => ({ id: r.id, text: r.text.trim() })),
          rules_seen: d.seen, tags: d.tags, relations: d.relations,
        }),
      );
      if (ok) flash(self, name);
    }
    return { form, isFaction, missing, duplicate, addRule, addTag, addRelation, save, LATER, PAGE, SHEET, PEDIT };
  },
  template: `
    <div class="wp-ob" data-scroll><div class="wp-ef">
      <div class="wp-newf">
        <label class="fm-f wp-f3"><span class="fm-lb">{{ SHEET.name }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
          <input v-model="form.name" type="text" class="ui-in ui-in--work" :disabled="edit.draft.busy" maxlength="40"><span v-if="duplicate" class="fm-warn">{{ PAGE.duplicate }}</span></label>
        <label v-if="kind.look === 'era'" class="fm-f wp-f3"><span class="fm-lb">{{ SHEET.when }}<span class="fm-lb__opt">{{ SHEET.whenHint }}</span></span>
          <input v-model="form.when" type="text" class="ui-in ui-in--work" :disabled="edit.draft.busy" maxlength="40"></label>
      </div>
      <div class="wp-el"><span class="wp-l">{{ SHEET.one }}<span>{{ SHEET.oneHint }}</span></span>
        <RefInput v-model="form.one" tall :label="SHEET.one" :placeholder="SHEET.onePlaceholder" :disabled="edit.draft.busy" /></div>
      <div v-if="isFaction" class="wp-el"><span class="wp-l">{{ SHEET.tags }}<span>{{ SHEET.tagsHint }}</span></span>
        <div class="wp-chips"><span v-for="(t, i) in form.tags" :key="i + t" class="wp-chip wp-round"><span class="wp-tt"><RefText :text="t" /></span>
          <button type="button" class="wp-x" :title="PEDIT.drop" :aria-label="PEDIT.drop" @click="form.tags.splice(i, 1)">×</button></span></div>
        <div class="wp-erow"><RefInput v-model="form.tag" :label="SHEET.tags" :placeholder="SHEET.tagPlaceholder" :disabled="edit.draft.busy" @enter="addTag" />
          <button type="button" class="wp-plus" :disabled="!form.tag.trim()" @click="addTag">{{ PAGE.add }}</button></div></div>
      <div class="wp-el"><span class="wp-l">{{ isFaction ? SHEET.factionRules : SHEET.rules }}<span>{{ PAGE.optional }}</span></span>
        <div v-for="(r, i) in form.rules" :key="r.key" class="wp-erow">
          <RefInput v-model="r.text" :label="SHEET.rulePlaceholder" :placeholder="SHEET.rulePlaceholder" :disabled="edit.draft.busy" @enter="addRule" />
          <button type="button" class="ui-icon ui-icon--s" :title="SHEET.removeRule" :aria-label="SHEET.removeRule" @click="form.rules.splice(i, 1)">×</button></div>
        <div class="wp-chips"><button type="button" class="wp-plus" @click="addRule">{{ SHEET.addRule }}</button></div></div>
      <div class="wp-el"><span class="wp-l">{{ SHEET.relations }}</span>
        <div class="wp-chips"><span v-for="(r, i) in form.relations" :key="r" class="wp-chip wp-bare"><RefChip :ref-id="r" still />
          <button type="button" class="wp-x" :title="SHEET.dropRelation" :aria-label="SHEET.dropRelation" @click="form.relations.splice(i, 1)">×</button></span>
          <button type="button" class="wp-plus" @click="addRelation">{{ SHEET.addRelation }}</button></div></div>
      <div class="wp-el"><span class="wp-l wp-brown">{{ LATER.title }}<span>{{ LATER.editHint }}</span></span>
        <RefInput v-model="form.later" later :label="LATER.title" :placeholder="LATER.placeholder" :disabled="edit.draft.busy" /></div>
    </div></div>
    <div class="wp-oact wp-oact--form"><FormActs :busy="edit.draft.busy" :error="edit.draft.error" :need="missing" @submit="save" @cancel="edit.drop()" /></div>`,
};
