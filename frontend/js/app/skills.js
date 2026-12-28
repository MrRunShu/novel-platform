import { watch } from "vue";
import { api } from "../api.js";
import { resource } from "../book/resource.js";
import { SKILLS } from "../labels/skills.js";

const MB = 1024 * 1024;
const SIZE_MAX = 20; // MB。和后端一样：太大的传到一半会被掐断，那时只看得到「连不上」，所以先在这里说清
const COUNT_MAX = 500;

// 作者装的写作 Skill，全软件一份：{ skills: [{ id, name, when, category, use 用在哪, on, from_where }], categories 真有 Skill 的, builtin_categories 自带的,
//   recommended 跟着软件放的推荐 [{ id, name, when, category, added 装过没有 }], sorting AI 正在归类的那几个的 id }
export const skills = resource(() => api("GET", "/skills"));

// AI 在后台归类，归好了没有人来说：还有没归好的就隔一会儿再读一遍
const SORTING_MS = 1200;
let again = 0;
watch(() => skills.data, (now) => {
  clearTimeout(again);
  if (now?.sorting.length) again = setTimeout(skills.load, SORTING_MS);
});

// 一本书在用的几个：{ skills: [{ id, name, use 用在哪, by 谁加载的 author｜auto｜ai, why 现在为什么用不了 }] }；drop(id) 去掉一个
export function bookSkills(bookId) {
  const root = `/novels/${encodeURIComponent(bookId)}/skills`;
  const it = resource(() => api("GET", root));
  it.drop = async (id) => {
    await api("DELETE", `${root}/${encodeURIComponent(id)}`);
    await it.load();
  };
  return it;
}

const at = (id, tail = "") => `/skills/${encodeURIComponent(id)}${tail}`;
async function changed(work) {
  const made = await work;
  await skills.load();
  return made;
}

// 几种来法：{ files: [File] }｜{ url }｜{ recommended 推荐的 id }｜{ name, when, body } 自己写的
function formOf({ files = [], ...cells }) {
  if (files.length > COUNT_MAX) throw new Error(SKILLS.tooMany(files.length, COUNT_MAX));
  if (files.reduce((sum, f) => sum + f.size, 0) > SIZE_MAX * MB) throw new Error(SKILLS.tooBig(SIZE_MAX));
  const form = new FormData();
  for (const file of files) {
    form.append("files", file, file.name);
    if (file.webkitRelativePath) form.append("paths", file.webkitRelativePath);
  }
  for (const [key, value] of Object.entries(cells)) form.append(key, value);
  return form;
}

const look = async (source) => api("POST", "/skills/look", formOf(source));
// 装上看过的第 n 个，name、when 是他改过的；同名的换掉
const add = ({ token, n = 1, name, when }) => changed(api("POST", "/skills", { token, n, name, when }));

// 设置里那一页要做的事，都返回 Promise，办完 skills 已经是新的
export const skillActions = {
  look, // 读出里面有几个，不装：{ token, from_where, origin 推荐的才有 { author, license, url }, found: [{ n, name, when, body, files, programs, from_file, notes }], bad: [{ name, why }] }
  add,
  write: async (cells) => add({ token: (await look(cells)).token, when: cells.when }),
  read: (id) => api("GET", at(id)), // 清单里的一项，另有 body、files、programs
  file: ({ id, token, n }, path) => api("GET", (id ? at(id) : `/skills/look/${token}/${n}`) + `/file?path=${encodeURIComponent(path)}`).then((x) => x.text),
  edit: (id, cells) => changed(api("PUT", at(id), cells)),
  sort: (id, category) => skillActions.edit(id, { category: category === SKILLS.noCategory ? "" : category }), // 换到这一类，「未分类」也行
  turn: (id, on) => changed(api("PUT", at(id, "/on"), { on })),
  remove: (id) => changed(api("DELETE", at(id))),
};
