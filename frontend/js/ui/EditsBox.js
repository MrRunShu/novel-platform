import { computed, nextTick, ref, shallowRef, watch } from "vue";
import { EDITS } from "../labels/base.js";
import { useDismiss } from "./dismiss.js";
import EditDots from "./EditDots.js";
import EditList from "./EditList.js";
import EditReceipt from "./EditReceipt.js";
import { roomAround } from "./room.js";
import { scaleOf } from "./zoom.js";

const LIST_MOST = 344;
const GAP = 6;
const TIP_MOST = 56;

// 顶框右段：左边改过几处、AI 读了没有；连着它的清单、回执、停在点上的小条。画在 NextBox 里。
// edits 见 book/useEdits.js；undo(id) 见 EditList。open(id) 从外面打开清单（卡和输入框上的小标记）。
export default {
  components: { EditDots, EditList, EditReceipt },
  props: { edits: { type: Object, required: true }, undo: { type: Function, required: true } },
  emits: ["go"],
  setup(props, { expose }) {
    const root = ref(null);
    const button = ref(null);
    const list = ref(null);
    const isOpen = ref(false);
    const hit = ref("");
    const busy = ref(false);
    const room = ref(LIST_MOST);
    const none = computed(() => !props.edits.total);

    function close() {
      if (list.value?.$el.contains(document.activeElement)) button.value.focus();
      isOpen.value = false;
    }
    async function open(id = "", byKey = false) {
      tip.value = null;
      hit.value = id;
      room.value = Math.min(LIST_MOST, roomAround(root.value).below - GAP);
      isOpen.value = true;
      await nextTick();
      if (byKey) list.value.$el.focus();
    }
    useDismiss(root, () => isOpen.value && !busy.value, close);
    function press(e) {
      const id = e.target.dataset?.dot || "";
      if (isOpen.value && !id) close();
      else open(id);
    }
    // 清单开着时又改了一处：不出回执，在清单里点出来
    watch(() => props.edits.news, ([id]) => isOpen.value && (hit.value = id));

    const mood = computed(() => {
      const { ready, total, unread, reading, items } = props.edits;
      if (!ready || !total) return "idle";
      if (unread) return reading ? "reading" : "unread";
      return items.some((x) => x.state === "read") ? "read" : "direct";
    });
    const lit = ref(false);
    let timer = 0;
    watch(() => props.edits.news, () => {
      lit.value = false;
      clearTimeout(timer);
      requestAnimationFrame(() => (lit.value = true));
      timer = setTimeout(() => (lit.value = false), 800);
    });

    // ---- 停在点上：那一处的字 ----
    const tip = shallowRef(null); // { x, item }
    const bubble = ref(null);
    async function hover(e) {
      const item = props.edits.items.find((x) => x.id === e.target.dataset?.dot);
      if (!item || isOpen.value) return (tip.value = null);
      const whole = root.value.offsetParent; // 小条贴着整个框摆，不只贴着右段
      const [dot, box] = [e.target, whole].map((el) => el.getBoundingClientRect());
      const k = scaleOf(whole);
      const middle = (dot.left + dot.width / 2 - box.left) / k;
      tip.value = { x: 0, item };
      await nextTick();
      if (!bubble.value) return;
      const width = bubble.value.offsetWidth;
      tip.value = { x: Math.max(0, Math.min(box.width / k - width, middle - width / 2)), item };
    }
    const short = (text) => (text.length > TIP_MOST ? `${text.slice(0, TIP_MOST - 1)}…` : text);

    expose({ open });
    return { root, button, list, isOpen, hit, busy, room, none, close, open, press, mood, lit, tip, bubble, hover, short, EDITS };
  },
  template: `
    <div ref="root" class="ui-eds" @focusout="tip = null">
      <button ref="button" type="button" class="ui-eds__seg" :class="['ui-eds__seg--' + mood, { 'ui-eds__seg--open': isOpen, 'ui-eds__seg--lit': lit }]" :disabled="none && !isOpen"
              :aria-expanded="isOpen" @click="press" @mouseover="hover" @mouseleave="tip = null">
        <span class="ui-eds__cap" :class="{ 'ui-eds__cap--long': edits.unread > 99, 'ui-eds__cap--two': edits.unread > 9 }">
          <template v-if="mood === 'reading'"><i class="ui-eds__ai">AI</i><span class="ui-eds__lead">{{ EDITS.reading }}</span><b :key="edits.unread">{{ EDITS.count(edits.unread) }}</b></template>
          <template v-else-if="mood === 'unread'"><span class="ui-eds__lead">{{ EDITS.name }}</span><b :key="edits.unread">{{ EDITS.count(edits.unread) }}</b><span><span class="ui-eds__opt">AI </span>{{ EDITS.unread }}</span></template>
          <template v-else-if="mood === 'read'"><span>{{ EDITS.name }}<span class="ui-eds__opt"> · AI</span> {{ EDITS.read }}</span></template>
          <template v-else-if="mood === 'direct'"><span>{{ EDITS.name }}</span><b>{{ EDITS.count(edits.total) }}</b></template>
          <span v-else>{{ EDITS.name }}</span></span>
        <span class="ui-eds__row"><EditDots v-if="edits.ready" :items="edits.items" :count="edits.total" :news="edits.news" />
          <span v-if="none" class="ui-eds__none" :title="edits.error || null">{{ edits.ready ? EDITS.idle : edits.error ? EDITS.failed : '' }}</span>
          <span v-else class="ui-eds__go"><span>{{ isOpen ? EDITS.fold : EDITS.list }}</span><i aria-hidden="true">▾</i></span></span>
      </button>
      <EditReceipt :edits="edits" :quiet="isOpen" @open="open($event)" />
      <Transition name="ui-edits"><EditList v-if="isOpen" ref="list" :style="{ maxHeight: room + 'px' }" :edits="edits" :hit="hit" :undo="undo" @look="hit = $event" @go="$emit('go', $event)" @busy="busy = $event" @close="close" /></Transition>
      <div v-if="tip" ref="bubble" class="ui-eds__tip" role="tooltip" :style="{ left: tip.x + 'px' }"><small>{{ EDITS.what(tip.item) }} · {{ EDITS.state[tip.item.state] }}</small><span class="ui-serif">{{ short(tip.item.text) }}</span></div>
    </div>`,
};
