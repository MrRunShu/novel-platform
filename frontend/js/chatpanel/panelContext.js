import { inject, provide } from "vue";
import { useTask } from "../ui/useTask.js";

// 聊天栏里各行、各张卡共用的几样东西，免得一层层往下传：
//   go(引用, 多带的)    去看某样东西（页面决定怎么去）；正文能带 { para 第几段，从 0 数 }
//   opinion(章 id, 文字) => Promise  对写好的一整章提修改意见
//   rowAction(row, 哪个动作) => Promise
//   replying          AI 正在回复（computed）
//   arriving.value    这会儿挂上来的行是不是「新来的」（新来的亮一下；打开对话时一次读出来的不亮）
//   shelf             模板库（选世界模板的卡用）
//   next              后端说的下一步（computed），没读出来是 null
//   refGroups         书里能引用的东西（computed，见 ui/RefPicker.js），没读出来是 null；needRefs() 说现在要用了
//   skills            装着的 Skill（computed）：停在名字上弹的小卡要写它什么时候用
//   edits             左边改过的几处（computed，见 book/useEdits.js）；openEdits(事件) 打开顶框的清单
//   review            审核的结果卡要的（computed），见 app/ChatSide.js 的 review
const KEY = Symbol("chatpanel");

export const providePanel = (context) => provide(KEY, context);
export const usePanel = () => inject(KEY);

// 一行上的按钮：点了先变灰，失败把原因写在这一行下面。同一行同一时刻只做一件
export function useRowAction(props) {
  const { rowAction } = usePanel();
  const { busy, error, run } = useTask();
  return { busy, error, run: (name) => run(() => rowAction(props.row, name)) };
}
