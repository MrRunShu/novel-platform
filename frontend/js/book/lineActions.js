// 线库的动作（名字和参数见接线对照 0.5）→ 发给后端。每个都等新的数据到了才算完，没做成就抛错。
export function lineActions(book) {
  const { change } = book;
  const post = (path, body = {}) => change("POST", path, body);
  const put = (path, body) => change("PUT", path, body);
  const drop = (path) => change("DELETE", path);
  const seed = ({ text, chapter_no, line_id }) => ({ text, chapter_no, line_id: line_id || null });

  const actions = {
    "line-create": ({ name, intro, color, spawn_from = "" }) => post("/lines", { name, intro, color: color || "", spawn_from }),
    "line-edit": ({ id, name, intro }) => put(`/lines/${id}`, { name, intro }),
    "line-color": ({ id, color }) => put(`/lines/${id}`, { color }),
    "line-close": ({ id, step_id }) => post(`/lines/${id}/end`, { step_id }),
    "line-reopen": ({ id }) => drop(`/lines/${id}/end`),
    "line-merge": ({ id, into_id }) => post(`/lines/${id}/merge`, { into: into_id }),
    "line-delete": ({ id }) => drop(`/lines/${id}`),
    "line-pending": ({ id, accept }) => post(`/pending/${id}/${accept ? "accept" : "reject"}`),
    "line-use": ({ id, where }) => post(`/lines/${id}/use`, { where }),
    "step-line": ({ step_id, line_id }) => post("/steps/line", { step_ids: [step_id], line_id: line_id || null }),
    "relation-add": ({ step_id, kind, line_id }) => put(`/steps/${step_id}/lines`, { kind, line_id }),
    "relation-remove": ({ step_id, line_id }) => drop(`/steps/${step_id}/lines/${line_id}`),
    "seed-create": (a) => post("/seeds", seed(a)),
    "seed-edit": ({ id, ...a }) => put(`/seeds/${id}`, seed(a)),
    "seed-close": ({ id, chapter_no, text }) => post(`/seeds/${id}/close`, { chapter_no, text }),
    "seed-reopen": ({ id }) => drop(`/seeds/${id}/close`),
    "seed-delete": ({ id }) => drop(`/seeds/${id}`),
  };
  return async (action) => actions[action.type](action);
}
