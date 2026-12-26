import { computed, nextTick, ref, watch } from "vue";
import Glyph from "./Glyph.js";
import { useDismiss } from "./dismiss.js";
import { roomAround } from "./room.js";

let instances = 0;
const MIN_ROOM = 120;

// 自己画的下拉：下面放不下就往上开。键盘：上下键移动，回车选，Esc 收起。
// options：[{ value, label, note, group }]，note 是右边的灰色小字；group 相同的要挨着，前面写一次组名。
// text：按钮上写的字，不给就写选中那一项的。icon 插槽（收到 option）画在按钮和组名前面。
// look：""（带框）｜quiet（平时不画框，用在一排设置里）｜own（已经单独指定过：浅绿底）。
export default {
  components: { Glyph },
  props: {
    options: { type: Array, required: true },
    modelValue: { default: null },
    label: { type: String, required: true },
    placeholder: { type: String, default: "" },
    text: { type: String, default: "" },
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
    const shown = computed(() => props.text || (current.value ? current.value.label : props.placeholder));
    const close = () => (open.value = false);
    const uid = "ui-sel-" + ++instances;
    // 用键盘挪到的那一项要滚到看得见
    watch(active, async () => {
      await nextTick();
      list.value?.querySelector(".ui-sel__opt--active")?.scrollIntoView({ block: "nearest" });
    });
    useDismiss(root, () => open.value, close);

    // 下面放得下就往下开；放不下而上面更宽敞就往上开。两边都不够高时把单子压矮，让它自己滚
    async function toggle() {
      if (open.value) return close();
      up.value = false;
      room.value = 0;
      active.value = props.options.findIndex((o) => o.value === props.modelValue);
      open.value = true;
      await nextTick();
      const { above, below } = roomAround(root.value);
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
    return { root, list, open, up, room, active, current, shown, uid, toggle, pick, onKey };
  },
  template: `
    <span ref="root" class="ui-sel" :class="look ? 'ui-sel--' + look : ''" @keydown="onKey">
      <button type="button" class="ui-sel__btn" :class="{ 'ui-sel__btn--open': open }" :disabled="disabled" aria-haspopup="listbox"
              :aria-expanded="open" :aria-label="label" :aria-activedescendant="open && active >= 0 ? uid + '-' + active : null" @click="toggle">
        <slot v-if="current" name="icon" :option="current" /><span class="ui-one" :title="shown">{{ shown }}</span><Glyph name="down" class="ui-sel__chev" />
      </button>
      <div v-if="open" ref="list" class="ui-sel__list" :class="{ 'ui-sel__list--up': up, 'ui-sel__list--right': alignRight }" role="listbox" :aria-label="label"
           :style="room ? { maxHeight: Math.min(340, room) + 'px' } : null" data-scroll="list">
        <template v-for="(o, i) in options" :key="o.value">
          <div v-if="o.group && o.group !== options[i - 1]?.group" class="ui-sel__group" role="presentation"><slot name="icon" :option="o" />{{ o.group }}</div>
          <button :id="uid + '-' + i" type="button" role="option" tabindex="-1" class="ui-sel__opt"
                  :class="{ 'ui-sel__opt--in': o.group, 'ui-sel__opt--on': o.value === modelValue, 'ui-sel__opt--active': i === active }" :aria-selected="o.value === modelValue"
                  @click="pick(o)"><span class="ui-one" :title="o.label">{{ o.label }}</span><span v-if="o.note" class="ui-sel__note">{{ o.note }}</span>
            <span class="ui-sel__tick" aria-hidden="true">{{ o.value === modelValue ? '✓' : '' }}</span></button>
        </template>
      </div>
    </span>`,
};
