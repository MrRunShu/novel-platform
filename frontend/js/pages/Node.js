import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import Abilities from "../components/abilities/Abilities.js";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import GenreTags from "../components/GenreTags.js";
import ItemList from "../components/ItemList.js";
import NameForm from "../components/NameForm.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import PersonSheet from "../components/people/PersonSheet.js";
import WorldToc from "../components/WorldToc.js";
import { api, errorText } from "../api.js";
import { isAbilitiesDoc } from "../abilities/abilityTree.js";
import { firstSentence } from "../format.js";
import { latestOnly } from "../latest.js";
import { groupByCategory, nodePath, objectRef, overviewRoute, parseAbilityRef, parseNodeRef, volumePath } from "../nodes.js";
import { PERSON } from "../labels.js";
import { lineColor } from "../lines/lineColors.js";
import { hasH2Line, introOf, personText } from "../people.js";
import { stanceKind } from "../stance.js";
import { chat } from "../stores/chat.js";
import { novels } from "../stores/novel.js";

const WORLD_TITLE = "世界观设定";
const FOLDED_DOCS = ["故事引擎", "大纲"]; // 每行"小标题：内容"的设定，页面画成折叠行
const OUTLINE_DOC = "大纲"; // 题材标签放在这份设定的纲块顶上
const PERSON_EMPTY = "这个派系还没有人物。点下面的「＋ 新增人物」自己加，或者让右边的 AI 帮你想。";

// 世界观节点页：根、类别、一份设定、一个派系、一个人物都是这一页，由路径里的 ref 决定显示什么；认不得的 ref（旧链接）回到世界观根页。
export default {
  components: { Abilities, ChatPanel, CrumbBar, ErrorNotice, GenreTags, ItemList, NameForm, OutlineBlock, PageFrame, PersonSheet, WorldToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const docs = ref(null);
    const overview = ref(null);
    const templates = ref(null);
    const volumes = ref([]);
    const lineSerials = ref({}); // 线 id -> 颜色序号：人物行上的线色小点用
    const error = ref("");
    const introOpen = ref(false);
    const addingPerson = ref(false);
    const addingFaction = ref(false);

    const id = computed(() => route.params.id);
    const node = computed(() => parseNodeRef(route.params.ref));
    const path = () => `/novels/${encodeURIComponent(id.value)}`;
    const docPath = (docId) => `${path()}/docs/${encodeURIComponent(docId)}`;

    const beginLoad = latestOnly(); // 换书、@changed 触发的并发 load 只采用最新一次
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const [d, t, v, o, l] = await Promise.all([
          api("GET", path() + "/docs"),
          templates.value ?? api("GET", "/templates"),
          api("GET", path() + "/volumes").catch(() => []), // 只用来算"→"指向哪，拿不到不影响本页
          api("GET", path() + "/overview").catch(() => null), // 只用来知道补完走到哪一站，拿不到就不自动补完
          api("GET", path() + "/lines").catch(() => []), // 人物行上的线色点；拿不到就没有色点
        ]);
        if (isLatest()) {
          [docs.value, templates.value, volumes.value, overview.value] = [d, t, v, o];
          lineSerials.value = Object.fromEntries(l.map((x) => [x.id, x.serial]));
        }
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    // 侧栏换书时本页不会重建，得自己重新拉
    watch(id, () => { docs.value = null; overview.value = null; load(); }, { immediate: true });
    watch(() => route.params.ref, () => {
      introOpen.value = false;
      addingPerson.value = false;
      addingFaction.value = false;
    });

    // 哪个类别放派系由模板表决定，不写死类别名
    const factionCategory = computed(
      () => Object.entries(templates.value?.category_children ?? {}).find(([, t]) => t === "faction")?.[0] ?? "",
    );
    // 设定、派系介绍的点缀色取自它所在类别能建的模板（规则同后端 category_child）；没写 accent 的模板后端已补成石墨绿
    function accentOf(category) {
      const t = templates.value;
      if (!t) return "graphite";
      const child = t.category_children[category] ?? t.templates.find((x) => x.id === "category")?.modules[0]?.child_template;
      return t.templates.find((x) => x.id === child)?.accent ?? "graphite";
    }
    // ---- 当前页要的数据 ----
    const doc = computed(() => {
      const { kind, id: objId } = node.value;
      return kind === "doc" || kind === "faction" ? (docs.value?.find((d) => d.kind === kind && d.id === objId) ?? null) : null;
    });
    // 人物页的所属派系，从各派系的 people 里反查
    const factionDoc = computed(() => {
      const { kind, id: objId } = node.value;
      if (kind === "faction") return doc.value;
      return kind === "person" ? (docs.value?.find((d) => d.kind === "faction" && d.people.some((p) => p.id === objId)) ?? null) : null;
    });
    const person = computed(() => (node.value.kind === "person" ? (factionDoc.value?.people.find((p) => p.id === node.value.id) ?? null) : null));
    const foldedDoc = computed(() => FOLDED_DOCS.includes(doc.value?.name));
    // 每段都是 AI 写的才标"AI 写的"（作者标记按段，没有最近一次写入的单独记录）
    const aiWritten = (d) => !!d.authors?.length && d.authors.every((a) => a.author === "ai");
    const abilitiesPage = computed(() => isAbilitiesDoc(doc.value)); // "能力与规则"（老书叫"力量体系"）这份设定有专页
    const abilitiesDocId = computed(() => docs.value?.find(isAbilitiesDoc)?.id ?? ""); // 人物页的等级点一下跳到这里
    const focusRef = computed(() => parseAbilityRef(route.query.path)); // 要圈出的那一级（地址里的 path）
    const intro = computed(() => (node.value.kind === "faction" && doc.value ? introOf(doc.value.text) : ""));
    const categoryDocs = computed(() => docs.value?.filter((d) => d.category === node.value.name) ?? []);

    const found = computed(() => {
      const { kind } = node.value;
      if (kind === "world") return true;
      if (kind === "category") return categoryDocs.value.length > 0;
      if (kind === "person") return !!person.value;
      return (kind === "doc" || kind === "faction") && !!doc.value;
    });
    const missing = computed(() => !!docs.value && !found.value);
    const worldPath = computed(() => nodePath(id.value, "world"));
    watch(missing, (gone) => gone && router.replace(worldPath.value), { immediate: true });

    // 世界观里一份设定都没写时，页面只留聊天（聊天优先）；数据没到之前不下结论，由 loading 显示占位
    const loading = computed(() => !docs.value && !error.value);
    const hasContent = computed(() => node.value.kind !== "world" || !docs.value || docs.value.some((d) => d.has_content));

    // ---- 世界观补完：站清单和"全新的书"都来自总览（后端判定）；聊天一打开放什么见 flowSession.open ----
    const steps = computed(() => overview.value?.world.steps ?? []);
    const autoStart = computed(() => !!overview.value?.world.empty && steps.value.length > 0);
    const firstUndone = computed(() => steps.value.find((s) => !s.done));
    const offer = computed(() => {
      const title = firstUndone.value?.title;
      if (!title) return null;
      return {
        ask: { text: `还有“${title}”没补完，现在补吗？`, label: "补完它" },
        resume: true, // 停在半路的补完不自动弹卡，由聊天的常驻入口问"继续吗"
      };
    });

    // AI 或确认卡请这本书补某一站，由本页的聊天去开：聊天栏关着要先打开
    const stationWaiting = computed(() => chat.stationRequest?.novelId === id.value);

    // ---- 聊天：这次说的话针对哪个对象（根页和类别页没有） ----
    const chatModifier = computed(() => {
      const { kind } = node.value;
      if (kind === "doc" && doc.value) return { ref: objectRef(kind, doc.value.id), label: `${WORLD_TITLE} · ${doc.value.name}` };
      if (kind === "faction" && doc.value) return { ref: objectRef(kind, doc.value.id), label: `${doc.value.category} · ${doc.value.name}` };
      if (kind === "person" && person.value) {
        return { ref: objectRef(kind, person.value.id), label: `${factionDoc.value.category} · ${factionDoc.value.name} · ${person.value.name}` };
      }
      return null;
    });

    // ---- 路径栏 ----
    const crumbs = computed(() => {
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      const world = { text: "世界观", to: worldPath.value };
      const { kind } = node.value;
      if (!docs.value || missing.value) return null;
      if (kind === "world") return [book, { text: "世界观" }];
      if (kind === "category") return [book, world, { text: node.value.name }];
      const owner = doc.value ?? factionDoc.value;
      const catCrumb = { text: owner.category, to: nodePath(id.value, `category:${owner.category}`) };
      if (kind !== "person") return [book, world, catCrumb, { text: doc.value.name }];
      return [book, world, catCrumb, { text: owner.name, to: nodePath(id.value, objectRef("faction", owner.id)) }, { text: person.value.name }];
    });

    // ---- 目录 ----
    const current = computed(() => doc.value?.id ?? factionDoc.value?.id ?? "");
    const forward = computed(() => {
      const last = volumes.value.at(-1); // 后端按卷的顺序给，最后一项就是最后一卷
      return last ? volumePath(id.value, last.id) : "";
    });

    // ---- 列表 ----
    function docSummary(d) {
      if (!d.has_content) return "还没有内容";
      if (d.kind !== "faction") return firstSentence(d.text);
      return firstSentence(introOf(d.text)) || `${d.people.length} 个人物`;
    }
    const docItems = (list) =>
      list.map((d) => ({
        key: d.id,
        title: d.name,
        summary: docSummary(d),
        muted: !d.has_content,
        to: nodePath(id.value, objectRef(d.kind, d.id)),
      }));
    const groups = computed(() => groupByCategory(docs.value ?? []).map((g) => ({ name: g.name, items: docItems(g.items) })));
    const categoryItems = computed(() => docItems(categoryDocs.value));
    const peopleItems = computed(() =>
      (doc.value?.people ?? []).map((p) => ({
        key: p.id,
        title: p.name,
        tags: [p.stance && { text: p.stance, kind: stanceKind(p.stance) }, ...p.tags].filter(Boolean),
        dots: p.line_ids.filter((l) => lineSerials.value[l]).map((l) => `background:${lineColor(lineSerials.value[l]).color}`),
        dotsLabel: PERSON.dotsAria(p.line_ids.length, p.resource_count),
        badge: p.resource_count ? PERSON.resourceCount(p.resource_count) : "",
        summary: firstSentence(p.body),
        to: nodePath(id.value, objectRef("person", p.id)),
      })),
    );

    // ---- 写 ----
    async function saveDoc(text) {
      await api("PUT", docPath(doc.value.id), { body: text });
      await load();
    }
    // 只改介绍走专门的接口：人物由后端从库里取，不会因为这边的快照过期而被冲掉
    async function saveIntro(text) {
      if (hasH2Line(text)) throw new Error("派系介绍里不能有以 ## 开头的行（会被当成新的人物）");
      await api("PUT", `${docPath(doc.value.id)}/intro`, { body: text });
      await load();
    }
    async function savePerson(text) {
      await api("PUT", `${docPath(factionDoc.value.id)}/people/${encodeURIComponent(person.value.id)}`, { body: text });
      await load();
    }
    async function addPerson(name, body) {
      await api("POST", `${docPath(doc.value.id)}/people`, { name, body });
      await load();
    }
    async function addFaction(name) {
      const made = await api("POST", path() + "/factions", { name });
      await load();
      router.push(nodePath(id.value, made.ref));
    }

    // 人物页、设定页本身就是整页展开态，"收起"回上一级：人物 → 所属派系，设定 → 世界观根
    const personBack = computed(() => (factionDoc.value ? nodePath(id.value, objectRef("faction", factionDoc.value.id)) : worldPath.value));

    return {
      stationWaiting, docs, steps, autoStart, abilitiesPage, abilitiesDocId, foldedDoc, aiWritten, focusRef, offer, error, load, chatModifier, node, doc, factionDoc, intro, person, missing, hasContent, loading, crumbs, current, forward, factionCategory, accentOf, groups,
      categoryItems, peopleItems, worldPath, personBack, introOpen, addingPerson, addingFaction, id, route, personText, objectRef,
      saveDoc, saveIntro, savePerson, addPerson, addFaction, PERSON_EMPTY, OUTLINE_DOC,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="node" :has-content="hasContent" :loading="loading" :need-chat="stationWaiting">
        <template #toc>
          <WorldToc v-if="docs" :novel-id="id" :docs="docs" :faction-category="factionCategory" :current="current"
                   :world-active="node.kind === 'world'" :forward="forward" :add-faction="addFaction" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" scope="world" :modifier="chatModifier" flow :steps="steps" :ready="!loading" :auto-start="autoStart" :offer="offer" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!docs" class="page__hint">加载中…</p>
        <p v-else-if="missing" class="page__hint">找不到这个页面，正在回到世界观。</p>

        <template v-else-if="node.kind === 'world'">
          <div class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">世界观</span><h1 class="doc-head__title">世界观设定</h1>
          </div></div>
          <div class="items-stack">
            <ItemList v-for="g in groups" :key="g.name" :title="g.name" :items="g.items" />
          </div>
        </template>

        <template v-else-if="node.kind === 'category'">
          <div class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">世界观</span><h1 class="doc-head__title" :title="node.name">{{ node.name }}</h1>
          </div></div>
          <ItemList :items="categoryItems" :add-label="node.name === factionCategory ? '＋ 新增派系' : ''"
                    :adding="addingFaction" :on-add="() => (addingFaction = true)">
            <template #form>
              <NameForm name-placeholder="新派系的名字" :submit="addFaction" @done="addingFaction = false" @cancel="addingFaction = false" />
            </template>
          </ItemList>
        </template>

        <template v-else-if="node.kind === 'doc' && abilitiesPage">
          <Abilities :novel-id="id" :doc="doc" :accent="accentOf(doc.category)" :target="objectRef('doc', doc.id)" :save="saveDoc" :focus-ref="focusRef" v-model:intro-open="introOpen" @changed="load" />
        </template>

        <template v-else-if="node.kind === 'doc'">
          <GenreTags v-if="doc.name === OUTLINE_DOC" :novel-id="id" :version="doc.text" />
          <OutlineBlock :key="route.params.ref" :expanded="!foldedDoc" :folds="foldedDoc" :ai-written="foldedDoc && aiWritten(doc)" :collapse-to="foldedDoc ? '' : worldPath"
                        :accent="accentOf(doc.category)" :title="doc.name" :kicker="doc.category" :text="doc.text" :target="objectRef('doc', doc.id)" :save="saveDoc" />
        </template>

        <template v-else-if="node.kind === 'faction'">
          <div v-if="!introOpen" class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">{{ doc.category }}</span><h1 class="doc-head__title" :title="doc.name">{{ doc.name }}</h1>
          </div></div>
          <OutlineBlock v-if="!doc.fixed" :key="route.params.ref" v-model:expanded="introOpen" :accent="accentOf(doc.category)" title="派系介绍" :kicker="doc.name"
                        :text="intro" :target="objectRef('faction', doc.id)" :save="saveIntro" />
          <ItemList v-if="!introOpen" title="人物" :items="peopleItems" :empty-text="PERSON_EMPTY" add-label="＋ 新增人物"
                    :adding="addingPerson" :on-add="() => (addingPerson = true)">
            <template #form>
              <NameForm name-placeholder="人物的名字" body-placeholder="描述（首行可以写 标签：a、b）" :submit="addPerson"
                        @done="addingPerson = false" @cancel="addingPerson = false" />
            </template>
          </ItemList>
        </template>

        <template v-else-if="node.kind === 'person'">
          <OutlineBlock :key="route.params.ref" expanded :collapse-to="personBack" :title="person.name" :kicker="factionDoc.category + ' · ' + factionDoc.name"
                        :text="personText(person)" :shown="person.body" :tags="person.tags"
                        :target="objectRef('person', person.id)" :save="savePerson">
            <template #after><PersonSheet :novel-id="id" :person-id="person.id" :abilities-doc-id="abilitiesDocId" @changed="load" /></template>
          </OutlineBlock>
        </template>
      </PageFrame>
    </div>`,
};
