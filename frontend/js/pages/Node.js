import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import ItemList from "../components/ItemList.js";
import NameForm from "../components/NameForm.js";
import OutlineBlock from "../components/OutlineBlock.js";
import PageFrame from "../components/PageFrame.js";
import WorldToc from "../components/WorldToc.js";
import { api, errorText } from "../api.js";
import { firstSentence } from "../format.js";
import { latestOnly } from "../latest.js";
import { groupByCategory, nodePath, parseNodeRef, volumePath } from "../nodes.js";
import { hasH2Line, joinDoc, personText, splitDoc } from "../people.js";
import { reportPosition } from "../position.js";
import { novels } from "../stores/novel.js";

const WORLD_TITLE = "世界观设定";
const PERSON_EMPTY = "这个派系还没有人物。点下面的「＋ 新增人物」自己加，或者让右边的 AI 帮你想。";

// 世界观节点页：根、类别、一份设定、一个派系、一个人物都是这一页，由路径里的 ref 决定显示什么。
export default {
  components: { ChatPanel, CrumbBar, ErrorNotice, ItemList, NameForm, OutlineBlock, PageFrame, WorldToc },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const docs = ref(null);
    const overview = ref(null);
    const templates = ref(null);
    const volumes = ref([]);
    const error = ref("");
    const introOpen = ref(false);
    const addingPerson = ref(false);
    const addingFaction = ref(false);

    const id = computed(() => route.params.id);
    const node = computed(() => parseNodeRef(route.params.ref));
    const path = () => `/novels/${encodeURIComponent(id.value)}`;
    const docPath = (name) => `${path()}/docs/${encodeURIComponent(name)}`;

    const beginLoad = latestOnly(); // 换书、@changed 触发的并发 load 只采用最新一次
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const [d, t, v, o] = await Promise.all([
          api("GET", path() + "/docs"),
          templates.value ?? api("GET", "/templates"),
          api("GET", path() + "/volumes").catch(() => []), // 只用来算"→"指向哪，拿不到不影响本页
          api("GET", path() + "/overview").catch(() => null), // 只用来知道补完走到哪一站，拿不到就不自动补完
        ]);
        if (isLatest()) [docs.value, templates.value, volumes.value, overview.value] = [d, t, v, o];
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
    const isFaction = (d) => d.category === factionCategory.value;
    const findDoc = (name) => docs.value?.find((d) => d.name === name);

    // ---- 当前页要的数据 ----
    const doc = computed(() => (node.value.kind === "doc" ? findDoc(node.value.name) : null));
    const factionDoc = computed(() => findDoc(node.value.kind === "person" ? node.value.faction : doc.value?.name));
    const parts = computed(() => (factionDoc.value && isFaction(factionDoc.value) ? splitDoc(factionDoc.value.text) : null));
    const person = computed(() => parts.value?.people.find((p) => p.name === node.value.name));
    const categoryDocs = computed(() => docs.value?.filter((d) => d.category === node.value.name) ?? []);

    const missing = computed(() => {
      if (!docs.value) return "";
      const { kind, name } = node.value;
      if (kind === "unknown") return "这个地址不认识。";
      if (kind === "doc" && !doc.value) return `找不到设定「${name}」。`;
      if (kind === "person" && !person.value) return `找不到人物「${name}」。`;
      if (kind === "category" && !categoryDocs.value.length) return `找不到类别「${name}」。`;
      return "";
    });

    // 世界观里一份设定都没写时，页面只留聊天（聊天优先）；数据没到之前不下结论，由 loading 显示占位
    const loading = computed(() => !docs.value && !error.value);
    const hasContent = computed(() => node.value.kind !== "world" || !docs.value || docs.value.some((d) => d.has_content));

    // ---- 世界观补完：站清单来自总览；新书（没有内容、没有做完过任何一站）第一次进来自动开始 ----
    const steps = computed(() => overview.value?.world.steps ?? []);
    const autoStart = computed(() => !!docs.value && !hasContent.value && steps.value.length > 0 && !steps.value.some((s) => s.done));

    // ---- 聊天：这次说的话针对哪个对象（根页和类别页没有） ----
    const chatModifier = computed(() => {
      const { kind, name, faction } = node.value;
      if (kind === "doc" && doc.value) {
        return isFaction(doc.value)
          ? { ref: `doc:${name}`, label: `${doc.value.category} · ${name}` }
          : { ref: `doc:${name}`, label: `${WORLD_TITLE} · ${name}` };
      }
      if (kind === "person" && factionDoc.value) {
        return { ref: `person:${faction}:${name}`, label: `${factionDoc.value.category} · ${faction} · ${name}` };
      }
      return null;
    });

    // ---- 路径栏和"上次停在这里" ----
    const crumbs = computed(() => {
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: `/n/${encodeURIComponent(id.value)}` };
      const world = { text: "世界观", to: nodePath(id.value, "world") };
      const { kind } = node.value;
      if (!docs.value || missing.value) return null;
      if (kind === "world") return [book, { text: "世界观" }];
      if (kind === "category") return [book, world, { text: node.value.name }];
      const category = kind === "doc" ? doc.value.category : factionDoc.value.category;
      const catCrumb = { text: category, to: nodePath(id.value, `category:${category}`) };
      if (kind === "doc") return [book, world, catCrumb, { text: doc.value.name }];
      return [
        book,
        world,
        catCrumb,
        { text: node.value.faction, to: nodePath(id.value, `doc:${node.value.faction}`) },
        { text: node.value.name },
      ];
    });
    const positionLabel = computed(() => crumbs.value?.slice(1).map((c) => c.text).join(" · ") ?? "");
    watch([positionLabel, () => route.fullPath], () => {
      if (positionLabel.value) reportPosition(route, positionLabel.value);
    }, { immediate: true });

    // ---- 目录 ----
    const current = computed(() => (node.value.kind === "doc" ? node.value.name : node.value.kind === "person" ? node.value.faction : ""));
    const forward = computed(() => {
      const last = volumes.value.at(-1);
      return last ? volumePath(id.value, last.id) : "";
    });

    // ---- 列表 ----
    function docSummary(d) {
      if (!d.has_content) return "还没有内容";
      if (!isFaction(d)) return firstSentence(d.text);
      const { intro, people } = splitDoc(d.text);
      return firstSentence(intro) || `${people.length} 个人物`;
    }
    const docItems = (list) =>
      list.map((d) => ({
        key: d.name,
        title: d.name,
        summary: docSummary(d),
        muted: !d.has_content,
        to: nodePath(id.value, `doc:${d.name}`),
      }));
    const groups = computed(() => groupByCategory(docs.value ?? []).map((g) => ({ name: g.name, items: docItems(g.items) })));
    const categoryItems = computed(() => docItems(categoryDocs.value));
    const peopleItems = computed(() =>
      (parts.value?.people ?? []).map((p) => ({
        key: p.name,
        title: p.name,
        tags: p.tags,
        summary: firstSentence(p.body),
        to: nodePath(id.value, `person:${node.value.name}:${p.name}`),
      })),
    );

    // ---- 写 ----
    async function saveDoc(text) {
      await api("PUT", docPath(doc.value.name), { body: text });
      await load();
    }
    // 派系文件是一个整体：只改介绍时，人物小节要原样带回去，否则 PUT 会把人物冲掉
    async function saveIntro(text) {
      if (hasH2Line(text)) throw new Error("派系介绍里不能有以 ## 开头的行（会被当成新的人物）");
      await api("PUT", docPath(doc.value.name), { body: joinDoc(text, parts.value.people) });
      await load();
    }
    async function savePerson(text) {
      const { faction, name } = node.value;
      await api("PUT", `${docPath(faction)}/people/${encodeURIComponent(name)}`, { body: text });
      await load();
    }
    async function addPerson(name, body) {
      await api("POST", `${docPath(doc.value.name)}/people`, { name, body });
      await load();
    }
    async function addFaction(name) {
      const made = await api("POST", path() + "/factions", { name });
      await load();
      router.push(nodePath(id.value, made.ref));
    }

    return {
      docs, steps, autoStart, error, load, chatModifier, node, doc, factionDoc, parts, person, missing, hasContent, loading, crumbs, current, forward, factionCategory, groups,
      categoryItems, peopleItems, introOpen, addingPerson, addingFaction, isFaction, id, route, personText,
      saveDoc, saveIntro, savePerson, addPerson, addFaction, PERSON_EMPTY,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="node" :has-content="hasContent" :loading="loading">
        <template #toc>
          <WorldToc v-if="docs" :novel-id="id" :docs="docs" :faction-category="factionCategory" :current="current"
                   :world-active="node.kind === 'world'" :forward="forward" :add-faction="addFaction" />
        </template>

        <template #chat>
          <ChatPanel :novel-id="id" scope="world" :modifier="chatModifier" flow :steps="steps" :auto-start="autoStart" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!docs" class="page__hint">加载中…</p>
        <p v-else-if="missing" class="page__hint">{{ missing }}</p>

        <template v-else-if="node.kind === 'world'">
          <div class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">世界观</span><h1 class="doc-head__title">世界观设定</h1>
          </div></div>
          <ItemList v-for="g in groups" :key="g.name" :title="g.name" :items="g.items" />
        </template>

        <template v-else-if="node.kind === 'category'">
          <div class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">世界观</span><h1 class="doc-head__title">{{ node.name }}</h1>
          </div></div>
          <ItemList :items="categoryItems" :add-label="node.name === factionCategory ? '＋ 新增派系' : ''"
                    :adding="addingFaction" :on-add="() => (addingFaction = true)">
            <template #form>
              <NameForm name-placeholder="新派系的名字" :submit="addFaction" @done="addingFaction = false" @cancel="addingFaction = false" />
            </template>
          </ItemList>
        </template>

        <template v-else-if="node.kind === 'doc' && !isFaction(doc)">
          <OutlineBlock :key="route.params.ref" expanded :title="doc.name" :kicker="doc.category" :text="doc.text"
                        :target="'doc:' + doc.name" :save="saveDoc" />
        </template>

        <template v-else-if="node.kind === 'doc'">
          <div v-if="!introOpen" class="doc-head"><div class="doc-head__text">
            <span class="doc-head__kicker">{{ doc.category }}</span><h1 class="doc-head__title">{{ doc.name }}</h1>
          </div></div>
          <OutlineBlock :key="route.params.ref" v-model:expanded="introOpen" title="派系介绍" :kicker="doc.name"
                        :text="parts.intro" :target="'doc:' + doc.name" :save="saveIntro" />
          <ItemList v-if="!introOpen" title="人物" :items="peopleItems" :empty-text="PERSON_EMPTY" add-label="＋ 新增人物"
                    :adding="addingPerson" :on-add="() => (addingPerson = true)">
            <template #form>
              <NameForm name-placeholder="人物的名字" body-placeholder="描述（首行可以写 标签：a、b）" :submit="addPerson"
                        @done="addingPerson = false" @cancel="addingPerson = false" />
            </template>
          </ItemList>
        </template>

        <template v-else-if="node.kind === 'person'">
          <OutlineBlock :key="route.params.ref" expanded :title="person.name" :kicker="factionDoc.category + ' · ' + node.faction"
                        :text="personText(person)" :shown="person.body" :tags="person.tags"
                        :target="'person:' + node.faction + ':' + person.name" :save="savePerson" />
        </template>
      </PageFrame>
    </div>`,
};
