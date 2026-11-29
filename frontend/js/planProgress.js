import { api } from "./api.js";
import { refreshSuggestions } from "./stores/chat.js";

// 规划是一次要几十秒的同步请求；被校验打回时后端在重问，进度只能轮询取：每 1.5 秒问一次 {retry: n}。
// base 是这张卡的接口路径；onRetry(n) 每次轮询都调（n 为 0 表示没有重问）。返回停止函数，规划结束或组件卸载时调。
const INTERVAL = 1500;

export function watchPlanRetry(base, onRetry) {
  const timer = setInterval(async () => {
    try {
      onRetry((await api("GET", `${base}/plan/status`)).retry);
    } catch {
      // 取不到进度不打扰作者，规划本身的结果由主请求报告
    }
  }, INTERVAL);
  return () => clearInterval(timer);
}

// 让 AI 规划（或重新规划）这张卡：发请求、规划期间轮询进度、成功后让聊天里的建议卡跟着出现。
// 卡页的"让 AI 规划章节"（PlanEmpty）和聊天里的问题卡共用这一处；失败原样抛出，由调用方显示。
export async function generatePlan(base, opinion, onRetry) {
  const stop = watchPlanRetry(base, onRetry);
  try {
    await api("POST", `${base}/plan/generate`, { opinion });
    refreshSuggestions();
  } finally {
    stop();
    onRetry(0);
  }
}
