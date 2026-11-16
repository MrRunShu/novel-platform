import { useRouter } from "vue-router";

export const NO_ROUTE_TEXT = "这个位置现在去不了";

// 聊天里"带你去某页"的统一入口（确认卡的按钮、聊天事件）。
// reach(path) 不动页面，只回答：去得了吗（路由表里有没有这页，通配兜底会静默回书架，所以要单独拦）、是不是已经在那页。
// go(path) 能去且不在那页才跳，返回同样的 {ok, here}。
export function useGoto() {
  const router = useRouter();
  const reach = (path) => {
    const to = router.resolve(path);
    return { ok: !to.meta.fallback, here: to.fullPath === router.currentRoute.value.fullPath };
  };
  const go = (path) => {
    const status = reach(path);
    if (status.ok && !status.here) router.push(path);
    return status;
  };
  return { reach, go };
}
