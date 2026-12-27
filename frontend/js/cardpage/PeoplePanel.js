import { computed, ref } from "vue";
import { Segmented, StateBlock, useTask } from "../ui/index.js";
import { CHAPTERS, PEOPLE } from "./labels.js";
import { castOf, seedsOf } from "./model.js";

const FIND_OVER = 5; // 人多到这个数才出「找人」

// 「人物与伏笔」页签：左边这张卡里埋下的伏笔，第几章埋的、收了没有；右边出场过的人，档位、最近在第几章。
// 点人名，图上圈出他出场的章；点第几章，图走到那一章。档位和世界观页是同一个，改了走 perform。
export default {
  components: { Segmented, StateBlock },
  props: {
    chapters: { type: Array, required: true }, // route/stageStory.js 的 storyOf 里那些章
    world: { type: Object, default: null }, // 世界观那一份，还没读出来是 null
    seeds: { type: Array, default: null }, // 线库里全书的伏笔，还没读出来是 null
    error: { type: String, default: "" }, // 这两份没读出来的原因
    perform: { type: Function, required: true },
  },
  emits: ["person", "chapter", "retry"],
  setup(props) {
    const query = ref("");
    const { busy, error: failed, run } = useTask();
    const cast = computed(() => castOf(props.chapters, props.world));
    const shown = computed(() => {
      const q = query.value.trim();
      return q ? cast.value.filter((p) => p.name.includes(q) || p.one.includes(q)) : cast.value;
    });
    const seeds = computed(() => seedsOf(props.chapters, props.seeds || []));
    const open = computed(() => seeds.value.filter((s) => !s.closed).length);
    const setTier = (p, tier) => run(() => props.perform({ type: "set-tier", personId: p.id, tier }), p.id);
    return { query, busy, failed, cast, shown, seeds, open, setTier, FIND_OVER, CHAPTERS, PEOPLE };
  },
  template: `
    <StateBlock v-if="error" class="cp-pf__state" kind="error" :text="error" @retry="$emit('retry')" />
    <StateBlock v-else-if="!world || !seeds" class="cp-pf__state" kind="loading" />
    <div v-else class="cp-pf">
      <section class="cp-pf__col" data-scroll="list" :aria-label="PEOPLE.seeds">
        <header class="cp-pf__head"><b>{{ PEOPLE.seeds }}</b><span class="cp-sub">{{ PEOPLE.seedCount(seeds.length, open) }}</span></header>
        <div v-if="!seeds.length" class="cp-empty cp-empty--s"><b>{{ PEOPLE.noSeeds }}</b><span>{{ PEOPLE.noSeedsText }}</span></div>
        <div v-for="s in seeds" :key="s.id" class="cp-seed" :class="{ 'cp-seed--closed': s.closed }" :data-seed="s.id"><i aria-hidden="true"></i><div class="cp-pf__info">
          <div class="cp-seed__text ui-serif" :title="s.text">{{ s.text }}</div>
          <div class="cp-pf__sub"><button type="button" class="cp-lk" @click="$emit('chapter', s.chapterId)">{{ CHAPTERS.range(s.no, s.no) }}</button>{{ PEOPLE.planted }} · <template v-if="s.closed">{{ PEOPLE.closed(s.closedNo) }}</template><b v-else>{{ PEOPLE.open }}</b></div></div></div>
      </section>
      <section class="cp-pf__col" data-scroll="list" :aria-label="PEOPLE.people">
        <header class="cp-pf__head"><b>{{ PEOPLE.people }}</b><span v-if="cast.length" class="cp-sub">{{ PEOPLE.count(cast.length) }}</span><span class="ui-sp"></span>
          <input v-if="cast.length > FIND_OVER" v-model="query" type="text" class="cp-find" :placeholder="PEOPLE.find" :aria-label="PEOPLE.find"></header>
        <div v-if="!cast.length" class="cp-empty cp-empty--s"><b>{{ PEOPLE.noPeople }}</b><span>{{ PEOPLE.noPeopleText }}</span></div>
        <div v-else-if="!shown.length" class="cp-empty cp-empty--s"><b>{{ PEOPLE.notFound(query.trim()) }}</b></div>
        <span v-if="failed" class="fm-warn cp-pf__error" role="alert">{{ failed }}</span>
        <div v-for="p in shown" :key="p.ref" class="cp-who" :data-person="p.ref">
          <button type="button" class="cp-who__name ui-serif ui-one" :title="PEOPLE.onMap(p.name)" @click="$emit('person', { ref: p.ref, name: p.name })">{{ p.name }}</button>
          <div class="cp-pf__info"><div class="cp-who__one ui-serif ui-one" :title="p.one">{{ p.known ? p.one : PEOPLE.gone }}</div><div class="cp-pf__sub">{{ PEOPLE.times(p.times, p.last) }}</div></div>
          <span v-if="p.tier === 'lead'" class="cp-lead">{{ PEOPLE.lead }}</span>
          <Segmented v-else-if="p.known" class="cp-tiers" :model-value="p.tier" :options="PEOPLE.tiers.map((t) => ({ ...t, disabled: !!busy }))" :label="PEOPLE.tierOf(p.name)" @update:model-value="setTier(p, $event)" /></div>
      </section>
    </div>`,
};
