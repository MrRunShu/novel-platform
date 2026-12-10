import { computed, ref } from "vue";
import { errorText } from "../../api.js";
import { LINES } from "../../labels.js";

const PLANT_MAX = 500; // 和后端一致：伏笔「埋了什么」最长 plan.TEXT_MAX
export const CLOSE_LINE = "line"; // 「收了什么」选「这条线」的取值，和后端 storage/lines.py CLOSE_LINE 一致

// 一个节点的两个可选属性：「埋下了什么」（一串，每笔一句，可加可删；已有的带伏笔 id）和「收了什么」（不收／这条线／一笔伏笔）。
// 章页选字标线（MarkPicker）和线页面记录的「埋下／收了…」共用这一份小表单，只管输入，保存由上层做。
// v-model 是 {plants: [{id?, what}], closes: null | CLOSE_LINE | {id, what}}；选「一笔伏笔」时才用 loadSeeds 读已埋没收的伏笔。
// 正在改的节点自己已经收了的那一笔（closes 是 {id, what}）不在「没收」的清单里，也列出来，免得一打开就丢了。
export default {
  props: {
    modelValue: { type: Object, required: true },
    loadSeeds: { type: Function, default: null }, // () => Promise<已埋没收的伏笔>；没给就只能「不收」或「这条线」
  },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const C = LINES.closes;
    const N = LINES.nodeMarks;
    const set = (patch) => emit("update:modelValue", { ...props.modelValue, ...patch });
    const plants = computed(() => props.modelValue.plants);
    const closes = computed(() => props.modelValue.closes);
    const closesSeed = computed(() => closes.value !== null && closes.value !== CLOSE_LINE);

    const setPlant = (i, what) => set({ plants: plants.value.map((p, k) => (k === i ? { ...p, what } : p)) });
    const addPlant = () => set({ plants: [...plants.value, { what: "" }] });
    const removePlant = (i) => set({ plants: plants.value.filter((_, k) => k !== i) });

    const seeds = ref(null); // null：还没读
    const seedError = ref("");
    const seedOptions = computed(() => {
      const list = seeds.value ?? [];
      // 刚点「一笔伏笔」还没挑时 closes 是 {}，没有 id，不算
      const own = closesSeed.value && closes.value.id && !list.some((s) => s.id === closes.value.id) ? [closes.value] : [];
      return [...own, ...list].map((s) => ({ id: s.id, what: s.what, at: s.chapter_label === undefined ? "" : C.at(s.chapter_label), seed: s }));
    });
    // 「一笔伏笔」先选中、还没挑哪一笔时是 {}：保存按钮由上层用 marksReady 拦
    async function chooseSeed() {
      if (!closesSeed.value) set({ closes: {} });
      if (seeds.value || !props.loadSeeds) return;
      try {
        seeds.value = await props.loadSeeds();
      } catch (e) {
        seeds.value = [];
        seedError.value = errorText(e);
      }
    }
    const pickSeed = (s) => set({ closes: { id: s.id, what: s.what } });

    return { C, N, CLOSE_LINE, PLANT_MAX, plants, closes, closesSeed, seeds, seedError, seedOptions, set, setPlant, addPlant, removePlant, chooseSeed, pickSeed };
  },
  template: `
    <div class="nmarks">
      <div class="mkpick__group">
        <span class="mkpick__label">{{ N.plants }}</span>
        <div v-for="(p, i) in plants" :key="p.id ?? 'new:' + i" class="nmarks__plant">
          <input :value="p.what" class="pk__in" type="text" :placeholder="N.plantHolder" :aria-label="N.plants" :maxlength="PLANT_MAX" @input="setPlant(i, $event.target.value)">
          <button type="button" class="soft-btn nmarks__drop" :aria-label="N.removePlant(i + 1)" @click="removePlant(i)">×</button>
        </div>
        <button type="button" class="soft-btn nmarks__add" @click="addPlant">{{ N.addPlant }}</button>
      </div>
      <div class="mkpick__group">
        <span class="mkpick__label">{{ C.label }}</span>
        <div class="mkpick__opts" role="radiogroup" :aria-label="C.label">
          <button type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': closes === null }" :aria-checked="closes === null" @click="set({ closes: null })">{{ C.noClose }}</button>
          <button type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': closes === CLOSE_LINE }" :aria-checked="closes === CLOSE_LINE" @click="set({ closes: CLOSE_LINE })">{{ C.line }}</button>
          <button v-if="loadSeeds" type="button" role="radio" class="mkpick__opt" :class="{ 'mkpick__opt--on': closesSeed }" :aria-checked="closesSeed" @click="chooseSeed">{{ C.seed }}</button>
        </div>
        <template v-if="closesSeed">
          <p v-if="seeds === null && !seedOptions.length" class="mkpick__hint">{{ C.loading }}</p>
          <p v-else-if="seedError" class="form-error" role="alert">{{ seedError }}</p>
          <p v-else-if="!seedOptions.length" class="mkpick__hint">{{ C.none }}</p>
          <div v-else class="mkpick__seeds" role="radiogroup" :aria-label="C.pick">
            <button v-for="o in seedOptions" :key="o.id" type="button" role="radio" class="mkpick__seed" :class="{ 'mkpick__seed--on': closes.id === o.id }" :aria-checked="closes.id === o.id" :title="o.what" @click="pickSeed(o.seed)">
              <span class="mkpick__seed-what">{{ o.what }}</span><span v-if="o.at" class="mkpick__seed-at">{{ o.at }}</span>
            </button>
          </div>
        </template>
      </div>
    </div>`,
};

// 选了「一笔伏笔」却还没挑哪一笔时不能保存
export const marksReady = (value) => value.closes === null || value.closes === CLOSE_LINE || !!value.closes.id;

// 发给后端的「收了什么」：null（不收）、CLOSE_LINE（收了这条线）或伏笔 id
export const closesForApi = (closes) => (closes === null || closes === CLOSE_LINE ? closes : closes.id);

// 一条记录在这条线上现在收了什么，换成 NodeMarks 的 closes
export const closesOf = (item) => (item.closes_line ? CLOSE_LINE : item.closes_seed ? { ...item.closes_seed } : null);

// 存之前：去掉首尾空白，空着的那几笔丢掉（已有的那笔被清空＝删掉它）
export const cleanPlants = (plants) => plants.map((p) => ({ ...p, what: p.what.trim() })).filter((p) => p.what);
