import { ref } from "vue";

// quiet：他自己点了取消，算没做成，但没有原因要写
export const reasonOf = (e) => (e?.quiet ? "" : e?.message || String(e));

// 一件要等结果的事：run(做法) 期间 busy 为真、再点不会发第二次；失败的原因放进 error，不往外抛。
// 成了返回 true（做法有返回值就返回它），失败或正忙返回 false。
// 一处有好几个按钮时给 run 第二个参数当名字，busy 就是正在做的那一件的名字。
export function useTask() {
  const busy = ref(false);
  const error = ref("");
  async function run(work, name = true) {
    if (busy.value) return false;
    busy.value = name;
    error.value = "";
    try {
      return (await work()) ?? true;
    } catch (e) {
      error.value = reasonOf(e);
      return false;
    } finally {
      busy.value = false;
    }
  }
  return { busy, error, run, clear: () => (error.value = "") };
}
