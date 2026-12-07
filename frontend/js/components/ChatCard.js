import { computed, onMounted, reactive, ref, watch } from "vue";
import { readDraft, writeDraft } from "../cardDrafts.js";
import { NO_ROUTE_TEXT, useGoto } from "../navigation.js";
import { actionRoute } from "../nodes.js";

// 点了"下一题"或"跳过"后这么久内的再次点击不算：双击会让下一题还没看到就被带过去
const REPEAT_MS = 400;

const joinAnswer = ({ choices = [], text = "" }) => [...choices, text].filter(Boolean).join("、");

// 对话里的卡：问题卡（一次一题）和确认卡。聊天和流程的暂停卡共用，所以只认统一形状的 payload：
//   {type:'question', card:{questions:[{id,header,question,placeholder?,options:[{label,description}],multi}]}}
//   {type:'confirm', text, primary:{label,action,target?}, secondary:{label,action}}
// payload.station（补完站的卡才有）：{task,no,title}，卡顶写成"第 N 站 · 站名 · 问题 i / m"。
// 回复发往哪由调用方的 onReply 决定：问题卡 {answers:{题id:{choices,text}}} 或 {skip:true}；确认卡 "primary" | "secondary"。
// 只画还在等回答的卡：回答过的由聊天面板折成细行（flowRows.js）。
export default {
  props: {
    payload: { type: Object, required: true },
    onReply: { type: Function, required: true },
    novelId: { type: String, default: "" }, // 确认卡的主按钮要跳到本书的页面
  },
  setup(props) {
    const { reach, go } = useGoto();
    const isQuestion = props.payload.type === "question";
    const questions = isQuestion ? props.payload.card.questions : [];

    // ---- 问题卡：每题一份作答状态 ----
    // 答到一半的内容记在 cardDrafts（卡被拆掉再出现时接着答）；清掉由提交它的一方做
    const { draftKey } = props.payload;
    const saved = draftKey ? readDraft(draftKey) : null;
    const step = ref(saved?.step ?? 0);
    const picks = reactive(Object.fromEntries(questions.map((q) => [q.id, { choices: [], fill: false, text: "", ...saved?.picks[q.id] }])));
    if (draftKey) watch([step, picks], () => writeDraft(draftKey, { step: step.value, picks }), { deep: true });
    // 带入的文字放进第一题的"我来填"，并把光标放到末尾等用户确认；不自动提交
    const prefill = saved ? "" : props.payload.prefill;
    if (isQuestion && prefill) Object.assign(picks[questions[0].id], { fill: true, text: prefill });
    const fillInput = ref(null);
    onMounted(() => {
      const el = fillInput.value;
      if (!prefill || !el) return;
      el.focus();
      el.setSelectionRange(prefill.length, prefill.length);
    });
    const current = computed(() => questions[step.value]);
    const pick = computed(() => picks[current.value.id]);
    const isLast = computed(() => step.value === questions.length - 1);

    const answerOf = (q) => ({ choices: [...picks[q.id].choices], text: picks[q.id].fill ? picks[q.id].text.trim() : "" });
    const answered = (q) => !!joinAnswer(answerOf(q));

    const isOn = (o) => pick.value.choices.includes(o.label);
    function choose({ label }) {
      const p = pick.value;
      if (current.value.multi) {
        p.choices = p.choices.includes(label) ? p.choices.filter((c) => c !== label) : [...p.choices, label];
      } else {
        p.choices = [label];
        p.fill = false;
      }
    }
    // 点进"我来填"或开始打字就算选了它；单选时其余选项取消
    function chooseFill() {
      pick.value.fill = true;
      if (!current.value.multi) pick.value.choices = [];
    }
    // 勾上"我来填"后要能撤销：点圆点切换；输入框里什么都没写就离开，也算没选它
    function toggleFill() {
      pick.value.fill = !pick.value.fill;
      if (pick.value.fill) fillInput.value?.focus();
    }
    function blurFill() {
      if (!pick.value.text.trim()) pick.value.fill = false;
    }
    function finish() {
      const answers = Object.fromEntries(questions.filter(answered).map((q) => [q.id, answerOf(q)]));
      props.onReply(Object.keys(answers).length ? { answers } : { skip: true });
    }
    function next() {
      if (isLast.value) finish();
      else step.value++;
    }
    function skip() {
      Object.assign(pick.value, { choices: [], fill: false, text: "" });
      next();
    }
    let movedAt = 0;
    function once(move) {
      if (Date.now() - movedAt < REPEAT_MS) return;
      movedAt = Date.now();
      move();
    }

    // "我来填"里回车等于点"下一题 / 完成"；输入法选字的回车、框里没字时不算
    function enterFill(e) {
      if (e.isComposing || e.keyCode === 229 || !pick.value.text.trim()) return;
      e.preventDefault();
      once(next);
    }

    // ---- 确认卡 ----
    // 去不了的动作（缺目标、路由不存在）不能当成"已回答"：在卡上留一行说明，让人还能点别的
    const hint = ref("");
    let resolving = false; // 查卡在哪一卷期间别重复点
    async function confirm(which) {
      if (resolving) return;
      hint.value = "";
      const { action } = props.payload.primary;
      resolving = true;
      const to = which === "primary" ? await actionRoute(props.payload.primary, props.novelId).catch(() => null) : null;
      resolving = false;
      // dismiss、local、adopt_card 不由这里跳页：dismiss 什么都不做，其余由 onReply 的调用方处理（adopt_card 要先采纳再进卡页）
      if (which === "primary" && !["dismiss", "local", "adopt_card"].includes(action) && !to) {
        hint.value = "这个操作现在做不了（缺少目标）";
        return;
      }
      const status = to ? reach(to) : null;
      if (status && !status.ok) {
        hint.value = NO_ROUTE_TEXT;
        return;
      }
      props.onReply(which);
      if (!to) return;
      go(to);
    }
    return {
      isQuestion, fillInput, questions, step, current, pick, isLast, choose, isOn, chooseFill, toggleFill, blurFill, enterFill, next, skip, once, confirm, hint,
    };
  },
  template: `
    <div v-if="isQuestion" class="qcard">
      <div v-if="payload.station" class="qcard__where">
        <span class="qcard__dot" aria-hidden="true"></span>
        <span><span class="qcard__no">第 {{ payload.station.no }} 站</span> · <span class="qcard__name">{{ payload.station.title }}</span><template v-if="questions.length > 1"> · 问题 {{ step + 1 }} / {{ questions.length }}</template></span>
      </div>
      <div v-else class="qcard__meta">
        <span>{{ current.header || '问你几个问题' }}</span>
        <span v-if="questions.length > 1">问题 {{ step + 1 }} / {{ questions.length }}</span>
      </div>
      <span class="qcard__title">{{ current.question }}<span v-if="current.multi" class="qcard__multi">（可多选）</span></span>
      <div role="group" aria-label="选项" class="qcard__opts">
        <button v-for="o in current.options" :key="current.id + o.label" type="button" class="qopt"
                :class="{ 'qopt--on': isOn(o) }" :aria-pressed="isOn(o)" @click="choose(o)">
          <span class="qopt__dot"></span>
          <span class="qopt__label">{{ o.label }}<span v-if="o.description" class="qopt__desc">{{ o.description }}</span></span>
        </button>
        <div class="qopt qopt--fill" :class="{ 'qopt--on': pick.fill }">
          <span class="qopt__dot" role="checkbox" :aria-checked="pick.fill" aria-label="我来填：选中或取消" style="cursor: pointer" @click="toggleFill"></span>
          <input ref="fillInput" v-model="pick.text" type="text" class="qopt__input" aria-label="我来填" :placeholder="current.placeholder || '我来填：写下你自己的想法'"
                 @focus="chooseFill" @input="chooseFill" @blur="blurFill" @keydown.enter="enterFill">
        </div>
      </div>
      <div class="qcard__foot">
        <span class="qcard__side">
          <button v-if="questions.length > 1" type="button" class="qcard__plain" :disabled="step === 0" @click="step--">上一题</button>
          <button type="button" class="qcard__plain" @click="once(skip)">跳过</button>
        </span>
        <button type="button" class="soft-btn soft-btn--deep" @click="once(next)">{{ isLast ? '完成' : '下一题' }}</button>
      </div>
    </div>

    <div v-else class="qcard qcard--confirm">
      <span class="qcard__meta">下一步</span>
      <span class="qcard__title qcard__title--plain">{{ payload.text }}</span>
      <div class="qcard__actions">
        <button type="button" class="soft-btn soft-btn--deep" @click="confirm('primary')">{{ payload.primary.label }}</button>
        <button v-if="payload.secondary" type="button" class="soft-btn" @click="confirm('secondary')">{{ payload.secondary.label }}</button>
      </div>
      <p v-if="hint" class="form-error" role="alert">{{ hint }}</p>
    </div>`,
};
