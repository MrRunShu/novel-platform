import { computed, onBeforeUnmount, shallowReactive, watch } from "vue";
import { reasonOf } from "../ui/useTask.js";

const GONE = 404;

// 从后端读来的一样东西：data（还没到是 null）、error（读取失败的原因；读到过的话 data 还留着，除非那样东西已经没了）、users（几个组件正在用）。
// load() 重新读，读完才算完。几次读同时在路上时只认最后发出的那次，晚到的旧结果不会盖住新的。
export function resource(read) {
  let latest = null;
  const it = shallowReactive({ data: null, error: "", users: 0, load });

  function load() {
    const mine = (async () => {
      const got = await read().then((data) => ({ data, error: "" }), (e) => ({ error: reasonOf(e), ...(e.status === GONE && { data: null }) }));
      if (latest !== mine) return latest;
      Object.assign(it, got);
    })();
    latest = mine;
    return mine;
  }
  return it;
}

// 在组件里用一样东西：马上读一次，组件在的时候书一变就跟着重读。pick() 给用哪一个，换了就换着用（例：换了一章）；
// 可以给空。返回的 value 就是现在用的那一个。
export function use(pick) {
  const current = computed(pick);
  let held = null; // 不能只看 current：离开页面时它可能已经变了，watch 却来不及跑
  function hold(next) {
    if (held) held.users--;
    held = next || null;
    if (!held) return;
    held.users++;
    held.load();
  }
  watch(current, hold, { immediate: true });
  onBeforeUnmount(() => hold(null));
  return current;
}
