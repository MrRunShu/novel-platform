// 出错页：后端把「模型出错」存成一种暂停，重试就是再发一次 retry。
import { errorCard } from "../layout.js";
import { worldSpec } from "./world_parts.js";

export function errorSpec(p, send) {
  return worldSpec(p, "出错页", `「${p.title}」这一站，模型出错了，等你点重试`, {
    tone: "err",
    cls: "solo",
    main: [
      errorCard({
        title: "这一步出错了",
        lead: "模型这次没有按要求回复，所以没能继续。你已经答过的内容都还在，没有丢。",
        detail: p.message,
        retry: () => send({ action: "retry" }),
        large: true,
      }),
    ],
  });
}
