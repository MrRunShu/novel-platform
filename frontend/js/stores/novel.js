import { reactive } from "vue";
import { api } from "../api.js";

// 侧栏和书架页共用的书列表；改动后一律重新拉，列表以后端为准
export const novels = reactive({ list: [], loaded: false, error: null });

// 侧栏和书架页启动时会同时要，合并成一次请求
let inflight = null;
export function loadNovels() {
  inflight ??= api("GET", "/novels")
    .then((list) => {
      novels.list = list;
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

export const createNovel = async (title) => (await changeThenReload("POST", "/novels", { title })).novel_id;
export const renameNovel = (id, title) => changeThenReload("PUT", novelPath(id), { title });
export const deleteNovel = (id) => changeThenReload("DELETE", novelPath(id));
