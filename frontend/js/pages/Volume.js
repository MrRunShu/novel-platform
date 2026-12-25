import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import CardBoard from "../components/CardBoard.js";
import ChatPanel from "../components/ChatPanel.js";
import Console from "../components/Console.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InlineName from "../components/InlineName.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import VolumeToc from "../components/VolumeToc.js";
import { api, errorText } from "../api.js";
import { volumeLabel, volumeTitle } from "../format.js";
import { CHAT_SESSIONS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { nodePath, overviewRoute, volumePath } from "../nodes.js";
import { refreshSuggestions } from "../stores/chat.js";
import { novels, UNTITLED } from "../stores/novel.js";

// 整卷页：一个卷纲块加一大框故事卡，旁边和 AI 聊这一卷。卷纲空着时也在，点开就能自己写。
export default {
  components: { CardBoard, ChatPanel, Console, CrumbBar, ErrorNotice, InlineName, OutlineBlock, PageFrame, VolumeToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const volumes = ref(null);
    const outline = ref(null);
    const cards = ref(null);
    const error = ref("");
    const outlineOpen = ref(false);
    const libOpen = ref(false); // 左栏换成线库：控制台的"＋ 加一条线"和目录最下面的"线库"都开它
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
        if (!isLatest()) return;
        [volumes.value, outline.value, cards.value] = [v, o, c];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(
      [id, vol],
      () => {
        volumes.value = outline.value = cards.value = null;
        outlineOpen.value = libOpen.value = false;
        load();
      },
      { immediate: true },
    );

    const loaded = computed(() => !!volumes.value && !!outline.value && !!cards.value);
    const volume = computed(() => volumes.value?.find((v) => v.id === vol.value));
    const hasOutline = computed(() => !!volume.value?.has_outline);
    const label = computed(() => (volume.value ? volumeLabel(volume.value.position) : ""));
    const shownName = computed(() => (volume.value ? volumeTitle(volume.value) : ""));

    const loading = computed(() => !loaded.value && !error.value);
    const opener = computed(() => (loaded.value && !hasOutline.value ? CHAT_SESSIONS.openingVolume : ""));
    const chatModifier = computed(() =>
      hasOutline.value ? { ref: `outline:${vol.value}`, label: `${shownName.value} · 卷纲` } : null,
    );

    const crumbs = computed(() => {
      if (!loaded.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      return [book, { text: shownName.value }];
    });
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
      volume, outlineOpen, libOpen, adding, volConsole: computed(() => volPath() + "/console"), back: computed(() => nodePath(id.value, "world")),
      load, saveOutline, saveTone, renameVolume, removeCard, acceptCard, addVolume,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="volume" :loading="loading">
        <template #toc>
          <VolumeToc v-if="volumes" :novel-id="id" :volumes="volumes" :current="vol" :back="back" :adding="adding" v-model:lib="libOpen" :line-ids="outline?.line_ids ?? []" @add="addVolume" @lines-saved="load" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" :scope="'volume:' + vol" :modifier="chatModifier" :opener="opener" :suggest-volume="vol" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!loaded" class="page__hint">加载中…</p>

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
                   @saved="load" @open-lines="libOpen = true" @open-text="outlineOpen = true" />
          <OutlineBlock v-else :key="vol" v-model:expanded="outlineOpen" class="vol-outline" accent="forest" title="卷纲" :kicker="shownName"
                        :text="outline.text" :preview="outline.preview" :target="'outline:' + vol" :save="saveOutline" />

          <CardBoard v-if="!outlineOpen" :novel-id="id" :volume="vol" :cards="cards" :remove="removeCard" :accept="acceptCard" />
        </template>
      </PageFrame>
    </div>`,
};
