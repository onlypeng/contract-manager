<script setup>
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { api } from "../api";
import { usePermissions } from "../permissions";
import ContractEditor from "./ContractEditor.vue";
import SignedContractEditor from "./SignedContractEditor.vue";

const route = useRoute();
const sourceId = computed(() => (route.params.id ? Number(route.params.id) : null));
const source = ref(null);
const mode = ref("standard");

const { can } = usePermissions();
const canExternal = computed(() => can("contract_external"));
const canSigned = computed(() => can("contract_signed_entry"));

const modes = computed(() => [
  {
    value: "standard",
    label: "新建合同",
    hint: "沿用原合同信息生成新草稿，走标准审批流程；可上传盖章件",
  },
  {
    value: "external",
    label: "外部合同登记",
    hint: "对方已盖章，上传扫描件后走外部审批流程",
    disabled: !canExternal.value,
  },
  {
    value: "signed",
    label: "已签合同录入",
    hint: "双方已签署完成，上传签署件后直接归档管理",
    disabled: !canSigned.value,
  },
]);

async function loadSource() {
  if (!sourceId.value) return;
  try {
    const response = await api.get(`/contracts/${sourceId.value}`);
    source.value = response.data.contract;
  } catch (error) {
    // The editor itself surfaces the error; keep the mode selector usable.
  }
}
onMounted(loadSource);
</script>

<template>
  <div class="renew-wrap">
    <div class="panel mb">
      <div class="panel-body">
        <div class="renew-head">
          <div>
            <div class="renew-title">合同续期</div>
            <div v-if="source" class="tool-hint">
              原合同：{{ source.contract_no }} · {{ source.title }}
              <span v-if="source.end_date"> · 到期 {{ source.end_date }}</span>
            </div>
          </div>
        </div>
        <div class="renew-modes">
          <button
            v-for="item in modes"
            :key="item.value"
            type="button"
            class="renew-mode"
            :class="{ active: mode === item.value }"
            :disabled="item.disabled"
            @click="!item.disabled && (mode = item.value)"
          >
            <span class="renew-mode-label">{{ item.label }}</span>
            <span class="renew-mode-hint">{{ item.hint }}</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Standard / external registration both handled by ContractEditor -->
    <ContractEditor
      v-if="mode !== 'signed'"
      :key="mode"
      :renew="true"
      :external="mode === 'external'"
    />
    <SignedContractEditor v-else :key="mode" :renew="true" />
  </div>
</template>

<style scoped>
.renew-head { margin-bottom: 14px; }
.renew-title { font-size: 16px; font-weight: 600; }
.renew-modes { display: flex; gap: 12px; flex-wrap: wrap; }
.renew-mode {
  flex: 1 1 220px;
  text-align: left;
  padding: 12px 14px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: var(--el-bg-color);
  cursor: pointer;
  color: var(--el-text-color-primary);
  transition: border-color 0.15s, background 0.15s;
}
.renew-mode:hover:not(:disabled) { border-color: var(--el-color-primary); }
.renew-mode.active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
.renew-mode:disabled { opacity: 0.5; cursor: not-allowed; }
.renew-mode-label { display: block; font-weight: 600; margin-bottom: 4px; }
.renew-mode-hint { display: block; font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.5; }
</style>
