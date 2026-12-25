<script setup>
import { firstFieldError } from "../validators";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, loadBootstrap } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

// 字典类型列表：高度限制为屏幕剩余高度，超出时内部出现纵向滚动条
const pageRootRef = ref(null);
const dictSideRef = ref(null);
// 左右并列时（宽屏）两栏共用同一高度：默认屏幕剩余高度，保证卡片等高。
const panelHeight = ref(null);
const isWide = ref(typeof window !== "undefined" ? window.innerWidth > 992 : true);
let sideRaf = 0;

function measureSide() {
  const wide = window.innerWidth > 992;
  isWide.value = wide;
  if (!wide) {
    if (panelHeight.value !== null) panelHeight.value = null;
    return;
  }
  const el = dictSideRef.value;
  if (!el || !el.offsetParent) return;
  const rect = el.getBoundingClientRect();
  const next = Math.max(320, Math.floor(window.innerHeight - rect.top - 16));
  if (panelHeight.value !== next) panelHeight.value = next;
}

function scheduleSideMeasure() {
  if (sideRaf) cancelAnimationFrame(sideRaf);
  sideRaf = requestAnimationFrame(() => {
    sideRaf = 0;
    measureSide();
  });
}

let sideObserver = null;
onMounted(async () => {
  await nextTick();
  scheduleSideMeasure();
  window.addEventListener("resize", scheduleSideMeasure);
  if (typeof ResizeObserver !== "undefined") {
    sideObserver = new ResizeObserver(scheduleSideMeasure);
    if (pageRootRef.value) sideObserver.observe(pageRootRef.value);
    if (dictSideRef.value) sideObserver.observe(dictSideRef.value);
  }
});
onBeforeUnmount(() => {
  window.removeEventListener("resize", scheduleSideMeasure);
  sideObserver?.disconnect();
  if (sideRaf) cancelAnimationFrame(sideRaf);
});

const { can } = usePermissions();
const { isBusy, run: runRow } = useRowBusy();
const tableRef = ref(null);
const typeBusy = ref("");
const canManageDicts = computed(() => can("dictionary:manage"));
const types = ref([]);
const grouped = ref({});
const selectedCode = ref("");
const keyword = ref("");

const typeOpen = ref(false);
const typeMode = ref("create");
const typeForm = reactive({ code: "", name: "", description: "", sort_order: 0 });

const entryOpen = ref(false);
const entryMode = ref("create");
const entryForm = reactive({
  id: null, type_code: "", type_name: "", value: "", label: "",
  sort_order: 0, is_active: true, is_default: false, remark: "",
});
const busy = ref(false);

const totals = computed(() => ({
  types: types.value.length,
  active: types.value.reduce((sum, item) => sum + (item.active_count || 0), 0),
  entries: types.value.reduce((sum, item) => sum + (item.entry_count || 0), 0),
}));

const filteredTypes = computed(() => {
  const q = keyword.value.trim().toLowerCase();
  if (!q) return types.value;
  return types.value.filter(
    (item) =>
      (item.name || "").toLowerCase().includes(q) ||
      (item.code || "").toLowerCase().includes(q)
  );
});

const currentType = computed(
  () => types.value.find((item) => item.code === selectedCode.value) || null
);
const isSystemConfig = computed(() => selectedCode.value === "system_config");

const currentEntries = computed(() =>
  selectedCode.value ? grouped.value[selectedCode.value] || [] : []
);

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/dictionaries");
  if (isStale()) return;
  types.value = response.data.types;
  grouped.value = response.data.grouped;
  if (!types.value.some((item) => item.code === selectedCode.value)) {
    selectedCode.value = types.value[0]?.code || "";
  }
});

// 列表加载完成或筛选变化后，重新计算侧栏可用高度
watch([loading, keyword, panelHeight], () => nextTick(scheduleSideMeasure), { flush: "post" });

// 列表加载完成或筛选变化后，重新计算侧栏可用高度

function selectType(code) {
  selectedCode.value = code;
  tableRef.value?.resetPage();
}

function openTypeCreate() {
  typeMode.value = "create";
  Object.assign(typeForm, { code: "", name: "", description: "", sort_order: 0 });
  typeOpen.value = true;
}

function openTypeEdit(type) {
  typeMode.value = "edit";
  Object.assign(typeForm, {
    code: type.code,
    name: type.name,
    description: type.description || "",
    sort_order: type.sort_order || 0,
  });
  typeOpen.value = true;
}

async function saveType() {
  const fieldError = firstFieldError(typeForm, { code: "类型编码", name: "类型名称" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  busy.value = true;
  try {
    const payload = {
      code: typeForm.code.trim().toLowerCase(),
      name: typeForm.name.trim(),
      description: typeForm.description,
      sort_order: Number(typeForm.sort_order) || 0,
    };
    const response = typeMode.value === "create"
      ? await api.post("/dictionaries/types", payload)
      : await api.put(`/dictionaries/types/${typeForm.code}`, payload);
    ElMessage.success(response.message);
    typeOpen.value = false;
    if (typeMode.value === "create") selectedCode.value = payload.code;
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function deleteType(type) {
  try {
    await ElMessageBox.confirm(
      `删除字典类型「${type.name}」前需要先清空其下所有选项。确定继续？`,
      "删除字典类型",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  typeBusy.value = type.code;
  try {
    const response = await api.del(`/dictionaries/types/${type.code}`);
    ElMessage.success(response.message);
    if (selectedCode.value === type.code) selectedCode.value = "";
    refresh();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    typeBusy.value = "";
  }
}

function openEntryCreate(type) {
  entryMode.value = "create";
  Object.assign(entryForm, {
    id: null,
    type_code: type.code,
    type_name: type.name,
    value: "",
    label: "",
    sort_order: 0,
    is_active: true,
    is_default: false,
    remark: "",
  });
  entryOpen.value = true;
}

function openEntryEdit(type, entry) {
  entryMode.value = "edit";
  Object.assign(entryForm, {
    id: entry.id,
    type_code: entry.type_code,
    type_name: type.name,
    value: entry.value,
    label: entry.label,
    sort_order: entry.sort_order || 0,
    is_active: Boolean(entry.is_active),
    is_default: Boolean(entry.is_default),
    remark: entry.remark || "",
  });
  entryOpen.value = true;
}

async function saveEntry() {
  const fieldError = firstFieldError(entryForm, { label: "显示名称" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  busy.value = true;
  try {
    const payload = {
      type_code: entryForm.type_code,
      value: entryForm.value,
      label: entryForm.label,
      sort_order: Number(entryForm.sort_order) || 0,
      is_active: entryForm.is_active,
      is_default: entryForm.is_default,
      remark: entryForm.remark,
    };
    const response = entryMode.value === "create"
      ? await api.post("/dictionaries/entries", payload)
      : await api.put(`/dictionaries/entries/${entryForm.id}`, payload);
    ElMessage.success(response.message);
    entryOpen.value = false;
    refresh();
    loadBootstrap(true);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggleEntry(entry) {
  await runRow(entry, "toggle", async () => {
    try {
      const response = await api.post(`/dictionaries/entries/${entry.id}/toggle`, {});
      entry.is_active = response.data?.is_active ?? !entry.is_active;
      ElMessage.success(response.message);
      refresh();
      loadBootstrap(true);
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function deleteEntry(entry) {
  try {
    await ElMessageBox.confirm(`确定删除选项「${entry.label}」？此操作不可恢复。`, "删除选项", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  await runRow(entry, "remove", async () => {
    try {
      const response = await api.del(`/dictionaries/entries/${entry.id}`);
      ElMessage.success(response.message);
      const code = entry.type_code || selectedCode.value;
      if (grouped.value[code]) {
        grouped.value[code] = grouped.value[code].filter((item) => item.id !== entry.id);
      }
      refresh();
      loadBootstrap(true);
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}
</script>

<template>
  <div ref="pageRootRef">
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">数据字典</div>
        <div class="page-heading-sub">统一维护枚举选项、上传规则与表格分页配置</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManageDicts" type="primary" @click="openTypeCreate"><el-icon><Collection /></el-icon>新建类型</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.types }}</div><div class="stat-label">字典类型</div></div>
          <div class="stat-icon"><el-icon><Collection /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.active }}</div><div class="stat-label">启用选项</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-slate">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.entries }}</div><div class="stat-label">选项总数</div></div>
          <div class="stat-icon"><el-icon><List /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="inline-note">字典选项说明 <HintTip content="选项的「值」是实际存储内容（如 CNY），「显示名称」用于界面展示。停用后不再出现在下拉框中，已有数据不受影响；被数据引用的选项只能停用、不能删除。" /></div>

    <div class="dict-layout">
      <!-- 左：类型列表 -->
      <div ref="dictSideRef" class="panel dict-side" :style="panelHeight ? { height: panelHeight + 'px' } : {}">
        <div class="dict-side-head">
          <span class="panel-title">字典类型</span>
          <span class="tool-hint">{{ filteredTypes.length }} 个</span>
        </div>
        <div class="dict-search">
          <el-input v-model="keyword" size="small" clearable placeholder="搜索类型名称或编码">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
        </div>
        <div class="dict-type-list">
          <button
            v-for="type in filteredTypes"
            :key="type.code"
            type="button"
            class="dict-type-item"
            :class="{ active: type.code === selectedCode }"
            @click="selectType(type.code)"
          >
            <div class="dict-type-name">
              <span>{{ type.name }}</span>
              <el-tag v-if="type.is_system" size="small" type="info" effect="plain">内置</el-tag>
            </div>
            <div class="dict-type-meta">
              <code class="dict-code">{{ type.code }}</code>
              <span class="tool-hint">{{ type.active_count || 0 }} / {{ type.entry_count }} 项启用</span>
            </div>
          </button>
          <div v-if="!filteredTypes.length" class="empty-state">
            <el-icon><Search /></el-icon>没有匹配的字典类型
          </div>
        </div>
      </div>

      <!-- 右：当前类型的选项明细 -->
      <div class="panel dict-main" :style="panelHeight ? { height: panelHeight + 'px' } : {}">
        <template v-if="currentType">
          <div class="panel-head">
            <div class="dict-main-title">
              <span class="dict-name">{{ currentType.name }}</span>
              <code class="dict-code">{{ currentType.code }}</code>
              <el-tag v-if="currentType.is_system" size="small" type="info" effect="plain">系统内置</el-tag>
              <span class="tool-hint">{{ currentType.description || "暂无说明" }}</span>
            </div>
            <div class="page-actions">
              <el-button v-if="canManageDicts" size="small" type="primary" plain @click="openEntryCreate(currentType)">
                <el-icon><Plus /></el-icon>添加选项
              </el-button>
              <el-button v-if="canManageDicts" size="small" @click="openTypeEdit(currentType)">编辑类型</el-button>
              <el-button
                v-if="!currentType.is_system"
                size="small"
                type="danger"
                plain
                :loading="typeBusy === currentType.code"
                @click="deleteType(currentType)"
              >删除类型</el-button>
            </div>
          </div>

          <div class="dict-summary">
            <span>共 {{ currentType.entry_count }} 个选项，{{ currentType.active_count || 0 }} 个启用</span>
          </div>
          <div v-if="isSystemConfig" class="inline-note" style="margin: 0 16px 12px">
            系统配置为单项值参数：点击「编辑」修改「配置值」并保存即生效。附件数量与附件大小限制作用于普通附件上传；合同大小上限为单份合同全部文件合计大小（MB）；合同数量上限为系统内合同总数上限（0 表示不限制）。
          </div>

          <DataTable
            ref="tableRef"
            :data="currentEntries"
            :loading="loading"
            :fill="isWide"
            :auto-height="!isWide"
            size="small"
            empty-text="该类型暂无选项"
          >
            <el-table-column label="显示名称" min-width="150">
              <template #default="{ row }"><strong>{{ row.label }}</strong></template>
            </el-table-column>
            <el-table-column label="值" width="130">
              <template #default="{ row }"><span class="mono">{{ row.value }}</span></template>
            </el-table-column>
            <el-table-column prop="sort_order" label="排序" width="78" />
            <el-table-column label="默认" width="76">
              <template #default="{ row }">
                <el-tag v-if="row.is_default" size="small" type="primary">默认</el-tag>
                <span v-else class="tool-hint">-</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="88">
              <template #default="{ row }">
                <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="isSystemConfig ? '配置值' : '备注'" min-width="130">
              <template #default="{ row }">
                <strong v-if="isSystemConfig" class="mono">{{ row.remark || "-" }}</strong>
                <span v-else>{{ row.remark || "-" }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="158" align="right">
              <template #default="{ row }">
                <template v-if="canManageDicts">
                  <el-button link type="primary" :disabled="isBusy(row)" @click="openEntryEdit(currentType, row)">编辑</el-button>
                  <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="toggleEntry(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
                  <el-button link type="danger" :loading="isBusy(row, 'remove')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="deleteEntry(row)">删除</el-button>
                </template>
              </template>
            </el-table-column>
          </DataTable>
        </template>

        <div v-else class="empty-state dict-main-empty">
          <el-icon><Collection /></el-icon>
          还没有字典类型，先点击右上角「新建类型」创建一个
        </div>
      </div>
    </div>

    <el-dialog v-model="typeOpen" :title="typeMode === 'create' ? '新建字典类型' : '编辑字典类型'" width="500px">
      <el-form label-position="top">
        <el-form-item v-if="typeMode === 'create'" label="类型编码" required>
          <el-input v-model="typeForm.code" placeholder="字母、数字、下划线，例如 payment_method" />
        </el-form-item>
        <el-form-item label="类型名称" required>
          <el-input v-model="typeForm.name" placeholder="例如：付款方式" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="typeForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="排序值">
          <el-input-number v-model="typeForm.sort_order" :min="0" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="typeOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveType">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="entryOpen" :title="`${entryMode === 'create' ? '新增' : '编辑'}选项 · ${entryForm.type_name}`" width="540px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item :label="entryForm.type_code === 'system_config' ? '配置键' : '选项值'" :required="entryMode === 'create'">
              <el-input
                v-model="entryForm.value"
                :disabled="entryMode === 'edit'"
                :placeholder="entryForm.type_code === 'system_config' ? '配置项编码，例如 attachment_max_count' : '实际存储值，例如 CNY'"
              />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="entryForm.type_code === 'system_config' ? '配置名称' : '显示名称'" required>
              <el-input v-model="entryForm.label" placeholder="界面展示文案" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="排序值">
              <el-input-number v-model="entryForm.sort_order" :min="0" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="状态">
              <el-switch v-model="entryForm.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item :label="entryForm.type_code === 'system_config' ? '配置值' : '备注'">
              <el-input
                v-model="entryForm.remark"
                :placeholder="entryForm.type_code === 'system_config' ? '例如 20 / 500（0 表示不限制）' : '可选'"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <el-checkbox v-if="entryForm.type_code !== 'system_config'" v-model="entryForm.is_default">
          设为该类型的默认值（同时取消其他选项的默认）
        </el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="entryOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveEntry">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.dict-layout {
  display: grid;
  grid-template-columns: 292px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}
.dict-side {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.dict-side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 13px 16px 10px;
}
.dict-search { padding: 0 14px 12px; }
.dict-type-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0 10px 12px;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.5) transparent;
}
.dict-type-list::-webkit-scrollbar { width: 8px; }
.dict-type-list::-webkit-scrollbar-track { background: transparent; }
.dict-type-list::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.45);
  border-radius: 4px;
}
.dict-type-list::-webkit-scrollbar-thumb:hover { background: rgba(100, 116, 139, 0.6); }
.dict-type-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid transparent;
  border-radius: 11px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 0.16s ease, border-color 0.16s ease;
  font-family: inherit;
}
.dict-type-item:hover { background: #f6f8fc; }
.dict-type-item.active {
  background: var(--app-primary-soft);
  border-color: #c7d0fb;
}
.dict-type-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--app-ink);
}
.dict-type-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.dict-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.dict-main > .panel-head,
.dict-main > .dict-summary,
.dict-main > .inline-note {
  flex: 0 0 auto;
}
.dict-main-title {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
  min-width: 0;
}
.dict-name { font-weight: 750; font-size: 15px; }
.dict-code {
  font-size: 11.5px;
  padding: 2px 7px;
  border-radius: 6px;
  background: #f1f4f8;
  color: #64748b;
}
.dict-summary {
  padding: 11px 18px;
  border-bottom: 1px solid var(--app-line-soft);
  font-size: 12px;
  color: var(--app-muted);
}
.dict-main-empty {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 64px 16px;
}

@media (max-width: 992px) {
  .dict-layout { grid-template-columns: minmax(0, 1fr); }
  .dict-type-list { max-height: 320px; }
}

@media (max-width: 640px) {
  .dict-layout { gap: 10px; }
  .dict-side-head { padding: 12px 14px 8px; }
  .dict-search { padding: 0 12px 10px; }
  .dict-type-list { max-height: 240px; padding: 0 8px 10px; }
  .dict-type-item { padding: 9px 10px; }
  .dict-main-title { gap: 6px; }
  .dict-summary { padding: 10px 14px; }
}
</style>
