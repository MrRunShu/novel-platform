import { computed } from "vue";
import { PROVIDER } from "../labels/settings.js";
import ProviderIcon from "./ProviderIcon.js";

// 「服务商」一页：连好的一行一家，没连的在下面点了去添加。
export default {
  components: { ProviderIcon },
  props: { providers: { type: Array, required: true } }, // 设置数据里的 providers
  emits: ["open"],
  setup(props) {
    const connected = computed(() => props.providers.filter((p) => p.connected));
    const others = computed(() => props.providers.filter((p) => !p.connected));
    const count = (p) => PROVIDER.count(p.models.filter((m) => !m.gone).length);
    return { connected, others, count, PROVIDER };
  },
  template: `
    <div class="st-body">
      <div v-if="connected.length" class="st-f"><span class="st-f__label">{{ PROVIDER.connected }}</span>
        <button v-for="p in connected" :key="p.id" type="button" class="st-prov st-prov--row" @click="$emit('open', p.id)">
          <ProviderIcon :id="p.id" :name="p.label" /><b class="ui-one">{{ p.label }}</b><span class="st-prov__count">{{ count(p) }}</span></button></div>
      <div v-if="others.length" class="st-f"><span class="st-f__label">{{ PROVIDER.addProvider }}</span>
        <div class="st-provs"><button v-for="p in others" :key="p.id" type="button" class="st-prov" @click="$emit('open', p.id)">
          <ProviderIcon :id="p.id" :name="p.label" /><span class="ui-one">{{ p.label }}</span></button></div></div>
      <div class="st-note">{{ PROVIDER.foot }}</div>
    </div>`,
};
