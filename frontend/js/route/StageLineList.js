import { computed, ref } from "vue";
import { STAGE_ROUTE } from "../labels/stageRoute.js";
import { Popover } from "../ui/index.js";

// 「全部 N 条」：点开是带搜索的清单。停在哪条上，图上就亮哪条；点一条，图走到它第一次出现的地方。
export default {
  components: { Popover },
  directives: { focus: { mounted: (el) => el.focus({ preventScroll: true }) } },
  props: { lines: { type: Array, required: true }, count: { type: Function, required: true } }, // count(线 id) 是这张卡里写到几处
  emits: ["pick", "hover"],
  setup(props, { emit }) {
    const open = ref(false);
    const query = ref("");
    const found = computed(() => props.lines.filter((l) => l.name.includes(query.value.trim())));
    function toggle() {
      open.value = !open.value;
      query.value = "";
      emit("hover", "", null);
    }
    function pick(line) {
      if (!line) return;
      toggle();
      emit("pick", line.id);
    }
    return { open, query, found, toggle, pick, STAGE_ROUTE };
  },
  template: `
    <Popover :open="open" menu :width="240" :label="STAGE_ROUTE.searchLine" class="sr-lines" @close="toggle">
      <template #trigger><button type="button" class="sr-all" :aria-expanded="open" @click="toggle">{{ STAGE_ROUTE.allLines(lines.length) }}</button></template>
      <input v-model="query" v-focus class="sr-lines__q" :placeholder="STAGE_ROUTE.searchLine" :aria-label="STAGE_ROUTE.searchLine" @keydown.enter="$event.isComposing || pick(found[0])">
      <div class="sr-lines__list" data-scroll="list">
        <div v-if="found.length" class="sr-lines__n">{{ STAGE_ROUTE.linesFound(found.length, !!query.trim()) }}</div>
        <div v-else class="sr-lines__none">{{ STAGE_ROUTE.noLine(query.trim()) }}</div>
        <button v-for="l in found" :key="l.id" type="button" class="sr-lines__row" @click="pick(l)" @mousemove="$emit('hover', l.id, $event)" @mouseleave="$emit('hover', '', null)" @focus="$emit('hover', l.id, $event)" @blur="$emit('hover', '', null)">
          <i :style="{ background: l.color }"></i><span class="ui-one">{{ l.name }}</span><small>{{ STAGE_ROUTE.linePlaces(count(l.id)) }}</small></button>
      </div>
    </Popover>`,
};
