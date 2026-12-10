import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import LineTrack from "../lines/LineTrack.js";
import PersonResources from "./PersonResources.js";
import PersonStates from "./PersonStates.js";
import { api, errorText } from "../../api.js";
import { PERSON } from "../../labels.js";
import { latestOnly } from "../../latest.js";
import { lineVars } from "../../lines/lineColors.js";
import { linesPath } from "../../nodes.js";
import { chat } from "../../stores/chat.js";

// 人物页简介下面的三块：状态、资源、相关的线（画布 WorldView2）。数据是一份 GET /people/{id}/sheet；
// 三块各自改完都只发 changed，这里重新取一次并告诉页面（派系里的"资源 N"、线色点也要跟着变）。
// 相关的线是线库栏那样的紧凑行（同一套 .lib__* 样式），双击跳到线库页并展开那条线。
export default {
  components: { LineTrack, PersonResources, PersonStates },
  props: {
    novelId: { type: String, required: true },
    personId: { type: String, required: true },
    abilitiesDocId: { type: String, default: "" }, // "能力与规则"那份设定的 id：等级点一下跳过去
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const router = useRouter();
    const sheet = ref(null);
    const nodes = ref({}); // 线 id -> 最近几个节点收没收这条线（sheet 里的线只有名字和作用）
    const abilities = ref(null); // 整份能力与规则：状态、资源的等级文字由它算；取不到就按存下的文字显示
    const error = ref("");
    const beginLoad = latestOnly();
    async function load() {
      const isLatest = beginLoad();
      const base = `/novels/${encodeURIComponent(props.novelId)}`;
      try {
        const [s, all, abil] = await Promise.all([
          api("GET", `${base}/people/${encodeURIComponent(props.personId)}/sheet`),
          api("GET", `${base}/lines`),
          api("GET", `${base}/abilities`).catch(() => null),
        ]);
        if (!isLatest()) return;
        sheet.value = s;
        abilities.value = abil;
        nodes.value = Object.fromEntries(all.map((l) => [l.id, l.recent_nodes]));
        error.value = "";
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(() => props.personId, () => ((sheet.value = null), load()), { immediate: true });
    watch(() => chat.suggestTick, load); // 聊天里提了待确认的资源、状态
    const changed = () => load().then(() => emit("changed"));

    const lines = computed(() => (sheet.value?.lines ?? []).map((l) => ({ ...l, vars: lineVars(l.serial), nodes: nodes.value[l.id] ?? [] })));
    const jump = (l) => router.push(linesPath(props.novelId, l.id));
    return { P: PERSON.lines, sheet, abilities, error, lines, changed, jump };
  },
  template: `
    <div class="psheet">
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <template v-if="sheet">
        <PersonStates :novel-id="novelId" :person-id="personId" :states="sheet.states" :pending="sheet.pending_states" :abilities="abilities" :abilities-doc-id="abilitiesDocId" @changed="changed" />
        <PersonResources :novel-id="novelId" :person-id="personId" :resources="sheet.resources" :abilities="abilities" :abilities-doc-id="abilitiesDocId" @changed="changed" />
        <section class="psec" aria-label="相关的线">
          <div class="psec__head"><span class="psec__title" role="heading" aria-level="2">{{ P.title }}</span><span class="psec__hint">{{ P.hint }}</span></div>
          <div v-for="l in lines" :key="l.id" class="lib__row psheet__line" :style="l.vars" :title="P.tip" @dblclick="jump(l)">
            <div class="lib__head">
              <span class="lib__tag" aria-hidden="true"></span>
              <span class="lib__text"><span class="lib__name">{{ l.name }}</span><span class="lib__role">{{ l.role }}</span></span>
            </div>
            <LineTrack class="lib__track" :nodes="l.nodes" :closed="!l.open" />
          </div>
          <p v-if="!lines.length" class="psec__empty">{{ P.empty }}</p>
        </section>
      </template>
    </div>`,
};
