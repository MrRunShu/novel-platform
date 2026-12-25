import { computed, nextTick, ref, watch } from "vue";
import Glyph from "./Glyph.js";
import { useDismiss } from "./dismiss.js";
import { scaleOf } from "./zoom.js";

let instances = 0;
const GAP = 12; // 单子离裁切边至少这么远
const MIN_ROOM = 120;

// 自己画的下拉：下面放不下就往上开。键盘：上下键移动，回车选，Esc 收起。
// options：[{ value, label, note }]，note 是右边的灰色小字。
// look：""（带框）｜quiet（平时不画框，用在一排设置里）｜own（已经单独指定过：浅绿底）。
export default {
  components: { Glyph },
  props: {
    options: { type: Array, required: true },
    modelValue: { default: null },
    label: { type: String, required: true },
    placeholder: { type: String, default: "" },
    disabled: Boolean,
    look: { type: String, default: "" },
    alignRight: Boolean,
  },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const root = ref(null);
    const list = ref(null);
    const open = ref(false);
    const up = ref(false);
    const room = ref(0); // 单子最多能有多高；0 = 还没量
    const active = ref(-1);
    const current = computed(() => props.options.find((o) => o.value === props.modelValue) || null);
    const close = () => (open.value = false);
    const uid = "ui-sel-" + ++instances;
    // 用键盘挪到的那一项要滚到看得见
    watch(active, async () => {
      await nextTick();
      list.value?.querySelector(".ui-sel__opt--active")?.scrollIntoView({ block: "nearest" });
    });
    useDismiss(root, () => open.value, close);

    // 能用的上下边界：窗口，或者外层会裁切的容器
    function clipBox() {
      let top = 0;
      let bottom = window.innerHeight;
      for (let el = root.value.parentElement; el && el !== document.body; el = el.parentElement) {
        if (!/(auto|scroll|hidden|clip)/.test(getComputedStyle(el).overflowY)) continue;
        const box = el.getBoundingClientRect();
        top = Math.max(top, box.top);
        bottom = Math.min(bottom, box.bottom);
      }
      return { top, bottom };
    }
    // 下面放得下就往下开；放不下而上面更宽敞就往上开。两边都不够高时把单子压矮，让它自己滚
    async function toggle() {
      if (open.value) return close();
      up.value = false;
      room.value = 0;
      active.value = props.options.findIndex((o) => o.value === props.modelValue);
      open.value = true;
      await nextTick();
      const k = scaleOf(root.value);
      const clip = clipBox();
      const at = root.value.getBoundingClientRect();
      const below = (clip.bottom - at.bottom) / k - GAP;
      const above = (at.top - clip.top) / k - GAP;
      up.value = list.value.offsetHeight > below && above > below;
      room.value = Math.max(MIN_ROOM, up.value ? above : below);
    }
    function pick(option) {
      close();
      if (option.value !== props.modelValue) emit("update:modelValue", option.value);
    }
    function onKey(e) {
      if (!open.value) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = props.options.length;
        active.value = (active.value + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      } else if (e.key === "Enter" && props.options[active.value]) {
        e.preventDefault();
        pick(props.options[active.value]);
      }
    }
    return { root, list, open, up, room, active, current, uid, toggle, pick, onKey };
  },
  template: `
    <span ref="root" class="ui-sel" :class="look ? 'ui-sel--' + look : ''" @keydown="onKey">
      <button type="button" class="ui-sel__btn" :class="{ 'ui-sel__btn--open': open }" :disabled="disabled" aria-haspopup="listbox"
              :aria-expanded="open" :aria-label="label" :aria-activedescendant="open && active >= 0 ? uid + '-' + active : null" @click="toggle">
        <span class="ui-one">{{ current ? current.label : placeholder }}</span><Glyph name="down" class="ui-sel__chev" />
      </button>
      <div v-if="open" ref="list" class="ui-sel__list" :class="{ 'ui-sel__list--up': up, 'ui-sel__list--right': alignRight }" role="listbox" :aria-label="label"
           :style="room ? { maxHeight: Math.min(340, room) + 'px' } : null" data-scroll="list">
        <button v-for="(o, i) in options" :id="uid + '-' + i" :key="o.value" type="button" role="option" tabindex="-1" class="ui-sel__opt"
                :class="{ 'ui-sel__opt--on': o.value === modelValue, 'ui-sel__opt--active': i === active }" :aria-selected="o.value === modelValue"
                @click="pick(o)"><span class="ui-one">{{ o.label }}</span><span v-if="o.note" class="ui-sel__note">{{ o.note }}</span>
          <span class="ui-sel__tick" aria-hidden="true">{{ o.value === modelValue ? '✓' : '' }}</span></button>
      </div>
    </span>`,
};
