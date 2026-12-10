import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import BeatBoard from "../components/beats/BeatBoard.js";
import CardBoard from "../components/CardBoard.js";
import ChatPanel from "../components/ChatPanel.js";
import Console from "../components/Console.js";
import CrumbBar from "../components/CrumbBar.js";
import DirectionStart from "../components/directions/DirectionStart.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InlineName from "../components/InlineName.js";
import LineSheet from "../components/lines/LineSheet.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import VolumeToc from "../components/VolumeToc.js";
import { api, errorText } from "../api.js";
import { volumeLabel, volumeTitle } from "../format.js";
import { BEATS, CHAT_SESSIONS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { nodePath, overviewRoute, volumePath } from "../nodes.js";
import { refreshSuggestions } from "../stores/chat.js";
import { novels, UNTITLED } from "../stores/novel.js";

// 整卷页：一个卷纲块加一大框故事卡，旁边和 AI 聊这一卷。卷页固定流程两步：主线、卷纲。
// 节拍表开着时地址带 ?view=beats：左栏卷名、包屑卷名、返回箭头、浏览器后退都换回不带它的地址，自然回到卷纲。
// 主线流程停在审稿时，聊天里建议卡的"看这条线"把中间那张卡换成这条线的线页面（LineSheet，只读）；稿没了（采纳、跳过、重新起草）自动切回，刷新后默认是卷纲。
export default {
  components: { BeatBoard, CardBoard, ChatPanel, Console, CrumbBar, DirectionStart, ErrorNotice, InlineName, LineSheet, OutlineBlock, PageFrame, VolumeToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const volumes = ref(null);
    const outline = ref(null);
    const cards = ref(null);
    const error = ref("");
    const outlineOpen = ref(false);
    const libOpen = ref(false); // 左栏换成线库：控制台的"＋ 加一条线"和目录最下面的"线库"都开它
    const beatsOpen = computed(() => route.query.view === "beats"); // 中间内容区换成节拍表（左边目录不动），跟着地址走
    const beatsTick = ref(0); // 加一，节拍表就重取（聊天里提了节拍、撤销了某一行）
    const adding = ref(false);
    const startedQuestion = ref(""); // 固定流程正停着、但聊天记录里可能没有的那一问（当开场白放），见 load、startMainline
    const starting = ref(false);
    const flowEnded = ref(false); // 固定流程在这次进页面期间刚做完或跳过：不再紧跟着放 openingVolume，流程的结束语已经说过了
    const chat = ref(null);
    const draft = ref(null); // 聊天里正等采纳的主线稿（流程 preview），没有是 null
    const draftOpen = ref(false); // 中间卡正显示这份稿的线页面
    const onDraft = (p) => {
      draft.value = p;
      if (!p) draftOpen.value = false;
    };

    const id = computed(() => route.params.id);
    const vol = computed(() => route.params.vol);
    const novelPath = () => `/novels/${encodeURIComponent(id.value)}`;
    const volPath = () => `${novelPath()}/volumes/${encodeURIComponent(vol.value)}`;

    const beginLoad = latestOnly(); // 换书、换卷后，慢的旧请求不能盖掉新的
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const v = await api("GET", novelPath() + "/volumes");
        if (!isLatest()) return;
        // 地址里的卷不存在（旧链接）：回总览，不显示错误
        if (!v.some((x) => x.id === vol.value)) return void router.replace(overviewRoute(id.value));
        const [o, c] = await Promise.all([api("GET", volPath() + "/outline"), api("GET", volPath() + "/cards")]);
        if (!isLatest()) return;
        // 进页面（不是页面内重取）时主线流程已经停在某一问上：那一问可能只在界面里放过（手动开始时），不在聊天记录里，再放一次。
        // 页面内重取不放：那时这一问刚由聊天流式说过
        if (!outline.value && o.volume_flow === "pending" && o.flow?.phase === "question") startedQuestion.value = o.flow.question;
        if (outline.value?.volume_flow === "pending" && o.volume_flow === "done") flowEnded.value = true;
        [volumes.value, outline.value, cards.value] = [v, o, c];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(
      [id, vol],
      () => {
        volumes.value = outline.value = cards.value = null;
        outlineOpen.value = libOpen.value = draftOpen.value = false;
        startedQuestion.value = "";
        flowEnded.value = false;
        load();
      },
      { immediate: true },
    );

    const loaded = computed(() => !!volumes.value && !!outline.value && !!cards.value);
    const volume = computed(() => volumes.value?.find((v) => v.id === vol.value));
    const hasOutline = computed(() => !!volume.value?.has_outline);
    const label = computed(() => (volume.value ? volumeLabel(volume.value.position) : ""));
    const shownName = computed(() => (volume.value ? volumeTitle(volume.value) : ""));

    // 没有卷纲时内容区放"让 AI 提几个方向"的空状态块；加载完才判断，免得先闪一下
    const loading = computed(() => !loaded.value && !error.value);
    // 固定流程（outline.volume_flow：off / done / pending / waiting，后端 Service.volume_flow_state 判定）：
    // pending 时聊天交给固定流程，开场白是现在要问的那一问：流程没启动用卷纲接口给的第一步（flow_opening）的问题，
    // 第一步是先起草的卷纲（没有问题）时放 outlineFirst；
    // 否则用 startedQuestion（刚点了"现在开始"时是开始接口返回的，进页面时流程已经停在某一问上是那一问，见 load）；
    // 其余时候照旧：没卷纲放 openingVolume（固定流程刚在本页结束时不放）。几句不会同时出现
    const volumeFlow = computed(() => outline.value?.volume_flow ?? "off");
    const opener = computed(() => {
      if (!loaded.value || !volume.value) return "";
      if (volumeFlow.value === "pending") {
        const opening = outline.value.flow_opening;
        return opening?.question || startedQuestion.value || (opening ? CHAT_SESSIONS.outlineFirst : "");
      }
      return hasOutline.value || flowEnded.value ? "" : CHAT_SESSIONS.openingVolume;
    });
    // 流程还没启动时顶替步骤条：从空对话起就有"第 n 步 / 共 2 步：步名"和"跳过这一步"（后端给的第一步）
    const firstStep = computed(() => (volumeFlow.value === "pending" ? outline.value.flow_opening : null));
    // 世界观还没开完书：作者也可以手动开始（启动这一卷的固定流程，后端按还没做完的步排；主线直接给第一问，卷纲直接起草）
    async function startMainline() {
      starting.value = true;
      try {
        const res = await api("POST", novelPath() + "/flows/start", { scope: "volume:" + vol.value });
        startedQuestion.value = res.question || "";
        await load();
      } catch (e) {
        error.value = errorText(e);
      } finally {
        starting.value = false;
      }
    }
    const chatModifier = computed(() =>
      hasOutline.value ? { ref: `outline:${vol.value}`, label: `${shownName.value} · 卷纲` } : null,
    );

    const crumbs = computed(() => {
      if (!loaded.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      if (!beatsOpen.value) return [book, { text: shownName.value }];
      return [book, { text: shownName.value, to: volumePath(id.value, vol.value) }, { text: BEATS.name }];
    });
    // 关节拍表用 replace：关掉之后再按后退，不会又回到节拍表
    const closeBeats = () => router.replace(volumePath(id.value, vol.value));
    const openBeats = () =>
      beatsOpen.value ? closeBeats() : router.push({ path: volumePath(id.value, vol.value), query: { view: "beats" } });
    // 从地址直接进节拍表时也收起卷纲展开页
    watch(beatsOpen, (v) => {
      if (v) outlineOpen.value = false;
    });
    // 聊天里的改动（提了节拍、撤销了合成的卡、采纳了卡）：页面和节拍表一起重取
    const chatChanged = () => {
      beatsTick.value++;
      return load();
    };

    // ---- 写 ----
    async function saveOutline(text) {
      await api("PUT", volPath() + "/outline", { body: text });
      await load();
    }
    async function saveTone(text) {
      await api("PUT", volPath() + "/console", { tone: text });
      await load();
    }
    async function renameVolume(name) {
      await api("PUT", volPath(), { name });
      await load();
    }
    async function removeCard(card) {
      await api("DELETE", `${volPath()}/cards/${encodeURIComponent(card.id)}`);
      await load();
    }
    async function acceptCard(card) {
      await api("POST", `${volPath()}/cards/${encodeURIComponent(card.id)}/accept`);
      refreshSuggestions(); // 聊天里这张卡的建议卡也该收起
      await load();
    }
    async function addVolume() {
      adding.value = true;
      try {
        const made = await api("POST", novelPath() + "/volumes");
        router.push(volumePath(id.value, made.id));
      } catch (e) {
        error.value = errorText(e);
      } finally {
        adding.value = false;
      }
    }

    return {
      UNTITLED, id, vol, volumes, outline, cards, error, loaded, hasOutline, loading, opener, chatModifier, crumbs, label, shownName,
      volume, outlineOpen, libOpen, beatsOpen, beatsTick, adding, openBeats, closeBeats, chatChanged, volConsole: computed(() => volPath() + "/console"), back: computed(() => nodePath(id.value, "world")),
      load, saveOutline, saveTone, renameVolume, removeCard, acceptCard, addVolume,
      volumeFlow, firstStep, starting, startMainline, CS: CHAT_SESSIONS, chat, draft, draftOpen, onDraft, acceptDraft: () => chat.value.acceptDraft(),
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" :on-back="beatsOpen ? closeBeats : null" back-label="回到卷纲" />

      <PageFrame kind="volume" :loading="loading">
        <template #toc>
          <VolumeToc v-if="volumes" :novel-id="id" :volumes="volumes" :current="vol" :back="back" :adding="adding" v-model:lib="libOpen" :beats="beatsOpen" :line-ids="outline?.line_ids ?? []" @add="addVolume" @lines-saved="load" @open-beats="openBeats" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="'volume:' + vol" :modifier="chatModifier" :opener="opener" :flow="outline?.flow ?? null" :opening-question="firstStep" :suggest-volume="vol" ref="chat" @changed="chatChanged" @draft="onDraft" @open-draft="draftOpen = true">
            <template #banner>
              <div v-if="volumeFlow === 'waiting'" class="mlwait" role="note">
                <span class="mlwait__text">{{ CS.mainlineWaiting }}</span>
                <button type="button" class="soft-btn soft-btn--deep mlwait__go" :disabled="starting" @click="startMainline">{{ CS.mainlineStart }}</button>
              </div>
            </template>
          </ChatPanel>
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!loaded" class="page__hint">加载中…</p>

        <LineSheet v-else-if="draftOpen && draft" :novel-id="id" :preview="draft" :busy="!!chat?.busy" :tick="beatsTick" @accept="acceptDraft" @back="draftOpen = false" />

        <BeatBoard v-else-if="beatsOpen" :novel-id="id" :volume="vol" :tick="beatsTick" @cards-changed="load" />

        <template v-else>
          <div v-if="!outlineOpen" class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">正文创作</span>
            <h1 class="doc-head__title">
              <InlineName :value="volume.name" label="卷名" placeholder="给这一卷起个名字" :save="renameVolume">
                <span class="inline-name__text" :class="{ untitled: !volume.name }">{{ volume.name || UNTITLED }}</span><span class="inline-name__no">{{ label }}</span>
              </InlineName>
            </h1>
          </div></div>

          <Console v-if="hasOutline && !outlineOpen" :key="'console-' + vol" kind="volume" :novel-id="id" accent="forest" title="卷纲" :target="'outline:' + vol" :scope="'volume:' + vol"
                   :console-url="volConsole" :big="outline.tone" :idea="outline.idea" :lines="outline.line_ids" :save-big="saveTone"
                   @saved="load" @open-lines="libOpen = true" @open-text="outlineOpen = true">
            <template #actions><DirectionStart variant="button" again :novel-id="id" :volume="vol" :scope="'volume:' + vol" /></template>
          </Console>
          <OutlineBlock v-else-if="hasOutline" :key="vol" v-model:expanded="outlineOpen" class="vol-outline" accent="forest" title="卷纲" :kicker="shownName"
                        :text="outline.text" :preview="outline.preview" :target="'outline:' + vol" :save="saveOutline" />
          <DirectionStart v-else :key="'dir-' + vol" variant="block" :novel-id="id" :volume="vol" :scope="'volume:' + vol" @changed="load" />

          <CardBoard v-if="!outlineOpen" :novel-id="id" :volume="vol" :cards="cards" :remove="removeCard" :accept="acceptCard" />
        </template>
      </PageFrame>
    </div>`,
};
