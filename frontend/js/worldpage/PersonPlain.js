import { computed, ref } from "vue";
import { itemsIn } from "./book.js";
import { useWorld } from "./context.js";
import ItemPills from "./ItemPills.js";
import ItemTile from "./ItemTile.js";
import { PERSON, RELATION } from "./labels.js";
import PersonFace from "./PersonFace.js";
import PersonTexts from "./PersonTexts.js";
import RelationList from "./RelationList.js";

const RELATIONS_SHOWN = 4;

// 人物卡的普通版：一张里全摆出来，整张一起滚。空的栏不显示。
export default {
  components: { ItemPills, ItemTile, PersonFace, PersonTexts, RelationList },
  props: { person: { type: Object, required: true } },
  emits: ["line"],
  setup(props) {
    const { book, readonly, openChanges } = useWorld();
    const showUsed = ref(false);
    const showDone = ref(false);
    const abilities = computed(() => itemsIn(props.person, "ability"));
    const states = computed(() => itemsIn(props.person, "state"));
    const resources = computed(() => itemsIn(props.person, "resource"));
    const used = computed(() => resources.value.filter((x) => x.status === "used").length);
    const done = computed(() => props.person.lines.filter((l) => l.done).length);
    const canAddState = computed(() => book.value.world.last_chapter > 0 && !readonly.value);
    return { showUsed, showDone, abilities, states, resources, used, done, canAddState, openChanges, RELATIONS_SHOWN, PERSON, RELATION };
  },
  template: `
    <div class="wp-pcb" data-scroll>
      <PersonFace :person="person" />
      <div class="wp-pright">
        <div class="wp-board">
          <template v-if="abilities.length">
            <div class="wp-bh"><b>{{ PERSON.abilities }}</b><span>{{ PERSON.abilitiesHint }}</span></div>
            <div class="wp-tiles"><ItemTile v-for="x in abilities.filter((a) => a.ref)" :key="x.id" :item="x" /></div>
            <ItemPills v-if="abilities.some((a) => !a.ref)" :items="abilities.filter((a) => !a.ref)" />
          </template>
          <div v-if="states.length || canAddState" class="wp-cdr"><b>{{ PERSON.states }}</b><ItemPills :items="states" states />
            <button v-if="canAddState" type="button" class="ui-lk ui-lk--s" @click="openChanges('new:state')">{{ PERSON.addState }}</button></div>
          <template v-if="resources.length">
            <div class="wp-bh"><b>{{ PERSON.resources }}</b><span>{{ PERSON.resourcesHint }}</span>
              <button v-if="used" type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="showUsed = !showUsed">{{ showUsed ? PERSON.hideUsed : PERSON.used(used) + ' ▸' }}</button></div>
            <div class="wp-tiles"><ItemTile v-for="x in resources.filter((r) => showUsed || r.status !== 'used')" :key="x.id" :item="x" /></div>
          </template>
        </div>
        <div class="wp-flds">
          <PersonTexts :texts="person.texts" />
          <RelationList class="wp-wide" :person="person" :limit="RELATIONS_SHOWN"><span>{{ RELATION.title }}</span></RelationList>
          <div v-if="person.lines.length" class="wp-fld wp-wide">
            <span class="wp-l">{{ PERSON.lines }}<span>{{ PERSON.linesHint }}</span>
              <button v-if="done" type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="showDone = !showDone">{{ showDone ? PERSON.hideClosed : PERSON.closedLines(done) + ' ▸' }}</button></span>
            <div class="wp-chips"><button v-for="l in person.lines.filter((x) => showDone || !x.done)" :key="l.id" type="button" class="wp-ref wp-big" @click="$emit('line', l.id)">
              <span class="wp-c1">{{ PERSON.line }}</span><span class="wp-c2">{{ l.name }}</span></button></div></div>
          <div class="wp-wide wp-tail"><slot /><slot name="notes" /></div>
        </div>
      </div>
    </div>`,
};
