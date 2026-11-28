import { ref } from "vue";
import { api, errorText } from "../api.js";
import { clone } from "./abilityTree.js";

// 一本书的能力与规则：整份读、整份写。改动都走 update(改法)：在最新的一份上套用改法再整体保存，
// 后端补好 id 后的整份就是新的 doc；几个 update 排队一个一个存，免得后一个盖掉前一个。
export function useAbilities(novelId) {
  const doc = ref(null);
  const error = ref("");
  const url = () => `/novels/${encodeURIComponent(novelId())}/abilities`;
  let queue = Promise.resolve();
  let epoch = 0; // 换书后，旧书还没回来的请求不能写进新书

  async function load() {
    const mine = ++epoch;
    doc.value = null;
    try {
      const got = await api("GET", url());
      if (mine === epoch) doc.value = got;
      return doc.value;
    } catch (e) {
      if (mine === epoch) error.value = errorText(e);
      return null;
    }
  }

  // 别处（聊天里采纳、撤销）改了这份文档：静默重取，不把页面清成"加载中"
  async function refresh() {
    const mine = epoch;
    try {
      const got = await api("GET", url());
      if (mine === epoch) doc.value = got;
    } catch {
      /* 取不到就留着现在的，下次操作会再报错 */
    }
  }

  // 返回保存后的整份；失败就抛出（原因由调用方显示），调用方可以留在原来的输入上
  function update(change) {
    const run = queue.then(async () => {
      const mine = epoch;
      const next = clone(doc.value);
      change(next);
      const saved = await api("PUT", url(), next);
      if (mine === epoch) doc.value = saved;
      return saved;
    });
    queue = run.catch(() => {}); // 一个失败不能卡住后面排队的
    return run;
  }

  return { doc, error, load, refresh, update };
}
