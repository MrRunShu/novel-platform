import { computed, ref } from "vue";
import { useDismiss } from "../ui/dismiss.js";
import { DIVIDER } from "../labels/route.js";
import { localPoint } from "../ui/zoom.js";
import { cutRange, cutX, nearestCut } from "./layout.js";

const CLICK_SLOP = 4; // 鼠标动不到这么多算点击

// 两张阶段卡之间的分界线把手。按住左右拖，只吸附到两步之间；松手才把新位置交出去。
// 拖的过程只改这里自己的一个下标，不动整张图，所以几百步也不卡。
// 点一下（没拖动）：弹出小框，可以和前一张合并。键盘：左右键挪一步，回车确定，Esc 取消。
export default {
  props: {
    layout: { type: Object, required: true },
    divider: { type: Object, required: true }, // layout.dividers 里的一项
    names: { type: Object, required: true }, // { left, right }：两边阶段卡的号和名字
    numbers: { type: Array, required: true }, // 每一步显示成第几步
    flip: Boolean, // 靠近窗口右边：说明文字和小框放到左边
  },
  emits: ["move", "merge"],
  setup(props, { emit }) {
    const cut = ref(null); // 拖到哪一步前面（下标）；不在拖时是 null
    const menu = ref(false);
    const root = ref(null);
    useDismiss(root, () => menu.value, () => (menu.value = false));
    let start = null;
    let dragged = false;
    const range = computed(() => cutRange(props.layout, props.divider));
    const preview = computed(() => {
      if (cut.value == null) return null;
      const at = cut.value; // 分界落在下标 at 这一步前面
      const [first, last] = range.value; // first - 1 是左边那张卡第一步的下标，last 是右边那张卡最后一步的下标
      const no = props.numbers;
      return {
        x: cutX(props.layout.nodes[at]),
        title: DIVIDER.between(no[at - 1], no[at]),
        sub: DIVIDER.split(props.names.left, DIVIDER.steps(no[first - 1], no[at - 1]), props.names.right, DIVIDER.steps(no[at], no[last])),
      };
    });
    function commit() {
      const at = cut.value;
      cut.value = null;
      if (at != null && at !== props.divider.beforeIndex) {
        emit("move", { stageId: props.divider.stageId, from: props.divider.beforeStep, beforeStepId: props.layout.nodes[at].id });
      }
    }
    function onDown(e) {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      start = { x: e.clientX };
      dragged = false;
    }
    function onMove(e) {
      if (!start) return;
      if (!dragged && Math.abs(e.clientX - start.x) < CLICK_SLOP) return;
      dragged = true;
      menu.value = false;
      const track = e.currentTarget.closest(".rt-track");
      cut.value = nearestCut(props.layout, range.value[0], range.value[1], localPoint(track, e).x);
    }
    function onUp() {
      if (!start) return;
      start = null;
      if (dragged) commit();
      else menu.value = !menu.value;
    }
    function onKey(e) {
      const [first, last] = range.value;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        menu.value = false;
        const now = cut.value ?? props.divider.beforeIndex;
        cut.value = Math.max(first, Math.min(last, now + (e.key === "ArrowLeft" ? -1 : 1)));
      } else if (e.key === "Enter" && cut.value != null) {
        e.preventDefault();
        commit();
      } else if (e.key === "Escape" && cut.value != null) {
        e.preventDefault(); // 只取消这次挪动，别把外面的窗口一起关了
        cut.value = null;
      }
    }
    const merge = () => {
      menu.value = false;
      emit("merge", { stageId: props.divider.stageId });
    };
    return { root, cut, menu, preview, onDown, onMove, onUp, onKey, merge, DIVIDER };
  },
  template: `
    <div ref="root" class="rt-div" :class="{ 'rt-div--drag': cut != null }" :style="{ left: divider.x + 'px' }">
      <button type="button" class="rt-div__handle" :title="DIVIDER.handle" :aria-label="DIVIDER.handle" :aria-expanded="menu"
              @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointercancel="cut = null" @keydown="onKey" @blur="cut = null"><i></i><i></i></button>
      <div v-if="menu" class="rt-div__menu" :class="{ 'rt-div__menu--left': flip }" role="dialog" :aria-label="DIVIDER.merge">
        <span>{{ DIVIDER.mergeNote(names.left, names.right) }}</span>
        <button type="button" class="ui-b2 ui-b2--s" @click="merge">{{ DIVIDER.merge }}</button>
      </div>
    </div>
    <div v-if="preview" class="rt-cut" :style="{ left: preview.x + 'px' }">
      <div class="rt-cut__label" :class="{ 'rt-cut__label--left': flip }"><b>{{ preview.title }}</b><span>{{ preview.sub }}</span></div>
    </div>`,
};
