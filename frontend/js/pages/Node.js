import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InPlaceText from "../components/InPlaceText.js";
import NameForm from "../components/NameForm.js";
import PageFrame from "../components/PageFrame.js";
import PageToc from "../components/PageToc.js";
import { api, errorText } from "../api.js";
import { changeRow } from "../chatSession.js";
import { WORLD } from "../labels.js";
import { latestOnly } from "../latest.js";
import { overviewRoute, worldRoute } from "../nodes.js";
import { postToChat } from "../stores/chat.js";
import { novels } from "../stores/novel.js";

// 世界观页：各类设定、人物、力量体系一条条列出来，双击改字，清空一条小规则、一样东西就是删掉它。
// 数据是 GET /world 整份，每次写完整份重取。
const TEXT_MAX = 2000;

// 力量体系的各项摊平成一列：[{node, depth}]，node 就是体系里的那一项，改了它整套存回去
const flat = (nodes, depth = 0) => nodes.flatMap((node) => [{ node, depth }, ...flat(node.items, depth + 1)]);
const rowsOf = (system) => [...flat(system.items), ...system.layers.flatMap((layer) => flat(layer.items, 1))];

export default {
  components: { ChatPanel, CrumbBar, ErrorNotice, InPlaceText, NameForm, PageFrame, PageToc },
  setup() {
    const route = useRoute();
    const id = computed(() => route.params.id);
    const world = ref(null);
    const error = ref("");
    const adding = ref(""); // 正在哪一处新建：种类 id、people 或 systems
    const base = () => `/novels/${encodeURIComponent(id.value)}/world`;

    const beginLoad = latestOnly(); // 换书、连着改几处时只采用最新一次
    async function load() {
      const isLatest = beginLoad();
      try {
        const got = await api("GET", base());
        if (isLatest()) [world.value, error.value] = [got, ""];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(id, () => { world.value = null; load(); }, { immediate: true });

    async function write(method, path, body) {
      const made = await api(method, base() + path, body);
      await load();
      return made;
    }
    // 删除、确认这类点一下就做的：出错显示在页顶，做成了在对话里留一行可以撤销的
    async function act(what, method, path, body) {
      try {
        const { change_id } = await write(method, path, body);
        postToChat(id.value, "world", changeRow("已改", what, change_id));
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const remove = (thing, path) => act(WORLD.removed(thing.name), "DELETE", path);
    const decide = (verb, ref, name) => act(WORLD.decided[verb](name), "POST", "/decide", { verb, refs: [ref] });

    const groups = computed(() => world.value?.kinds.map((k) => ({ ...k, entries: world.value.entries.filter((e) => e.kind_id === k.id) })) ?? []);
    const saveEntry = (e, field) => (text) => write("PUT", `/entries/${e.id}`, { [field]: text });
    // at 等于规则条数时是新加一条
    const saveRule = (e, at) => (text) => {
      const rules = e.rules.map(({ id: ruleId, text: old }) => ({ id: ruleId, text: old }));
      rules.splice(at, 1, { id: e.rules[at]?.id ?? null, text });
      return write("PUT", `/entries/${e.id}`, { rules: rules.filter((r) => r.text), rules_seen: e.rules.map((r) => r.id) });
    };

    const savePerson = (p, body) => write("PUT", `/people/${p.id}`, body);
    // 改了名字就不再指着力量体系里原来的那一项
    const saveItem = (p, item, column) => (name) => {
      const rest = p.items.filter((i) => i !== item && !i.pending);
      return savePerson(p, { items_seen: p.items.map((i) => i.id), items: name ? [...rest, { ...(item ?? { column }), name, ref: "" }] : rest });
    };
    const saveRelation = (r) => (now) => (now ? write("PUT", `/relations/${r.id}`, { now }) : write("DELETE", `/relations/${r.id}`));

    const saveSystem = (system, node, field) => (text) => {
      const old = node[field];
      node[field] = text;
      return write("PUT", "/systems", system).catch((e) => {
        node[field] = old;
        throw e;
      });
    };

    const add = {
      entry: (kindId) => (name) => write("POST", "/entries", { kind_id: kindId, name }),
      person: (name) => write("POST", "/people", { name }),
      system: (name) => write("PUT", "/systems", { name, layers: [], items: [] }),
    };

    const crumbs = computed(() => [
      { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) },
      { text: "世界观" },
    ]);
    const jump = (key) => document.getElementById(`world-${key}`)?.scrollIntoView({ block: "start" });
    return {
      id, world, error, adding, load, groups, rowsOf, remove, decide, saveEntry, saveRule, savePerson, saveItem, saveRelation, saveSystem, add,
      crumbs, jump, worldTo: computed(() => worldRoute(id.value)), W: WORLD, TEXT_MAX,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />
      <PageFrame kind="node" :loading="!world && !error">
        <template #toc>
          <PageToc :label="W.toc" icon="globe" :title="W.title" :to="worldTo" active>
            <button v-for="g in groups" :key="g.id" type="button" class="toc__row lit" @click="jump(g.id)"><span class="toc__label">{{ g.name }}</span></button>
            <button type="button" class="toc__row lit" @click="jump('people')"><span class="toc__label">{{ W.people }}</span></button>
            <button type="button" class="toc__row lit" @click="jump('systems')"><span class="toc__label">{{ W.systems }}</span></button>
          </PageToc>
        </template>
        <template #chat><ChatPanel :novel-id="id" scope="world" @changed="load" /></template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-if="!world && !error" class="page__hint">加载中…</p>
        <template v-if="world">
          <section v-for="g in groups" :id="'world-' + g.id" :key="g.id" class="wsec">
            <h2 class="wsec__title">{{ g.name }}</h2>
            <article v-for="e in g.entries" :key="e.id" class="wcard">
              <div class="wcard__head">
                <InPlaceText class="wcard__name" :value="e.name" :label="W.name" :save="saveEntry(e, 'name')" :max="60" />
                <span v-if="e.spare" class="pill-tag">{{ W.spare }}</span>
                <template v-if="e.pending">
                  <button type="button" class="soft-btn soft-btn--deep" @click="decide('accept', 'entry:' + e.id, e.name)">{{ W.accept }}</button>
                  <button type="button" class="soft-btn" @click="decide('reject', 'entry:' + e.id, e.name)">{{ W.reject }}</button>
                </template>
                <button v-else type="button" class="soft-btn" @click="remove(e, '/entries/' + e.id)">{{ W.remove }}</button>
              </div>
              <InPlaceText :value="e.one" :label="W.one" :placeholder="W.one" :save="saveEntry(e, 'one')" :max="TEXT_MAX" />
              <InPlaceText v-for="(r, i) in e.rules" :key="r.id" class="wcard__row" :value="r.text" :label="W.rule" :save="saveRule(e, i)" :max="TEXT_MAX" />
              <InPlaceText class="wcard__row" value="" :label="W.rule" :placeholder="W.addRule" :save="saveRule(e, e.rules.length)" :max="TEXT_MAX" />
              <InPlaceText class="wcard__row" :value="e.later" :label="W.later" :placeholder="W.later" :save="saveEntry(e, 'later')" :max="TEXT_MAX" />
            </article>
            <NameForm v-if="adding === g.id" :name-placeholder="W.name" :submit="add.entry(g.id)" @done="adding = ''" @cancel="adding = ''" />
            <button v-else type="button" class="soft-btn" @click="adding = g.id">{{ W.add }}</button>
          </section>

          <section id="world-people" class="wsec">
            <h2 class="wsec__title">{{ W.people }}</h2>
            <article v-for="p in world.people" :key="p.id" class="wcard">
              <div class="wcard__head">
                <InPlaceText class="wcard__name" :value="p.name" :label="W.name" :save="(name) => savePerson(p, { name })" :max="60" />
                <template v-if="p.pending">
                  <button type="button" class="soft-btn soft-btn--deep" @click="decide('accept', 'person:' + p.id, p.name)">{{ W.accept }}</button>
                  <button type="button" class="soft-btn" @click="decide('reject', 'person:' + p.id, p.name)">{{ W.reject }}</button>
                </template>
                <button v-else type="button" class="soft-btn" @click="remove(p, '/people/' + p.id)">{{ W.remove }}</button>
              </div>
              <InPlaceText :value="p.one" :label="W.one" :placeholder="W.one" :save="(one) => savePerson(p, { one })" :max="TEXT_MAX" />
              <div v-for="t in p.texts" :key="t.key" class="wcard__pair"><span class="wcard__k">{{ t.label }}</span><InPlaceText :value="t.text" :label="t.label" :placeholder="W.blank" :save="(text) => savePerson(p, { texts: [{ key: t.key, text }] })" :max="TEXT_MAX" /></div>
              <div v-for="(label, column) in W.columns" :key="column" class="wcard__pair">
                <span class="wcard__k">{{ label }}</span>
                <div>
                  <template v-for="i in p.items" :key="i.id">
                    <div v-if="i.column === column" class="wcard__item">
                      <InPlaceText :value="i.name" :label="label" :save="saveItem(p, i)" :max="60" />
                      <span v-if="i.value !== null" class="num">{{ i.value }} {{ i.unit }}</span>
                      <template v-if="i.pending || i.proposal">
                        <span v-if="i.proposal" class="pill-tag">{{ W.becomes(i.proposal.to) }}</span>
                        <button type="button" class="soft-btn soft-btn--deep" @click="decide('accept', i.pending ? 'item:' + i.id : 'change:' + i.proposal.id, i.name)">{{ W.accept }}</button>
                        <button type="button" class="soft-btn" @click="decide('reject', i.pending ? 'item:' + i.id : 'change:' + i.proposal.id, i.name)">{{ W.reject }}</button>
                      </template>
                    </div>
                  </template>
                  <InPlaceText value="" :label="label" :placeholder="W.blank" :save="saveItem(p, null, column)" :max="60" />
                </div>
              </div>
              <div v-for="r in p.relations" :key="r.id" class="wcard__pair"><span class="wcard__k">{{ W.relation(r.to_name) }}</span><InPlaceText :value="r.now" :label="W.relation(r.to_name)" :save="saveRelation(r)" :max="TEXT_MAX" /></div>
            </article>
            <NameForm v-if="adding === 'people'" :name-placeholder="W.name" :submit="add.person" @done="adding = ''" @cancel="adding = ''" />
            <button v-else type="button" class="soft-btn" @click="adding = 'people'">{{ W.add }}</button>
          </section>

          <section id="world-systems" class="wsec">
            <h2 class="wsec__title">{{ W.systems }}</h2>
            <article v-for="p in world.proposals" :key="p.id" class="wcard">
              <div class="wcard__head">
                <span class="wcard__name">{{ p.summary }}</span>
                <button type="button" class="soft-btn soft-btn--deep" @click="decide('accept', 'proposal:' + p.id, p.name)">{{ W.accept }}</button>
                <button type="button" class="soft-btn" @click="decide('reject', 'proposal:' + p.id, p.name)">{{ W.reject }}</button>
              </div>
              <p class="wcard__text">{{ p.text }}</p>
            </article>
            <article v-for="s in world.systems" :key="s.id" class="wcard">
              <div class="wcard__head">
                <InPlaceText class="wcard__name" :value="s.name" :label="W.name" :save="saveSystem(s, s, 'name')" :max="60" />
                <button type="button" class="soft-btn" @click="remove(s, '/systems/' + s.id)">{{ W.remove }}</button>
              </div>
              <InPlaceText :value="s.text" :label="W.one" :placeholder="W.one" :save="saveSystem(s, s, 'text')" :max="TEXT_MAX" />
              <div v-for="{ node, depth } in rowsOf(s)" :key="node.id" class="wcard__pair" :style="{ paddingLeft: depth * 20 + 'px' }">
                <InPlaceText class="wcard__k" :value="node.name" :label="W.name" :save="saveSystem(s, node, 'name')" :max="60" />
                <InPlaceText :value="node.text" :label="W.one" :placeholder="W.blank" :save="saveSystem(s, node, 'text')" :max="TEXT_MAX" />
              </div>
            </article>
            <NameForm v-if="adding === 'systems'" :name-placeholder="W.name" :submit="add.system" @done="adding = ''" @cancel="adding = ''" />
            <button v-else type="button" class="soft-btn" @click="adding = 'systems'">{{ W.add }}</button>
          </section>
        </template>
      </PageFrame>
    </div>`,
};
