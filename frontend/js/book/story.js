// 书下那一列里的卡和卷：新建、改名、删。总览和侧栏都用它。
import { refId, refType } from "../ui/refs.js";

export async function create(book, { kind, premise, name, volumeId = null, scenes = [] }) {
  if (kind === "volume") return book.change("POST", "/volumes", { name, premise });
  return book.change("POST", "/cards", { body: `# ${name}\n\n## 核心\n${premise}`, volume_id: volumeId, scenes }, { quiet: true });
}

// 卡名是卡纲的第一行
export async function renameCard(book, cardId, name) {
  const { body } = await book.get(`/cards/${cardId}`);
  const rest = body.startsWith("#") && !body.startsWith("##") ? body.replace(/^.*\n*/, "") : body;
  return book.change("PUT", `/cards/${cardId}`, { body: `# ${name}\n\n${rest}` });
}

export const rename = (book, ref, name) => (refType(ref) === "volume" ? book.change("PUT", `/volumes/${refId(ref)}`, { name }) : renameCard(book, refId(ref), name));

// done 见 book.js 的 change
export const remove = (book, ref, done) => book.change("DELETE", `/${refType(ref)}s/${refId(ref)}`, undefined, { done });
