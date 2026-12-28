import { renameCard } from "./story.js";

/**
 * 故事卡页要改书的动作（页面怎么说）→ 发给后端。now() 给后端的 { route } 和占着这张卡的 job。
 * 返回 perform(动作) => Promise，没做成就抛错。
 */
export function cardActions(book, cardId, now) {
  const url = `/cards/${cardId}`;
  const put = (path, body) => book.change("PUT", path, body);
  const post = (path, body = {}) => book.change("POST", path, body);
  const drop = (path, more) => book.change("DELETE", path, undefined, more);
  const write = (mode) => ({ chapterId }) => post(`${url}/chapters/write`, { items: [{ mode, chapter_id: chapterId }] });
  const editChapter = ({ chapterId, field, value }) => put(`${url}/chapters/${chapterId}/outline`, { [field]: value });

  // 「按此重写正文」：先把改过的那段话存上，再照它重写。story 没给就照原来的
  async function rewrite({ chapterId, story }) {
    if (story !== undefined) await editChapter({ chapterId, field: "story", value: story });
    return write("rewrite")({ chapterId });
  }
  const askTurn = ({ stageId, wish = "" }) => post(`/stages/${stageId}/turn`, { wish });
  // 换一个转折点：已经定下的那个先拿掉，再请 AI 另提一个
  async function swapTurn({ stageId, index }) {
    const { turns } = now().route.stages.find((g) => g.id === stageId);
    await put(`/stages/${stageId}`, { turns: turns.filter((_, i) => i !== index) });
    return askTurn({ stageId, wish: `不要这一个：${turns[index].text}` });
  }

  const editCard = {
    premise: (core) => put(`${url}/console`, { core }),
    name: (name) => renameCard(book, cardId, name),
    scenes: (scenes) => put(url, { scenes }), // 全部的场景，写过的原样带着
  };
  const actions = {
    "edit-card": ({ field, value }) => editCard[field](value),
    // 阶段卡
    "edit-stage": ({ stageId, cells }) => put(`/stages/${stageId}`, cells),
    "ask-turn": askTurn,
    "swap-turn": swapTurn,
    "end-stage": ({ stageId }) => post(`/stages/${stageId}/end`),
    // 章
    "edit-chapter": editChapter,
    "edit-text": ({ chapterId, edits }) => put(`${url}/paragraphs`, { edits: edits.map((x) => ({ chapter_id: chapterId, ...x })) }),
    opinion: ({ chapterId, index, before, text }) => post(`${url}/rework`, { notes: [{ chapter_id: chapterId, index, before, text }] }),
    "delete-chapter": ({ chapterId, done }) => drop(`${url}/chapters/${chapterId}`, { done }),
    "write-chapter": write("new"),
    "resume-chapter": write("continue"),
    "rewrite-chapter": rewrite,
    stop: () => post(`/jobs/${now().job.id}/stop`),
    // 审核。where 是哪一处，照抄那一次的 fixes 里的
    "review-now": ({ stageId }) => post(`${url}/reviews`, stageId ? { stage_id: stageId } : {}), // 不说哪个阶段：还没审过的都审
    "review-restore": ({ id, ideaId }) => post(`/reviews/${id}/ideas/${ideaId}/restore`),
    "review-go-on": ({ id }) => post(`/reviews/${id}/go-on`),
    "review-stop": ({ jobId }) => post(`/jobs/${jobId}/stop`),
    "review-back": ({ id, where }) => post(`/reviews/${id}/back`, where),
    // 人物的档位，和世界观页是同一个
    "set-tier": ({ personId, tier }) => put(`/world/people/${personId}`, { tier }),
  };
  return async (action) => actions[action.type](action);
}
