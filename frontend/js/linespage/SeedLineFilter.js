import { computed, nextTick, ref } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import { Glyph, Popover, SearchBox } from "../ui/index.js";
import { SEED } from "./labels.js";
import { lineVars } from "./lineVars.js";
import { NO_LINE, linesBySeeds } from "./model.js";

// 按故事线筛伏笔的下拉：能搜，每条线带伏笔条数，多的在前。modelValue：null 全部、NO_LINE 无故事线、线的 id。
export default {
  components: { Glyph, Popover, SearchBox },
  props: { modelValue: { type: String, default: null }, lines: { type: Array, required: true }, seeds: { type: Array, required: true } },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const open = ref(false);
    const query = ref("");
    const list = ref(null);
    const sorted = computed(() => linesBySeeds(props.lines, props.seeds));
    const found = computed(() => sorted.value.lines.filter((l) => l.name.includes(query.value.trim())));
    const current = computed(() => props.lines.find((l) => l.id === props.modelValue) || null);
    const label = computed(() => current.value?.name || (props.modelValue === NO_LINE ? LINE.none : SEED.line));
    const pick = (id) => {
      open.value = false;
      emit("update:modelValue", id);
    };
    const toggle = async () => {
      open.value = !open.value;
      query.value = "";
      await nextTick();
      if (open.value) list.value?.parentElement.querySelector("input")?.focus();
    };
    return { open, query, list, sorted, found, current, label, pick, toggle, lineVars, COMMON, LINE, NO_LINE, SEED };
  },
  template: `
    <span class="lp-linefilter">
      <Popover :open="open" :width="300" :label="SEED.line" @close="open = false">
        <template #trigger><button type="button" class="lp-linebtn" :class="{ 'lp-linebtn--on': modelValue }" :style="current ? lineVars(current) : null" :aria-expanded="open"
                                   :title="SEED.byLine" @click="toggle"><i class="lp-half lp-half--s"></i><span class="ui-one">{{ label }}</span><Glyph name="down" /></button></template>
        <SearchBox v-model="query" class="lp-linesearch" :label="LINE.search" small />
        <div ref="list" class="lp-linelist" data-scroll="list">
          <template v-if="!query.trim()">
            <button type="button" class="ui-row" :class="{ 'ui-row--on': modelValue === null }" @click="pick(null)"><i class="lp-half lp-half--s lp-half--no"></i>
              <span class="ui-one ui-sp">{{ SEED.allLines }}</span><span class="ui-pm">{{ SEED.count(seeds.length) }}</span></button>
            <button type="button" class="ui-row" :class="{ 'ui-row--on': modelValue === NO_LINE }" @click="pick(NO_LINE)"><i class="lp-half lp-half--s"></i><span class="ui-one ui-sp">{{ LINE.none }}</span>
              <span class="ui-pm">{{ SEED.count(sorted.none) }}</span></button>
          </template>
          <button v-for="l in found" :key="l.id" type="button" class="ui-row" :class="{ 'ui-row--on': modelValue === l.id }" :style="lineVars(l)" @click="pick(l.id)"><i class="lp-half lp-half--s"></i>
            <span class="ui-one ui-sp">{{ l.name }}</span><span class="ui-pm">{{ SEED.count(l.seeds) }}</span></button>
          <span v-if="!found.length" class="lp-foot__none">{{ COMMON.noMatch }}</span>
        </div>
      </Popover>
      <button v-if="modelValue" type="button" class="ui-icon ui-icon--s" :aria-label="SEED.clearLine" :title="SEED.clearLine" @click="pick(null)"><Glyph name="close" :size="12" /></button>
    </span>`,
};
