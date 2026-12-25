import { computed } from "vue";
import { EditInPlace, refOf, useTask } from "../ui/index.js";
import { useWorld } from "./context.js";
import { ASK, PAGE, PERSON, RELATION } from "./labels.js";
import RefChip from "./RefChip.js";

// 一条关系的抽屉顶上那一块：和谁、现在一句话、修改和删除、对方那一边怎么看。
export default {
  components: { EditInPlace, RefChip },
  props: { person: { type: Object, required: true }, relation: { type: Object, required: true } },
  emits: ["other"], // other：{ ref, track } 去对方那一边的这条关系
  setup(props, { emit }) {
    const { book, actions, askRemove } = useWorld();
    const { busy, error, run } = useTask();
    const { id } = props.relation;
    const other = computed(() => book.value.personOf(props.relation.to));
    const name = computed(() => other.value?.name || props.relation.to_name);
    const mirror = computed(() => other.value?.relations.find((r) => r.to === props.person.id) || null);
    const save = (now) => actions.saveRelation(id, now);
    const remove = () => askRemove({ ...ASK.relation, title: ASK.relation.title(name.value) }, refOf("relation", id), () => actions.removeRelation(id));
    // 对方那边还没有这一条：先照这一边抄一句，再去那边改成他自己的看法
    const create = () => actions.createRelation({ person_id: props.relation.to, to: props.person.id, now: props.relation.now });
    async function goOther() {
      const theirs = mirror.value || (await run(create));
      if (theirs) emit("other", { ref: refOf("person", props.relation.to), track: refOf("relation", theirs.id) });
    }
    return { other, name, mirror, busy, error, save, remove, goOther, refOf, PAGE, RELATION, PERSON };
  },
  template: `
    <div class="wp-rh">
      <div class="wp-rh1"><RefChip :ref-id="refOf('person', relation.to)" :name="name" :tip="RELATION.openPerson(name)" /><span class="ui-sp"></span>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="$refs.now.edit()">{{ PAGE.edit }}</button>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="remove">{{ RELATION.remove }}</button></div>
      <EditInPlace ref="now" :keep="'relation:' + relation.id + '/now'" :value="relation.now" :label="RELATION.now" :save="save" buttons required>
        <template #view><div class="wp-rnow"><span>{{ PERSON.nowTitle }}</span>{{ relation.now }}</div></template></EditInPlace>
      <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
      <div v-if="other" class="wp-oth"><span class="wp-l">{{ RELATION.otherSide(name, person.name) }}</span><span class="wp-t">{{ mirror ? mirror.now : RELATION.unwritten }}</span>
        <button type="button" class="ui-lk ui-lk--s" :disabled="busy" @click="goOther">{{ mirror ? RELATION.goOther : RELATION.addOther }}</button></div>
      <div class="wp-gh"><b>{{ RELATION.history }}</b><span>{{ RELATION.count(relation.changes) }}</span></div>
      <div class="wp-hint">{{ RELATION.editHint }}</div>
    </div>`,
};
