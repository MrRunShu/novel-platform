import { nextTick, ref } from "vue";
import { SKILLS } from "../labels/skills.js";
import { Glyph, roomAround, useDismiss } from "../ui/index.js";

const NAME_MAX = 20; // 分类的名字，和后端一样
const TALLEST = 392;

// 一个 Skill 归哪一类：挑一个，或写个名字新建
export default {
  components: { Glyph },
  props: { options: { type: Array, required: true }, modelValue: { type: String, required: true }, busy: Boolean },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const root = ref(null);
    const button = ref(null);
    const open = ref(false);
    const tall = ref(TALLEST);
    const made = ref("");
    useDismiss(root, () => open.value, close);
    function close() {
      open.value = false;
      button.value?.focus();
    }
    async function toggle() {
      if (open.value) return close();
      made.value = "";
      tall.value = Math.min(TALLEST, roomAround(root.value).below);
      open.value = true;
      await nextTick();
      root.value.querySelector(".sk-menu__opt--on")?.scrollIntoView({ block: "nearest" });
    }
    function pick(category) {
      close();
      if (category !== props.modelValue) emit("update:modelValue", category);
    }
    // 输入法选字的回车不算
    function onEnter(e) {
      if (e.isComposing || e.keyCode === 229 || !made.value.trim()) return;
      e.preventDefault(); // 不然这一下回车会落到刚拿到焦点的按钮上，菜单又开了
      pick(made.value.trim());
    }
    return { root, button, open, tall, made, toggle, pick, onEnter, NAME_MAX, SKILLS };
  },
  template: `
    <div ref="root" class="sk-pick">
      <button ref="button" type="button" class="sk-pick__btn" :class="{ 'sk-pick__btn--open': open, 'sk-pick__btn--none': modelValue === SKILLS.noCategory }" :disabled="busy" aria-haspopup="listbox" :aria-expanded="open" :aria-label="SKILLS.category" @click="toggle">
        <span class="ui-one">{{ modelValue }}</span><Glyph name="down" /></button>
      <div v-if="open" class="sk-menu sk-menu--pick" :style="{ maxHeight: tall + 'px' }">
        <div class="sk-menu__list" role="listbox" :aria-label="SKILLS.category" data-scroll="list">
          <button v-for="c in options" :key="c" type="button" role="option" class="sk-menu__opt" :class="{ 'sk-menu__opt--on': c === modelValue }" :aria-selected="c === modelValue" @click="pick(c)"><span class="ui-one" :title="c">{{ c }}</span><em v-if="c === modelValue" aria-hidden="true">✓</em></button></div>
        <div class="sk-menu__new"><input v-model="made" type="text" :maxlength="NAME_MAX" :placeholder="SKILLS.newCategory" :aria-label="SKILLS.newCategory" @keydown.enter="onEnter">
          <button type="button" class="ui-lk ui-lk--s" :disabled="!made.trim()" @click="pick(made.trim())">{{ SKILLS.make }}</button></div>
      </div>
    </div>`,
};
