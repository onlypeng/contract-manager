<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";
import { tagGroupOptions, pruneTagsForGroup, feeItemOptions as pickFeeItemOptions } from "../tagOptions";
import { filterMasterItems } from "../masterFilter";
import { isPositiveAmount, isNonNegativeAmount, firstFieldError } from "../validators";

const props = defineProps({
  renew: { type: Boolean, default: false },
});
const router = useRouter();
const route = useRoute();
const formRef = ref();
const saving = ref(false);
const uploadPercent = ref(0);   // 扫描件/附件上传进度 0..100
const loading = ref(false);
const renewFromId = computed(() => (props.renew && route.params.id ? Number(route.params.id) : null));

const meta = computed(() => session.meta || {});
const types = computed(() => (meta.value.dicts?.contract_type || []).filter((t) => t.is_active !== false));
const currencies = computed(() => meta.value.dicts?.currency || []);
const pricingTypes = computed(() =>
  (meta.value.dicts?.pricing_type || []).filter((p) => p.is_active !== false)
);
const feeBasisOptions = computed(() => {
  const list = (meta.value.dicts?.fee_pricing_basis || [])
    .filter((b) => b.is_active !== false);
  return list.length
    ? list
    : [
        { value: "fixed", label: "固定单价" },
        { value: "market", label: "交易时市场行情价" },
      ];
});
function isMarketFeeRow(row) {
  return (row?.pricing_basis || "fixed") === "market";
}
const tagOptions = computed(() => meta.value.tags || []);
const attachmentRules = computed(() => ({
  extensions: ["pdf", "jpg", "jpeg", "png"],
  max_count: 20,
  max_size_mb: 20,
  accept: ".pdf,.jpg,.jpeg,.png",
  ...(meta.value.attachment_rules || {}),
}));
const attachmentExtText = computed(() =>
  (attachmentRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);
const sealedRules = computed(() => ({
  extensions: ["pdf", "jpg", "jpeg", "png"],
  accept: ".pdf,.jpg,.jpeg,.png",
  ...(meta.value.sealed_scan_rules || {}),
}));
const sealedExtText = computed(() =>
  (sealedRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);
// Tags follow the selected contract group; ungrouped tags remain universal.
const tagGroups = computed(() => tagGroupOptions(tagOptions.value, form.group_name));
const groups = computed(() => (meta.value.groups || []).filter((g) => g.is_active));
const counterparties = computed(() => meta.value.counterparties || []);
const departments = computed(() => meta.value.departments || []);

// Pick group/tags first so the counterparty list is already narrowed down.
const strictGroupFilter = ref(false);
const availableCounterparties = computed(() => filterMasterItems(
  counterparties.value, form.group_name, form.tags,
  { keepValues: [form.counterparty], strictGroup: strictGroupFilter.value }
));
const filterActive = computed(() => Boolean(
  String(form.group_name || "").trim() || (form.tags || []).length
));
const filterHint = computed(() => {
  if (!filterActive.value) return "";
  return `已按分组/标签过滤：相对方 ${availableCounterparties.value.length}/${counterparties.value.length} 个，`
    + `处理项目 ${feeItemOptions.value.length}/${tagOptions.value.length} 个`
    + (strictGroupFilter.value ? "（仅本分组）" : "（含未分组的通用项）");
});

const form = reactive({
  title: "",
  contract_type: "",
  counterparty: "",
  amount: "",
  pricing_type: "fixed_total",
  currency: "CNY",
  start_date: "",
  signed_date: "",
  end_date: "",
  department: session.user?.department || "",
  group_name: "",
  signer: "",
  remark: "",
  tags: [],
});

// 处理费明细（按量计费/付款+按量模式）
const feeItems = reactive([]);
const feeItemsEnabled = computed(
  () => form.pricing_type === "unit_price" || form.pricing_type === "mixed"
);
// 处理项目下拉：仅显示合同已勾选的标签（标签本身已随分组裁剪），
// 同时保留处理费明细里已引用的项目，避免编辑旧合同时静默丢值。
const feeItemOptions = computed(() =>
  pickFeeItemOptions(tagOptions.value, form.tags, feeItems)
);
const isUnitOnly = computed(() => form.pricing_type === "unit_price");
function addFeeItem() {
  feeItems.push({
    item_name: "",
    pricing_basis: "fixed",
    unit_price: "",
    price_unit: "",
    price_note: "",
  });
}
function removeFeeItem(index) {
  feeItems.splice(index, 1);
}
function loadFeeItems(items) {
  feeItems.splice(0, feeItems.length);
  (items || []).forEach((row) => {
    feeItems.push({
      item_name: row.item_name || "",
      pricing_basis: row.pricing_basis || "fixed",
      unit_price: row.unit_price ?? "",
      price_unit: row.price_unit || "",
      price_note: row.price_note || "",
    });
  });
}

watch(() => form.group_name, (next) => {
  form.tags = pruneTagsForGroup(form.tags, tagOptions.value, next);
});

// ---- Renewal helpers (reuse the original term when renewing) ---------------
function parseIso(value) {
  if (!value) return null;
  const d = new Date(`${value}T00:00:00`);
  return Number.isNaN(d.getTime()) ? null : d;
}
function fmtIso(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
async function loadRenewalSource() {
  loading.value = true;
  try {
    const response = await api.get(`/contracts/${renewFromId.value}`);
    const data = response.data;
    const source = data.contract;
    const end = parseIso(source.end_date);
    const newStart = end ? fmtIso(new Date(end.getTime() + 86400000)) : "";
    const start = parseIso(source.start_date);
    const span = start && end ? Math.round((end - start) / 86400000) : -1;
    const nextStart = parseIso(newStart);
    const newEnd = nextStart && span >= 0
      ? fmtIso(new Date(nextStart.getTime() + span * 86400000))
      : "";
    Object.assign(form, {
      title: `${source.title}（续签）`,
      contract_type: source.contract_type,
      counterparty: source.counterparty,
      amount: source.amount ?? "",
      pricing_type: source.pricing_type || "fixed_total",
      currency: source.currency || "CNY",
      start_date: newStart,
      signed_date: fmtIso(new Date()),
      end_date: newEnd,
      department: source.department || "",
      group_name: source.group_name || "",
      signer: source.signer || "",
      remark: source.remark || "",
      tags: [...(data.tags || data.waste_types || [])],
    });
    loadFeeItems(data.fee_items || source.fee_items);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}
onMounted(() => {
  form.pricing_type = pricingTypes.value.find((p) => p.is_default)?.value || "fixed_total";
  if (props.renew && renewFromId.value) loadRenewalSource();
});

const scanFiles = ref([]);
const attachmentFiles = ref([]);

const rules = {
  title: [{ required: true, message: "请填写合同标题", trigger: "blur" }],
  contract_type: [{ required: true, message: "请选择合同类型", trigger: "change" }],
  counterparty: [{ required: true, message: "请填写相对方", trigger: "blur" }],
  signed_date: [{ required: true, message: "请选择签订日期", trigger: "change" }],
  end_date: [{ required: true, message: "请选择到期日期", trigger: "change" }],
};

function onScanChange(_file, fileList) {
  scanFiles.value = fileList.map((item) => item.raw).filter(Boolean);
}

function onScanRemove(_file, fileList) {
  scanFiles.value = fileList.map((item) => item.raw).filter(Boolean);
}

function onScanExceed() {
  ElMessage.warning("扫描件最多上传 9 个文件，请合并或分批上传。");
}

function onAttachmentChange(_file, fileList) {
  attachmentFiles.value = (fileList || []).map((item) => item.raw).filter(Boolean);
}

function onAttachmentExceed() {
  ElMessage.warning(`其他附件最多上传 ${attachmentRules.value.max_count} 个文件，请分批上传（可在数据字典调整上限）。`);
}

async function submit() {
  const fieldError = firstFieldError(form, {
    title: "合同标题", counterparty: "相对方", signer: "签署人", remark: "备注",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!formRef.value) return;
  const amountText = String(form.amount ?? "").trim();
  if (isUnitOnly.value) {
    if (amountText) {
      ElMessage.warning("按量计费的合同金额应留空，只有付款金额才计入统计。");
      return;
    }
  } else if (!isPositiveAmount(form.amount)) {
    ElMessage.warning("付款金额必须是大于 0 的数字（最多两位小数）。");
    return;
  }
  if (feeItemsEnabled.value) {
    if (!feeItems.length) {
      ElMessage.warning("请至少填写一项处理费用。");
      return;
    }
    for (let i = 0; i < feeItems.length; i += 1) {
      const row = feeItems[i];
      if (!String(row.item_name || "").trim()) {
        ElMessage.warning(`处理费用第 ${i + 1} 项请选择处理项目。`);
        return;
      }
      if (!isMarketFeeRow(row) && !isNonNegativeAmount(row.unit_price)) {
        ElMessage.warning(`处理费用第 ${i + 1} 项的单价必须是数字（可为 0，最多两位小数）。`);
        return;
      }
    }
  }
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  if (!scanFiles.value.length) {
    ElMessage.error("请上传已签署的合同扫描件或照片（双方签字盖章）。");
    return;
  }
  saving.value = true;
  uploadPercent.value = 0;
  try {
    const payload = new FormData();
    Object.entries(form).forEach(([key, value]) => {
      if (Array.isArray(value)) {
        value.forEach((item) => payload.append(key, item));
      } else if (value !== "" && value !== null) {
        payload.append(key, value);
      }
    });
    scanFiles.value.forEach((file) => payload.append("sealed_scan", file));
    attachmentFiles.value.forEach((file) => payload.append("attachment", file));
    if (renewFromId.value) payload.append("renewed_from_id", renewFromId.value);
    if (feeItemsEnabled.value) {
      payload.append(
        "fee_items",
        JSON.stringify(
          feeItems.map((row) => ({
            item_name: row.item_name,
            pricing_basis: row.pricing_basis || "fixed",
            unit_price: row.unit_price,
            price_unit: row.price_unit || "",
            price_note: row.price_note || "",
          }))
        )
      );
    }
    const response = await api.uploadWithProgress(
      "/contracts/signed", payload, (p) => { uploadPercent.value = p; }
    );
    const warnings = response.data.warnings || [];
    ElMessage.success(response.message || "已签订合同已录入。");
    warnings.forEach((item) => ElMessage.warning(item));
    router.replace(`/contracts/${response.data.id}`);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    saving.value = false;
    uploadPercent.value = 0;
  }
}
</script>

<template>
  <div>
    <div class="inline-note">功能区别说明 <HintTip content="与「外部合同登记」的区别：外部登记用于对方先盖章、需我方内部审批后才生效的合同；本功能用于双方均已签署完成、仅需补录归档管理的合同。" /></div>

    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <div class="panel mb filter-start">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Collection /></el-icon>01 · 分组与标签（先选，相对方自动过滤）</span>
          <span class="tool-hint">分组/标签也可在「分组维护」与「标签管理」中维护</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="分组">
                <el-select v-model="form.group_name" clearable filterable placeholder="不分组（通用）" style="width: 100%">
                  <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="12">
              <el-form-item>
                <template #label>
                  合同标签
                  <HintTip content="可多选；选择分组后只显示该分组的标签（未分组标签仍可选）。下方相对方会按这里的分组和标签过滤。" />
                </template>
                <el-select
                  v-model="form.tags"
                  multiple
                  collapse-tags
                  collapse-tags-tooltip
                  clearable
                  placeholder="可多选，用于过滤相对方"
                  style="width: 100%"
                >
                  <el-option-group
                    v-for="grp in tagGroups"
                    :key="grp.name || '__none__'"
                    :label="grp.name || '未分组'"
                  >
                    <el-option
                      v-for="w in grp.tags"
                      :key="w.value"
                      :label="w.label"
                      :value="w.value"
                      :disabled="w.is_active === false"
                    />
                  </el-option-group>
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="6">
              <div class="filter-meta">
                <el-checkbox v-model="strictGroupFilter">仅看本分组（排除通用项）</el-checkbox>
                <div v-if="filterActive" class="tool-hint filter-hint">{{ filterHint }}</div>
                <el-button v-if="filterActive" link type="primary" @click="form.group_name = ''; form.tags = []">
                  清除筛选条件
                </el-button>
              </div>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Document /></el-icon>02 · 基本信息</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="合同标题" prop="title">
                <el-input v-model="form.title" placeholder="例如：2026 年度技术服务合同" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="合同类型" prop="contract_type">
                <el-select v-model="form.contract_type" filterable placeholder="请选择" style="width: 100%">
                  <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="相对方" prop="counterparty">
                <el-select
                  v-model="form.counterparty"
                  filterable
                  allow-create
                  clearable
                  default-first-option
                  placeholder="选择或输入相对方（按上方分组/标签过滤）"
                  style="width: 100%"
                >
                  <el-option
                    v-for="cp in availableCounterparties"
                    :key="cp.id || cp.name"
                    :label="cp.name"
                    :value="cp.name"
                  >
                    <span>{{ cp.name }}</span>
                    <span class="tool-hint" style="float: right">
                      {{ [cp.group_name || '通用', cp.category].filter(Boolean).join(' · ') }}
                    </span>
                  </el-option>
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item :label="isUnitOnly ? '金额（按量模式留空）' : '付款金额'">
                <el-input v-model="form.amount" :placeholder="isUnitOnly ? '留空' : '0.00'" :disabled="isUnitOnly">
                  <template #prefix>¥</template>
                </el-input>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="币种">
                <el-select v-model="form.currency" style="width: 100%">
                  <el-option v-for="c in currencies" :key="c.value" :label="c.label" :value="c.value" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="计价方式">
                <el-select v-model="form.pricing_type" placeholder="请选择" style="width: 100%">
                  <el-option
                    v-for="p in pricingTypes"
                    :key="p.value"
                    :label="p.label"
                    :value="p.value"
                  />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="16">
              <div class="tool-hint" style="padding-top: 6px; line-height: 1.5">
                <template v-if="isUnitOnly">
                  按量计费：付款金额留空，仅登记各处理项目的计价依据（固定单价或交易时市场行情价）；实际消费金额不参与统计。
                </template>
                <template v-else-if="form.pricing_type === 'mixed'">
                  付款+按量：填写付款金额（计入统计）并登记各处理项目单价；处理费仅作商务条款，不计入统计。
                </template>
                <template v-else>
                  付款：金额即签约应付金额，计入台账、看板与金额大写；不登记处理费单价。
                </template>
              </div>
            </el-col>
          </el-row>
          <el-row v-if="feeItemsEnabled">
            <el-col :span="24">
              <div class="fee-items">
                <div class="fee-items-head">
                  <span class="tool-hint">处理费用明细（项目仅可选上方已勾选的合同标签，可多项；可选固定单价或交易时市场行情价；单价不计入金额统计）</span>
                  <el-button link type="primary" @click="addFeeItem"><el-icon><Plus /></el-icon>添加一项</el-button>
                </div>
                <div v-if="!feeItemOptions.length" class="tool-hint fee-empty-hint">
                  <template v-if="!tagOptions.length">暂无标签，请先到「标签管理」创建处理项目标签。</template>
                  <template v-else>请先在上方「合同标签」勾选相关标签，处理项目将只从已勾选标签中选择。</template>
                </div>
                <div v-for="(row, index) in feeItems" :key="index" class="fee-item-row">
                  <el-select
                    v-model="row.item_name"
                    filterable
                    clearable
                    placeholder="从已勾选标签中选择处理项目"
                    style="width: 25%"
                  >
                    <el-option
                      v-for="opt in feeItemOptions"
                      :key="opt.value || opt.label"
                      :label="opt.label || opt.value"
                      :value="opt.value || opt.label"
                    />
                  </el-select>
                  <el-select v-model="row.pricing_basis" style="width: 19%">
                    <el-option
                      v-for="b in feeBasisOptions"
                      :key="b.value"
                      :label="b.label"
                      :value="b.value"
                    />
                  </el-select>
                  <el-input
                    v-if="!isMarketFeeRow(row)"
                    v-model="row.unit_price"
                    placeholder="单价 0.00"
                    style="width: 18%"
                  >
                    <template #prefix>¥</template>
                  </el-input>
                  <el-input
                    v-else
                    v-model="row.price_note"
                    placeholder="行情说明，如：按交易当日市场行情价"
                    maxlength="200"
                    style="width: 25%"
                  />
                  <el-input
                    v-model="row.price_unit"
                    placeholder="单位（吨/立方米）"
                    maxlength="20"
                    :style="{ width: isMarketFeeRow(row) ? '16%' : '22%' }"
                  />
                  <el-button link type="danger" @click="removeFeeItem(index)"><el-icon><Delete /></el-icon></el-button>
                </div>
              </div>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Calendar /></el-icon>03 · 签署日期与归类</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="签订日期" prop="signed_date">
                <el-date-picker
                  v-model="form.signed_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选择日期"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="开始日期">
                <el-date-picker
                  v-model="form.start_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选填"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="到期日期" prop="end_date">
                <el-date-picker
                  v-model="form.end_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选择日期"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="所属部门">
                <el-select v-model="form.department" filterable allow-create clearable placeholder="选择或输入部门" style="width: 100%">
                  <el-option v-for="d in departments" :key="d.id" :label="d.label" :value="d.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="签署人">
                <el-input v-model="form.signer" :placeholder="session.user?.display_name || '默认当前用户'" />
              </el-form-item>
            </el-col>
            <el-col :span="24">
              <el-form-item label="备注">
                <el-input v-model="form.remark" placeholder="可选，例如：纸质原件存档位置、补充说明" />
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Paperclip /></el-icon>04 · 已签署合同扫描件</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :md="14">
              <el-form-item label="已签署合同扫描件 / 照片（必填，可多页）">
                <el-upload
                  :auto-upload="false"
                  multiple
                  :limit="9"
                  :accept="sealedRules.accept"
                  :on-change="onScanChange"
                  :on-remove="onScanRemove"
                  :on-exceed="onScanExceed"
                >
                  <el-button><el-icon><Upload /></el-icon>选择扫描件或照片</el-button>
                  <template #tip>
                    <div class="tool-hint">
                      支持 {{ sealedExtText }}，可一次选择多张（最多 9 个）；第 1 个为主合同，其余按顺序记为「第 N 页」。格式可在数据字典「合同文件上传类型」调整。
                    </div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="10">
              <el-form-item label="其他附件">
                <el-upload
                  :auto-upload="false"
                  multiple
                  :limit="attachmentRules.max_count"
                  :accept="attachmentRules.accept"
                  :on-change="onAttachmentChange"
                  :on-remove="onAttachmentChange"
                  :on-exceed="onAttachmentExceed"
                >
                  <el-button><el-icon><FolderOpened /></el-icon>选择附件</el-button>
                  <template #tip>
                    <div class="tool-hint">支持 {{ attachmentExtText }}；单文件 ≤ {{ attachmentRules.max_size_mb }}MB，最多 {{ attachmentRules.max_count }} 个；每个附件独立保存。</div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div v-if="saving && uploadPercent > 0" class="form-upload-progress">
        <span>扫描件上传中 {{ uploadPercent }}%</span>
        <el-progress :percentage="uploadPercent" :stroke-width="14" :text-inside="true" style="flex: 1" />
      </div>
      <div class="form-actions">
        <el-button type="primary" :loading="saving" @click="submit">
          <el-icon><Check /></el-icon>保存并查看
        </el-button>
        <el-button @click="router.back()">取消</el-button>
      </div>
    </el-form>
  </div>
</template>

<style scoped>
.mb { margin-bottom: 14px; }
.form-actions { display: flex; gap: 10px; padding: 4px 0 24px; }
.form-upload-progress { display: flex; align-items: center; gap: 12px; padding: 4px 0 12px; font-size: 12px; color: var(--app-muted); }
.filter-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  min-height: 32px;
  padding-top: 28px;
}
.filter-hint { line-height: 1.5; }
.fee-items {
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--app-surface-soft, #fff);
}
.fee-items-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.fee-empty-hint { padding: 4px 0; }
.fee-item-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.fee-item-row:last-child { margin-bottom: 0; }
@media (max-width: 768px) {
  .fee-item-row { flex-wrap: wrap; }
  .fee-item-row > * { width: 100% !important; }
}
</style>
