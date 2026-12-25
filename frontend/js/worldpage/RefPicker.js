import { computed, onMounted, ref, watch } from "vue";
import { isEnter, isEscape, useWorld } from "./context.js";
import { pickGroups } from "./book.js";
import { NEW, PAGE, PICK } from "./labels.js";
import Picks from "./Picks.js";
import { FormActs, refOf, useDismiss, useTask } from "../ui/index.js";

const FEW = 4; // 不打字时每组先列几条
const MANY = 8; // 搜索时每组最多几条

// 挑引用的小窗：打字搜索，上下键选，回车插入；没有的可以当场新建一条再引用。
// 选好发 pick {ref, name, …}，关掉发 close。
export default {
  components: { FormActs, Picks },
  props: { mode: { type: String, required: true }, exclude: { type: Array, default: () => [] } },
  emits: ["pick", "close"],
  setup(props, { emit }) {
    const { book, actions } = useWorld();
    const root = ref(null);
    const input = ref(null);
    const query = ref("");
    const active = ref(0);
    const creating = ref(null); // { name, one, kindId }
    const { busy, error, run } = useTask();
    useDismiss(root, () => !creating.value, () => emit("close")); // 正在新建时点外面不关，打的字还在

    const q = computed(() => query.value.trim());
    const all = computed(() => pickGroups(book.value, props.mode, props.exclude));
    const groups = computed(() =>
      all.value
        .map((g) => {
          const hits = q.value ? g.options.filter((o) => o.name.includes(q.value)) : g.options;
          const head = g.people ? PICK.people : g.system ? PICK.system(g.system) : g.head;
          return { key: g.key, head: !q.value && hits.length > FEW ? PICK.many(head, hits.length) : head, options: hits.slice(0, q.value ? MANY : FEW) };
        })
        .filter((g) => g.options.length),
    );
    const flat = computed(() => groups.value.flatMap((g) => g.options));
    // 归属、资源只能建在自己那一类里；能力要去力量体系里建
    const fixedKind = computed(() => (props.mode === "affiliation" ? book.value.factions : props.mode === "resource" ? book.value.things : null));
    const canCreate = computed(() => props.mode !== "ability" && !!q.value && !flat.value.some((o) => o.name === q.value));
    const missing = computed(() => PAGE.missing(!creating.value?.kindId && PICK.kind, !creating.value?.name.trim() && NEW.name.label));
    watch(q, () => (active.value = 0));
    watch(active, () => root.value?.querySelector(".wp-pko.wp-hi")?.scrollIntoView({ block: "nearest" }), { flush: "post" });
    onMounted(() => input.value.focus());

    const choose = (option) => option && emit("pick", option);
    function onKey(e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = flat.value.length;
        if (n) active.value = (active.value + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      } else if (isEnter(e)) {
        e.preventDefault();
        choose(flat.value[active.value]);
      } else if (isEscape(e)) emit("close");
    }
    const startCreate = () => (creating.value = { name: q.value, one: "", kindId: fixedKind.value?.id || "" });
    async function create() {
      if (missing.value) return;
      const name = creating.value.name.trim();
      await run(async () => {
        const made = await actions.createEntry({ kind_id: creating.value.kindId, name, one: creating.value.one.trim(), rules: [], tags: [], when: "" });
        emit("pick", { ref: refOf("entry", made.id), name });
      });
    }
    const kinds = computed(() => book.value.world.kinds.map((k) => ({ value: k.id, label: k.name })));
    const order = (option) => flat.value.indexOf(option);
    return { root, input, query, q, active, groups, all, canCreate, creating, fixedKind, missing, busy, error, choose, onKey, startCreate, create, order, kinds, NEW, PAGE, PICK };
  },
  template: `
    <div ref="root" class="wp-pk" role="dialog" :aria-label="PICK.title">
      <template v-if="!creating">
        <div class="wp-pkq"><input ref="input" v-model="query" type="text" class="ui-in ui-in--s" :placeholder="PICK.placeholder[mode]" :aria-label="PICK.placeholder[mode]" @keydown="onKey"></div>
        <div class="wp-pkl" data-scroll>
          <template v-for="g in groups" :key="g.key">
            <div class="wp-pkg">{{ g.head }}</div>
            <button v-for="o in g.options" :key="o.ref" type="button" class="wp-pko" :class="{ 'wp-hi': order(o) === active }" @mousedown.prevent @click="choose(o)">
              <span class="wp-ref wp-still"><span class="wp-c1">{{ o.head }}</span><span class="wp-c2">{{ o.name }}</span></span><span class="wp-s">{{ o.sub }}</span></button>
          </template>
          <div v-if="q && !groups.length" class="wp-hint wp-pknone">{{ PICK.none(q) }}</div>
          <div v-else-if="!all.length" class="wp-hint wp-pknone">{{ PICK.empty }}</div>
          <button v-if="canCreate" type="button" class="wp-pknew" @mousedown.prevent @click="startCreate">{{ PICK.create(q) }}</button>
        </div>
        <div class="wp-pkft">{{ PICK.foot }}</div>
      </template>
      <form v-else class="wp-pknf" @submit.prevent="create">
        <div class="wp-newh"><span class="wp-t">{{ PICK.createTitle }}</span><span class="wp-w">{{ PICK.createNote }}</span></div>
        <input v-model="creating.name" type="text" class="ui-in ui-in--s ui-in--work" :aria-label="NEW.name.label" :placeholder="NEW.name.label" maxlength="40">
        <input v-model="creating.one" type="text" class="ui-in ui-in--s ui-in--work" :aria-label="NEW.one.label" :placeholder="NEW.one.label + '（' + PICK.oneHint + '）'">
        <Picks v-if="!fixedKind" v-model="creating.kindId" :options="kinds" :label="PICK.kind" />
        <FormActs small :submit="PICK.submit" :busy-text="PAGE.creating" :busy="busy" :error="error" :need="missing" @cancel="creating = null" />
      </form>
    </div>`,
};
