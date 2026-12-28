import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { SKILLS } from "../labels/skills.js";
import { Glyph, roomAround, scaleOf, useDismiss } from "../ui/index.js";

const NAME_MAX = 20; // 分类的名字，和后端一样
const TALLEST = 392;
const GAP = 6; // 菜单离按钮
const EDGE = 12; // 离窗口边

// 一个 Skill 归哪一类：挑一个，或写个名字新建。chip 是清单每一行上的小按钮，name 是哪一个 Skill 的；
// sorting：AI 正在归类，这时他照样能自己挑。菜单按窗口定位：清单自己会滚，放在里面会被切掉。
export default {
  components: { Glyph },
  props: { options: { type: Array, required: true }, modelValue: { type: String, required: true }, busy: Boolean, chip: Boolean, name: { type: String, default: "" }, sorting: Boolean },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const root = ref(null);
    const button = ref(null);
    const open = ref(false);
    const at = ref({}); // 菜单摆在哪
    const made = ref("");
    useDismiss(root, () => open.value, close);
    function close() {
      open.value = false;
      button.value?.focus();
    }
    async function toggle() {
      if (open.value) return close();
      made.value = "";
      place();
      open.value = true;
      await nextTick();
      const now = root.value?.querySelector(".sk-menu__opt--on") || root.value?.querySelector(".sk-menu__opt");
      now?.scrollIntoView({ block: "nearest" });
      now?.focus({ preventScroll: true });
    }
    // 窗口里的数，写回样式前换成缩放前的。下面放不下、上面更宽敞就往上开
    function place() {
      const k = scaleOf(button.value);
      const own = button.value.getBoundingClientRect();
      const box = root.value.closest("dialog")?.getBoundingClientRect() || { top: 0, bottom: window.innerHeight };
      const [top, bottom] = [Math.max(0, box.top), Math.min(window.innerHeight, box.bottom)];
      const above = (own.top - top) / k - GAP - EDGE;
      const below = (bottom - own.bottom) / k - GAP - EDGE;
      const up = below < TALLEST && above > below;
      at.value = {
        right: `${(document.documentElement.clientWidth - own.right) / k}px`,
        ...(up ? { top: "auto", bottom: `${(window.innerHeight - own.top) / k + GAP}px` } : { top: `${own.bottom / k + GAP}px` }),
        maxHeight: `${Math.min(TALLEST, up ? above : below)}px`,
      };
    }
    // 清单滚了、窗口变了：跟着走；按钮滚出去看不见了就收起
    function follow(e) {
      if (e.type === "scroll" && root.value.contains(e.target)) return;
      const { above, below } = roomAround(root.value);
      if (Math.min(above, below) + root.value.offsetHeight < 0) open.value = false;
      else place();
    }
    const listen = (how) => ["scroll", "resize"].forEach((name) => window[how](name, follow, true));
    watch(open, (now) => listen(now ? "addEventListener" : "removeEventListener"));
    onBeforeUnmount(() => listen("removeEventListener"));
    const onLeave = (e) => e.relatedTarget && !root.value.contains(e.relatedTarget) && (open.value = false); // 用 Tab 走出去了
    function onArrow(e, d) {
      if (e.isComposing) return;
      const all = [...root.value.querySelectorAll(".sk-menu__opt, .sk-menu__new input")];
      const next = all[all.indexOf(e.target) + d];
      if (!next) return;
      e.preventDefault();
      next.focus();
    }
    function pick(category) {
      close();
      if (category === props.modelValue) return;
      picked = true;
      emit("update:modelValue", category);
    }
    // 存的那一下按钮按不了，焦点会丢：存好了还给它，用键盘的人接着往下走
    let picked = false;
    watch(() => props.busy, async (now) => {
      if (now || !picked) return;
      picked = false;
      await nextTick();
      if (document.activeElement === document.body) button.value?.focus({ preventScroll: true });
    });
    // 输入法选字的回车不算
    function onEnter(e) {
      if (e.isComposing || e.keyCode === 229 || !made.value.trim()) return;
      e.preventDefault(); // 不然这一下回车会落到刚拿到焦点的按钮上，菜单又开了
      pick(made.value.trim());
    }
    return { root, button, open, at, made, toggle, pick, onEnter, onLeave, onArrow, NAME_MAX, SKILLS };
  },
  template: `
    <div ref="root" class="sk-pick" :class="{ 'sk-pick--chip': chip }" @focusout="onLeave">
      <button ref="button" type="button" class="sk-pick__btn" :class="{ 'sk-pick__btn--open': open, 'sk-pick__btn--none': modelValue === SKILLS.noCategory }" :disabled="busy" aria-haspopup="listbox" :aria-expanded="open" :aria-label="chip ? SKILLS.categoryOf(name, modelValue) : SKILLS.category" :title="chip ? SKILLS.changeCategory(modelValue) : null" @click="toggle">
        <span class="ui-one">{{ sorting ? SKILLS.sorting : modelValue }}</span><Glyph name="down" /></button>
      <div v-if="open" class="sk-menu sk-menu--pick" :style="at" @keydown.down="onArrow($event, 1)" @keydown.up="onArrow($event, -1)">
        <div class="sk-menu__list" role="listbox" :aria-label="SKILLS.category" data-scroll="list">
          <button v-for="c in options" :key="c" type="button" role="option" class="sk-menu__opt" :class="{ 'sk-menu__opt--on': c === modelValue }" :aria-selected="c === modelValue" @click="pick(c)"><span class="ui-one" :title="c">{{ c }}</span><em v-if="c === modelValue" aria-hidden="true">✓</em></button></div>
        <div class="sk-menu__new"><input v-model="made" type="text" :maxlength="NAME_MAX" :placeholder="SKILLS.newCategory" :aria-label="SKILLS.newCategory" @keydown.enter="onEnter">
          <button type="button" class="ui-lk ui-lk--s" :disabled="!made.trim()" @click="pick(made.trim())">{{ SKILLS.make }}</button></div>
      </div>
    </div>`,
};
