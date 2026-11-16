import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { errorText } from "../api.js";
import { FILTERS, RECENT_LABEL, SOURCE_TEXT, applyFilters, countBy } from "../cardFilter.js";
import { cardRoute } from "../nodes.js";
import { STATUS } from "../status.js";
import ConfirmDialog from "./ConfirmDialog.js";
import Icon from "./Icon.js";
import PopMenu from "./PopMenu.js";

// 一眼看情况的三个数字，点一下就是一次筛选；其余筛选放在下面一排
const STATS = [
  { name: "wip", label: "施工中" },
  { name: "done", label: "已完成" },
  { name: "news", label: "有新章" },
];
const CHIPS = [
  { name: "ai", label: "AI 建议的" },
  { name: "auto", label: "AI 自动创建的" },
];
const MORE = [
  { name: "recent", label: RECENT_LABEL },
  { name: "mine", label: "只看自己建的" },
];

// 整卷页的故事卡大框：统计、搜索、筛选、一行一张卡。卡本身的增删由页面通过 remove 完成。
export default {
  components: { ConfirmDialog, Icon, PopMenu },
  props: {
    novelId: { type: String, required: true },
    volume: { type: String, required: true },
    cards: { type: Array, required: true }, // GET /cards
    remove: { type: Function, required: true }, // (card) => Promise
  },
  setup(props) {
    const router = useRouter();
    const on = reactive(Object.fromEntries(Object.keys(FILTERS).map((n) => [n, false])));
    const query = ref("");
    const newestFirst = ref(true);
    const deleting = ref(null);
    const busy = ref(false);
    const error = ref("");

    const rows = computed(() =>
      applyFilters(props.cards, { active: Object.keys(on).filter((n) => on[n]), query: query.value, newestFirst: newestFirst.value }).map((c) => ({
        ...c,
        done: c.status === STATUS.DONE,
        source: SOURCE_TEXT[c.source] ?? "",
        position: c.position || "不指定",
        chapterText: c.chapters ? `${c.chapters} 章` : "还没写章",
        date: c.created ? `创建于 ${c.created.slice(5)}` : "",
        label: `故事卡 ${c.title}，双击打开`,
      })),
    );
    const stats = computed(() => STATS.map((s) => ({ ...s, n: countBy(props.cards, s.name) })));
    const open = (id) => router.push(cardRoute(props.novelId, props.volume, id));

    function ask(card) {
      error.value = "";
      deleting.value = card;
    }
    async function confirmDelete() {
      busy.value = true;
      error.value = "";
      try {
        await props.remove(deleting.value);
        deleting.value = null;
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }

    return {
      on, query, newestFirst, rows, stats, deleting, busy, error, CHIPS, MORE,
      toggle: (name) => (on[name] = !on[name]),
      open, ask, confirmDelete,
      add: () => open("new"),
    };
  },
  template: `
    <section class="board" aria-label="故事卡">
      <div class="board__head">
        <h2 class="board__title">故事卡<span class="board__total">共 {{ cards.length }} 张</span></h2>
        <button type="button" class="board__add lit" @click="add">＋ 新增故事卡</button>
      </div>

      <div class="board__row">
        <button v-for="s in stats" :key="s.name" type="button" class="stat lit" :aria-pressed="on[s.name]" @click="toggle(s.name)">
          <span class="stat__label">{{ s.label }}</span><span class="stat__n">{{ s.n }}</span>
        </button>
        <span class="board__spacer"></span>
        <label for="card-q" class="sr-only">搜索故事卡</label>
        <input id="card-q" v-model="query" class="board__search" type="text" placeholder="搜索名字或内容">
        <button type="button" class="board__sort lit" @click="newestFirst = !newestFirst">{{ newestFirst ? '创建日期 ↓ 新的在前' : '创建日期 ↑ 旧的在前' }}</button>
      </div>

      <div class="board__row board__row--filters">
        <button v-for="c in CHIPS" :key="c.name" type="button" class="chip-btn lit" :aria-pressed="on[c.name]" @click="toggle(c.name)">{{ c.label }}</button>
        <PopMenu :width="240" down>
          <template #trigger="{ open: menuOpen, toggle: toggleMenu }">
            <button type="button" class="chip-btn chip-btn--more lit" :aria-expanded="menuOpen" @click="toggleMenu">＋ 筛选</button>
          </template>
          <button v-for="m in MORE" :key="m.name" type="button" class="pop__item lit" @click="toggle(m.name)">
            <span>{{ m.label }}</span><span v-if="on[m.name]" class="pop__check">✓</span>
          </button>
        </PopMenu>
      </div>

      <div class="board__list">
        <div v-for="c in rows" :key="c.id" class="card-row">
          <button type="button" class="card-row__main" :aria-label="c.label" @dblclick="open(c.id)" @keydown.enter.prevent="open(c.id)">
            <span class="card-row__band" aria-hidden="true"></span>
            <span class="card-row__line">
              <span class="card-row__name">{{ c.title }}</span>
              <span class="card-row__id">{{ c.id }}</span>
              <span v-if="c.has_new" class="card-row__new">● 有新章</span>
            </span>
            <span class="card-row__core">{{ c.preview }}</span>
            <span class="card-row__meta">
              <span class="badge" :class="c.done ? 'badge--done' : 'badge--wip'">{{ c.status }}</span>
              <span v-if="c.source" class="badge badge--ai">{{ c.source }}</span>
              <span class="badge badge--pos">{{ c.position }}</span>
              <span class="card-row__chapters">{{ c.chapterText }}</span>
              <span class="card-row__date">{{ c.date }}</span>
            </span>
          </button>
          <div class="card-row__menu">
            <PopMenu :width="230" align="right" down>
              <template #trigger="{ open: menuOpen, toggle: toggleMenu }">
                <button type="button" class="card-row__more lit" :aria-label="'「' + c.title + '」的更多操作'" :aria-expanded="menuOpen" @click="toggleMenu">
                  <Icon name="more" :size="20" />
                </button>
              </template>
              <template #default="{ close }">
                <button type="button" class="pop__item pop__item--deep lit" @click="close(); open(c.id)">进入</button>
                <button type="button" class="pop__item pop__item--delete lit" @click="close(); ask(c)">删除</button>
              </template>
            </PopMenu>
          </div>
        </div>
        <p v-if="!cards.length" class="board__none">还没有故事卡。点右上角“＋ 新增故事卡”，<br>或者直接对右边的 AI 说你想写什么。</p>
        <p v-else-if="!rows.length" class="board__none board__none--short">没有符合条件的故事卡。放宽一下筛选试试。</p>
      </div>
      <div class="board__foot">显示 {{ rows.length }} / {{ cards.length }} 张 · 双击打开一张卡</div>

      <ConfirmDialog v-if="deleting" :title="'删除故事卡 ' + deleting.id + '？'" warm confirm-label="确认删除" :busy="busy" :error="error"
                     :message="'「' + deleting.title + '」会被永久删除，不能恢复。这张卡下已写的章也会一起删除；如果这张卡正在写章，写章会被停止。'"
                     @confirm="confirmDelete" @cancel="deleting = null" />
    </section>`,
};
