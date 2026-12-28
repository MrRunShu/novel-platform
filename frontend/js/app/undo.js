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

// 清单里的一处：连着改的几次一起撤。已经没有了的（别处撤过），把清单换成现在的
export const undoEdit = (book, id) =>
  confirmed((confirm) => book.change("POST", `/edits/${id}/undo`, { confirm }, { quiet: true })).catch((e) => {
    if (e.status === 404) book.edits.load();
    throw e;
  });

// 一次改动存好以后，底下说一句，给一个「撤销」。undone 是撤完以后做的
export function offerUndo(book, changeId, undone) {
  say(SAID.changed, async () => {
    if (!(await undoChange(book, changeId))) return;
    say(SAID.undone);
    undone();
  });
}
