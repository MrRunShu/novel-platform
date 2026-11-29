import { computed, reactive, ref, watch } from "vue";
import AbilityModule from "./AbilityModule.js";
import AbilityRules from "./AbilityRules.js";
import AbilitySystem from "./AbilitySystem.js";
import OutlineBlock from "../OutlineBlock.js";
import PendingActions from "../PendingActions.js";
import { useAbilities } from "../../abilities/abilitiesSession.js";
import { errorText } from "../../api.js";
import { resolveRef } from "../../abilities/abilityTree.js";
import { useAbilityProposal } from "../../abilities/abilityProposal.js";
import { ABILITIES, LINES } from "../../labels.js";
import { readStored, writeStored } from "../../storage.js";
import { askChat, chat } from "../../stores/chat.js";

// "能力与规则"这份世界观设定的整页（Node.js 识别到这份设定时用它代替普通的纲块页）：
// 标题行（带"现实向"小开关）、纲块"力量体系介绍"（正文就是这份设定的概述）、力量体系和规则两个带胶囊开关的大框；
// 现实向打开后只剩"超常设定"。力量体系、规则的内容整份读写 /abilities；两个大框开没开只是这台浏览器上的折叠，不存后端。
export default {
  components: { AbilityModule, AbilityRules, AbilitySystem, OutlineBlock, PendingActions },
  props: {
    novelId: { type: String, required: true },
    doc: { type: Object, required: true }, // 世界观设定：{id, name, category, text}
    accent: { type: String, default: "graphite" },
    target: { type: String, required: true }, // 引用时带给聊天的 ref
    save: { type: Function, required: true }, // (text) => Promise：存这份设定的正文
    introOpen: { type: Boolean, default: false },
    focusRef: { type: Array, default: null }, // 人物页点等级跳过来时要圈出的那一级（引用：体系 id、项 id…）
  },
  emits: ["update:introOpen", "changed"],
  setup(props, { emit }) {
    const L = ABILITIES;
    const { doc: data, error, load, refresh, update } = useAbilities(() => props.novelId);
    watch(() => props.novelId, () => load(), { immediate: true });
    watch(() => chat.suggestTick, refresh); // 聊天里采纳、撤销之后这一页跟着变
    // AI 提的待确认修改：和聊天里的建议卡同一份；采纳后设定正文（概述）也可能变，让上层重取
    const ai = useAbilityProposal(() => props.novelId, () => true, { changed: () => emit("changed") });
    // "让 AI 搭／写"：把这句话作为作者说的话发进世界观聊天，并附一条说明让 AI 走提议
    const askAi = (text) => askChat(props.novelId, "world", text, [ABILITIES.proposal.note]);

    const foldKey = computed(() => `novel-platform.abilities.${props.novelId}`);
    const open = reactive({ system: true, rules: true });
    watch(foldKey, (key) => {
      try {
        Object.assign(open, { system: true, rules: true }, JSON.parse(readStored(key)));
      } catch {
        /* 存的不是合法 JSON：当没记过 */
      }
    }, { immediate: true });
    const toggle = (name) => {
      open[name] = !open[name];
      writeStored(foldKey.value, JSON.stringify(open));
    };

    // 引用对得上就让大框展开并把力量体系切到那一级；对不上（体系或项被删了）提示一句。同一个引用只处理一次，免得改动后又被拉回去
    const focus = ref(null); // {path}：新对象才会触发力量体系去切
    const gone = ref(false);
    let applied = null;
    watch(
      () => [props.focusRef, data.value],
      ([wanted, abilities]) => {
        if (!wanted || !abilities || applied === wanted) return;
        applied = wanted;
        const { ok, path } = resolveRef(abilities, wanted);
        gone.value = !ok;
        if (!ok) return;
        open.system = true;
        emit("update:introOpen", false);
        focus.value = { path };
      },
      { immediate: true },
    );

    async function flip() {
      try {
        await update((d) => (d.realistic = !d.realistic));
        error.value = "";
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const saveSupernatural = (text) => update((d) => (d.supernatural = text));
    return { L, LINES, data, error, load, update, open, toggle, flip, saveSupernatural, focus, gone, ai, askAi };
  },
  template: `
    <div class="abil">
      <div v-if="ai.proposal.value" class="lcand abil-pend" role="status">
        <span class="lcand__main">
          <span class="lcand__head"><span class="lcand__name">{{ L.proposal.name }}</span><span class="lcand__badge">{{ L.proposal.badge }}</span></span>
          <span class="lcand__role">{{ ai.proposal.value.summary }}</span>
          <ul class="abil-pend__points"><li v-for="(point, i) in ai.proposal.value.points" :key="i">{{ point }}</li></ul>
        </span>
        <PendingActions :novel-id="novelId" base="/abilities/proposal" @done="ai.settle" />
      </div>
      <div v-if="!introOpen" class="doc-head abil-head">
        <div class="doc-head__text"><span class="doc-head__kicker">{{ doc.category }}</span><h1 class="doc-head__title" :title="doc.name">{{ doc.name }}</h1></div>
        <button v-if="data" type="button" role="switch" class="abil-real" :class="{ 'abil-real--on': data.realistic }" :aria-checked="data.realistic" :title="L.realisticTip" @click="flip">
          <span>{{ L.realistic }}</span><span class="abil-switch" :class="{ 'abil-switch--on': data.realistic }" aria-hidden="true"><span class="abil-switch__knob"></span></span>
        </button>
      </div>
      <OutlineBlock :key="doc.id" :expanded="introOpen" :accent="accent" :title="L.introTitle" :kicker="doc.name" :text="doc.text" :target="target" :save="save"
                    @update:expanded="$emit('update:introOpen', $event)" />
      <template v-if="!introOpen">
        <p v-if="error" class="form-error" role="alert">{{ error }} <button v-if="!data" type="button" class="soft-btn" @click="load">重试</button></p>
        <p v-if="!data && !error" class="page__hint">加载中…</p>
        <p v-if="gone" class="abil-gone" role="status"><span>{{ L.gradeGone }}</span><button type="button" class="abil-gone__x" :aria-label="L.cancel" @click="gone = false">×</button></p>
        <template v-if="data?.realistic">
          <OutlineBlock :key="'real' + doc.id" accent="graphite" :title="L.supernatural" :text="data.supernatural" :target="target" :save="saveSupernatural" />
          <div class="abil-realnote">{{ L.realisticNote }}</div>
        </template>
        <template v-else-if="data">
          <AbilitySystem :doc="data" :update="update" :target="target" :ask="askAi" :on="open.system" :focus="focus" @toggle="toggle('system')" />
          <AbilityModule :title="L.rules.title" :note="L.rules.hint" :on="open.rules" :switch-aria="L.rules.switchAria" @toggle="toggle('rules')">
            <AbilityRules :rules="data.rules" :update="update" :target="target" :ask="askAi" />
          </AbilityModule>
        </template>
      </template>
    </div>`,
};
