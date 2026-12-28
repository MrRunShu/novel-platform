import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { Glyph, useDismiss } from "../ui/index.js";

// 清单上面一行分类，点一个只看那一类；空是全部。只有一种时不画。一行排不下的，从后往前收进「更多」。
export default {
  components: { Glyph },
  props: { categories: { type: Array, required: true }, modelValue: { type: String, required: true } },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const root = ref(null);
    const row = ref(null);
    const open = ref(false);
    const fits = ref(Infinity); // 露得出几个
    const shown = computed(() => props.categories.slice(0, fits.value));
    const rest = computed(() => props.categories.slice(fits.value));
    const hidden = computed(() => rest.value.includes(props.modelValue)); // 选中的收在「更多」里：按钮上写它的名字
    useDismiss(root, () => open.value, () => (open.value = false));

    const over = () => row.value && row.value.scrollWidth > row.value.clientWidth + 1;
    async function fit() {
      fits.value = Infinity;
      await nextTick();
      if (over()) fits.value = props.categories.length - 1;
      await nextTick();
      while (over() && fits.value > 0) {
        fits.value--;
        await nextTick();
      }
    }
    watch(() => [props.categories.join(), props.modelValue], fit);
    const sizes = new ResizeObserver(fit); // 字体晚到、窗口变窄
    onMounted(() => root.value && sizes.observe(root.value));
    onBeforeUnmount(() => sizes.disconnect());
    function pick(category) {
      open.value = false;
      emit("update:modelValue", category);
    }
    return { root, row, open, shown, rest, hidden, pick, COMMON, SKILLS };
  },
  template: `
    <div v-if="categories.length > 1" ref="root" class="sk-cats">
      <div ref="row" class="sk-cats__row" role="group" :aria-label="SKILLS.category">
        <button type="button" class="sk-cat" :class="{ 'sk-cat--on': !modelValue }" :aria-pressed="!modelValue" @click="pick('')">{{ COMMON.all }}</button>
        <button v-for="c in shown" :key="c" type="button" class="sk-cat" :class="{ 'sk-cat--on': c === modelValue }" :aria-pressed="c === modelValue" :title="c" @click="pick(c)">{{ c }}</button>
        <button v-if="rest.length" type="button" class="sk-cat sk-cat--more" :class="{ 'sk-cat--on': hidden }" aria-haspopup="menu" :aria-expanded="open" @click="open = !open"><span class="ui-one">{{ hidden ? modelValue : SKILLS.more }}</span><Glyph name="down" /></button></div>
      <div v-if="open && rest.length" class="sk-menu" role="menu"><div class="sk-menu__list" data-scroll="list">
        <button v-for="c in rest" :key="c" type="button" role="menuitem" class="sk-menu__opt" :class="{ 'sk-menu__opt--on': c === modelValue }" @click="pick(c)"><span class="ui-one" :title="c">{{ c }}</span><em v-if="c === modelValue" aria-hidden="true">✓</em></button></div></div>
    </div>`,
};
