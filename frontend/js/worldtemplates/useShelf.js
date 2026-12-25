import { computed, reactive } from "vue";
import { search, shelve } from "./library.js";

/**
 * 一处「找模板」：在看哪个大类、搜什么、点开了哪一份。library：() => 模板库（形状见 library.js）。
 * 世界观页和聊天拿同一个，所以一边点了另一边跟着变；换一本书时外面 open() 一次，回到开头。
 */
export function useShelf(library) {
  const at = reactive({ group: "", template: "", q: "" });
  const stock = computed(() => shelve(library()));
  const all = computed(() => stock.value.all);
  const group = computed(() => stock.value.groups.find((g) => g.id === at.group) || null);
  const hits = computed(() => (at.q.trim() ? search(all.value, at.q) : null)); // null = 没在搜
  const listed = computed(() => hits.value || group.value?.items || all.value); // 眼前列着的几份
  const byId = (id) => all.value.find((t) => t.id === id) || null;

  const open = (groupId = "") => Object.assign(at, { group: groupId, template: "", q: "" });
  const find = (q) => Object.assign(at, { q, template: "" });
  // 点开的那一份总在眼前的名单里：不在（从别处点过来的）就回到全部
  function look(id) {
    if (id && !listed.value.some((t) => t.id === id)) open();
    at.template = id;
  }
  // 眼前名单里它前后的那一份，没有就是 undefined
  const beside = (id, step) => listed.value[listed.value.findIndex((t) => t.id === id) + step];

  return reactive({ library: computed(library), at, all, groups: computed(() => stock.value.groups), group, hits, listed, picked: computed(() => byId(at.template)), byId, open, find, look, beside });
}
