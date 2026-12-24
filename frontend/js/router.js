import { createRouter, createWebHashHistory } from "vue-router";
import Shelf from "./pages/Shelf.js";
import Overview from "./pages/Overview.js";
import Node from "./pages/Node.js";
import Volume from "./pages/Volume.js";
import Card from "./pages/Card.js";
import EnterVolume from "./pages/EnterVolume.js";
import Lines from "./pages/Lines.js";
import Book from "./pages/Book.js";
import { leaveGuard } from "./leaveGuard.js";

// 路由全表（草案 5.10）。meta.fallback 标出通配兜底，聊天的跳转靠它判断"去不了"。
// 带 ref 的路径要对 ref 做 encodeURIComponent（里面有 ":"）；新故事卡的路由必须排在故事卡页前面。
const routes = [
  { path: "/", component: Shelf },
  { path: "/n/:id", component: Overview },
  { path: "/n/:id/book", component: Book }, // 从头读到尾的正文
  // ref 里有编码过的冒号，用 (.*) 接住；bare 是整页铺满，不要外壳的内边距
  { path: "/n/:id/node/:ref(.*)", component: Node, meta: { bare: true } },
  { path: "/n/:id/lines", component: Lines, meta: { bare: true } },
  { path: "/n/:id/volume/:vol", component: Volume, meta: { bare: true } },
  { path: "/n/:id/enter-volume", component: EnterVolume }, // 过渡页：建好第一卷（若还没有）再跳卷页
  // 故事卡页只有一个：:card 是 new 时是新故事卡
  { path: "/n/:id/card/:vol/new", component: Card, meta: { bare: true } },
  { path: "/n/:id/card/:vol/:card", component: Card, meta: { bare: true } },
  { path: "/:rest(.*)*", redirect: "/", meta: { fallback: true } },
];

export const router = createRouter({ history: createWebHashHistory(), routes });
router.beforeEach(leaveGuard);
