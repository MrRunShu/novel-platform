import { nextTick, reactive, ref, watch } from "vue";
import { LABELS } from "../labels.js";

// 开书时挑卖点、挑书名的候选卡（画布 WorldView2 "第 1 站"）：每个候选一张金色虚线卡，"选这个"就是定了。
// payload：{stationLine, subLabel, placeholder, candidates:[{text, sub?}], regenerate, typed, remember}
//   typed {edits: {候选原文: 改过的字}, own} 是还没提交的字，改一下就交给 remember，离开页面再回来还在（见 pitchSession.js）。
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
    const typed = reactive(props.payload.typed);
    watch(typed, () => props.payload.remember(typed));
    const regenerating = ref(false);
    let editEl = null;

    const original = (i) => props.payload.candidates[i].text;
    const textOf = (i) => typed.edits[original(i)] ?? original(i);
    const submit = (text) => {
      const t = text.trim();
      props.onReply(t ? { answers: { pick: { choices: [], text: t } } } : { skip: true });
    };
    async function toggleEdit(i) {
      editing.value = editing.value === i ? -1 : i;
      if (editing.value < 0) return;
      typed.edits[original(i)] ??= original(i);
      await nextTick();
      editEl?.focus();
    }
    async function more() {
      if (regenerating.value) return;
      regenerating.value = true;
      try {
        await props.payload.regenerate();
        editing.value = -1;
        typed.edits = {};
      } finally {
        regenerating.value = false;
      }
    }
    // 输入法选字的回车不是提交
    const onEnter = (e, text) => !e.isComposing && e.keyCode !== 229 && text.trim() && submit(text);
    return { L, editing, typed, regenerating, setEditEl: (el) => (editEl = el), original, textOf, submit, onEnter, toggleEdit, more };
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
        <input v-if="editing === i" v-model="typed.edits[original(i)]" type="text" class="pitch__edit" :ref="setEditEl" :aria-label="L.editAria"
               @keydown.enter="onEnter($event, textOf(i))" @keydown.esc="editing = -1">
        <span v-else class="pitch__text">{{ textOf(i) }}</span>
        <span v-if="c.sub" class="pitch__sub">{{ payload.subLabel }}{{ c.sub }}</span>
        <span class="pitch__btns">
          <button type="button" class="pitch__btn" @click="toggleEdit(i)">{{ editing === i ? L.stopEdit : L.edit }}</button>
          <button type="button" class="pitch__btn pitch__btn--deep" @click="submit(textOf(i))">{{ editing === i ? L.useEdited : L.pick }}</button>
        </span>
      </div>
      <div class="pitch__own">
        <span class="qopt__dot" aria-hidden="true"></span>
        <input v-model="typed.own" type="text" class="qopt__input" :aria-label="L.ownAria" :placeholder="payload.placeholder" @keydown.enter="onEnter($event, typed.own)">
        <button v-if="typed.own.trim()" type="button" class="pitch__btn pitch__btn--deep" @click="submit(typed.own)">{{ L.useOwn }}</button>
      </div>
      <div class="pitch__foot">
        <button type="button" class="qcard__plain" :disabled="regenerating" @click="more">{{ regenerating ? L.thinking : L.more }}</button>
        <button type="button" class="qcard__plain" @click="submit('')">{{ L.skip }}</button>
      </div>
    </section>`,
};
