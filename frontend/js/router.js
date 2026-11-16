import { createRouter, createWebHashHistory } from "vue-router";
import Shelf from "./pages/Shelf.js";
import Overview from "./pages/Overview.js";
import Node from "./pages/Node.js";
import Volume from "./pages/Volume.js";
import Card from "./pages/Card.js";

// 路由全表（草案 5.10）。meta.label 是"上次停在"里显示的页面名；meta.fallback 标出通配兜底，聊天的跳转靠它判断"去不了"。
// 带 ref 的路径要对 ref 做 encodeURIComponent（里面有 ":"）；新故事卡的路由必须排在故事卡页前面。
const routes = [
  { path: "/", component: Shelf },
  { path: "/n/:id", component: Overview, meta: { label: "总览" } },
  // ref 里有编码过的冒号，用 (.*) 接住；位置名要等数据到了才知道，由页面自己报；bare 是整页铺满，不要外壳的内边距
  { path: "/n/:id/node/:ref(.*)", component: Node, meta: { selfReport: true, bare: true } },
  // 同节点页：位置名要等卷名到了才知道，由页面自己报；整页铺满
  { path: "/n/:id/volume/:vol", component: Volume, meta: { selfReport: true, bare: true } },
  // 故事卡页只有一个：:card 是 new 时是新故事卡。位置名同样等数据到了由页面自己报
  { path: "/n/:id/card/:vol/new", component: Card, meta: { selfReport: true, bare: true } },
  { path: "/n/:id/card/:vol/:card", component: Card, meta: { selfReport: true, bare: true } },
  { path: "/:rest(.*)*", redirect: "/", meta: { fallback: true } },
];

export const router = createRouter({ history: createWebHashHistory(), routes });
