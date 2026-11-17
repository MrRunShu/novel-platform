import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/Icon.js";
import ErrorNotice from "../components/ErrorNotice.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import { errorText } from "../api.js";
import { dateOnly, relativeTime } from "../format.js";
import { worldRoute } from "../nodes.js";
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

export default {
  components: { Icon, ErrorNotice, ConfirmDialog },
  setup() {
    const router = useRouter();
    onMounted(loadNovels);

    const books = computed(() =>
      novels.list.map((b, i) => ({
        ...b,
        name: bookTitle(b, novels.list),
        untitled: isUntitled(b),
        href: `#/n/${encodeURIComponent(b.novel_id)}`,
        theme: `cover-${i % COVER_THEMES}`,
        date: dateOnly(b.created_at),
        progressText: progressText(b.progress),
        pct: percent(b.progress),
      })),
    );

    // 最近一次记录过位置的那本书；记录时间是同一格式的 UTC ISO，字符串比较即时间比较
    const resume = computed(() => {
      const withPos = books.value.filter((b) => b.last_position);
      if (!withPos.length) return null;
      const b = withPos.reduce((a, c) => (c.last_position.time > a.last_position.time ? c : a));
      const { route, label, time } = b.last_position;
      const when = relativeTime(time);
      return { title: bookTitle(b, novels.list), untitled: b.untitled, href: `#${route}`, where: [label, when].filter(Boolean).join("，") };
    });

    // ---- 新建：书名以后再起，直接进世界观 ----
    async function create() {
      const id = await createBlankNovel();
      if (id) await router.push(worldRoute(id)); // 新书先进世界观，AI 带着补完
    }

    // ---- 改名 / 删除：同一个对话框，kind 决定内容 ----
    const dialog = ref(null); // {kind: "rename" | "delete", book, title, busy, error}
    const openDialog = (kind, book) => (dialog.value = { kind, book, title: book.title, busy: false, error: "" }); // 改名框里是真实书名，空的就是空框
    const closeDialog = () => (dialog.value = null);
    async function confirmDialog() {
      const d = dialog.value;
      const title = d.title.trim();
      d.busy = true;
      d.error = "";
      try {
        if (d.kind === "rename") await renameNovel(d.book.novel_id, title);
        else await deleteNovel(d.book.novel_id);
        closeDialog();
      } catch (e) {
        d.error = errorText(e);
        d.busy = false;
      }
    }

    // 书名在封面的链接里：单击延后一拍再跳，给双击改名留出时间
    let openTimer = 0;
    function titleClick(book) {
      clearTimeout(openTimer);
      openTimer = setTimeout(() => router.push(book.href.slice(1)), 250);
    }
    function titleDblclick(book) {
      clearTimeout(openTimer);
      openDialog("rename", book);
    }
    onBeforeUnmount(() => clearTimeout(openTimer));

    const listError = computed(() => (novels.error ? errorText(novels.error) : ""));

    return { books, resume, listError, loadNovels, newBook, create, titleClick, titleDblclick, dialog, openDialog, closeDialog, confirmDialog };
  },
  template: `
    <div class="page">
      <div class="page__head">
        <span class="page__crumb">书架</span>
        <h1 class="page__title">选一本继续写，或者新建一本</h1>
      </div>

      <ErrorNotice v-if="listError" :text="listError" @retry="loadNovels" />

      <section v-if="resume" class="resume">
        <div class="resume__text">
          <span class="resume__tag">● 继续上次</span>
          <span class="resume__title" :class="{ untitled: resume.untitled }" :title="resume.title">{{ resume.title }}</span>
          <span class="resume__where" :title="resume.where">上次停在：{{ resume.where }}</span>
        </div>
        <a class="btn btn--lg" :href="resume.href">继续创作</a>
      </section>

      <section class="page__section">
        <h2 class="page__section-title">全部小说（{{ books.length }}）</h2>
        <div class="shelf">
          <article v-for="b in books" :key="b.novel_id" class="book" :class="b.theme">
            <a class="book__cover" :href="b.href">
              <span class="book__leaf"><Icon name="leaf" :size="56" /></span>
              <span class="book__date">创建于 {{ b.date }}</span>
              <span class="book__title" :class="{ untitled: b.untitled }" :title="b.name + '（双击改名）'"
                    @click.prevent="titleClick(b)" @dblclick.prevent="titleDblclick(b)">{{ b.name }}</span>
            </a>
            <div class="book__body">
              <span class="book__progress" :title="b.progressText">{{ b.progressText }}</span>
              <div class="bar"><div class="bar__fill" :style="{ width: b.pct + '%' }"></div></div>
            </div>
            <div class="book__foot">
              <span class="book__actions">
                <button type="button" class="link-btn" @click="openDialog('rename', b)">改名</button>
                <button type="button" class="link-btn" @click="openDialog('delete', b)">删除</button>
              </span>
              <a class="enter" :href="b.href" :aria-label="'进入《' + b.name + '》'"><Icon name="arrow" /></a>
            </div>
          </article>

          <div class="new-book">
            <span class="new-book__title">新建一本</span>
            <ErrorNotice v-if="newBook.error" :text="newBook.error" />
            <button type="button" class="btn" :disabled="newBook.busy" @click="create">新建小说</button>
            <span class="new-book__hint">新建后先进入世界观，AI 会带你补完。</span>
          </div>
        </div>
      </section>

      <ConfirmDialog v-if="dialog && dialog.kind === 'delete'"
        :title="'删除《' + dialog.book.name + '》？'" message="这本书的所有设定、卷和章都会被永久删除，不能恢复"
        confirm-label="确认删除" warm :busy="dialog.busy" :error="dialog.error"
        @confirm="confirmDialog" @cancel="closeDialog" />
      <ConfirmDialog v-if="dialog && dialog.kind === 'rename'"
        title="改名" confirm-label="保存" :busy="dialog.busy" :error="dialog.error"
        @confirm="confirmDialog" @cancel="closeDialog">
        <label class="field-label" for="rename-title">新书名</label>
        <input id="rename-title" v-model="dialog.title" class="field-input" type="text" placeholder="给这本书起个名" autocomplete="off">
      </ConfirmDialog>
    </div>`,
};
