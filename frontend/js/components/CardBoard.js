import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { errorText } from "../api.js";
import { FILTERS, TAG_GROUPS, applyFilters, countBy } from "../cardFilter.js";
import { LABELS } from "../labels.js";
import { cardRoute } from "../nodes.js";
import ConfirmDialog from "./ConfirmDialog.js";
import Icon from "./Icon.js";
import PopMenu from "./PopMenu.js";

// 动效的周期和起点按卡 id 哈希算：每张卡不一样，重绘也不跳（同一个 id 永远是同一组）
function motionOf(id) {
  const hv = Array.from(id).reduce((a, ch) => (a * 31 + ch.charCodeAt(0)) % 9973, 7);
  const sec = (n) => `${n.toFixed(2)}s`;
  return { "--d": sec((hv % 23) / 7), "--t": sec(2.3 + (hv % 17) / 8), "--d2": sec((hv % 31) / 5), "--sp": sec(3.9 + (hv % 29) / 9) };
}

// 整卷页的故事卡大框：搜索、标签、排序、一行一张卡。卡本身的增删、采纳由页面通过 remove、accept 完成。
export default {
  components: { ConfirmDialog, Icon, PopMenu },
  props: {
    novelId: { type: String, required: true },
    volume: { type: String, required: true },
    cards: { type: Array, required: true }, // GET /cards
    remove: { type: Function, required: true }, // (card) => Promise
    accept: { type: Function, required: true }, // (card) => Promise：采纳（认可）并刷新列表
  },
  setup(props) {
    const router = useRouter();
    const on = reactive(Object.fromEntries(Object.keys(FILTERS).map((n) => [n, false])));
    const query = ref("");
    const newestFirst = ref(true);
    const deleting = ref(null);
    const busy = ref(false);
    const error = ref("");

    const activeNames = computed(() => Object.keys(on).filter((n) => on[n]));
    const rows = computed(() =>
      applyFilters(props.cards, { active: activeNames.value, query: query.value, newestFirst: newestFirst.value }).map((c) => ({
        ...c,
        progressText: FILTERS[c.progress]?.label ?? "", // 进度三态由后端的 progress 给，标签文字和筛选共用同一份配置
        isAi: c.source === "ai",
        unaccepted: c.pending === "new", // 未认可的 AI 创建卡：淡桂花虚线样式
        alive: c.pending === "new" && !c.entered, // 没进过的才有动效
        motion: c.pending === "new" && !c.entered ? motionOf(c.id) : null,
        label: `故事卡 ${c.title}，双击打开`,
      })),
    );
    // 标签小框：按标签名或组名搜；每个标签带这一卷里的数量
    const tagQuery = ref("");
    const tagGroups = computed(() => {
      const q = tagQuery.value.trim();
      return TAG_GROUPS.map((g) => ({
        ...g,
        tags: g.tags
          .filter((t) => !q || t.label.includes(q) || g.label.includes(q))
          .map((t) => ({ ...t, n: countBy(props.cards, t.name), on: on[t.name] })),
      })).filter((g) => g.tags.length);
    });
    const activeTags = computed(() => activeNames.value.map((n) => ({ name: n, text: `${TAG_GROUPS.find((g) => g.key === FILTERS[n].group).label}：${FILTERS[n].label}` })));
    // 有"AI 创建、等你认可"的卡时，列表上方说一声（pending 为 new 的卡）
    const pendingNew = computed(() => props.cards.filter((c) => c.pending === "new").length);
    const open = (id, query = "") => router.push(cardRoute(props.novelId, props.volume, id) + query);
    const menuError = ref("");
    const planningId = ref(""); // 正在采纳的那张卡：点子卡采纳时才规划，要等一会，期间行菜单不能再点
    // 行菜单里的动作：失败时在列表上方说一句，不进卡页
    async function run(action, card) {
      menuError.value = "";
      planningId.value = card.id;
      try {
        await action();
      } catch (e) {
        menuError.value = errorText(e);
      } finally {
        planningId.value = "";
      }
    }
    const adopt = (card) => run(() => props.accept(card), card);
    const startWrite = (card) => run(async () => {
      if (card.unaccepted) await props.accept(card); // 认可并进卡页，停在卡页不自动写
      open(card.id);
    }, card);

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
      on, query, newestFirst, rows, deleting, busy, error, tagQuery, tagGroups, activeTags, pendingNew, menuError, planningId, LABELS, adopt, startWrite,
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

      <p v-if="pendingNew" class="board__note"><span class="board__notedot" aria-hidden="true"></span><span>AI 根据卷纲和世界观，先放了 {{ pendingNew }} 张它觉得可能合适的卡，用虚线框标出来；质量不一定好，你来判断。点卡右边“⋯”里的“{{ LABELS.accept }}”，或者开始写，它就变成普通的卡（保留“{{ LABELS.aiCreated }}”的标记）；不想要的直接删。</span></p>

      <p v-if="menuError" class="form-error" role="alert">{{ menuError }}</p>

      <div class="board__row board__row--filters">
        <label for="card-q" class="sr-only">搜索故事卡</label>
        <input id="card-q" v-model="query" class="board__search" type="text" placeholder="搜索名字或内容">
        <PopMenu :width="400" down>
          <template #trigger="{ open: menuOpen, toggle: toggleMenu }">
            <button type="button" class="board__tags lit" :class="{ 'board__tags--on': activeTags.length }" :aria-expanded="menuOpen" @click="toggleMenu">标签<template v-if="activeTags.length"> · {{ activeTags.length }}</template> ▾</button>
          </template>
          <div role="dialog" aria-label="按标签筛选" class="tagbox">
            <label for="tag-q" class="sr-only">搜标签</label>
            <input id="tag-q" v-model="tagQuery" class="tagbox__search" type="text" placeholder="搜标签，例如：施工中、AI、开头">
            <div v-for="g in tagGroups" :key="g.key" class="tagbox__group">
              <span class="tagbox__name">{{ g.label }}</span>
              <span class="tagbox__tags">
                <button v-for="t in g.tags" :key="t.name" type="button" class="tagbox__tag" :aria-pressed="t.on" @click="on[t.name] = !on[t.name]">{{ t.label }}<span class="tagbox__n">{{ t.n }}</span></button>
              </span>
            </div>
            <p v-if="!tagGroups.length" class="tagbox__none">没有这个标签</p>
          </div>
        </PopMenu>
        <button v-for="a in activeTags" :key="a.name" type="button" class="board__active lit" :aria-label="'去掉筛选 ' + a.text" @click="on[a.name] = false">{{ a.text }}<span aria-hidden="true">×</span></button>
        <span class="board__spacer"></span>
        <button type="button" class="board__sort lit" @click="newestFirst = !newestFirst">{{ newestFirst ? '创建日期 ↓ 新的在前' : '创建日期 ↑ 旧的在前' }}</button>
      </div>

      <div class="board__list">
        <div v-for="c in rows" :key="c.id" class="card-row" :class="{ 'card-row--osm': c.unaccepted, 'card-row--alive': c.alive }" :style="c.motion">
          <button type="button" class="card-row__main" :aria-label="c.label" @dblclick="open(c.id)" @keydown.enter.prevent="open(c.id)">
            <span class="card-row__band" aria-hidden="true"></span>
            <span class="card-row__line">
              <span class="card-row__name" :title="c.title">{{ c.title }}</span>
              <span v-if="c.has_new" class="card-row__new">● 有新章</span>
            </span>
            <span class="card-row__core">{{ c.preview }}</span>
            <span class="card-row__meta">
              <span class="badge" :class="c.progress === 'done' ? 'badge--done' : 'badge--wip'">{{ c.progressText }}</span>
              <span v-if="c.isAi" class="badge" :class="c.unaccepted ? 'badge--ai' : 'badge--ai-mini'">{{ LABELS.aiCreated }}</span>
              <span v-if="c.position" class="badge badge--pos">{{ c.position }}</span>
              <span v-if="planningId === c.id" class="card-row__plan" role="status">{{ LABELS.planning }}</span>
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
                <button v-if="c.unaccepted" type="button" class="pop__item pop__item--deep lit" :disabled="!!planningId" @click="close(); adopt(c)">{{ LABELS.accept }}</button>
                <button type="button" class="pop__item pop__item--deep lit" :disabled="!!planningId" @click="close(); startWrite(c)">{{ LABELS.startWrite }}</button>
                <button type="button" class="pop__item lit" @click="close(); open(c.id, '?edit=1')">{{ LABELS.edit }}</button>
                <button type="button" class="pop__item pop__item--delete lit" @click="close(); ask(c)">{{ LABELS.remove }}</button>
              </template>
            </PopMenu>
          </div>
        </div>
        <p v-if="!cards.length" class="board__none">还没有故事卡。点右上角“＋ 新增故事卡”，<br>或者直接对右边的 AI 说你想写什么。</p>
        <p v-else-if="!rows.length" class="board__none board__none--short">没有符合条件的故事卡。放宽一下筛选试试。</p>
      </div>
      <div class="board__foot">显示 {{ rows.length }} / {{ cards.length }} 张 · 双击打开一张卡</div>

      <ConfirmDialog v-if="deleting" :title="'删除故事卡「' + deleting.title + '」？'" warm confirm-label="确认删除" :busy="busy" :error="error"
                     :message="'「' + deleting.title + '」会被永久删除，不能恢复。这张卡下已写的章也会一起删除；如果这张卡正在写章，写章会被停止。'"
                     @confirm="confirmDelete" @cancel="deleting = null" />
    </section>`,
};
