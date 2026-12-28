import { computed, nextTick, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { Segmented, StateBlock, useDismiss, useTask } from "../ui/index.js";
import CategoryPick from "./CategoryPick.js";
import SkillSwitch from "./SkillSwitch.js";
import SkillText from "./SkillText.js";

// 看一个装好的：全文，换分类，开关，去修改，原地删除。
export default {
  components: { CategoryPick, Segmented, SkillSwitch, SkillText, StateBlock },
  props: {
    skill: { type: Object, required: true }, // 清单里的一项
    categories: { type: Array, required: true }, // 能选的分类
    sorting: Boolean, // AI 正在给它归类
    actions: { type: Object, required: true }, // 见 app/skills.js
    remove: { type: Function, required: true }, // () => Promise
  },
  emits: ["edit"],
  setup(props) {
    const whole = ref(null);
    const reading = useTask();
    const read = () => reading.run(async () => (whole.value = await props.actions.read(props.skill.id)) && true);
    watch(() => props.skill.id, read, { immediate: true });

    const task = useTask(); // 换分类、开关、删，一次一件
    const setCategory = (category) => task.run(() => props.actions.sort(props.skill.id, category));
    const setUse = (use) => task.run(() => props.actions.edit(props.skill.id, { use }));
    const uses = SKILLS.uses.map((x) => ({ value: x, label: x }));
    const turn = (on) => task.run(() => props.actions.turn(props.skill.id, on));
    const line = ref(null);
    const asking = ref(false);
    useDismiss(line, () => asking.value && !task.busy.value, () => ask(false));
    async function ask(now) {
      asking.value = now;
      await nextTick();
      line.value?.querySelector(now ? ".ui-b2" : ".ui-lk--gray")?.focus();
    }
    const readFile = (path) => props.actions.file({ id: props.skill.id }, path);
    return { whole, wrong: reading.error, read, busy: task.busy, error: task.error, setCategory, setUse, uses, turn, line, asking, ask, drop: () => task.run(props.remove), readFile, ready: computed(() => !!whole.value), COMMON, SKILLS };
  },
  template: `
    <div class="sk-body sk-body--scroll" data-scroll="text">
      <div ref="line" class="sk-title"><b class="ui-one" :title="skill.name">{{ skill.name }}</b>
        <template v-if="asking"><span class="sk-title__ask">{{ SKILLS.removeNote }}</span><button type="button" class="ui-b2" :disabled="!!busy" @click="ask(false)">{{ COMMON.cancel }}</button><button type="button" class="ui-del" :disabled="!!busy" @click="drop">{{ COMMON.remove }}</button></template>
        <template v-else><button type="button" class="ui-lk ui-lk--s" :disabled="!ready" @click="$emit('edit', whole)">{{ COMMON.edit }}</button><button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="ask(true)">{{ COMMON.remove }}</button><SkillSwitch :skill="skill" :busy="!!busy" @turn="turn" /></template></div>
      <div v-if="error" class="sk-err" role="alert">{{ error }}</div>
      <StateBlock v-if="!ready" :kind="wrong ? 'error' : 'loading'" :text="wrong" @retry="read" />
      <div v-if="ready" class="sk-f"><span class="sk-f__label">{{ SKILLS.use }}</span><div><Segmented small :options="uses.map((x) => ({ ...x, disabled: !!busy }))" :model-value="skill.use" :label="SKILLS.use" @update:model-value="setUse" /></div></div>
      <SkillText v-if="ready" :skill="whole" :read-file="readFile"><template #category><div class="sk-f"><span class="sk-f__label">{{ SKILLS.category }}</span><CategoryPick :options="categories" :model-value="skill.category" :sorting="sorting" :busy="!!busy" @update:model-value="setCategory" /></div></template></SkillText>
    </div>`,
};
