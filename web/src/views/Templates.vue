<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, download, session } from "../api";

const loading = ref(false);
const rows = ref([]);
const dialogOpen = ref(false);
const busy = ref(false);
const file = ref(null);
const form = reactive({ name: "", contract_type: "" });

const types = computed(() => session.meta?.dicts?.contract_type || []);

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/templates");
    rows.value = response.data.items;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openUpload() {
  form.name = "";
  form.contract_type = "";
  file.value = null;
  dialogOpen.value = true;
}

function onPick(selected) {
  file.value = selected.raw || null;
  return false;
}

async function save() {
  if (!form.name.trim() || !form.contract_type) {
    ElMessage.warning("请填写模板名称并选择合同类型");
    return;
  }
  if (!file.value) {
    ElMessage.warning("请选择模板文件");
    return;
  }
  busy.value = true;
  try {
    const payload = new FormData();
    payload.append("name", form.name.trim());
    payload.append("contract_type", form.contract_type);
    payload.append("file", file.value);
    const response = await api.upload("/templates", payload);
    ElMessage.success(response.message);
    dialogOpen.value = false;
    await load();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  try {
    const response = await api.post(`/templates/${row.id}/toggle`, {});
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function downloadTemplate(row) {
  download(`/templates/${row.id}/download`, row.original_name);
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">模板管理</h1>
        <div class="page-subtitle">上传并启停合同模板，新建合同时可快速选用</div>
      </div>
      <div class="page-actions">
        <el-button type="primary" @click="openUpload"><el-icon><UploadFilled /></el-icon>上传模板</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Files /></el-icon>已有模板</span>
        <span class="tool-hint">共 {{ rows.length }} 个</span>
      </div>
      <el-table :data="rows" empty-text="暂无模板">
        <el-table-column prop="name" label="名称" min-width="180">
          <template #default="{ row }"><strong>{{ row.name }}</strong></template>
        </el-table-column>
        <el-table-column prop="contract_type" label="合同类型" width="140" />
        <el-table-column prop="original_name" label="原文件名" min-width="180" show-overflow-tooltip />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="creator_name" label="上传人" width="110">
          <template #default="{ row }">{{ row.creator_name || "-" }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="上传时间" width="170" />
        <el-table-column label="操作" width="150" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="downloadTemplate(row)">下载</el-button>
            <el-button link @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogOpen" title="上传模板" width="520px">
      <el-form label-position="top">
        <el-form-item label="模板名称" required>
          <el-input v-model="form.name" placeholder="例如：标准服务协议模板" />
        </el-form-item>
        <el-form-item label="适用合同类型" required>
          <el-select v-model="form.contract_type" placeholder="请选择" style="width: 100%">
            <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="模板文件" required>
          <el-upload :auto-upload="false" :limit="1" accept=".pdf,.doc,.docx" :on-change="onPick">
            <el-button><el-icon><FolderOpened /></el-icon>选择文件</el-button>
            <template #tip><div class="tool-hint">仅支持 PDF / DOC / DOCX。</div></template>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">上传</el-button>
      </template>
    </el-dialog>
  </div>
</template>
