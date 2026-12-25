import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SearchBox } from "../ui/index.js";
import { itemsIn, statusLabel, tileOf } from "./book.js";
import ChangeMark from "./ChangeMark.js";
import { useWorld } from "./context.js";
import ItemPills from "./ItemPills.js";
import ItemTile from "./ItemTile.js";
import { PAGE, PERSON, RELATION, STATUSES } from "./labels.js";
import PersonFace from "./PersonFace.js";
import PersonTexts from "./PersonTexts.js";
import Picks from "./Picks.js";
import RelationList from "./RelationList.js";

const TOP = 3;
const ABILITIES_SHOWN = 9;
const LINES_SHOWN = 5;
const RELATIONS_SHOWN = 10;

const recentFirst = (a, b) => (b.last_chapter || 0) - (a.last_chapter || 0);

// 人物卡内容多的版：左边名片自己滚，右上「现在」，下面五个标签各自滚。
export default {
  components: { ChangeMark, ItemPills, ItemTile, PersonFace, PersonTexts, Picks, RelationList, SearchBox },
  props: { person: { type: Object, required: true } },
  emits: ["line", "lines"],
  setup(props) {
    const { book, readonly, openRef, openChanges } = useWorld();
    const tab = ref("texts");
    const allAbilities = ref(false);
    const showUsed = ref(false);
    const query = ref("");
    const status = ref("all");
    const abilities = computed(() => itemsIn(props.person, "ability"));
    const inSystem = computed(() => abilities.value.filter((x) => x.ref));
    const own = computed(() => abilities.value.filter((x) => !x.ref));
    const states = computed(() => itemsIn(props.person, "state"));
    const resources = computed(() => itemsIn(props.person, "resource"));
    // 「现在」一排放最近变过的各三样
    const latest = (items) => [...items].sort(recentFirst).slice(0, TOP);
    const top = computed(() => [...latest(inSystem.value), ...latest(resources.value.filter((x) => x.status !== "used"))]);
    const tabs = computed(() => [
      ["abilities", PERSON.abilities, abilities.value.length],
      ["resources", PERSON.resources, resources.value.length],
      ["relations", RELATION.title, props.person.relations.length],
      ["texts", PERSON.texts, props.person.texts.filter((t) => t.text).length],
      ["lines", PERSON.lines, props.person.lines.length],
    ]);
    const used = computed(() => resources.value.filter((x) => x.status === "used").length);
    const filters = computed(() => [
      { value: "all", label: `${COMMON.all} ${resources.value.length}` },
      ...STATUSES.map((s) => ({ value: s.value, label: `${s.label} ${resources.value.filter((x) => x.status === s.value).length}` })),
    ]);
    const rows = computed(() => {
      const q = query.value.trim();
      const order = STATUSES.map((s) => s.value);
      return resources.value
        .map((item) => ({ item, tile: tileOf(book.value, item, PERSON.tile) }))
        .filter(({ item, tile }) => (!q || tile.name.includes(q)) && (status.value === "all" ? showUsed.value || q || item.status !== "used" : item.status === status.value))
        .sort((a, b) => order.indexOf(a.item.status) - order.indexOf(b.item.status));
    });
    const openLines = computed(() => props.person.lines.filter((l) => !l.done).sort(recentFirst));
    const canAddState = computed(() => book.value.world.last_chapter > 0 && !readonly.value);
    return {
      tab, tabs, allAbilities, showUsed, query, status, inSystem, own, abilities, states, resources, top, used, filters, rows, openLines, canAddState,
      openRef, openChanges, statusLabel, ABILITIES_SHOWN, LINES_SHOWN, RELATIONS_SHOWN, PAGE, PERSON, COMMON,
    };
  },
  template: `
    <div class="wp-rc">
      <PersonFace :person="person" rich />
      <div class="wp-rmain">
        <div class="wp-now"><div class="wp-bh"><b>{{ PERSON.nowTitle }}</b><span>{{ PERSON.nowHint }}</span></div>
          <div class="wp-tiles"><ItemTile v-for="x in top" :key="x.id" :item="x" /></div>
          <div v-if="states.length || canAddState" class="wp-cdr"><b>{{ PERSON.states }}</b><ItemPills :items="states" states />
            <button v-if="canAddState" type="button" class="ui-lk ui-lk--s" @click="openChanges('new:state')">{{ PERSON.addState }}</button></div></div>
        <div class="wp-tabs wp-rtabs" role="tablist">
          <button v-for="[key, name, n] in tabs" :key="key" type="button" class="wp-tab" :class="{ 'wp-on': tab === key }" role="tab" :aria-selected="tab === key" @click="tab = key">{{ name }}<span class="wp-n">{{ n }}</span></button></div>
        <div class="wp-rbody" data-scroll>
          <template v-if="tab === 'abilities'">
            <div class="wp-bh"><span>{{ PERSON.abilityCount(inSystem.length, own.length) }}</span></div>
            <div class="wp-tiles"><ItemTile v-for="x in allAbilities ? inSystem : inSystem.slice(0, ABILITIES_SHOWN)" :key="x.id" :item="x" /></div>
            <ItemPills v-if="own.length" :items="own" />
            <button v-if="inSystem.length > ABILITIES_SHOWN" type="button" class="ui-lk ui-lk--s ui-lk--gray wp-more" @click="allAbilities = !allAbilities">
              {{ allAbilities ? PERSON.fewer : PERSON.more(inSystem.length - ABILITIES_SHOWN, '项') + ' ▸' }}</button>
          </template>
          <template v-else-if="tab === 'resources'">
            <div class="wp-bar"><SearchBox v-model="query" :label="PERSON.searchResource" small /><Picks v-model="status" :options="filters" :label="PERSON.resources" /></div>
            <div class="wp-rrs"><div v-for="r in rows" :key="r.item.id" class="wp-rr2" :class="{ 'wp-used': r.item.status === 'used' }">
              <button type="button" class="wp-rb" :disabled="!r.item.ref || r.tile.gone" :title="PERSON.jumpTip" @click="openRef(r.item.ref, $event)">
                <span class="wp-st">{{ statusLabel(r.item.status) }}</span><span class="wp-nm" :title="r.tile.name">{{ r.tile.name }}</span>
                <span class="wp-qty ui-num">{{ r.tile.value === null ? '' : r.tile.value + ' ' + r.tile.unit }}</span></button>
              <ChangeMark :track="'item:' + r.item.id" :changes="r.item.changes" :last="r.item.last_chapter" :proposed="!!r.item.proposal" /></div></div>
            <div v-if="!rows.length" class="wp-hint">{{ resources.length ? PAGE.noMatch : COMMON.nothing }}</div>
            <button v-if="used && status === 'all' && !query.trim()" type="button" class="ui-lk ui-lk--s ui-lk--gray wp-more" @click="showUsed = !showUsed">{{ showUsed ? PERSON.hideUsed : PERSON.used(used) + ' ▸' }}</button>
          </template>
          <RelationList v-else-if="tab === 'relations'" :person="person" :limit="RELATIONS_SHOWN" />
          <template v-else-if="tab === 'texts'"><PersonTexts :texts="person.texts" fold /><slot /></template>
          <template v-else>
            <div class="wp-bh"><span>{{ PERSON.lineCount(openLines.length, Math.min(LINES_SHOWN, openLines.length), person.lines.length - openLines.length) }}</span></div>
            <div class="wp-rrs"><button v-for="l in openLines.slice(0, LINES_SHOWN)" :key="l.id" type="button" class="wp-rr wp-line" @click="$emit('line', l.id)">
              <span class="wp-st">{{ PERSON.lineState.open }}</span><span class="wp-nm" :title="l.name">{{ l.name }}</span><span class="wp-seen">{{ l.last_chapter ? PERSON.lineSeen(l.last_chapter) : '' }}</span></button></div>
            <button type="button" class="ui-lk wp-more" @click="$emit('lines')">{{ PERSON.allLines(person.lines.length) }}</button>
          </template>
          <slot name="notes" />
        </div>
      </div>
    </div>`,
};
