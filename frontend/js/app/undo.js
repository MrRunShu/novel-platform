import { SAID } from "../book/labels.js";
import { COMMON } from "../labels/base.js";
import { ask, say } from "./notice.js";

const named = (list) => list.map((x) => (x.name ? `${x.label}「${x.name}」` : x.label)).join("、") || SAID.nothing;

// send(confirm) 去撤。后来又改过、或撤不干净时后端先不动、列出清单：给作者看过，点了再真的撤
async function confirmed(send) {
  const made = await send(false);
  if (made.done !== false) return true;
  const note = made.kept.length ? SAID.undoKept(named(made.kept)) : "";
  return ask({ title: SAID.undoTitle, goneLabel: SAID.undoLost, gone: named(made.lost), note, action: COMMON.undo, plain: true, work: () => send(true) });
}

export const undoChange = (book, changeId) => confirmed((confirm) => book.change("POST", `/changes/${changeId}/undo`, { confirm }, { quiet: true }));
export const undoBlend = (book) => confirmed((confirm) => book.change("POST", "/blueprint/blend/undo", { confirm }));

// 一次改动存好以后，底下说一句，给一个「撤销」
export function offerUndo(book, changeId) {
  say(SAID.changed, async () => (await undoChange(book, changeId)) && say(SAID.undone));
}
