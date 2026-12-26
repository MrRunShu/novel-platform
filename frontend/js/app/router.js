import { createRouter, createWebHashHistory } from "vue-router";
import BookFrame from "./BookFrame.js";
import CardView from "./CardView.js";
import LinesView from "./LinesView.js";
import OverviewView from "./OverviewView.js";
import ReadView from "./ReadView.js";
import ShelfView from "./ShelfView.js";
import VolumeView from "./VolumeView.js";
import WorldView from "./WorldView.js";

// meta.page 是侧栏里亮哪一页；meta.paper 是排版页的底（书架、总览、正文），其余是卡片页的底；meta.chat 是右边有聊天栏的，也是聊天里对这一页的叫法
const routes = [
  { path: "/", component: ShelfView },
  {
    path: "/n/:book",
    component: BookFrame,
    children: [
      { path: "", component: OverviewView, meta: { page: "overview", paper: true } },
      { path: "world", component: WorldView, meta: { page: "world", chat: "world" } },
      { path: "read", component: ReadView, meta: { page: "read", paper: true } },
      { path: "lines", component: LinesView, meta: { page: "lines", chat: "lines" } },
      { path: "card/:card", component: CardView, meta: { chat: "card" } },
      { path: "volume/:volume", component: VolumeView, meta: { chat: "volume" } },
    ],
  },
  { path: "/:rest(.*)*", redirect: "/" },
];

export const router = createRouter({ history: createWebHashHistory(), routes });
