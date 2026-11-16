import { api } from "./api.js";

// 卡 id 全书唯一，卡也不会换卷，所以查到的对应关系不会过期。
const volumeOf = new Map();
const keyOf = (novelId, cardId) => `${novelId}/${cardId}`;

// 聊天事件和确认卡只给卡 id，而卡页的路由要卷 id：按需把各卷的卡扫一遍，扫到的都记下，之后不再请求。
export async function findCardVolume(novelId, cardId) {
  const key = keyOf(novelId, cardId);
  if (!volumeOf.has(key)) {
    const base = `/novels/${encodeURIComponent(novelId)}/volumes`;
    const volumes = await api("GET", base);
    const lists = await Promise.all(volumes.map((v) => api("GET", `${base}/${encodeURIComponent(v.id)}/cards`)));
    volumes.forEach((v, i) => lists[i].forEach((c) => volumeOf.set(keyOf(novelId, c.id), v.id)));
  }
  return volumeOf.get(key) ?? null;
}
