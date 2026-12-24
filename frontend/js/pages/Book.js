import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import ErrorNotice from "../components/ErrorNotice.js";
import { api, errorText } from "../api.js";
import { volumeTitle } from "../format.js";
import { BOOK } from "../labels.js";
import { latestOnly } from "../latest.js";
import { cardRoute, overviewRoute } from "../nodes.js";

// 正文页：按卷、按卡顺序从头读到尾。章号和哪些章能读都由后端现算（GET /book），这里只排版。
// 标题栏和目录不跟着正文滚；点目录跳到那一章，点正文里的章名回写章页改。
export default {
  components: { ErrorNotice },
  setup() {
    const route = useRoute();
    const data = ref(null);
    const error = ref("");
    const id = computed(() => route.params.id);
    const path = () => `/novels/${encodeURIComponent(id.value)}`;

    const beginLoad = latestOnly(); // 换书时慢的旧请求不能盖掉新的
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const book = await api("GET", path() + "/book");
        if (isLatest()) data.value = book;
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(id, () => { data.value = null; load(); }, { immediate: true });

    // 「改过」是整张卡的事，只标在这张卡的第一项上
    const volumes = computed(() =>
      (data.value?.volumes ?? []).map((v) => ({
        id: v.id,
        name: volumeTitle(v),
        items: v.items.map((x, i) => ({
          ...x,
          key: x.chapter_id ?? x.card_id,
          marked: x.changed && v.items[i - 1]?.card_id !== x.card_id,
          to: x.kind === "chapter" ? `${cardRoute(id.value, v.id, x.card_id)}?chapter=${x.chapter_id}` : "",
        })),
      })),
    );
    const jump = (key) => document.getElementById(`read-${key}`)?.scrollIntoView({ block: "start" });
    const exportUrl = computed(() => `/api${path()}/book.txt`);
    const back = computed(() => overviewRoute(id.value));

    return { data, error, load, volumes, jump, exportUrl, back, B: BOOK };
  },
  template: `
    <div class="page page--tight page--fit">
      <div class="reader__head">
        <div class="page__head">
          <router-link class="page__crumb reader__back" :to="back">{{ B.back }}</router-link>
          <h1 class="page__title">{{ B.title }}</h1>
        </div>
        <a v-if="volumes.length" class="soft-btn soft-btn--bold reader__export" :href="exportUrl" download>{{ B.export }}</a>
      </div>

      <ErrorNotice v-if="error" :text="error" @retry="load" />
      <p v-else-if="!data" class="page__hint">加载中…</p>
      <p v-else-if="!volumes.length" class="page__hint">{{ B.empty }}</p>

      <div v-else class="reader__body">
        <nav class="reader__toc" :aria-label="B.toc">
          <template v-for="v in volumes" :key="v.id">
            <span class="reader__tocvol" :title="v.name">{{ v.name }}</span>
            <template v-for="x in v.items" :key="x.key">
              <button v-if="x.kind === 'chapter'" type="button" class="reader__tocitem" :title="B.chapter(x.number, x.title)" @click="jump(x.key)">{{ B.chapter(x.number, x.title) }}</button>
            </template>
          </template>
        </nav>

        <article class="reader__text">
          <section v-for="v in volumes" :key="v.id" class="reader__vol">
            <h2 class="reader__volname">{{ v.name }}</h2>
            <div v-for="x in v.items" :key="x.key" :id="'read-' + x.key" class="reader__item">
              <span v-if="x.marked" class="pill-tag reader__mark">{{ B.changed }}</span>
              <template v-if="x.kind === 'chapter'">
                <h3 class="reader__title"><router-link :to="x.to">{{ B.chapter(x.number, x.title) }}</router-link></h3>
                <p class="reader__para">{{ x.body }}</p>
              </template>
              <p v-else class="reader__gap">{{ x.kind === 'unwritten' ? B.unwritten(x.number) : B.unmerged(x.card_title) }}</p>
            </div>
          </section>
        </article>
      </div>
    </div>`,
};
