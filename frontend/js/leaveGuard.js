import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { errorText } from "./api.js";

// 离开页面前的确认：谁手里有"丢了会可惜"的东西，谁登记一个读取函数；这里统一读取、统一问。
// 读取函数返回 null（没事，可以直接走）或 {title, message, keepLabel, dropLabel, keep(), drop()}：
//   keep()  保留已有内容（写到一半的存成半成品 / 保存手改）；drop()  丢弃；抛错表示没做成，不离开。
const sources = shallowRef([]);
export const pending = ref(null); // 正在问的这一次：{state, busy, error, resolve}

// 当前需要确认的第一项；读取函数里读的响应式数据一变，它就跟着变
const current = computed(() => {
  for (const read of sources.value) {
    const state = read();
    if (state) return state;
  }
  return null;
});

// 页面登记：组件卸载就注销
export function useLeaveGuard(read) {
  sources.value = [...sources.value, read];
  onBeforeUnmount(() => (sources.value = sources.value.filter((r) => r !== read)));
}

// 刷新、关标签页走浏览器自带的提示；只在有东西要确认时才挂着（sync：一结束立刻摘掉）
const warnUnload = (e) => {
  e.preventDefault();
  e.returnValue = "";
};
watch(
  () => current.value !== null,
  (need) => window[need ? "addEventListener" : "removeEventListener"]("beforeunload", warnUnload),
  { flush: "sync" },
);

// 程序自己换地址（写章开始、写完换到那一章）不算"离开"：包住它的导航
let bypass = 0;
export async function withoutGuard(navigate) {
  bypass++;
  try {
    return await navigate();
  } finally {
    bypass--;
  }
}

// 返回 "keep" | "drop" | "stay"
function ask(state) {
  return new Promise((resolve) => (pending.value = { state, busy: false, error: "", resolve }));
}

// 对话框里点了某个按钮。做事失败（保存失败等）时对话框留着，显示原因
export async function choose(choice) {
  const p = pending.value;
  if (!p || p.busy) return;
  if (choice === "stay") {
    pending.value = null;
    return p.resolve("stay");
  }
  p.busy = true;
  p.error = "";
  try {
    await p.state[choice]();
  } catch (e) {
    p.busy = false;
    p.error = errorText(e);
    return;
  }
  pending.value = null;
  p.resolve(choice);
}

// 要把当前页面整个重画之前问（手改到一半的会丢），和离开页面是同一个确认框；返回能不能重画
export async function mayDiscard() {
  const state = current.value;
  return !state || (!pending.value && (await ask(state)) !== "stay");
}

// router.beforeEach 用：要确认就等用户选，选"继续留在这里"或没做成就取消这次导航
export async function leaveGuard(to, from) {
  const state = current.value;
  if (!state || bypass > 0 || to.fullPath === from.fullPath) return true;
  if (pending.value) return false; // 对话框开着时又来一次导航（连点、后退）：忽略
  return (await ask(state)) !== "stay";
}
