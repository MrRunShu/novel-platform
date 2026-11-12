// 路由：每次跳转新建一个 view，旧 view 的 alive() 随即为 false，它名下还没回来的请求结果一律丢弃。
// 页面状态都在各自的闭包和 DOM 里，换路由就整个丢掉，所以输入内容不会带到另一本书。
import { api, novelPath } from "./api.js";
import { createView } from "./layout.js";
import { novelsPage } from "./pages/novels.js";
import { worldPage } from "./pages/world.js";
import { libraryPage } from "./pages/library.js";
import { planPage } from "./pages/plan.js";
import { planBoardPage } from "./pages/plan_board.js";
import { cardChaptersPage } from "./pages/card_chapters.js";
import { planWritePage } from "./pages/plan_write.js";

const ROUTES = [
  { re: /^\/$/, page: novelsPage },
  { re: /^\/n\/([^/]+)\/world$/, nav: "world", page: worldPage },
  { re: /^\/n\/([^/]+)\/plan$/, nav: "plan", page: planPage },
  { re: /^\/n\/([^/]+)\/plan\/board$/, nav: "plan", page: planBoardPage },
  { re: /^\/n\/([^/]+)\/plan\/card\/([^/]+)$/, nav: "plan", page: cardChaptersPage },
  { re: /^\/n\/([^/]+)\/plan\/write$/, nav: "plan", page: planWritePage },
  { re: /^\/n\/([^/]+)\/library(?:\/([^/]+))?$/, nav: "library", page: libraryPage },
];

const app = document.getElementById("app");
let token = 0;

// 目标就是当前地址时 hashchange 不会触发，要手动重跑
function go(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

async function route() {
  const mine = ++token;
  const alive = () => mine === token;
  const path = location.hash.replace(/^#/, "") || "/";
  const hit = ROUTES.map((r) => [r, r.re.exec(path)]).find(([, m]) => m);
  if (!hit) return location.replace("#/");

  const [r, m] = hit;
  let id = null;
  let param;
  try {
    id = r.nav ? decodeURIComponent(m[1]) : null;
    param = m[2] ? decodeURIComponent(m[2]) : undefined;
  } catch {
    return location.replace("#/"); // 地址里有非法的 % 转义
  }
  const view = createView({ alive, novelId: id, nav: r.nav });
  app.replaceChildren(view.root);
  const ctx = { id, param, view, go };

  try {
    if (id) {
      ctx.novel = await api("GET", novelPath(id));
      if (!alive()) return;
      view.setNovelTitle(ctx.novel.title);
    }
    await r.page(ctx);
  } catch (e) {
    if (alive()) view.fail(e, { retry: route });
  }
}

window.addEventListener("hashchange", route);
route();
