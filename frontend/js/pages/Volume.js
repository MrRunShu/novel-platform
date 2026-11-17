import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardBoard from "../components/CardBoard.js";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InlineName from "../components/InlineName.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import VolumeToc from "../components/VolumeToc.js";
import { api, errorText } from "../api.js";
import { volumeLabel, volumeTitle } from "../format.js";
import { latestOnly } from "../latest.js";
import { nodePath, overviewRoute, volumePath } from "../nodes.js";
import { reportPosition } from "../position.js";
import { novels } from "../stores/novel.js";

// 整卷页：一个卷纲块加一大框故事卡。这一卷还没有卷纲时只有聊天，并自动开始"写卷纲"的流程。
export default {
  components: { CardBoard, ChatPanel, CrumbBar, ErrorNotice, InlineName, OutlineBlock, PageFrame, VolumeToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const volumes = ref(null);
    const outline = ref(null);
    const cards = ref(null);
    const error = ref("");
    const outlineOpen = ref(false);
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
        outlineOpen.value = false;
        load();
      },
      { immediate: true },
    );

    const loaded = computed(() => !!volumes.value && !!outline.value && !!cards.value);
    const volume = computed(() => volumes.value?.find((v) => v.id === vol.value));
    const hasOutline = computed(() => !!volume.value?.has_outline);
    const label = computed(() => (volume.value ? volumeLabel(volume.value.position) : ""));
    const shownName = computed(() => (volume.value ? volumeTitle(volume.value) : ""));

    // 没有卷纲时只留聊天（聊天优先），聊天里问一句"现在聊聊吗"；加载完才判断（loading 时显示占位），免得先闪一下
    const loading = computed(() => !loaded.value && !error.value);
    const hasContent = computed(() => !loaded.value || hasOutline.value);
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
      return [book, { text: shownName.value }];
    });
    const positionLabel = computed(() => (loaded.value ? `正文创作 · ${shownName.value}` : ""));
    watch([positionLabel, () => route.fullPath], () => {
      if (positionLabel.value) reportPosition(route, positionLabel.value);
    }, { immediate: true });

    // ---- 写 ----
    async function saveOutline(text) {
      await api("PUT", volPath() + "/outline", { body: text });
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
      id, vol, volumes, outline, cards, error, loaded, hasOutline, hasContent, loading, steps, offer, chatModifier, crumbs, label,
      volume, outlineOpen, adding, back: computed(() => nodePath(id.value, "world")),
      load, saveOutline, renameVolume, removeCard, addVolume,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="volume" :has-content="hasContent" :loading="loading">
        <template #toc>
          <VolumeToc v-if="volumes" :novel-id="id" :volumes="volumes" :current="vol" :back="back" :adding="adding" @add="addVolume" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="'volume:' + vol" :modifier="chatModifier" flow :steps="steps" :ready="!loading" :offer="offer" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!loaded" class="page__hint">加载中…</p>

        <template v-else>
          <div v-if="!outlineOpen" class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">正文创作</span>
            <h1 class="doc-head__title">
              <InlineName :value="volume.name" label="卷名" placeholder="给这一卷起个名字" :save="renameVolume">
                {{ volume.name || label }}<span v-if="volume.name" class="doc-head__no">{{ label }}</span>
              </InlineName>
            </h1>
          </div></div>

          <OutlineBlock v-if="hasOutline" :key="vol" v-model:expanded="outlineOpen" class="vol-outline" accent="forest" title="卷纲" :kicker="shownName"
                        :text="outline.text" :preview="outline.preview" :target="'outline:' + vol" :save="saveOutline" />

          <CardBoard v-if="!outlineOpen" :novel-id="id" :volume="vol" :cards="cards" :remove="removeCard" />
        </template>
      </PageFrame>
    </div>`,
};
