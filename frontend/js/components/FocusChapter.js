import { computed, nextTick, onMounted, ref, watch } from "vue";
import { api, errorText } from "../api.js";
import { CHAPTER_STATUS, TONE_TAG, chapterHeading, oversteps, toneOf, verdictOf } from "../chapterInfo.js";
import { formatNumber, wordCount } from "../format.js";
import { LABELS, LINES } from "../labels.js";
import { AnnoEntry, AnnoPop } from "./Annotation.js";
import EditableText from "./EditableText.js";
import ChapterLines from "./lines/ChapterLines.js";
import { isOpen } from "../annotations.js";

// 聚焦页里的一章（画布的 pl-row）：左边是章节点和往下连的竖线，右边是章卡 + 章末 + 写完后的"实际"。
// 章卡：标题（写过的点了进章页）、状态标签、字数、"✦ AI 刚改"、"写这一章"；本章功能；"展开这一章的细节"
// （本章伏笔 / 会加载的技巧 / 这一章看得到 / 看不到（没发给它）/ 涉及的线 / 涉及的人物 / 看看写章组件，顺序同画布）。
// 章末：普通章是这一章自己的章末情形；最后一章显示并改的是卡的终点（终点只存卡上一处，最后一章自己的章末不再单独显示）。
// 写完的章并排一条"实际"（摘要，可改）和 ✓ 达成 / ⚠ 偏离加那一句话。写完的章任务、章末只读；正在写章（disabled）时什么都不能改。
// 批注（和直接改是两条路）：本章功能、章末（最后一章是终点）、写完后的"实际"各有一个"批注"入口；写完的章任务、章末没有入口。
// "这章有什么戏"一行：卡规划或作者勾的开关是绿标签带 ×，程序按章的位置判断出的是灰标签（不能删），末尾"＋ 加一种戏"从名单里挑。
// 细节里的"本章伏笔"一行：埋（内容 → 打算在哪收）和收（哪一笔、在哪章埋的）；没写完的章可以加、去掉，保存走章计划的 plant、close。
// 细节里的"会加载的技巧"只显示名字，来自写章组件的预览（见 bundle 接口的 skill_names）。
// 标题行右边的"张力 N"：点开 1–5 五格（每格带说明），选了走章计划的 tension；写完的章也能改。
// 改动交给上层（savePlan、saveEndpoint 返回 Promise），这里不碰接口，只有"看看写章组件"自己取。
const L = LABELS.focus;
const LS = LABELS.scenes;
const MAX_SWITCHES = 8; // 和后端 plan._check_switches 一致

// 开关名单整个页面共用一份，取一次
let switchNames = null;
const loadSwitchNames = () => (switchNames ??= api("GET", "/skill-switches").catch((e) => ((switchNames = null), Promise.reject(e))));

export default {
  components: { AnnoEntry, AnnoPop, ChapterLines, EditableText },
  props: {
    chapter: { type: Object, required: true }, // GET chapters 的一项
    base: { type: String, required: true }, // 这张卡的接口路径，取写章组件用
    to: { type: String, required: true }, // 章页的路由
    people: { type: Array, default: () => [] }, // 这一章有人物状态变化的人物名（聚焦页下面那份变化列表按章归过来）
    disabled: Boolean,
    canWrite: Boolean, // 这是下一个要写的待写章：标题行右边有"写这一章"
    isLast: Boolean, // 这是这张卡的最后一章：章末就是卡的终点，竖线到此为止
    joinsAdd: Boolean, // 最后一章下面还有"＋ 加一章"那一行：竖线延伸下去连到它
    endpoint: { type: String, default: "" },
    pending: Boolean, // 这张卡还是 AI 新建、没被认可的：待写章用淡桂花样式
    highlight: Boolean, // 从卡页点进来定位到这一章：短暂高亮
    delay: { type: Number, default: 0 }, // 淡桂花章依次浮现的间隔（秒）
    scope: { type: String, required: true }, // 批注说明条属于哪个对话
    savePlan: { type: Function, required: true }, // (fields) => Promise
    saveEndpoint: { type: Function, required: true }, // (text) => Promise
  },
  emits: ["write", "delete"],
  setup(props) {
    const written = computed(() => props.chapter.status !== CHAPTER_STATUS.PLANNED);
    const done = computed(() => props.chapter.status === CHAPTER_STATUS.DONE);
    const mode = computed(() => (written.value ? "solid" : props.pending ? "pend" : "plan"));
    const heading = computed(() => chapterHeading(props.chapter.position, props.chapter.title));
    const tag = computed(() => TONE_TAG[toneOf(props.chapter)]);
    const words = computed(() => `${formatNumber(wordCount(props.chapter.body))} 字`);
    const verdict = computed(() => verdictOf(props.chapter.check));
    const over = computed(() => oversteps(props.chapter.check));

    // 写章组件（预览或开写时的快照）：看看写章组件和"会加载的技巧"、灰标签共用这一份
    const pack = ref(null); // {sections, source, skill_names?, derived_switches?}
    const packError = ref("");
    const packBusy = ref(false);
    let latest = 0; // 开关连着改时只采用最后一次请求的结果
    async function loadBundle() {
      const mine = ++latest;
      packBusy.value = true;
      packError.value = "";
      try {
        const got = await api("GET", `${props.base}/chapters/${encodeURIComponent(props.chapter.id)}/bundle`);
        if (mine === latest) pack.value = got;
      } catch (e) {
        if (mine === latest) packError.value = errorText(e);
      } finally {
        if (mine === latest) packBusy.value = false;
      }
    }
    function loadPack(event) {
      if (event.target.open && !pack.value && !packBusy.value) loadBundle();
    }
    // 待写章一进来就取：灰标签要立刻显示；写过的章等作者展开细节再取
    onMounted(() => props.chapter.status === CHAPTER_STATUS.PLANNED && loadBundle());
    // 开关变了，会加载的技巧跟着变
    watch(() => props.chapter.switches?.join(","), () => pack.value && loadBundle());

    const derived = computed(() => pack.value?.derived_switches ?? []);
    const baseCount = computed(() => pack.value?.skill_names?.always.length ?? 0);
    // 保底条目常有几十条：默认折成一个「保底 N 条」，点开才摆名字
    const baseOpen = ref(false);
    const skills = computed(() => {
      const names = pack.value?.skill_names;
      if (!names) return [];
      return [
        ...(baseOpen.value ? names.always.map((name) => ({ name, kind: "base", title: LS.always })) : []),
        ...names.picked.map((name) => ({ name, kind: "tech", title: LS.picked })),
        ...names.switched.map((name) => ({ name, kind: "tech", title: LS.switchedTitle })),
      ];
    });

    // ---- 这章有什么戏 ----
    const chosen = computed(() => props.chapter.switches ?? []);
    const allNames = ref([]);
    const menuOpen = ref(false);
    const menu = computed(() => allNames.value.filter((n) => !chosen.value.includes(n)));
    const canAddScene = computed(() => chosen.value.length < MAX_SWITCHES && (menu.value.length > 0 || !allNames.value.length));
    const sceneError = ref("");
    async function openMenu() {
      menuOpen.value = !menuOpen.value;
      if (menuOpen.value) tensionOpen.value = false;
      if (menuOpen.value && !allNames.value.length) {
        try {
          allNames.value = await loadSwitchNames();
        } catch (e) {
          menuOpen.value = false;
          sceneError.value = errorText(e);
        }
      }
    }
    async function saveScenes(list) {
      sceneError.value = "";
      try {
        await props.savePlan({ switches: list });
      } catch (e) {
        sceneError.value = errorText(e);
      }
    }
    const dropScene = (name) => saveScenes(chosen.value.filter((n) => n !== name));
    const addScene = (name) => {
      menuOpen.value = false;
      return saveScenes([...chosen.value, name]);
    };
    // ---- 张力分：章卡头的"张力 N"按钮，点开 1–5 五格；0 是没填 ----
    const tension = computed(() => props.chapter.tension ?? 0);
    const tensionOpen = ref(false);
    const tensionBtn = ref(null);
    const tensionMenu = ref(null);
    const tensionError = ref("");
    async function toggleTension() {
      tensionOpen.value = !tensionOpen.value;
      if (!tensionOpen.value) return;
      menuOpen.value = false; // 和"这章有什么戏"的菜单互斥
      await nextTick();
      const cells = tensionMenu.value?.querySelectorAll("button");
      cells?.[Math.max(tension.value - 1, 0)]?.focus(); // 键盘进来直接落在当前分上
    }
    function closeTension() {
      if (!tensionOpen.value) return;
      tensionOpen.value = false;
      tensionBtn.value?.focus();
    }
    async function pickTension(score) {
      closeTension();
      if (score === tension.value) return;
      tensionError.value = "";
      try {
        await props.savePlan({ tension: score });
      } catch (e) {
        tensionError.value = errorText(e);
      }
    }
    // 每处批注的描述：id 按章 id 定，章换了位置也还是同一处；章末对最后一章是卡的终点
    const A = LABELS.anno.where;
    const anno = (part, kind, label) => ({ noteId: `${props.chapter.id}:${part}`, label, target: { kind, chapter_id: props.chapter.id }, scope: props.scope });
    const annoTask = computed(() => anno("task", "chapter_task", A.task(props.chapter.position)));
    const annoEnd = computed(() => anno("end", "chapter_end", A.end(props.chapter.position, props.isLast)));
    // 写完的章只有这一个批注（对这一章的意见，范围仅限这一章）。chapter_body 只在前端用：后端 annotations/apply 不认它，发送时由 flowSession.assign 分出去重写章（不能进那个接口）
    const annoBody = computed(() => anno("body", "chapter_body", A.body(props.chapter.position)));
    // 最后一章的"终点"是卡的终点，写完了也能批注；其余章写完后任务、章末只读，没有入口
    const endNotable = computed(() => props.isLast || !done.value);
    const field = (name) => (text) => props.savePlan({ [name]: text });

    // ---- 本章伏笔：plant 是这一章埋的（已埋的不能动，只有计划中的能改）、close 是计划在这一章收的 ----
    const seedsOf = computed(() => props.chapter.seeds ?? { plant: [], close: [] });
    const seedEditable = computed(() => !props.disabled && !done.value);
    const plantChips = computed(() => seedsOf.value.plant.map((s) => ({ ...s, text: L.plant(s.what, s.close_label || s.plan_close), removable: seedEditable.value && !s.planted })));
    const closeChips = computed(() => seedsOf.value.close.map((s) => ({ ...s, text: L.close(s.what, s.chapter_label), removable: seedEditable.value })));
    const seedError = ref("");
    async function saveSeeds(fields) {
      seedError.value = "";
      try {
        await props.savePlan(fields);
        return true;
      } catch (e) {
        seedError.value = errorText(e);
        return false;
      }
    }
    const plannedPlants = () => seedsOf.value.plant.filter((s) => !s.planted).map((s) => ({ id: s.id, what: s.what, plan_close: s.plan_close, line_id: s.line_id }));
    const dropPlant = (s) => saveSeeds({ plant: plannedPlants().filter((p) => p.id !== s.id) });
    const dropClose = (s) => saveSeeds({ close: seedsOf.value.close.filter((c) => c.id !== s.id).map((c) => ({ seed_id: c.id })) });
    const plantForm = ref(null); // {what, to}：正在填的新伏笔
    const plantInput = ref(null);
    async function togglePlantForm() {
      plantForm.value = plantForm.value ? null : { what: "", to: "" };
      if (!plantForm.value) return;
      await nextTick();
      plantInput.value?.focus();
    }
    async function addPlant() {
      const form = plantForm.value;
      if (!form.what.trim()) return;
      if (await saveSeeds({ plant: [...plannedPlants(), { what: form.what.trim(), plan_close: form.to.trim() }] })) plantForm.value = null;
    }
    const closeMenu = ref(null); // null 没开；数组是可选的没收的伏笔
    async function openCloseMenu() {
      if (closeMenu.value) return void (closeMenu.value = null);
      try {
        const here = new Set(seedsOf.value.close.map((c) => c.id));
        closeMenu.value = (await api("GET", `${props.base}/seeds`)).unclosed.filter((s) => !here.has(s.id));
      } catch (e) {
        seedError.value = errorText(e);
      }
    }
    async function addClose(s) {
      closeMenu.value = null;
      await saveSeeds({ close: [...seedsOf.value.close.map((c) => ({ seed_id: c.id })), { seed_id: s.id }] });
    }
    return { tension, tensionOpen, tensionBtn, tensionMenu, tensionError, toggleTension, closeTension, pickTension, plantInput, togglePlantForm, plantChips, closeChips, seedEditable, seedError, dropPlant, dropClose, plantForm, addPlant, closeMenu, openCloseMenu, addClose, L, LS, LN: LINES.chapterLines, chosen, derived, skills, baseOpen, baseCount, menu, menuOpen, canAddScene, sceneError, openMenu, dropScene, addScene, isOpen, annoTask, annoEnd, annoBody, endNotable, written, done, mode, heading, tag, words, verdict, over, pack, packError, packBusy, loadPack, field };
  },
  template: `
    <div class="pl-row" :id="'fchap-' + chapter.id" :class="{ 'pl-weave': mode === 'pend', 'pl-row--hit': highlight }" :style="{ '--d': delay + 's' }">
      <div class="pl-seg" :class="isLast && !joinsAdd ? 'none' : mode"></div>
      <div class="pl-node" :class="mode" aria-hidden="true"><span>{{ chapter.position }}</span></div>

      <article class="pl-card" :class="{ ai: mode === 'pend', plan: mode === 'plan' }">
        <header class="pl-card-h">
          <router-link v-if="written" class="pl-ttl pl-ttl-link serif" :to="to" :aria-label="'打开' + heading" title="进入这一章">{{ heading }}</router-link>
          <h3 v-else class="pl-ttl serif">{{ heading }}</h3>
          <span class="pill-tag" :class="tag.kind && 'pill-tag--' + tag.kind">{{ tag.text }}</span>
          <span v-if="written" class="pl-words">{{ words }}</span>
          <span v-if="chapter.ai_touched" class="pl-aitag">{{ L.aiTouched }}</span>
          <button type="button" class="pl-tz" :disabled="disabled" :title="disabled ? '正在写章，写完再改' : L.tensionTitle(tension)" :aria-expanded="tensionOpen" ref="tensionBtn" @click="toggleTension">{{ L.tension }}<b>{{ tension || L.tensionNone }}</b></button>
          <span class="pl-acts">
            <button v-if="canWrite" type="button" class="pl-act" :disabled="disabled || !chapter.task" @click="$emit('write')">{{ L.write }}</button>
            <button type="button" class="soft-btn soft-btn--warm" :disabled="disabled" :title="disabled ? '正在写章，写完再改' : ''" @click="$emit('delete')">{{ L.remove }}</button>
          </span>
        </header>

        <div v-if="tensionOpen" ref="tensionMenu" class="pl-menu pl-menu--tz" role="group" :aria-label="L.tensionMenu" @keydown.esc.stop="closeTension">
          <button v-for="(note, i) in L.tensionNotes" :key="i" type="button" :class="{ on: tension === i + 1 }" :aria-pressed="tension === i + 1" :disabled="disabled" @click="pickTension(i + 1)"><b>{{ i + 1 }}</b>{{ note }}</button>
        </div>
        <p v-if="tensionError" class="form-error" role="alert">{{ tensionError }}</p>

        <div class="fchap__row" :class="{ 'pl-sel': isOpen(annoTask.noteId) }">
          <span class="fchap__k">{{ L.task }}<AnnoEntry v-if="!done" :a="annoTask" :disabled="disabled" /></span>
          <EditableText :value="chapter.task" :label="L.task" placeholder="这一章要发生什么？点这里写" :readonly="disabled || done" :save="field('task')" />
        </div>
        <AnnoPop v-if="!done" :a="annoTask" />

        <div class="pl-line pl-scenes" @keydown.esc="menuOpen = false">
          <span class="pl-lbl">{{ LS.label }}</span>
          <span v-for="n in chosen" :key="'s' + n" class="pl-chip scn">{{ n }}<button type="button" class="pl-chip__x" :disabled="disabled" :aria-label="LS.remove(n)" @click="dropScene(n)">×</button></span>
          <span v-for="n in derived" :key="'d' + n" class="pl-chip auto" :title="LS.auto(n)">{{ n }}</span>
          <button v-if="canAddScene" type="button" class="pl-addscn" :disabled="disabled" :aria-expanded="menuOpen" @click="openMenu">{{ LS.add }}</button>
        </div>
        <div v-if="menuOpen" class="pl-menu" role="group" :aria-label="LS.menu">
          <button v-for="n in menu" :key="n" type="button" @click="addScene(n)">{{ n }}</button>
        </div>
        <p v-if="sceneError" class="form-error" role="alert">{{ sceneError }}</p>

        <details class="pl-more">
          <summary>{{ L.details }}</summary>
          <div class="pl-line pl-seeds"><span class="pl-lbl">{{ L.seeds }}</span>
            <span v-for="s in plantChips" :key="'p' + s.id" class="pl-chip fs"><span class="pl-chip__text" :title="s.text">{{ s.text }}</span><button v-if="s.removable" type="button" class="pl-chip__x" :aria-label="L.removeSeed(s.what)" @click="dropPlant(s)">×</button></span>
            <span v-for="s in closeChips" :key="'c' + s.id" class="pl-chip fs"><span class="pl-chip__text" :title="s.text">{{ s.text }}</span><button v-if="s.removable" type="button" class="pl-chip__x" :aria-label="L.removeSeed(s.what)" @click="dropClose(s)">×</button></span>
            <span v-if="!plantChips.length && !closeChips.length" class="fchap__none">{{ L.seedsNone }}</span>
            <template v-if="seedEditable">
              <button type="button" class="pl-addscn" :aria-expanded="!!plantForm" @click="togglePlantForm">{{ L.addPlant }}</button>
              <button type="button" class="pl-addscn" :aria-expanded="!!closeMenu" @click="openCloseMenu">{{ L.addClose }}</button>
            </template>
          </div>
          <form v-if="plantForm" class="pl-seedform" @submit.prevent="addPlant">
            <input ref="plantInput" v-model="plantForm.what" class="pk__in" type="text" maxlength="500" :placeholder="L.plantWhat" :aria-label="L.plantWhat">
            <input v-model="plantForm.to" class="pk__in" type="text" maxlength="500" :placeholder="L.plantTo" :aria-label="L.plantTo">
            <span class="pl-seedform__btns"><button type="submit" class="soft-btn soft-btn--deep" :disabled="!plantForm.what.trim()">{{ L.plantOk }}</button><button type="button" class="soft-btn" @click="plantForm = null">{{ L.plantCancel }}</button></span>
          </form>
          <div v-if="closeMenu" class="pl-menu" role="group" :aria-label="L.closeMenu">
            <button v-for="s in closeMenu" :key="s.id" type="button" :title="s.what" @click="addClose(s)">{{ s.what }}</button>
            <span v-if="!closeMenu.length" class="fchap__none">{{ L.closeNone }}</span>
          </div>
          <p v-if="seedError" class="form-error" role="alert">{{ seedError }}</p>
          <div class="pl-line"><span class="pl-lbl">{{ LS.skills }}</span>
            <button v-if="baseCount" type="button" class="pl-chip tech base pl-chip--btn" :aria-expanded="baseOpen" :title="LS.always" @click="baseOpen = !baseOpen">{{ baseOpen ? LS.baseHide : LS.baseCount(baseCount) }}</button>
            <span v-for="k in skills" :key="k.kind + k.name" class="pl-chip tech" :class="{ base: k.kind === 'base' }" :title="k.title">{{ k.name }}</span>
            <span v-if="pack?.preview" class="fchap__none">{{ pack.preview_note }}</span>
            <span v-if="!skills.length && !baseCount && !pack?.preview" class="fchap__none">{{ packBusy ? '加载中…' : LS.noSkills }}</span>
          </div>
          <div class="pl-line"><span class="pl-lbl">{{ L.sees }}</span>
            <template v-if="chapter.needs.length"><span v-for="n in chapter.needs" :key="n.ref" class="pl-chip clear">{{ n.name }}</span></template>
            <span v-else class="fchap__none">没有点名的设定</span>
          </div>
          <div class="pl-line pl-fogrow"><span class="pl-lbl">{{ L.unseen }}</span>
            <template v-if="chapter.withheld.length"><span v-for="w in chapter.withheld" :key="w.name" class="pl-chip fog" aria-hidden="true">{{ w.name }}（{{ w.type }}）</span></template>
            <span v-else class="fchap__none">没有</span>
          </div>
          <div class="pl-line"><span class="pl-lbl">{{ LN.title }}</span>
            <ChapterLines v-if="chapter.lines?.length" :lines="chapter.lines" detail />
            <span v-else class="fchap__none">没有</span>
          </div>
          <div class="pl-line"><span class="pl-lbl">{{ L.chapterPeople }}</span>
            <template v-if="people.length"><span v-for="n in people" :key="n" class="pl-chip clear">{{ n }}</span></template>
            <span v-else class="fchap__none">没有</span>
          </div>
          <details class="pl-pack" @toggle="loadPack">
            <summary>{{ L.pack }}</summary>
            <p v-if="packBusy" class="fchap__none">加载中…</p>
            <p v-if="packError" class="form-error" role="alert">{{ packError }}</p>
            <div v-if="pack" class="pl-packbox">
              <span class="fchap__packnote">{{ pack.source === 'snapshot' ? L.packSent : L.packWillSend }}</span>
              <div v-for="s in pack.sections" :key="s.key" class="pl-p"><b>{{ s.title }}</b><span class="pl-p__text">{{ s.text }}</span></div>
            </div>
          </details>
        </details>
      </article>

      <div class="pl-ribbon" :class="{ end: isLast, 'pl-sel': isOpen(annoEnd.noteId) }">
        <span class="pl-rl">{{ isLast ? L.endpoint : done ? L.plannedEnd : L.end }}</span>
        <EditableText v-if="isLast" class="pl-rt" :value="endpoint" :label="L.endpoint" placeholder="这张卡最后停在哪里？点这里写" :readonly="disabled" :save="saveEndpoint" />
        <EditableText v-else class="pl-rt" :value="chapter.end_state" :label="L.end" placeholder="这一章写到哪里停？点这里写" :readonly="disabled || done" :save="field('end_state')" />
        <AnnoEntry v-if="endNotable" :a="annoEnd" :disabled="disabled" />
      </div>
      <AnnoPop v-if="endNotable" :a="annoEnd" />

      <div v-if="done" class="pl-actual" :class="{ 'pl-sel': isOpen(annoBody.noteId) }">
        <span class="pl-rl">{{ L.actual }}</span>
        <EditableText class="pl-rt" :value="chapter.summary" label="这一章的摘要" :max="150" placeholder="还没有摘要，点这里写" :readonly="disabled" :save="field('summary')" />
        <span v-if="verdict" class="pl-ck" :class="verdict.kind">{{ verdict.text }}</span>
        <span v-if="verdict?.note" class="pl-note-text">{{ verdict.note }}</span>
        <span v-if="over.length" class="pl-ck over">{{ L.overstep(over.join('、')) }}</span>
        <AnnoEntry :a="annoBody" :disabled="disabled" />
      </div>
      <AnnoPop v-if="done" :a="annoBody" />
    </div>`,
};
