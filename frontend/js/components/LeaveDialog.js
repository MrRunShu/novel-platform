import { choose, pending } from "../leaveGuard.js";
import ConfirmDialog from "./ConfirmDialog.js";

// 离开页面前的确认框：内容由 leaveGuard 里登记的页面给，这里只负责摆出来
export default {
  components: { ConfirmDialog },
  setup() {
    const choices = (state) => [
      { value: "stay", label: "继续留在这里", tone: "main" },
      { value: "keep", label: state.keepLabel, tone: "soft" },
      { value: "drop", label: state.dropLabel, tone: "warm" },
    ];
    return { pending, choose, choices };
  },
  template: `
    <ConfirmDialog v-if="pending" :title="pending.state.title" :message="pending.state.message" :choices="choices(pending.state)"
                   :busy="pending.busy" :error="pending.error" @choose="choose" @cancel="choose('stay')" />`,
};
