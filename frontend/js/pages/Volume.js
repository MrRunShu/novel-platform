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
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import VolumeToc from "../components/VolumeToc.js";
import { api, errorText } from "../api.js";
import { volumeLabel, volumeTitle } from "../format.js";
import { BEATS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { nodePath, overviewRoute, volumePath } from "../nodes.js";
import { refreshSuggestions } from "../stores/chat.js";
import { novels, UNTITLED } from "../stores/novel.js";

// 整卷页：一个卷纲块加一大框故事卡。这一卷还没有卷纲时只有聊天，并自动开始"写卷纲"的流程。
export default {
  components: { BeatBoard, CardBoard, ChatPanel, Console, CrumbBar, DirectionStart, ErrorNotice, InlineName, OutlineBlock, PageFrame, VolumeToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const volumes = ref(null);
    const outline = ref(null);
    const cards = ref(null);
    const error = ref("");
    const outlineOpen = ref(false);
    const libOpen = ref(false); // 左栏换成线库：控制台的"＋ 加一条线"和目录最下面的"线库"都开它
    const beatsOpen = ref(false); // 中间内容区换成节拍表（左边目录不动）
    const beatsTick = ref(0); // 加一，节拍表就重取（聊天里提了节拍、撤销了某一行）
    const adding = ref(false);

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
        if (isLatest()) [volumes.value, outline.value, cards.value] = [v, o, c];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(
      [id, vol],
      () => {
        volumes.value = outline.value = cards.value = null;
        outlineOpen.value = libOpen.value = beatsOpen.value = false;
        load();
      },
      { immediate: true },
    );

    const loaded = computed(() => !!volumes.value && !!outline.value && !!cards.value);
    const volume = computed(() => volumes.value?.find((v) => v.id === vol.value));
    const hasOutline = computed(() => !!volume.value?.has_outline);
    const label = computed(() => (volume.value ? volumeLabel(volume.value.position) : ""));
    const shownName = computed(() => (volume.value ? volumeTitle(volume.value) : ""));

    // 没有卷纲时内容区放"让 AI 提几个方向"的空状态块，聊天里仍问一句"现在聊聊吗"（问答是另一条路）；加载完才判断，免得先闪一下
    const loading = computed(() => !loaded.value && !error.value);
    const steps = computed(() => [{ id: "outline", title: "卷纲", done: hasOutline.value }]);
    const offer = computed(() =>
      loaded.value && volume.value && !hasOutline.value
        ? { ask: { text: "这一卷还没有卷纲，现在聊聊吗？", label: "聊聊" }, resume: null }
        : null,
    );
    const chatModifier = computed(() =>
      hasOutline.value ? { ref: `outline:${vol.value}`, label: `${shownName.value} · 卷纲` } : null,
    );

    const crumbs = computed(() => {
      if (!loaded.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      return [book, { text: beatsOpen.value ? `${shownName.value} / ${BEATS.name}` : shownName.value }];
    });
    const openBeats = () => {
      outlineOpen.value = false;
      beatsOpen.value = !beatsOpen.value;
    };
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
      UNTITLED, id, vol, volumes, outline, cards, error, loaded, hasOutline, loading, steps, offer, chatModifier, crumbs, label, shownName,
      volume, outlineOpen, libOpen, beatsOpen, beatsTick, adding, openBeats, chatChanged, volConsole: computed(() => volPath() + "/console"), back: computed(() => nodePath(id.value, "world")),
      load, saveOutline, saveTone, renameVolume, removeCard, acceptCard, addVolume,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" :on-back="beatsOpen ? () => (beatsOpen = false) : null" back-label="回到卷纲" />

      <PageFrame kind="volume" :loading="loading">
        <template #toc>
          <VolumeToc v-if="volumes" :novel-id="id" :volumes="volumes" :current="vol" :back="back" :adding="adding" v-model:lib="libOpen" :beats="beatsOpen" :line-ids="outline?.line_ids ?? []" @add="addVolume" @lines-saved="load" @open-beats="openBeats" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="'volume:' + vol" :modifier="chatModifier" flow :steps="steps" :ready="!loading" :offer="offer" :suggest-volume="vol" :volume-name="shownName" @changed="chatChanged" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!loaded" class="page__hint">加载中…</p>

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
