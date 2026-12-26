import { shallowReactive } from "vue";
import { api } from "../api.js";
import { resource } from "../book/resource.js";
import { reasonOf } from "../ui/index.js";
import { books, openFolder } from "./shelf.js";

// 放书的文件夹：{ dir, fixed 启动时指定的、不能改, problem 找不到时的原因 }
export const storage = resource(() => api("GET", "/storage"));

// 换到哪一步了，页面照着画（settings/StoragePane.js）：
//   busy   在等什么：pick 等他在系统窗口里选｜look 看能不能用｜copy、move 正在换；空是没在等
//   paste  弹不出系统窗口，让他粘贴路径
//   target 选好了、等他定书要不要带走：{ dir, books 有几本 }
//   done   换好了：{ dir, old, copied, books }
const IDLE = { busy: "", paste: false, target: null, error: "", done: null };
export const change = shallowReactive({ ...IDLE });

async function step(busy, work) {
  if (change.busy) return;
  Object.assign(change, { busy, error: "", done: null });
  try {
    await work();
  } catch (e) {
    change.error = reasonOf(e);
  } finally {
    change.busy = "";
  }
}

async function look(dir) {
  change.busy = "look";
  change.target = null;
  const found = await api("POST", "/storage/look", { dir });
  if (found.books) change.target = found;
  else await move(found, false);
}

async function move(target, copy) {
  change.busy = copy ? "copy" : "move";
  const made = await api("POST", "/storage/move", { dir: target.dir, copy_books: copy });
  Object.assign(change, { ...IDLE, busy: change.busy, done: { ...made, copied: copy, books: target.books } });
  await Promise.all([storage.load(), books.load()]);
}

export const storageEvents = {
  "open-folder": () => openFolder(),
  "pick-folder": () =>
    step("pick", async () => {
      Object.assign(change, { target: null, paste: false });
      const { dir } = await api("POST", "/storage/pick");
      if (dir === null) change.paste = true;
      else if (dir) await look(dir);
    }),
  "give-folder": (dir) => step("look", () => look(dir)),
  "move-books": (copy) => step(copy ? "copy" : "move", () => move(change.target, copy)),
  "keep-folder": () => Object.assign(change, IDLE),
};
