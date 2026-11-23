import { ref } from "vue";
import { errorText } from "./api.js";

// 一个按钮动作的"进行中 + 失败原因"：run(action) 期间 busy 为真，失败把后端的话放进 error，不往外抛。
export function useBusyAction() {
  const busy = ref(false);
  const error = ref("");
  async function run(action) {
    busy.value = true;
    error.value = "";
    try {
      await action();
    } catch (e) {
      error.value = errorText(e);
    } finally {
      busy.value = false;
    }
  }
  return { busy, error, run };
}
