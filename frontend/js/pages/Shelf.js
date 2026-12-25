import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/Icon.js";
import InlineName from "../components/InlineName.js";
import ErrorNotice from "../components/ErrorNotice.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import PopMenu from "../components/PopMenu.js";
import { errorText } from "../api.js";
import { dateOnly } from "../format.js";
import { worldRoute } from "../nodes.js";
import { createPicker } from "../worldQuotes.js";
import { novels, loadNovels, createBlankNovel, newBook, renameNovel, deleteNovel, bookTitle, isUntitled } from "../stores/novel.js";

const COVER_THEMES = 4; // 样式见 tokens.css 的 .cover-0 ~ .cover-3

// "世界观 2 / 5 站 · 故事卡 3 张 · 已写 7 章"；cards/chapters 为 null（数不出来）时省略该段
function progressText({ world_done, world_total, cards, chapters }) {
  const worldDone = world_total > 0 && world_done >= world_total;
  const parts = [];
  if (worldDone) parts.push("世界观已完成");
  else if (world_done > 0) parts.push(`世界观 ${world_done} / ${world_total} 站`);
  if (cards > 0) parts.push(`故事卡 ${cards} 张`);
  else if (cards === 0 && worldDone) parts.push("还没有故事卡");
  if (chapters > 0) parts.push(`已写 ${chapters} 章`);
  return parts.join(" · ") || "还没开始";
}

const percent = ({ world_done, world_total }) => (world_total > 0 ? Math.min(100, Math.round((world_done / world_total) * 100)) : 0);

// 问候按本地时间
function greeting(now = new Date()) {
  const h = now.getHours();
  const word = h >= 5 && h < 11 ? "早上好" : h >= 11 && h < 18 ? "下午好" : "晚上好";
  return `${word}，今天想写点什么`;
}

// 迷你书脊：每卷一条，高度随这一卷的章数；最后一卷用文字色。没有任何卷数据的空书是一条虚线空脊
const SPINE_BASE = 14;
const SPINE_PER_CHAPTER = 5;
const SPINE_MAX = 44;
function spines(volumeChapters) {
  if (!volumeChapters?.length) return [{ height: 12, kind: "empty" }];
  return volumeChapters.map((n, i) => ({
    height: Math.min(SPINE_MAX, SPINE_BASE + n * SPINE_PER_CHAPTER),
    kind: i === volumeChapters.length - 1 ? "last" : "",
  }));
}

// "新建一本"卡里浮现的题材台词：6 句装饰，按 [左%, 上%, 字号, 颜色] 错开摆放，每句 24 秒一轮，每轮开头换一句新的
const SLOGAN_SLOTS = [
  [2, 4, 16, "var(--deep)"],
  [42, 12, 14, "var(--mid-green)"],
  [6, 38, 15, "var(--slogan-mid)"],
  [40, 46, 14, "var(--deep)"],
  [0, 68, 16, "var(--mid-green)"],
  [38, 78, 14, "var(--quote-s)"],
].map(([left, top, size, color], k) => ({
  style: { left: `${left}%`, top: `${top}%`, fontSize: `${size}px`, color, animationDelay: `${-k * 4}s` },
}));
const SLOGAN_RECENT_KEEP = 20;

const byNewest = (key) => (a, b) => key(b).localeCompare(key(a)) || b.created_at.localeCompare(a.created_at) || b.novel_id.localeCompare(a.novel_id);

export default {
  components: { Icon, InlineName, ErrorNotice, ConfirmDialog, PopMenu },
  setup() {
    const router = useRouter();
    onMounted(loadNovels);

    // 按最近打开排（没打开过的按创建时间），时间相同再按创建时间、id，顺序才确定。
    // 颜色按创建顺序分：换了排位书也不变色
    const books = computed(() =>
      novels.list
        .map((b, i) => ({ ...b, theme: `cover-${i % COVER_THEMES}` }))
        .sort(byNewest((b) => b.last_opened ?? b.created_at))
        .map((b, i) => ({
          ...b,
          name: bookTitle(b, novels.list),
          untitled: isUntitled(b),
          href: `#/n/${encodeURIComponent(b.novel_id)}`,
          date: dateOnly(b.created_at),
          progressText: progressText(b.progress),
          pct: percent(b.progress),
          last: i === 0 && !!b.last_opened, // 上次打开的那本：放大、带"上次"药丸
          spines: spines(b.volume_chapters),
          stats: [
            { value: `${b.progress.world_done}/${b.progress.world_total}`, unit: "世界观" },
            { value: b.progress.volumes, unit: "卷" },
            { value: b.progress.chapters ?? 0, unit: "章" },
          ],
          delay: `${i * 60}ms`, // 依次立起
        })),
    );
    const greet = greeting();

    // ---- 新建：书名以后再起，直接进世界观 ----
    async function create() {
      const id = await createBlankNovel();
      if (id) await router.push(worldRoute(id)); // 新书先进世界观，在那里和 AI 聊着开书
    }

    // ---- 新建卡里的台词：只是装饰，不可点；每个槽位每轮开头从 60 句里重抽 ----
    const pick = createPicker(SLOGAN_RECENT_KEEP);
    const slogans = ref([]);
    SLOGAN_SLOTS.forEach(() => slogans.value.push(pick(slogans.value)));
    const redraw = (i) => (slogans.value[i] = pick(slogans.value));

    // ---- 删除：确认框；改名是封面上的行内编辑 ----
    const dialog = ref(null); // {book, busy, error}
    const openDelete = (book) => (dialog.value = { book, busy: false, error: "" });
    const closeDialog = () => (dialog.value = null);
    async function confirmDelete() {
      const d = dialog.value;
      d.busy = true;
      d.error = "";
      try {
        await deleteNovel(d.book.novel_id);
        closeDialog();
      } catch (e) {
        d.error = errorText(e);
        d.busy = false;
      }
    }

    // 改名保存后书列表刷新（书名可以为空）；"⋯"菜单里的"改名"和铅笔进同一个行内编辑
    const rename = (book, title) => renameNovel(book.novel_id, title);
    const editors = {};
    const setEditor = (id, el) => (el ? (editors[id] = el) : delete editors[id]);
    const startRename = (book) => editors[book.novel_id]?.start();

    // 封面是进入链接：点名字那一行单击延后一拍再进，给双击改名留出时间；点铅笔和编辑框不进
    let openTimer = 0;
    function titleClick(e, book) {
      if (e.target.closest(".inline-name__pen, .inline-name__edit")) return;
      clearTimeout(openTimer);
      openTimer = setTimeout(() => router.push(book.href.slice(1)), 250);
    }
    const titleDblclick = () => clearTimeout(openTimer);
    onBeforeUnmount(() => clearTimeout(openTimer));

    const listError = computed(() => (novels.error ? errorText(novels.error) : ""));

    return {
      books, novels, greet, listError, loadNovels, newBook, create, SLOGAN_SLOTS, slogans, redraw,
      titleClick, titleDblclick, rename, setEditor, startRename, dialog, openDelete, closeDialog, confirmDelete,
    };
  },
  template: `
    <div class="page page--shelf">
      <div class="shelf-glow" aria-hidden="true"><div class="shelf-glow__a"></div><div class="shelf-glow__b"></div></div>
      <div class="shelf-head">
        <h1 class="page__title">{{ greet }}</h1>
        <span class="shelf-head__count">书架 共 {{ books.length }} 本</span>
      </div>

      <ErrorNotice v-if="listError" :text="listError" @retry="loadNovels" />

      <div class="shelf">
        <article v-for="b in books" :key="b.novel_id" class="book" :class="[b.theme, { 'book--feat': b.last }]" :style="{ animationDelay: b.delay }">
          <div class="book__cover">
            <a class="book__open" :href="b.href" :aria-label="'进入《' + b.name + '》'"></a>
            <span class="book__meta">
              <span class="book__date">创建于 {{ b.date }}</span>
              <span v-if="b.last" class="book__last">上次</span>
            </span>
            <span class="book__spines" aria-hidden="true">
              <span v-for="(sp, i) in b.spines" :key="i" class="book__spine" :class="sp.kind && 'book__spine--' + sp.kind" :style="{ height: sp.height + 'px' }"></span>
            </span>
            <span class="book__leaf"><Icon name="leaf" :size="56" /></span>
            <div class="book__title" @click="titleClick($event, b)" @dblclick="titleDblclick">
              <InlineName :ref="(el) => setEditor(b.novel_id, el)" :value="b.title" label="书名" placeholder="给这本书起个名" :save="(t) => rename(b, t)">
                <span class="inline-name__text" :class="{ untitled: b.untitled }">{{ b.name }}</span>
              </InlineName>
            </div>
          </div>
          <PopMenu class="book__more" align="right" :width="140" down menu>
            <template #trigger="{ open, toggle }">
              <button type="button" class="book__more-btn" aria-label="更多：改名、删除" aria-haspopup="menu" :aria-expanded="open" @click="toggle">⋯</button>
            </template>
            <template #default="{ close }">
              <button type="button" class="pop__item" role="menuitem" @click="close(); startRename(b)">改名</button>
              <button type="button" class="pop__item pop__item--delete" role="menuitem" @click="close(); openDelete(b)">删除</button>
            </template>
          </PopMenu>
          <div class="book__body">
            <div class="book__info">
              <div v-if="b.last" class="book__stats">
                <span v-for="st in b.stats" :key="st.unit"><span class="num book__stat">{{ st.value }}</span><span class="book__unit">{{ st.unit }}</span></span>
              </div>
              <span class="book__progress" :title="b.progressText">{{ b.progressText }}</span>
              <div class="bar"><div class="bar__fill" :style="{ width: b.pct + '%' }"></div></div>
            </div>
            <a class="enter" :href="b.href" :aria-label="'进入《' + b.name + '》'"><Icon name="arrow" /></a>
          </div>
        </article>

        <div class="new-book">
          <span class="new-book__title">新建一本</span>
          <span class="new-book__hint">先从一句想法开始就行，书名没想好也没关系，以后随时可以起。</span>
          <div class="sbox" aria-hidden="true">
            <span v-for="(slot, i) in SLOGAN_SLOTS" :key="i" class="sbox__w" :style="slot.style" @animationiteration="redraw(i)">{{ slogans[i] }}</span>
          </div>
          <ErrorNotice v-if="newBook.error" :text="newBook.error" />
          <button type="button" class="btn" :disabled="newBook.busy" @click="create">新建小说</button>
        </div>
      </div>

      <p v-for="b in novels.locked" :key="b.novel_id" class="shelf-locked"><b>{{ b.title }}</b>{{ b.problem }}</p>

      <ConfirmDialog v-if="dialog"
        :title="'删除《' + dialog.book.name + '》？'" message="这本书的所有设定、卷和章都会被永久删除，不能恢复"
        confirm-label="确认删除" warm :busy="dialog.busy" :error="dialog.error"
        @confirm="confirmDelete" @cancel="closeDialog" />
    </div>`,
};
