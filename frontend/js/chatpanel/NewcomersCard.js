import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { Segmented, SelectMenu } from "../ui/index.js";
import { EditText } from "./IdeaParts.js";
import { NEWCOMERS } from "./labels.js";

const PERSON = "人物";
const BUILD = "build";
const NEW = "new"; // 归属选了「新建」

/**
 * 故事里写到、书里还没有的人和东西：每样现在建、先记名字、这次不用，都不替他选，没选的算这次不用。能先放着，什么时候答都行。
 * 名字、一句话点了就能改；人物选了现在建，多出档位、归属、立场。draft.things 只记他动过的 { 编号: { do, name, … } }。
 */
export default {
  components: { EditText, Segmented, SelectMenu },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const mine = (x) => props.draft.things[x.id] || {};
    const cell = (x, key) => mine(x)[key] ?? x[key] ?? "";
    const set = (x, more) => (props.draft.things[x.id] = { ...mine(x), ...more });
    const isPerson = (x) => x.kind === PERSON && mine(x).do === BUILD;
    const home = (x) => (cell(x, "newMain") === true ? NEW : cell(x, "main"));
    const setHome = (x, to) => set(x, to === NEW ? { newMain: true, main: "" } : { newMain: false, main: to });
    const homes = (x) => [{ value: "", label: NEWCOMERS.noHome }, ...(x.main_new ? [{ value: NEW, label: NEWCOMERS.newHome(x.main_new) }] : []), ...props.card.factions?.map((f) => ({ value: f.ref, label: f.name })) || []];
    const chosen = computed(() => props.card.things.filter((x) => mine(x).do));
    const blank = computed(() => chosen.value.some((x) => mine(x).do !== "skip" && !cell(x, "name").trim()));
    function answerOf(x) {
      const out = { id: x.id, do: mine(x).do };
      if (out.do === "skip") return out;
      Object.assign(out, { name: cell(x, "name").trim(), intro: cell(x, "intro").trim() });
      if (isPerson(x)) Object.assign(out, { tier: cell(x, "tier"), stance: cell(x, "stance").trim(), main: home(x) === NEW ? "" : home(x), main_new: home(x) === NEW ? x.main_new : "" });
      return out;
    }
    const yes = () => emit("answer", { key: "yes", body: { things: chosen.value.map(answerOf) } });
    return { mine, cell, set, isPerson, home, setHome, homes, NEW, chosen, blank, yes, COMMON, NEWCOMERS };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-say">{{ NEWCOMERS.hint }}</div>
      <div v-for="x in card.things" :key="x.id" class="ch-new" :data-thing="x.id">
        <div class="ch-new__top"><span class="ch-new__kind">{{ x.kind }}</span><EditText class="ch-new__name" :model-value="cell(x, 'name')" :label="NEWCOMERS.name" :busy="busy" @update:model-value="set(x, { name: $event })" /></div>
        <div v-if="!x.named" class="ch-say">{{ NEWCOMERS.nameless }}</div>
        <div class="ch-fld"><span class="ch-fld__k">{{ NEWCOMERS.intro }}</span><EditText :model-value="cell(x, 'intro')" :label="NEWCOMERS.intro" :busy="busy" @update:model-value="set(x, { intro: $event })" />
          <template v-if="x.from"><span class="ch-fld__k">{{ NEWCOMERS.from }}</span><span class="ch-new__from">{{ x.from }}</span></template>
          <template v-if="isPerson(x)">
            <span class="ch-fld__k ch-fld__k--seg">{{ NEWCOMERS.tier }}</span><div><Segmented :model-value="cell(x, 'tier')" :options="NEWCOMERS.tiers" :label="NEWCOMERS.tier" small @update:model-value="set(x, { tier: $event })" /></div>
            <span class="ch-fld__k ch-fld__k--seg">{{ NEWCOMERS.home }}</span><div><SelectMenu :model-value="home(x)" :options="homes(x)" :label="NEWCOMERS.home" :disabled="busy" @update:model-value="setHome(x, $event)" /><div v-if="home(x) === NEW" class="ch-say">{{ NEWCOMERS.together }}</div></div>
            <span class="ch-fld__k">{{ NEWCOMERS.stance }}</span><EditText :model-value="cell(x, 'stance')" :label="NEWCOMERS.stance" :hint="NEWCOMERS.canBlank" :busy="busy" @update:model-value="set(x, { stance: $event })" />
          </template></div>
        <div v-if="x.clash" class="ch-new__clash">{{ NEWCOMERS.clash(x.clash) }}</div>
        <Segmented :model-value="mine(x).do" :options="NEWCOMERS.ways" :label="NEWCOMERS.way(cell(x, 'name'))" small @update:model-value="set(x, { do: $event })" />
      </div>
    </div>
    <div class="ch-acts"><span class="ui-sp"></span><span class="ch-need">{{ blank ? NEWCOMERS.needName : chosen.length < card.things.length ? NEWCOMERS.rest(card.things.length - chosen.length) : '' }}</span>
      <button v-if="!card.parked" type="button" class="ui-b2" :title="NEWCOMERS.laterTip" :disabled="busy" @click="$emit('answer', { key: 'no' })">{{ card.no }}</button>
      <button type="button" class="ui-b1" :disabled="busy || blank" @click="yes">{{ busy ? COMMON.busy : card.yes }}</button></div>`,
};
