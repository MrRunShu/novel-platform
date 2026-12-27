import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON, REFS } from "../labels/base.js";
import { useDismiss } from "./dismiss.js";
import { scaleOf } from "./zoom.js";

const WIDTH = 300;
const EDGE = 8;

/**
 * 从书里已有的东西里挑引用：分组、限高、能搜，点一下加上，再点一下去掉。
 *   groups  [{ name, items: [{ ref, name, note }] }]，还没读出来是 null；chosen 是挑上的引用
 *   anchor  贴着哪个按钮开。外面那张卡自己会滚、会裁，所以浮在最近的 [data-pop-host] 上
 */
export default {
  props: { anchor: { type: Object, required: true }, groups: { type: Array, default: null }, chosen: { type: Array, required: true } },
  emits: ["toggle", "close"],
  setup(props, { emit }) {
    const host = props.anchor.closest("[data-pop-host]");
    const box = ref(null);
    const input = ref(null);
    const query = ref("");
    const at = reactive({ left: 0, top: 0 });
    // 点按钮自己不算点外面：由按钮去关
    useDismiss({ get value() { return { contains: (x) => box.value?.contains(x) || props.anchor.contains(x) }; } }, () => true, () => emit("close"));

    const found = computed(() => {
      const q = query.value.trim();
      return (props.groups || []).map((g) => ({ ...g, items: g.items.filter((x) => x.name.includes(q)) })).filter((g) => g.items.length);
    });
    function place() {
      const k = scaleOf(host);
      const outer = host.getBoundingClientRect();
      const own = props.anchor.getBoundingClientRect();
      const height = box.value.offsetHeight;
      const below = (own.bottom - outer.top) / k + 4;
      const room = Math.min(host.offsetHeight, (window.innerHeight - outer.top) / k) - EDGE;
      at.left = Math.max(EDGE, Math.min(host.offsetWidth - WIDTH - EDGE, (own.left - outer.left) / k));
      at.top = below + height <= room ? below : Math.max(EDGE, (own.top - outer.top) / k - height - 4);
    }
    const onScroll = (e) => !box.value?.contains(e.target) && place(); // 按钮跟着卡滚，小窗跟着它
    onMounted(() => {
      place();
      input.value.focus({ preventScroll: true });
      host.addEventListener("scroll", onScroll, true);
    });
    onBeforeUnmount(() => host.removeEventListener("scroll", onScroll, true));
    watch(() => [props.groups, props.chosen.length], () => nextTick(place));
    const pickFirst = (e) => !e.isComposing && found.value[0] && emit("toggle", found.value[0].items[0]);
    return { host, box, input, query, at, found, pickFirst, WIDTH, COMMON, REFS };
  },
  template: `
    <Teleport :to="host">
      <div ref="box" class="ui-refs" role="dialog" :aria-label="REFS.title" :style="{ left: at.left + 'px', top: at.top + 'px', width: WIDTH + 'px' }">
        <input ref="input" v-model="query" type="text" class="ui-in ui-in--s" :placeholder="REFS.search" :aria-label="REFS.search" @keydown.enter.prevent="pickFirst">
        <div class="ui-refs__list" role="listbox" aria-multiselectable="true" data-scroll="list">
          <template v-for="g in found" :key="g.name">
            <div class="ui-refs__head">{{ g.name }}</div>
            <button v-for="x in g.items" :key="x.ref" type="button" role="option" class="ui-refs__item" :aria-selected="chosen.includes(x.ref)" :title="x.name" @click="$emit('toggle', x)">
              <span class="ui-one">{{ x.name }}</span><small v-if="x.note">{{ x.note }}</small><b v-if="chosen.includes(x.ref)" aria-hidden="true">✓</b></button>
          </template>
          <div v-if="!groups" class="ui-refs__none" role="status">{{ COMMON.loading }}</div>
          <div v-else-if="!found.length" class="ui-refs__none">{{ query.trim() ? REFS.none(query.trim()) : REFS.empty }}</div>
        </div>
      </div>
    </Teleport>`,
};
