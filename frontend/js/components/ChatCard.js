import { computed, reactive, ref } from "vue";
import { NO_ROUTE_TEXT, useGoto } from "../navigation.js";
import { actionRoute } from "../nodes.js";

const joinAnswer = ({ choices = [], text = "" }) => [...choices, text].filter(Boolean).join("、");

// 对话里的卡：问题卡（一次一题）和确认卡。聊天和流程的暂停卡共用，所以只认统一形状的 payload：
//   {type:'question', card:{questions:[{id,header,question,options:[{label,description}],multi}]}}
//   {type:'confirm', text, primary:{label,action,target?}, secondary:{label,action}}
// payload.progress（可选）是卡顶的一行小字进度。回复发往哪由调用方的 onReply 决定；reply 是已经给出的回复（非 null 就折起来）：
//   问题卡 {answers:{题id:{choices,text}}}、{skip:true} 或 {rest:true}（交给 AI 了）；确认卡 "primary" | "secondary"。
export default {
  props: {
    payload: { type: Object, required: true },
    reply: { default: null },
    onReply: { type: Function, required: true },
    novelId: { type: String, default: "" }, // 确认卡的主按钮要跳到本书的页面
  },
  setup(props) {
    const { reach, go } = useGoto();
    const isQuestion = props.payload.type === "question";
    const questions = isQuestion ? props.payload.card.questions : [];

    // ---- 问题卡：每题一份作答状态 ----
    const step = ref(0);
    const picks = reactive(Object.fromEntries(questions.map((q) => [q.id, { choices: [], fill: false, text: "" }])));
    const current = computed(() => questions[step.value]);
    const pick = computed(() => picks[current.value.id]);
    const isLast = computed(() => step.value === questions.length - 1);
    const unfolded = ref(false);

    const answerOf = (q) => ({ choices: [...picks[q.id].choices], text: picks[q.id].fill ? picks[q.id].text.trim() : "" });
    const answered = (q) => !!joinAnswer(answerOf(q));

    function choose(label) {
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

    // ---- 折起来之后的内容 ----
    const foldTitle = computed(() => {
      if (props.reply?.folded) return "先放下了这张卡";
      if (props.reply?.skip) return "已跳过这张卡";
      if (props.reply?.rest) return "剩下的交给 AI 了";
      return `已回答 ${Object.keys(props.reply?.answers ?? {}).length} 个问题`;
    });
    const foldLines = computed(() =>
      props.reply?.answers
        ? questions.map((q) => `${q.question} → ${joinAnswer(props.reply.answers[q.id] ?? {}) || "跳过"}`)
        : [],
    );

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
      // dismiss、local 不跳页：前者什么都不做，后者由 onReply 的调用方处理
      if (which === "primary" && !["dismiss", "local"].includes(action) && !to) {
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
      if (status.here) hint.value = action === "start_worldbuild" ? "已回到世界观补完" : "已经在这一页";
    }
    const chosen = computed(() => props.payload[props.reply]?.label ?? "");

    return {
      isQuestion, questions, step, current, pick, isLast, unfolded, choose, chooseFill, next, skip, foldTitle, foldLines, confirm, chosen, hint,
    };
  },
  template: `
    <div v-if="isQuestion && reply !== null" class="qfold">
      <button type="button" class="qfold__head" :aria-expanded="unfolded" @click="unfolded = !unfolded">
        <span>{{ foldTitle }}</span><span class="qfold__hint">{{ unfolded ? '收起' : '展开' }}</span>
      </button>
      <div v-if="unfolded && foldLines.length" class="qfold__body"><span v-for="line in foldLines" :key="line">{{ line }}</span></div>
    </div>

    <div v-else-if="isQuestion" class="qcard">
      <span v-if="payload.progress" class="qcard__meta">{{ payload.progress }}</span>
      <div class="qcard__meta">
        <span>{{ current.header || '问你几个问题' }}</span>
        <span v-if="questions.length > 1">问题 {{ step + 1 }} / {{ questions.length }}</span>
      </div>
      <span class="qcard__title">{{ current.question }}<span v-if="current.multi" class="qcard__multi">（可多选）</span></span>
      <div role="group" aria-label="选项" class="qcard__opts">
        <button v-for="o in current.options" :key="current.id + o.label" type="button" class="qopt"
                :class="{ 'qopt--on': pick.choices.includes(o.label) }" :aria-pressed="pick.choices.includes(o.label)" @click="choose(o.label)">
          <span class="qopt__dot"></span>
          <span class="qopt__label">{{ o.label }}<span v-if="o.description" class="qopt__desc">{{ o.description }}</span></span>
        </button>
        <div class="qopt qopt--fill" :class="{ 'qopt--on': pick.fill }">
          <span class="qopt__dot"></span>
          <input v-model="pick.text" type="text" class="qopt__input" aria-label="我来填" placeholder="我来填：写下你自己的想法"
                 @focus="chooseFill" @input="chooseFill">
        </div>
      </div>
      <div class="qcard__foot">
        <span class="qcard__side">
          <button type="button" class="qcard__plain" :disabled="step === 0" @click="step--">上一题</button>
          <button type="button" class="qcard__plain" @click="skip">跳过</button>
        </span>
        <button type="button" class="soft-btn soft-btn--deep" @click="next">{{ isLast ? '完成' : '下一题' }}</button>
      </div>
    </div>

    <div v-else class="qcard qcard--confirm">
      <span class="qcard__meta">下一步</span>
      <span class="qcard__title qcard__title--plain">{{ payload.text }}</span>
      <p v-if="reply !== null" class="qcard__chosen">你点了「{{ chosen }}」<template v-if="hint">，{{ hint }}</template></p>
      <div v-else class="qcard__actions">
        <button type="button" class="soft-btn soft-btn--deep" @click="confirm('primary')">{{ payload.primary.label }}</button>
        <button v-if="payload.secondary" type="button" class="soft-btn" @click="confirm('secondary')">{{ payload.secondary.label }}</button>
      </div>
      <p v-if="hint && reply === null" class="form-error" role="alert">{{ hint }}</p>
    </div>`,
};
