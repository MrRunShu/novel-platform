import InPlaceText from "../InPlaceText.js";
import { api } from "../../api.js";
import { LINES } from "../../labels.js";

// 待确认新线的"作用"就地改（双击）：新线候选出现的三处（卡页控制台、线库页、聊天建议卡）共用。
// 改的是线本身的作用（lines.role），采纳时按改后的建线；保存成功后发出 saved(新的作用)，由上层刷新或同步自己手里的那份。
export default {
  components: { InPlaceText },
  props: {
    novelId: { type: String, required: true },
    lineId: { type: String, required: true },
    value: { type: String, default: "" },
  },
  emits: ["saved"],
  setup(props, { emit }) {
    const save = async (role) => {
      await api("PUT", `/novels/${encodeURIComponent(props.novelId)}/lines/${encodeURIComponent(props.lineId)}`, { intro: role });
      emit("saved", role);
    };
    return { save, L: LINES.roleEdit };
  },
  template: `<InPlaceText :value="value" :label="L.label" :placeholder="L.holder" :save="save" />`,
};
