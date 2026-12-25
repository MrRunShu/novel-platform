import { computed } from "vue";
import { useTask } from "../ui/index.js";
import BlendForm from "./BlendForm.js";
import BlendPlan from "./BlendPlan.js";
import { useWorld } from "./context.js";
import { BLENDING, PAGE } from "./labels.js";

// 说一句话，让 AI 融合。走到哪一步记在 blueprint.blend.state 里（后端管，所以切走、从聊天里开始都是同一份）：
//   没有｜draft 填写 → running AI 正在出方案 → ready 方案好了 → adopting 正在写进书 → done 写进书了；failed 是没做成，回到填写。
export default {
  components: { BlendForm, BlendPlan },
  props: { shelf: { type: Object, required: true } },
  emits: ["world"],
  setup() {
    const { book, actions } = useWorld();
    const { busy, error, run } = useTask();
    const blend = computed(() => book.value.world.blueprint.blend);
    const words = computed(() => (blend.value.state === "running" ? { title: BLENDING.running, hint: BLENDING.runningHint } : { title: BLENDING.adopting, hint: BLENDING.adoptingHint }));
    const steps = computed(() => {
      if (blend.value.state !== "running") return [];
      const { step, main, aids } = blend.value;
      return BLENDING.steps([main, ...aids].map((t) => t.name)).map((text, i) => ({ text, look: i < step ? "wt-ok" : i === step ? "wt-now" : "", note: i < step ? BLENDING.stepDone : i === step ? BLENDING.stepNow : "" }));
    });
    return { blend, words, steps, busy, error, run, actions, BLENDING, PAGE };
  },
  template: `
    <div class="wp-libh"><b>{{ BLENDING.title }}</b><span>{{ BLENDING.hint }}</span></div>
    <div v-if="['running', 'adopting'].includes(blend?.state)" class="wt-card wt-running" role="status">
      <div class="wt-line"><b>{{ words.title }}</b><span class="ui-sp"></span><button type="button" class="ui-b2" :disabled="busy" @click="run(actions.stopBlend)">{{ busy ? BLENDING.stopping : PAGE.stop }}</button></div>
      <div v-for="s in steps" :key="s.text" class="wt-step" :class="s.look"><i aria-hidden="true"></i><span>{{ s.text }}</span><small>{{ s.note }}</small></div>
      <div class="wt-cap">{{ words.hint }}</div>
    </div>
    <BlendPlan v-else-if="blend?.state === 'ready'" :blend="blend" :shelf="shelf" />
    <template v-else>
      <div v-if="blend?.state === 'done'" class="wt-done"><span>{{ BLENDING.done(blend) }}</span>
        <div class="wt-line"><button type="button" class="ui-b2" :disabled="busy" @click="run(actions.undoBlend)">{{ busy ? PAGE.busy : BLENDING.undo }}</button><button type="button" class="ui-b2" @click="$emit('world')">{{ BLENDING.toWorld }}</button>
          <button type="button" class="ui-lk ui-lk--gray" :disabled="busy" @click="run(actions.dropBlend)">{{ PAGE.dismiss }}</button></div></div>
      <BlendForm :shelf="shelf" />
    </template>
    <div v-if="error" class="fm-warn" role="alert">{{ error }}</div>`,
};
