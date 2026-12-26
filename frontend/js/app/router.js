import { createRouter, createWebHashHistory } from "vue-router";
import BookFrame from "./BookFrame.js";
import CardView from "./CardView.js";
import OverviewView from "./OverviewView.js";
import ReadView from "./ReadView.js";
import ShelfView from "./ShelfView.js";
import WorldView from "./WorldView.js";

// meta.page 是侧栏里亮哪一页，meta.paper 是排版页的底（书架、总览、正文），其余是卡片页的底
const routes = [
  { path: "/", component: ShelfView },
  {
    path: "/n/:book",
    component: BookFrame,
    children: [
      { path: "", component: OverviewView, meta: { page: "overview", paper: true } },
      { path: "world", component: WorldView, meta: { page: "world" } },
      { path: "read", component: ReadView, meta: { page: "read", paper: true } },
      { path: "card/:card", component: CardView, meta: {} },
    ],
  },
  { path: "/:rest(.*)*", redirect: "/" },
];

export const router = createRouter({ history: createWebHashHistory(), routes });
