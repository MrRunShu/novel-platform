import { computed, onMounted, ref, watch } from "vue";
import InPlaceText from "./InPlaceText.js";
import { api, errorText } from "../api.js";
import { hasIdeaDraft, saveIdeaDraft, sendIdea } from "../ideaDraft.js";
import { CONSOLE } from "../labels.js";
import { lineVars } from "../lines/lineColors.js";
import { chat, refreshSuggestions, setQuote } from "../stores/chat.js";

// 卷纲的控制台（画布 Volume）：一个大字、一排胶囊、一块最高 200 的详情区。一眼看到状态，每一项直接点、直接改；
// 双击控制台的空白处、或点大字右边的 ›，发出 open-text，由页面带去原来的文字页。
// 作者填的格子（想法、涉及的线）都经 consoleUrl 保存，保存后发出 saved，页面重新取数据再把新值传回来。
export default {
  components: { InPlaceText },
  props: {
    novelId: { type: String, required: true },
    title: { type: String, required: true }, // 引用时带给聊天的名字
    target: { type: String, required: true }, // 引用时的 ref
    scope: { type: String, required: true }, // 这一页的聊天对话（"我的想法"的"发送给 AI"发到这里）
    accent: { type: String, required: true },
    consoleUrl: { type: String, required: true }, // PUT 想法、线的接口
    big: { type: String, default: "" }, // 大字：卷的基调
    idea: { type: String, default: "" },
    lines: { type: Array, default: () => [] }, // 涉及的线 id
    saveBig: { type: Function, required: true }, // (text) => Promise
  },
  emits: ["saved", "open-lines", "open-text"],
  setup(props, { emit }) {
    const open = ref("mine");
    const error = ref("");

    const lineList = ref([]); // 线的名字、颜色序号
    async function loadNames() {
      try {
        lineList.value = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/lines`);
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(loadNames);
    watch(() => [chat.suggestTick, props.lines], loadNames);
    const chips = computed(() =>
      props.lines.flatMap((id) => {
        const line = lineList.value.find((l) => l.id === id);
        return line ? [{ id, name: line.name, vars: lineVars(line.serial) }] : [];
      }),
    );

    async function put(fields) {
      error.value = "";
      try {
        await api("PUT", props.consoleUrl, fields);
        emit("saved");
        refreshSuggestions();
        return true;
      } catch (e) {
        error.value = errorText(e);
        return false;
      }
    }
    const dropLine = (id) => put({ line_ids: props.lines.filter((x) => x !== id) });
    const quoteLine = (c) => setQuote({ ref: `line:${c.id}`, text: `线 · ${c.name}` });
    const quote = () => setQuote({ ref: props.target, text: `${props.title} · “${props.big || ""}”` });

    // ---- 我的想法：平时是渲染好的文字，点一下改，"保存"回去；"发送给 AI"把框里的字发进聊天 ----
    const mineEditing = ref(false);
    const mineDraft = ref("");
    const mineInput = ref(null);
    function mineStart() {
      mineDraft.value = props.idea;
      mineEditing.value = true;
      setTimeout(() => mineInput.value?.focus());
    }
    async function mineDone() {
      const value = mineDraft.value.trim();
      if (value === props.idea) return (mineEditing.value = false);
      if (!(await put({ idea: value }))) return;
      saveIdeaDraft(props.scope, value); // 存下的想法在发给 AI 之前是"想法未发送"（空的就没有）
      mineEditing.value = false;
    }
    const ideaUnsent = computed(() => hasIdeaDraft(props.scope));
    function mineSend() {
      const said = mineDraft.value.trim();
      if (!said) return;
      error.value = "";
      sendIdea(props.novelId, props.scope, said, (reason) => {
        error.value = reason;
        if (mineDraft.value === props.idea) mineDraft.value = said; // 这期间没写新的才放回去
      });
      mineDraft.value = props.idea; // 说出去的话不落库：框回到已保存的想法
    }

    function pick(id) {
      open.value = id;
      error.value = "";
    }
    const caps = computed(() => CONSOLE.caps.map((c) => ({ ...c, count: c.id === "lines" ? chips.value.length : 0, on: open.value === c.id })));
    const hint = computed(() => CONSOLE.caps.find((c) => c.id === open.value).hint);

    return { CONSOLE, open, error, caps, hint, chips, pick, dropLine, quoteLine, quote, mineEditing, mineDraft, mineInput, mineStart, mineDone, mineSend, ideaUnsent };
  },
  template: `
    <section class="block block--preview console console--volume" :class="'block--' + accent" :aria-label="title + '控制台'" @dblclick="$emit('open-text')">
      <div class="block__bar">
        <span class="block__label">{{ CONSOLE.kicker }}</span>
        <span class="block__actions" @dblclick.stop>
          <button type="button" class="soft-btn soft-btn--bold" @click="quote">{{ CONSOLE.quote }}</button>
        </span>
      </div>

      <div class="console__big-row">
        <InPlaceText class="console__big" :value="big" :label="CONSOLE.toneAria" :placeholder="CONSOLE.toneHolder" :save="saveBig" />
        <button type="button" class="console__big-enter" :aria-label="CONSOLE.openText" :title="CONSOLE.openText" @click.stop="$emit('open-text')" @dblclick.stop>›</button>
      </div>

      <div class="console__caps" role="group" :aria-label="CONSOLE.kicker" @dblclick.stop>
        <button v-for="c in caps" :key="c.id" type="button" class="console__cap" :class="{ 'console__cap--on': c.on }" :aria-pressed="c.on" @click="pick(c.id)">
          <span>{{ c.label }}</span><span v-if="c.count" class="console__badge">{{ c.count }}</span>
        </button>
      </div>

      <div class="console__detail" @dblclick.stop>
        <div class="console__hint-row">
          <span class="block__label console__hint">{{ hint }}</span>
          <span v-if="open === 'mine' && ideaUnsent" class="pl-mk draft">{{ CONSOLE.mineUnsent }}</span>
        </div>

        <template v-if="open === 'mine'">
          <button v-if="!mineEditing" type="button" class="console__mine serif" :class="{ 'console__mine--empty': !idea }" :aria-label="CONSOLE.mineEdit" :title="CONSOLE.mineTip" @click="mineStart">{{ idea || CONSOLE.mineEmpty }}</button>
          <template v-else>
            <textarea ref="mineInput" v-model="mineDraft" class="console__mine-edit" :aria-label="CONSOLE.mineAria" :placeholder="CONSOLE.mineHolder"></textarea>
            <div class="console__mine-foot">
              <span class="console__mine-btns">
                <button type="button" class="soft-btn console__done" @click="mineDone">{{ CONSOLE.mineSave }}</button>
                <button type="button" class="honey console__done" :disabled="!mineDraft.trim()" :title="CONSOLE.mineSendTip" @click="mineSend">{{ CONSOLE.mineSend }}</button>
              </span>
            </div>
          </template>
        </template>

        <div v-else class="console__chips">
          <span v-for="c in chips" :key="c.id" class="console__chip" :style="c.vars">
            <span class="console__chip-tag" aria-hidden="true"></span>
            <span class="serif" :title="c.name">{{ c.name }}</span>
            <button type="button" class="console__chip-quote" :aria-label="CONSOLE.quoteLine(c.name)" @click="quoteLine(c)">{{ CONSOLE.quote }}</button>
            <button type="button" class="console__chip-x" :aria-label="CONSOLE.removeLine(c.name)" @click="dropLine(c.id)">×</button>
          </span>
          <span v-if="!chips.length" class="console__none">{{ CONSOLE.noLines }}</span>
          <button type="button" class="console__add" @click="$emit('open-lines')">{{ CONSOLE.addLine }}</button>
        </div>

        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      </div>
    </section>`,
};
