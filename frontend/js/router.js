import { createRouter, createWebHashHistory } from "vue-router";
import Shelf from "./pages/Shelf.js";
import Overview from "./pages/Overview.js";
import Node from "./pages/Node.js";
import Volume from "./pages/Volume.js";
import Card from "./pages/Card.js";
import Lines from "./pages/Lines.js";
import Book from "./pages/Book.js";
import { leaveGuard } from "./leaveGuard.js";

// 路由全表（草案 5.10）。meta.fallback 标出通配兜底，聊天的跳转靠它判断"去不了"。
// 带 ref 的路径要对 ref 做 encodeURIComponent（里面有 ":"）。
const routes = [
  { path: "/", component: Shelf },
  { path: "/n/:id", component: Overview },
  { path: "/n/:id/book", component: Book }, // 从头读到尾的正文
  // ref 里有编码过的冒号，用 (.*) 接住；bare 是整页铺满，不要外壳的内边距
  { path: "/n/:id/node/:ref(.*)", component: Node, meta: { bare: true } },
  { path: "/n/:id/lines", component: Lines, meta: { bare: true } },
  { path: "/n/:id/volume/:volume", component: Volume, meta: { bare: true } },
  // 故事卡页只有一个：没有 :card 是新故事卡（建在哪一卷里写在 ?volume=，不写就不属于任何卷）。卡不跟着卷走，地址里没有卷
  { path: "/n/:id/card/new", component: Card, meta: { bare: true } },
  { path: "/n/:id/card/:card", component: Card, meta: { bare: true } },
  // 旧地址（卡前面带着卷）：聊天记录、收藏里还有，跳到新地址
  { path: "/n/:id/card/:vol/new", redirect: (to) => ({ path: `/n/${to.params.id}/card/new`, query: { ...to.query, volume: to.params.vol } }) },
  { path: "/n/:id/card/:vol/:card", redirect: (to) => ({ path: `/n/${to.params.id}/card/${to.params.card}`, query: to.query }) },
  { path: "/n/:id/enter-volume", redirect: (to) => `/n/${to.params.id}` },
  { path: "/:rest(.*)*", redirect: "/", meta: { fallback: true } },
];

export const router = createRouter({ history: createWebHashHistory(), routes });
router.beforeEach(leaveGuard);
