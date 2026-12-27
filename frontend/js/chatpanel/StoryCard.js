import { computed, reactive } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON, CREATE } from "../labels/base.js";
import { Reason, useTask } from "../ui/index.js";
import { STORY } from "./labels.js";

// 新建故事卡：就在聊天栏里填。只有梗概必填。card.called 是没起名时叫什么，card.names 是已经有的名字（重名只提醒）；
// card.think(想过的几个) 请 AI 想一个梗概，他自己写了的不盖。回答是 { key: "yes", premise, name, scenes }。
export default {
  components: { Reason },
  directives: { autoGrow },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = reactive(useTask());
    const byHand = computed(() => !!props.draft.premise.trim() && !props.draft.given.includes(props.draft.premise));
    const think = () =>
      idea.run(async () => {
        const { draft } = props;
        const text = await props.card.think(draft.given);
        if (byHand.value) return;
        draft.premise = text;
        draft.given.push(text);
      });
    const twice = computed(() => props.draft.scenes.includes(props.draft.scene.trim()));
    function addScene() {
      const { draft } = props;
      if (!draft.scene.trim() || twice.value) return;
      draft.scenes.push(draft.scene.trim());
      draft.scene = "";
    }
    const composing = (e) => e.isComposing || e.keyCode === 229; // 输入法选字的回车不算
    const onScene = (e) => !composing(e) && (e.preventDefault(), addScene());
    const ready = computed(() => !!props.draft.premise.trim());
    function yes() {
      if (!ready.value || props.busy) return;
      addScene(); // 打好了还没点「加上」的那一个也算
      const { premise, name, scenes } = props.draft;
      emit("answer", { key: "yes", premise: premise.trim(), name: name.trim(), scenes });
    }
    const onName = (e) => !composing(e) && (e.preventDefault(), yes());
    const sameName = computed(() => !!props.draft.name.trim() && props.card.names.includes(props.draft.name.trim()));
    return { idea, byHand, think, twice, addScene, onScene, onName, ready, yes, sameName, COMMON, CREATE, STORY };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-say">{{ card.where }}{{ STORY.hint }}</div>
      <div class="ch-lab"><b>{{ STORY.premise }}</b>{{ STORY.premiseHint }}<span class="ui-sp"></span>
        <button v-if="!byHand" type="button" class="ch-x ch-x--go" :disabled="busy || !!idea.busy" @click="think">{{ idea.busy ? CREATE.card.aiBusy : draft.premise ? CREATE.card.aiAgain : CREATE.card.ai }}</button></div>
      <textarea v-model="draft.premise" v-auto-grow rows="4" class="ch-area ch-area--tall" :placeholder="STORY.premiseExample" :aria-label="STORY.premise" :disabled="busy"></textarea>
      <div v-if="idea.error" class="ch-fail" role="alert"><Reason :text="idea.error" /></div>
      <label class="ch-lab"><b>{{ STORY.name }}</b>{{ STORY.nameHint(card.called) }}</label>
      <input v-model="draft.name" type="text" class="ch-area" maxlength="40" :placeholder="card.called" :aria-label="STORY.name" :disabled="busy" @keydown.enter="onName">
      <span v-if="sameName" class="fm-warn">{{ COMMON.duplicate }}</span>
      <div class="ch-lab"><b>{{ STORY.scenes }}</b>{{ STORY.scenesHint }}</div>
      <div v-if="draft.scenes.length" class="ch-scenes" data-scroll><span v-for="(s, i) in draft.scenes" :key="s" class="ch-ref" :title="s"><span class="ui-one">{{ s }}</span><button type="button" :aria-label="STORY.dropScene(s)" :disabled="busy" @click="draft.scenes.splice(i, 1)">×</button></span></div>
      <div class="ch-fill"><input v-model="draft.scene" type="text" class="ch-area" :placeholder="STORY.sceneHint" :aria-label="STORY.scenes" :disabled="busy" @keydown.enter="onScene">
        <button type="button" class="ui-b2" :disabled="busy || !draft.scene.trim() || twice" @click="addScene">{{ STORY.addScene }}</button></div>
      <span v-if="twice" class="fm-warn">{{ STORY.twice }}</span>
    </div>
    <div class="ch-acts"><span v-if="!ready" class="ch-need">{{ STORY.need }}</span><span class="ui-sp"></span>
      <button type="button" class="ui-b2" :disabled="busy" @click="$emit('answer', { key: 'no' })">{{ COMMON.cancel }}</button>
      <button type="button" class="ui-b1" :disabled="busy || !ready" @click="yes">{{ busy ? COMMON.creating : STORY.submit }}</button></div>`,
};
