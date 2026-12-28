import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import ChatStatusBar from "../chatbar/ChatStatusBar.js";
import { COMMON } from "../labels/base.js";
import { ConfirmDialog, Glyph, NextBox } from "../ui/index.js";
import ChatDock from "./ChatDock.js";
import ChatLog from "./ChatLog.js";
import Composer from "./Composer.js";
import { COMPOSER, PANEL, REASK, REWIND } from "./labels.js";
import { providePanel } from "./panelContext.js";
import SessionSwitcher from "./SessionSwitcher.js";

const SETTLE_MS = 1000; // 刚换上来的按钮头一秒不收点击
const PRESSED_MS = 3000; // 他点过以后这么久之内换的，才算是他那一下换出来的

// 聊天栏，各页共用。不认识是哪一页，不取数、不发请求：东西从外面传进来，要等结果的动作是 actions 里返回 Promise 的函数，其余抛事件
// （go 是去看某样东西，look 是去看左边改过的那一处，都带引用）。
//
// actions（都返回 Promise；抛错时原因显示在按下的那个地方，resolve 时外面的数据应该已经是新的）：
//   send(文字, 指定的 Skill)  收下了就 resolve，不等回复完
//   undoEdit(id)          把左边改过的一处撤回去
//   row(row, 动作)        记录里一行上的事：undo retry go next rewind fork
//   card(card, 回答)      待处理的一张卡；回答的形状见 cards.js
//   opinion(章 id, 文字)   对写好的一整章提修改意见，收下了就 resolve
//   searchSessions renameSession removeSession
export default {
  components: { ChatDock, ChatLog, ChatStatusBar, Composer, ConfirmDialog, Glyph, NextBox, SessionSwitcher },
  props: {
    sessions: { type: Array, default: null },
    conversation: { type: Object, required: true }, // {id, state:"ready"|"loading"|"error", error, rows}；id 空 = 新对话
    reply: { type: Object, default: null }, // 正在回复：{text（在做什么）, stopping}
    job: { type: Object, default: null }, // 正在推演、写章……：{kind, n, of, phase, stopping}，见 labels/base.js 的 jobText
    cards: { type: Array, default: () => [] }, // 等作者动手的，和页面上「待处理」是同一份；canWait 是不答也能往下做的
    composer: { type: Object, default: () => ({}) }, // {place, quotes, notes, handoff}
    step: { type: Object, default: null }, // 最上面那个框写的下一步，见 ui/NextBox.js
    stepBusy: Boolean,
    unsure: { type: Object, default: null }, // 他要逐条确认、还没定的 { count, link }，顶框里说一声
    edits: { type: Object, required: true }, // 左边改过的几处，AI 读了没有；顶框、卡、输入框三处都用它，见 book/useEdits.js
    next: { type: Object, default: null }, // 后端说的下一步 { kind, label, target }：最新一条交代上的按钮和它是同一件才给
    status: { type: Object, default: null }, // 输入框下面一栏：{settings, usedTokens, compacting}；设置还没读出来是 null
    request: { type: Object, default: null }, // 外面请它做一件事，每次给新对象：{row} 停到那一句｜{card} 展开那张卡｜{text} 放进输入框
    shelf: { type: Object, default: null }, // 模板库，和世界观页用同一个（worldtemplates/useShelf.js）；有 type=template 的卡时必须给
    review: { type: Object, default: null }, // 审核：{ line 正在审时的那一行小字, … }，见 app/ChatSide.js
    refGroups: { type: Array, default: null }, // 阶段卡「引用内容」能挑的，见 ui/RefPicker.js；抛过 need-refs 以后再给就行
    skills: { type: Object, default: null }, // 装着的 Skill { data, error, load }，见 app/skills.js；不给就不能打「/」
    closable: Boolean,
    actions: { type: Object, required: true },
  },
  emits: [
    "close", "go", "look", "inbox", "reload", "open-session", "new-session", "stop-reply", "stop-job",
    "next", "handoff", "only-notes", "drop-note", "drop-quote", "model", "effort", "more", "fill-context", "compact", "need-refs",
  ],
  setup(props, { emit }) {
    const composerBox = ref(null);
    const topBox = ref(null);
    const openEdits = (e) => topBox.value?.openEdits("", !e.detail); // 用键盘按的，焦点跟进清单里
    const foldTick = ref(0);
    const target = ref("");
    const pinned = ref(null);
    watch(() => props.request, async (now) => {
      if (now?.row) target.value = now.row;
      if (now?.card) pinned.value = { id: now.card };
      if (!now?.text) return;
      await nextTick();
      composerBox.value.fill(now.text);
    }, { immediate: true });

    // 退回会丢掉后面的对话，先问一句；退回、分叉之后，那句话放回输入框
    const rewinding = ref(null); // 要退回到哪一句
    const reasking = ref(null); // 要回到哪一问重选
    async function rowAction(row, name) {
      if (name === "rewind") return (rewinding.value = row);
      if (name === "reask") return (reasking.value = row);
      await props.actions.row(row, name);
      if (name === "fork" && row.kind === "author") composerBox.value.fill(row.text);
    }
    function rewound() {
      if (rewinding.value.kind === "author") composerBox.value.fill(rewinding.value.text);
      rewinding.value = null;
    }

    providePanel({ go: (ref, more) => emit("go", ref, more), opinion: props.actions.opinion, rowAction, replying: computed(() => !!props.reply), arriving: ref(false), shelf: props.shelf, refGroups: computed(() => props.refGroups), next: computed(() => props.next), needRefs: () => emit("need-refs"), skills: computed(() => props.skills?.data?.skills || []), review: computed(() => props.review), edits: computed(() => props.edits), openEdits });

    // 点完「确定」「去做」，同一处马上换成「撤销」「停」：手慢再点一下就误按了
    const settling = ref(false);
    let pressedAt = -PRESSED_MS;
    let timer = null;
    const onPress = () => (pressedAt = performance.now());
    watch([() => props.cards[0]?.id, () => !!props.job], () => {
      if (performance.now() - pressedAt > PRESSED_MS) return;
      settling.value = true;
      clearTimeout(timer);
      timer = setTimeout(() => (settling.value = false), SETTLE_MS);
    });
    onBeforeUnmount(() => clearTimeout(timer));

    const blocked = computed(() => {
      if (props.job) return COMPOSER.blockedByJob;
      if (props.cards.some((c) => !c.canWait)) return COMPOSER.blockedByCard;
      return props.reply ? COMPOSER.blockedByReply : "";
    });
    return { composerBox, topBox, openEdits, foldTick, target, pinned, rewinding, reasking, rewound, blocked, settling, onPress, COMMON, PANEL, REASK, REWIND };
  },
  template: `
    <section class="ui-card ch" :class="{ 'ch--settling': settling }" @pointerdown.capture="onPress" data-pop-host :aria-label="PANEL.label">
      <header class="ch-head">
        <SessionSwitcher :sessions="sessions" :current-id="conversation.id" :actions="actions" @open="$emit('open-session', $event)" @add="$emit('new-session')" />
        <button v-if="closable" type="button" class="ui-icon" :title="PANEL.close" :aria-label="PANEL.close" @click="$emit('close')"><Glyph name="close" /></button>
      </header>
      <NextBox v-if="step" ref="topBox" class="ch-top" :step="step" :busy="stepBusy" :unsure="unsure" :edits="edits" :undo-edit="actions.undoEdit" @go="$emit('next')" @stop="$emit('stop-job')" @look="$emit('look', $event)" />
      <ChatLog :conversation="conversation" :reply="reply" :job="job" :broken="cards.some((c) => c.type === 'error' && !c.aside)" :target="target"
               @reached="target = ''" @stop-job="$emit('stop-job')" @reload="$emit('reload')" />
      <div v-if="review?.line" class="rv-now" role="status"><i class="rv-live" aria-hidden="true"></i><span class="ui-one" :title="review.line">{{ review.line }}</span><button type="button" class="ch-x ch-x--go" @click="review.toRunning()">{{ COMMON.see }}</button></div>
      <ChatDock :cards="cards" :act="actions.card" :pinned="pinned" :fold-tick="foldTick" @inbox="$emit('inbox')" />
      <Composer ref="composerBox" :conversation-id="conversation.id" :context="composer" :replying="!!reply" :stopping="!!reply?.stopping" :blocked="blocked" :job-running="!!job"
                :skills="skills" :edits="edits" :send="actions.send" @open-edits="openEdits" @sent="foldTick++" @stop="$emit('stop-reply')" @handoff="$emit('handoff')" @only-notes="$emit('only-notes')"
                @drop-note="$emit('drop-note', $event)" @drop-quote="$emit('drop-quote', $event)" />
      <ChatStatusBar v-if="status" :settings="status.settings" :used-tokens="status.usedTokens" :compacting="status.compacting" @model="$emit('model', $event)"
                     @effort="$emit('effort', $event)" @more="$emit('more')" @fill-context="$emit('fill-context')" @compact="$emit('compact')" @new-chat="$emit('new-session')" />
      <ConfirmDialog v-if="reasking" :title="REASK.title(reasking.text)" :gone="REASK.gone" :gone-label="REWIND.goneLabel" :kept="REASK.kept" :action="REASK.submit" plain
                     :work="() => actions.row(reasking, 'reask')" @done="reasking = null" @cancel="reasking = null" />
      <ConfirmDialog v-if="rewinding" :title="REWIND.title" :gone="REWIND.gone" :gone-label="REWIND.goneLabel" :kept="REWIND.kept" :note="rewinding.kind === 'author' ? REWIND.note : ''" :action="REWIND.submit" plain
                     :work="() => actions.row(rewinding, 'rewind')" @done="rewound" @cancel="rewinding = null" />
    </section>`,
};
