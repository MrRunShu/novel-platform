import { nextTick, reactive, ref } from "vue";
import { LABELS } from "../labels.js";

// 开书时挑卖点、挑书名的候选卡（画布 WorldView2 "第 1 站"）：每个候选一张金色虚线卡，"选这个"就是定了。
// payload：{stationLine, subLabel, placeholder, candidates:[{text, sub?}], regenerate}
//   candidates 由调用方整体换掉（"换一批"调 regenerate，它是异步函数，返回前 candidates 已换好）。
// 回复：{answers:{pick:{choices:[], text}}}；点"跳过"回 {skip:true}。
const L = LABELS.pitchCard;

export default {
  props: {
    payload: { type: Object, required: true },
    onReply: { type: Function, required: true },
  },
  setup(props) {
    const editing = ref(-1);
    const drafts = reactive({}); // {序号: 改过的字}，只记动过的
    const own = ref("");
    const regenerating = ref(false);
    let editEl = null;

    const textOf = (i) => drafts[i] ?? props.payload.candidates[i].text;
    const submit = (text) => {
      const t = text.trim();
      props.onReply(t ? { answers: { pick: { choices: [], text: t } } } : { skip: true });
    };
    async function toggleEdit(i) {
      editing.value = editing.value === i ? -1 : i;
      if (editing.value < 0) return;
      drafts[i] ??= props.payload.candidates[i].text;
      await nextTick();
      editEl?.focus();
    }
    async function more() {
      if (regenerating.value) return;
      regenerating.value = true;
      try {
        await props.payload.regenerate();
        editing.value = -1;
        Object.keys(drafts).forEach((k) => delete drafts[k]);
      } finally {
        regenerating.value = false;
      }
    }
    return { L, editing, drafts, own, regenerating, setEditEl: (el) => (editEl = el), textOf, submit, toggleEdit, more };
  },
  template: `
    <div v-if="payload.folded" class="trail">
      <button type="button" class="trail__row trail__row--btn" @click="payload.unfold()">
        <span class="trail__dot trail__dot--skip"></span>
        <span class="trail__text"><span class="trail__name">{{ payload.foldTitle }}</span><span class="trail__rest"> · {{ L.foldedHint }}</span></span>
      </button>
    </div>
    <section v-else class="pitch" :aria-label="payload.stationLine">
      <div class="qcard__where">
        <span class="qcard__dot" aria-hidden="true"></span>
        <span>{{ payload.stationLine }}</span>
      </div>
      <div v-for="(c, i) in payload.candidates" :key="i" class="pitch__card">
        <span class="pitch__tag">{{ L.tag }}</span>
        <input v-if="editing === i" v-model="drafts[i]" type="text" class="pitch__edit" :ref="setEditEl" :aria-label="L.editAria"
               @keydown.enter="submit(textOf(i))" @keydown.esc="editing = -1">
        <span v-else class="pitch__text">{{ textOf(i) }}</span>
        <span v-if="c.sub" class="pitch__sub">{{ payload.subLabel }}{{ c.sub }}</span>
        <span class="pitch__btns">
          <button type="button" class="pitch__btn" @click="toggleEdit(i)">{{ editing === i ? L.stopEdit : L.edit }}</button>
          <button type="button" class="pitch__btn pitch__btn--deep" @click="submit(textOf(i))">{{ editing === i ? L.useEdited : L.pick }}</button>
        </span>
      </div>
      <div class="pitch__own">
        <span class="qopt__dot" aria-hidden="true"></span>
        <input v-model="own" type="text" class="qopt__input" :aria-label="L.ownAria" :placeholder="payload.placeholder" @keydown.enter="own.trim() && submit(own)">
        <button v-if="own.trim()" type="button" class="pitch__btn pitch__btn--deep" @click="submit(own)">{{ L.useOwn }}</button>
      </div>
      <div class="pitch__foot">
        <button type="button" class="qcard__plain" :disabled="regenerating" @click="more">{{ regenerating ? L.thinking : L.more }}</button>
        <button type="button" class="qcard__plain" @click="submit('')">{{ L.skip }}</button>
      </div>
    </section>`,
};
