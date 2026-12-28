import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON, EDITS } from "../labels/base.js";
import Reason from "./Reason.js";
import { reasonOf } from "./useTask.js";

const PAGE = 40; // 一组先列这么多，点了再加
const EMPTY_MS = 1300; // 撤光了，说一声再收起
const GROUPS = ["unread", "read", "direct"];

// 改动的清单，浮在聊天上。hit 是点名要看的那一处；undo(id) 去撤，返回 Promise，没撤成抛错。
// busy 事件：正在撤（可能摆出了确认框），这时候点外面不能把清单收掉。
export default {
  components: { Reason },
  props: { edits: { type: Object, required: true }, hit: { type: String, default: "" }, undo: { type: Function, required: true } },
  emits: ["go", "busy", "close", "look"],
  setup(props, { emit }) {
    const box = ref(null);
    const most = reactive(Object.fromEntries(GROUPS.map((g) => [g, PAGE])));
    const asking = ref(""); // AI 读过的，先提醒
    const busy = ref("");
    const failed = ref(null); // { id, text }

    const kinds = computed(() => Object.entries(EDITS.kind).map(([kind, name]) => `${name} ${props.edits.items.filter((x) => x.kind === kind).length}`).join(" · "));
    const sum = computed(() => (props.edits.cut ? EDITS.cut(props.edits.total, props.edits.items.length) : kinds.value));
    const groups = computed(() => GROUPS.map((key) => {
      const all = props.edits.items.filter((x) => x.state === key);
      // 清单不全的时候，只有未读的知道一共几处
      const count = key === "unread" ? props.edits.unread : props.edits.cut ? 0 : all.length;
      return { key, all, title: count ? `${EDITS.state[key]} · ${EDITS.count(count)}` : EDITS.state[key], items: all.slice(0, most[key]) };
    }).filter((g) => g.all.length));

    async function toHit() {
      const group = groups.value.find((g) => g.all.some((x) => x.id === props.hit));
      if (!group) return;
      most[group.key] = Math.max(most[group.key], group.all.findIndex((x) => x.id === props.hit) + 10);
      await nextTick();
      box.value?.querySelector(`[data-edit="${CSS.escape(props.hit)}"]`).scrollIntoView({ block: "nearest" });
    }
    onMounted(toHit);
    watch(() => props.hit, toHit);

    async function take(x) {
      if (x.state === "read" && asking.value !== x.id) return (asking.value = x.id);
      failed.value = null;
      busy.value = x.id;
      emit("busy", true);
      try {
        await props.undo(x.id);
        asking.value = "";
      } catch (e) {
        failed.value = { id: x.id, text: reasonOf(e) };
      }
      busy.value = "";
      emit("busy", false);
    }
    function look(x) {
      emit("look", x.id);
      emit("go", x.ref);
    }
    let timer = 0;
    watch(() => props.edits.total, (n) => {
      clearTimeout(timer);
      if (!n) timer = setTimeout(() => emit("close"), EMPTY_MS);
    });
    onBeforeUnmount(() => clearTimeout(timer));
    return { box, sum, groups, most, PAGE, asking, busy, failed, take, look, COMMON, EDITS };
  },
  template: `
    <div class="ui-edits" role="region" :aria-label="EDITS.title" tabindex="-1">
      <div class="ui-edits__head"><b>{{ EDITS.title }}</b><span class="ui-one" :title="sum">{{ sum }}</span></div>
      <div class="ui-edits__legend"><span><i class="ui-dot ui-dot--add"></i>{{ EDITS.legend.solid }}</span><span><i class="ui-dot ui-dot--del"></i>{{ EDITS.legend.hollow }}</span>
        <span><i class="ui-dot ui-dot--add"></i><i class="ui-dot ui-dot--del"></i>{{ EDITS.legend.dark }}</span><span><i class="ui-dot ui-dot--add ui-dot--read"></i><i class="ui-dot ui-dot--del ui-dot--read"></i>{{ EDITS.legend.light }}</span></div>
      <div ref="box" class="ui-edits__list" data-scroll>
        <section v-for="g in groups" :key="g.key"><h5>{{ g.title }}</h5>
          <TransitionGroup name="ui-place">
          <article v-for="x in g.items" :key="x.id" class="ui-place" :class="['ui-place--' + x.kind, { 'ui-place--hit': x.id === hit }]" :data-edit="x.id">
            <i class="ui-dot" :class="['ui-dot--' + x.kind, 'ui-dot--' + x.state]" aria-hidden="true"></i>
            <span class="ui-place__text ui-serif" :title="x.text">{{ x.text }}</span>
            <span class="ui-place__acts"><button v-if="x.ref" type="button" class="ui-pill" :title="EDITS.lookTip" @click="look(x)">{{ EDITS.look }}</button>
              <button type="button" class="ui-pill ui-pill--away" :disabled="!!busy" @click="take(x)">{{ busy === x.id ? COMMON.busy : EDITS.undo[x.kind] }}</button></span>
            <small class="ui-one" :title="x.where">{{ EDITS.what(x) }}{{ x.where && ' · ' + x.where }}</small>
            <p v-if="x.kind === 'edit' && x.before" class="ui-place__before" :title="x.before">{{ EDITS.before(x.before) }}</p>
            <div v-if="asking === x.id" class="ui-place__ask"><span>{{ EDITS.written }}</span>
              <button type="button" class="ui-pill ui-pill--away" :disabled="!!busy" @click="take(x)">{{ EDITS.still(EDITS.undo[x.kind]) }}</button><button type="button" class="ui-pill" :disabled="!!busy" @click="asking = ''">{{ COMMON.cancel }}</button></div>
            <p v-if="failed?.id === x.id" class="ui-place__fail" role="alert"><Reason :text="failed.text" /></p>
          </article></TransitionGroup>
          <div v-if="g.all.length > g.items.length" class="ui-edits__more"><button type="button" class="ui-pill" @click="most[g.key] += PAGE">{{ EDITS.more(Math.min(PAGE, g.all.length - g.items.length)) }}</button></div></section>
        <p v-if="!groups.length" class="ui-edits__none">{{ EDITS.none }}</p>
      </div>
    </div>`,
};
