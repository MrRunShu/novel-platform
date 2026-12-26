import { computed } from "vue";
import { FormActs, refOf, useDraft } from "../ui/index.js";
import { systemRef } from "./book.js";
import { useWorld } from "./context.js";
import Fields from "./Fields.js";
import { ASK, LATER, PAGE, POWER } from "./labels.js";
import LaterBox from "./LaterBox.js";
import { draftProblem, newForm, trimDraft } from "./newForms.js";
import { changeItem, columnOf, itemAt, removeItem } from "./power.js";
import RefText from "./RefText.js";

// 选中的那一项的介绍；一项都没选时是体系自己的说明。看和改都在这里。
export default {
  components: { Fields, FormActs, LaterBox, RefText },
  props: { system: { type: Object, required: true }, path: { type: Array, required: true } },
  emits: ["removed", "system-removed"],
  setup(props, { emit }) {
    const { book, readonly, actions, askRemove, quote, flash, openRef } = useWorld();
    const item = computed(() => itemAt(props.system, props.path));
    const shown = computed(() => item.value || props.system);
    const self = computed(() => systemRef(props.system.id, item.value ? props.path : []));
    const trail = computed(() => [props.system.name, ...props.path.map((_, i) => itemAt(props.system, props.path.slice(0, i + 1))?.name).filter(Boolean)]);
    const column = computed(() => (item.value ? columnOf(props.system, props.path, props.path.length - 1).filter((x) => x.id !== item.value.id) : []));
    const people = computed(() => (item.value ? book.value.onItem(props.system.id, props.path) : []));
    const facts = computed(() => {
      if (!item.value) return [[POWER.target, props.system.target]];
      const { range, unit, before } = item.value;
      const depth = props.path.length - 1;
      return [
        range && [POWER.range, `${range[0]} ～ ${range[1]} ${unit || ""}`],
        before != null && [POWER.before, column.value.find((x) => x.id === before)?.name || PAGE.gone],
        props.system.layers[depth].shared && depth > 0 && [POWER.shared, POWER.sharedUnder(props.system.layers[depth - 1].name)],
      ].filter(Boolean);
    });
    // 改的几栏和新建时一样，多一栏「以后的打算」；整套体系不在这里改第一层的名字
    const spec = computed(() => {
      const about = { book: book.value, system: props.system, path: props.path };
      if (!item.value) return newForm("system", { ...about, editing: props.system.id });
      return newForm("item", { ...about, depth: props.path.length - 1, editing: item.value.id });
    });
    const later = { key: "later", type: "ref", span: 6, later: true, label: LATER.title, hint: LATER.editHint, placeholder: LATER.placeholder };
    const fields = computed(() => [...spec.value.fields.filter((f) => f.key !== "layer"), ...(item.value ? [later] : [])]);
    const start = () => {
      const { name, text, range, unit, before, later } = shown.value;
      return { name, target: props.system.target, text: text || "", from: String(range?.[0] ?? ""), to: String(range?.[1] ?? ""), unit: unit || "", before: before ?? "", later: later || "" };
    };
    const { draft, open, save: store, drop } = useDraft(() => self.value + "/edit", start);
    const problem = computed(() => (draft.value ? draftProblem(fields.value, draft.value.now) : ""));
    // 存的时候才拿当时的整套：填的这一会儿别的地方可能改过它
    async function save() {
      const target = self.value;
      const { system, path } = props;
      const { item: toItem } = spec.value;
      const d = trimDraft(draft.value.now);
      const next = item.value ? changeItem(system, path, { ...toItem(d), id: item.value.id, later: d.later }) : { ...system, name: d.name, target: d.target, text: d.text };
      if (await store(() => actions.saveSystem(next))) flash(target, d.name);
    }
    async function remove() {
      const { system, path } = props;
      const words = item.value ? { ...ASK.item, title: ASK.entry.title(item.value.name) } : { ...ASK.system, title: ASK.system.title(system.name) };
      const work = item.value ? () => actions.saveSystem(removeItem(system, path)) : () => actions.removeSystem(system.id);
      const event = item.value ? "removed" : "system-removed";
      if (await askRemove(words, self.value, work)) emit(event);
    }
    return { draft, fields, open, drop, item, shown, self, trail, people, facts, problem, save, remove, readonly, quote, openRef, refOf, PAGE, POWER };
  },
  template: `
    <div class="wp-pwd">
      <div class="wp-pwp"><span v-for="(t, i) in trail" :key="i">{{ t }}</span></div>
      <template v-if="!draft">
        <div class="wp-pwb">
          <div class="wp-on2 wp-on2--s">{{ shown.name }}</div>
          <div v-if="shown.text" class="wp-otx"><RefText :text="shown.text" /></div><div v-else class="wp-hint">{{ POWER.noText }}</div>
          <div v-if="facts.length" class="wp-meta"><span v-for="[k, v] in facts" :key="k" class="wp-mt"><span class="wp-c1">{{ k }}</span><span class="wp-c2">{{ v }}</span></span></div>
          <div v-if="people.length" class="wp-whos"><span class="wp-hint">{{ POWER.holders }}</span>
            <button v-for="h in people" :key="h.person.id" type="button" class="wp-who" :title="POWER.holderTip" @click="openRef(refOf('person', h.person.id), $event)">
              <i>{{ h.person.name[0] }}</i>{{ h.person.name }}{{ h.item.value != null ? ' · ' + h.item.value + (item.unit || '') : '' }}</button></div>
          <LaterBox v-if="item && item.later" :text="item.later" /></div>
        <div v-if="!readonly" class="wp-oact">
          <button type="button" class="ui-lk ui-lk--gray" data-needs="chat" @click="quote(self)">{{ PAGE.quote }}</button>
          <button type="button" class="ui-lk ui-lk--gray" @click="open">{{ PAGE.edit }}</button><span class="ui-sp"></span>
          <button type="button" class="ui-lk ui-lk--gray" @click="remove">{{ item ? PAGE.remove : POWER.removeSystem }}</button></div>
      </template>
      <div v-else class="wp-pwb wp-pwb--edit">
        <Fields :fields="fields" :now="draft.now" :busy="draft.busy" @enter="problem || save()" />
        <FormActs :busy="draft.busy" :error="draft.error" :need="problem" @submit="save" @cancel="drop" />
      </div>
    </div>`,
};
