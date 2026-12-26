import { api } from "../api.js";
import { resource } from "../book/resource.js";
import { toBook } from "../book/shapes.js";
import { whereText } from "../shelfpage/labels.js";
import { reasonOf } from "../ui/index.js";
import { say } from "./notice.js";

// 书架上全部的书。换书的单子、书架页都用这一份。
export const books = resource(async () => (await api("GET", "/novels")).map(toBook));

// 换书单子里的一行。打不开的书不在单子里，只在书架上列着
export const bookRows = (list) => (list || []).filter((b) => !b.broken).map((b) => ({ id: b.id, name: b.name, sub: whereText(b) }));

const change = async (method, path, body) => {
  const made = await api(method, path, body);
  await books.load();
  return made;
};
export const createBook = async (title) => (await change("POST", "/novels", { title })).novel_id;
export const renameBook = (id, title) => change("PUT", `/novels/${id}`, { title });
export const removeBook = (id) => change("DELETE", `/novels/${id}`);
export const openFolder = (id = "") => api("POST", "/storage/open", { novel_id: id }).catch((e) => say(reasonOf(e)));
