import { useDraft } from "../ui/drafts.js";
import { newDraft } from "./cardQueue.js";

// 照意见改好的几处，要哪几处不要哪几处：右边的卡和左边的正文勾的是同一份，刷新也在。
// id 是待处理里那一件的编号；edit 是它 edits 里的一项，默认都要
export const useFix = (id) => useDraft(() => `inbox:${id()}/answer`, () => newDraft({}), { always: true, saved: true });
export const isWanted = (draft, edit) => !draft?.off[edit.id];
export const wantedOf = (draft, edits) => edits.filter((x) => isWanted(draft, x)).map((x) => x.id);
