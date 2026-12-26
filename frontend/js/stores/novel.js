import { reactive } from "vue";
import { api, errorText } from "../api.js";

// 侧栏和书架页共用的书列表；改动后一律重新拉，列表以后端为准。locked 是打不开的书（旧版软件的），带原因 problem
export const novels = reactive({ list: [], locked: [], loaded: false, error: null });

// 侧栏和书架页启动时会同时要，合并成一次请求
let inflight = null;
export function loadNovels() {
  inflight ??= api("GET", "/novels")
    .then((all) => {
      novels.list = all.filter((b) => !b.problem);
      novels.locked = all.filter((b) => b.problem);
      novels.error = null;
    })
    .catch((e) => {
      novels.error = e;
    })
    .finally(() => {
      novels.loaded = true;
      inflight = null;
    });
  return inflight;
}

async function changeThenReload(method, path, body) {
  const result = await api(method, path, body);
  await loadNovels();
  return result;
}

const novelPath = (id) => `/novels/${encodeURIComponent(id)}`;

export const createNovel = async () => (await changeThenReload("POST", "/novels", {})).novel_id;
export const renameNovel = (id, title) => changeThenReload("PUT", novelPath(id), { title });
export const deleteNovel = (id) => changeThenReload("DELETE", novelPath(id));

// ---- 显示名 ----
// 书名可以为空、可以重复，只有 id 是标识：空名只在显示时换成"未命名"，不写回书名字段。
export const UNTITLED = "未命名";
export const isUntitled = (book) => !(book.title ?? "").trim();

// all 传整个书架时，同时有 ≥2 本没取名才带创建日期区分；不传就只显示"未命名"
export function bookTitle(book, all = []) {
  if (!isUntitled(book)) return book.title.trim();
  const d = new Date(book.created_at);
  if (all.filter(isUntitled).length < 2 || Number.isNaN(d.getTime())) return UNTITLED;
  return `${UNTITLED} · ${d.getMonth() + 1}月${d.getDate()}日`;
}

// 书架的"新建一本"和侧栏的"新建小说"共用，防连点也是共用的
export const newBook = reactive({ busy: false, error: "" });
export async function createBlankNovel() {
  if (newBook.busy) return null;
  newBook.busy = true;
  newBook.error = "";
  try {
    return await createNovel();
  } catch (e) {
    newBook.error = errorText(e);
    return null;
  } finally {
    newBook.busy = false;
  }
}

// ---- 最近打开 ----
// 路由进入某本书（任意子页面）时记一次，书架按它排序；在同一本书里换页、刷新书架不重复记。
// 失败只在控制台提一句：记这个不能打扰写作。
export function trackOpened(router) {
  let current = "";
  router.afterEach((to) => {
    const id = to.params.id ?? "";
    if (id && id !== current) {
      api("POST", `${novelPath(id)}/opened`).catch((e) => console.warn("没能记下最近打开的书：", e.detail || e.message));
    }
    current = id;
  });
}
