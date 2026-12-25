import { computed, ref } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import LineChip from "./LineChip.js";

const PAGE = 8; // 一次最多列几条；多于这么多先给搜索

// 选一条故事线：多于 8 条先搜，一次列 8 条。allowNone 多一项「无故事线」；allowNew 末尾能当场新建（线名、介绍都必填，颜色由程序配）。
// 线的那几行在一个能滚的小列表里（外面可以限高），「无故事线」「新建」两项在列表外面，一直看得见。
// 只列和挑，不知道挑来干什么（归入、移到、交汇……都用它）。
export default {
  components: { LineChip },
  props: {
    lines: { type: Array, required: true }, // [{ id, name, color, intro }]
    exclude: { type: Array, default: () => [] }, // 不列出来的线的 id
    allowNone: Boolean,
    allowNew: Boolean,
    busy: Boolean, // 外面正在办刚挑的那件事
  },
  emits: ["pick", "create"],
  setup(props, { emit }) {
    const query = ref("");
    const creating = ref(false);
    const name = ref("");
    const intro = ref("");
    const pool = computed(() => props.lines.filter((l) => !props.exclude.includes(l.id)));
    const words = computed(() => query.value.trim().split(/\s+/).filter(Boolean));
    const found = computed(() => pool.value.filter((l) => words.value.every((w) => (l.name + " " + (l.intro || "")).includes(w))));
    const missing = computed(() => COMMON.missing(!name.value.trim() && LINE.name, !intro.value.trim() && LINE.intro));
    const create = () => {
      if (missing.value || props.busy) return;
      emit("create", { name: name.value.trim(), intro: intro.value.trim() });
    };
    return { query, creating, name, intro, pool, found, missing, create, PAGE, LINE, COMMON };
  },
  template: `
    <div v-if="creating" class="ui-linepick ui-linepick--form">
      <input v-model="name" class="ui-in ui-in--s" type="text" :aria-label="LINE.name" :placeholder="LINE.name" maxlength="20" @keydown.enter="!$event.isComposing && create()">
      <input v-model="intro" class="ui-in ui-in--s" type="text" :aria-label="LINE.intro" :placeholder="LINE.intro" @keydown.enter="!$event.isComposing && create()">
      <div class="ui-linepick__acts">
        <button type="button" class="ui-b1 ui-b1--s" :disabled="busy || !!missing" @click="create">{{ COMMON.create }}</button>
        <button type="button" class="ui-b2 ui-b2--s" @click="creating = false">{{ COMMON.cancel }}</button>
        <span class="ui-linepick__note">{{ missing }}</span>
      </div>
      <span class="ui-linepick__note">{{ LINE.introHint }}</span>
    </div>
    <div v-else class="ui-linepick">
      <input v-if="pool.length > PAGE" v-model="query" class="ui-in ui-in--s" type="search" :aria-label="LINE.search" :placeholder="LINE.search">
      <div class="ui-linepick__list" data-scroll="list">
        <button v-for="l in found.slice(0, PAGE)" :key="l.id" type="button" class="ui-linepick__item" :disabled="busy" @click="$emit('pick', l.id)"><LineChip :line="l" look="bar" /></button>
        <span v-if="found.length > PAGE" class="ui-linepick__note">{{ COMMON.more(found.length - PAGE) }}</span>
        <span v-if="!found.length && pool.length" class="ui-linepick__note">{{ COMMON.noMatch }}</span>
      </div>
      <button v-if="allowNone" type="button" class="ui-linepick__item" :disabled="busy" @click="$emit('pick', null)"><LineChip look="bar" /></button>
      <button v-if="allowNew" type="button" class="ui-linepick__item ui-linepick__item--new" @click="creating = true">{{ LINE.create }}</button>
    </div>`,
};
