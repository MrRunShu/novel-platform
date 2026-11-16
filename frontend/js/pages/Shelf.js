import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/Icon.js";
import ErrorNotice from "../components/ErrorNotice.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import { errorText } from "../api.js";
import { dateOnly, relativeTime } from "../format.js";
import { worldRoute } from "../nodes.js";
import { novels, loadNovels, createNovel, renameNovel, deleteNovel } from "../stores/novel.js";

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
      return { title: b.title, href: `#${route}`, where: [label, when].filter(Boolean).join("，") };
    });

    // ---- 新建 ----
    const newTitle = ref("");
    const creating = ref(false);
    const createError = ref("");
    async function create() {
      const title = newTitle.value.trim();
      if (!title) {
        createError.value = "书名不能为空";
        return;
      }
      creating.value = true;
      createError.value = "";
      try {
        const id = await createNovel(title);
        newTitle.value = "";
        await router.push(worldRoute(id)); // 新书先进世界观，AI 带着补完
      } catch (e) {
        createError.value = errorText(e);
      } finally {
        creating.value = false;
      }
    }

    // ---- 改名 / 删除：同一个对话框，kind 决定内容 ----
    const dialog = ref(null); // {kind: "rename" | "delete", book, title, busy, error}
    const openDialog = (kind, book) => (dialog.value = { kind, book, title: book.title, busy: false, error: "" });
    const closeDialog = () => (dialog.value = null);
    async function confirmDialog() {
      const d = dialog.value;
      const title = d.title.trim();
      if (d.kind === "rename" && !title) {
        d.error = "书名不能为空";
        return;
      }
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

    const listError = computed(() => (novels.error ? errorText(novels.error) : ""));

    return { books, resume, listError, loadNovels, newTitle, creating, createError, create, dialog, openDialog, closeDialog, confirmDialog };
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
          <span class="resume__title">{{ resume.title }}</span>
          <span class="resume__where">上次停在：{{ resume.where }}</span>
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
              <span class="book__title">{{ b.title }}</span>
            </a>
            <div class="book__body">
              <span class="book__progress">{{ b.progressText }}</span>
              <div class="bar"><div class="bar__fill" :style="{ width: b.pct + '%' }"></div></div>
            </div>
            <div class="book__foot">
              <span class="book__actions">
                <button type="button" class="link-btn" @click="openDialog('rename', b)">改名</button>
                <button type="button" class="link-btn" @click="openDialog('delete', b)">删除</button>
              </span>
              <a class="enter" :href="b.href" :aria-label="'进入《' + b.title + '》'"><Icon name="arrow" /></a>
            </div>
          </article>

          <form class="new-book" @submit.prevent="create">
            <span class="new-book__title">新建一本</span>
            <label class="field-label" for="new-title">书名（必填）</label>
            <input id="new-title" v-model="newTitle" class="field-input" type="text" placeholder="比如：天意爷逼我当勇者" autocomplete="off">
            <ErrorNotice v-if="createError" :text="createError" />
            <button type="submit" class="btn" :disabled="creating">新建小说</button>
            <span class="new-book__hint">新建后先进入世界观，AI 会带你补完。</span>
          </form>
        </div>
      </section>

      <ConfirmDialog v-if="dialog && dialog.kind === 'delete'"
        :title="'删除《' + dialog.book.title + '》？'" message="这本书的所有设定、卷和章都会被永久删除，不能恢复"
        confirm-label="确认删除" warm :busy="dialog.busy" :error="dialog.error"
        @confirm="confirmDialog" @cancel="closeDialog" />
      <ConfirmDialog v-if="dialog && dialog.kind === 'rename'"
        title="改名" confirm-label="保存" :busy="dialog.busy" :error="dialog.error"
        @confirm="confirmDialog" @cancel="closeDialog">
        <label class="field-label" for="rename-title">新书名</label>
        <input id="rename-title" v-model="dialog.title" class="field-input" type="text" autocomplete="off">
      </ConfirmDialog>
    </div>`,
};
