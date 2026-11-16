import { api } from "./api.js";

const ROUTE_MAX = 300;
const LABEL_MAX = 100;

// 超长的地址（人名、设定名很长）退到合法的上级页：节点页退到世界观页，故事卡页退到整卷页，其余退到书的总览。
// 用的是地址里已经编码过的片段，不再编码第二次。退完还超长就不记。
function fitRoute(route) {
  if (route.length <= ROUTE_MAX) return route;
  const [, , id, kind, vol] = route.split("?")[0].split("/"); // /n/<书>/card/<卷>/<卡>
  const parent = kind === "card" && vol ? `/n/${id}/volume/${vol}` : kind === "node" ? `/n/${id}/node/world` : `/n/${id}`;
  return parent.length <= ROUTE_MAX ? parent : null;
}

// 每次进入某本书里的页面，就记下"上次停在这里"，书架的"继续上次"用它。
// 失败只在控制台提一句：记位置不能打扰写作。
let lastSent = "";
function send(novelId, route, label) {
  const path = fitRoute(route);
  if (!novelId || !path) return;
  const shown = label.slice(0, LABEL_MAX);
  const key = `${path}\n${shown}`;
  if (key === lastSent) return;
  lastSent = key;
  api("PUT", `/novels/${encodeURIComponent(novelId)}/last-position`, { route: path, label: shown }).catch((e) => {
    lastSent = ""; // 没记上，下次进来还要再试
    console.warn("没能记下上次停在哪里：", e.detail || e.message);
  });
}

export function trackPosition(router) {
  router.afterEach((to) => {
    // selfReport 的页面名字要等数据到了才知道，由页面自己调 reportPosition
    if (to.meta.selfReport) return;
    send(to.params.id, to.path, to.meta.label ?? "");
  });
}

// path 缺省是当前页的地址（不带 ?query：query 里是一次性指令，如 chapter=new）；要带 query 的页面（故事卡页的 ?chapter=）自己给
export const reportPosition = (route, label, path = route.path) => send(route.params.id, path, label);
