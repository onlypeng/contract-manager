<script setup>
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import DataTable from "../components/DataTable.vue";

const loading = ref(false);
const status = ref(null);
const fileList = ref([]);
const force = ref(false);
const uploading = ref(false);
const uploadRef = ref(null);
const checkLoading = ref(false);
const autoBusy = ref(false);
const checkResult = ref(null);
const checkError = ref("");

const canManage = computed(() => Boolean(session.meta?.permissions?.can_manage_upgrade));
const enabled = computed(() => Boolean(status.value?.enabled));
const history = computed(() => status.value?.history || []);

async function checkUpdate(silent = false) {
  checkLoading.value = true;
  checkError.value = "";
  try {
    const response = await api.get("/system/upgrade/check");
    checkResult.value = response.data;
    if (!silent && !response.data.update_available) {
      ElMessage.success("当前已是最新版本");
    }
  } catch (error) {
    checkResult.value = null;
    checkError.value = error.errors?.join("；") || error.message || "检测更新失败";
    if (!silent) ElMessage.error(checkError.value);
  } finally {
    checkLoading.value = false;
  }
}

async function autoUpgrade() {
  if (!checkResult.value?.update_available) return;
  const target = checkResult.value.latest_version;
  const size = checkResult.value.size
    ? `（约 ${(checkResult.value.size / 1024 / 1024).toFixed(2)} MB）`
    : "";
  try {
    await ElMessageBox.confirm(
      `将自动下载 v${target} 升级包${size}，校验 SHA-256，先备份数据库并执行数据库迁移，然后切换版本并重启服务（约数秒）。`
        + "镜像内的 Python 依赖、字体与 LibreOffice 保持不变。",
      "自动升级",
      { confirmButtonText: "开始自动升级", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  autoBusy.value = true;
  try {
    const response = await api.post("/system/upgrade/auto", {});
    ElMessage.success(response.message || "升级完成");
    const deployed = response.data?.version || target;
    checkResult.value = null;
    await waitForRestart(deployed);
  } catch (error) {
    // A successful deployment can still break the request if the worker is
    // replaced while the response is in flight. Verify the running version
    // before reporting failure.
    const confirmed = await waitForRestart(target, { silent: true });
    if (!confirmed) {
      ElMessage.error(error.errors?.join("；") || error.message);
    }
  } finally {
    autoBusy.value = false;
  }
}

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/system/upgrade");
    status.value = response.data;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function onPick(_file, files) {
  fileList.value = (files || []).slice(-1);
}

function onRemove(_file, files) {
  fileList.value = files || [];
}

function clearSelection() {
  fileList.value = [];
  uploadRef.value?.clearFiles?.();
}

async function startUpgrade() {
  const file = fileList.value[0]?.raw;
  if (!file) {
    ElMessage.warning("请选择升级包（.zip）");
    return;
  }
  if (!file.name.toLowerCase().endsWith(".zip")) {
    ElMessage.warning("升级包必须是 .zip 文件");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `将部署升级包「${file.name}」。系统会先备份数据库，然后把代码切换到新版本并自动重启服务（约数秒）。`
        + "镜像内的 Python 依赖、字体与 LibreOffice 保持不变，无需重建或重新下载镜像。",
      "确认升级",
      { confirmButtonText: "开始升级", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  uploading.value = true;
  try {
    const form = new FormData();
    form.append("package", file);
    if (force.value) form.append("force", "1");
    const response = await api.upload("/system/upgrade", form);
    ElMessage.success(response.message || "升级包已部署。");
    const target = response.data?.version || "";
    clearSelection();
    force.value = false;
    await waitForRestart(target);
  } catch (error) {
    const confirmed = target ? await waitForRestart(target, { silent: true }) : false;
    if (!confirmed) ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    uploading.value = false;
  }
}

async function waitForRestart(targetVersion, options = {}) {
  for (let i = 0; i < 30; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    try {
      const response = await api.get("/system/upgrade");
      status.value = response.data;
      if (targetVersion && response.data.version === targetVersion) {
        if (!options.silent) {
          ElMessage.success(`新版本 ${targetVersion} 已生效，页面即将刷新`);
          setTimeout(() => window.location.reload(), 800);
        }
        return true;
      }
    } catch (error) {
      // Service is mid-restart; keep polling.
    }
  }
  if (!options.silent) ElMessage.warning("服务正在重启，请稍后手动刷新页面。");
  return false;
}

onMounted(async () => {
  await load();
  if (status.value?.enabled) checkUpdate(true);
});
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-actions">
        <el-button @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
      </div>
    </div>

    <div class="stat-grid stat-grid-3">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ status?.version || "-" }}</div>
            <div class="stat-label">当前运行版本</div>
          </div>
          <div class="stat-icon"><el-icon><Monitor /></el-icon></div>
        </div>
      </div>
      <div class="stat-card" :class="enabled ? 'tone-green' : 'tone-amber'">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ enabled ? "已启用" : "未启用" }}</div>
            <div class="stat-label">在线升级通道</div>
          </div>
          <div class="stat-icon"><el-icon><UploadFilled /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ history.length }}</div>
            <div class="stat-label">升级记录</div>
          </div>
          <div class="stat-icon"><el-icon><Clock /></el-icon></div>
        </div>
      </div>
    </div>

    <div v-if="!enabled && status" class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><WarningFilled /></el-icon>在线升级未启用</span>
      </div>
      <div class="panel-body tool-hint" style="line-height: 1.8">
        后台在线升级依赖 Docker 部署的代码卷与内置 supervisor。请使用生产编排
        <code>docker-compose.prod.yml</code> 启动（已设置
        <code>APP_UPGRADE_ENABLED=1</code> 与入口进程），升级包会解压到数据卷的
        <code>releases/</code> 目录并由 supervisor 自动重启 gunicorn，不需要更新 Docker
        镜像或重新下载 LibreOffice / Python 依赖。本地开发模式（<code>python wsgi.py</code>）不提供在线升级。
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Refresh /></el-icon>版本更新</span>
        <div class="update-actions">
          <el-button size="small" :loading="checkLoading" @click="checkUpdate(false)">
            <el-icon><Search /></el-icon>检查更新
          </el-button>
          <el-button
            v-if="checkResult?.update_available"
            size="small"
            type="primary"
            :loading="autoBusy"
            :disabled="!enabled || !canManage"
            @click="autoUpgrade"
          >
            <el-icon><Download /></el-icon>自动下载并升级
          </el-button>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="checkError" class="update-error">检测更新失败：{{ checkError }}</div>
        <div v-else-if="checkResult" class="update-result">
          <div class="update-row">
            <el-tag :type="checkResult.update_available ? 'warning' : 'success'" effect="plain">
              {{ checkResult.update_available ? `发现新版本 ${checkResult.latest_version}` : "已是最新版本" }}
            </el-tag>
            <span class="tool-hint">当前版本 {{ checkResult.current_version }} · 检测时间 {{ checkResult.checked_at }}</span>
          </div>
          <template v-if="checkResult.update_available">
            <div class="tool-hint" style="margin-top: 8px">
              升级包 SHA-256：<span class="mono">{{ checkResult.sha256 }}</span>
              <span v-if="checkResult.size"> · {{ (checkResult.size / 1024 / 1024).toFixed(2) }} MB</span>
              <span v-if="checkResult.published_at"> · {{ checkResult.published_at }}</span>
            </div>
            <pre v-if="checkResult.notes" class="release-notes">{{ checkResult.notes }}</pre>
            <div v-if="!enabled" class="tool-hint" style="margin-top: 6px">在线升级未启用，无法自动下载安装。</div>
          </template>
          <div v-else class="tool-hint" style="margin-top: 8px">
            自动升级流程：检测最新版本 → 下载升级包 → 校验 SHA-256 → 备份数据库 → 预检并迁移数据库 → 切换版本 → 重启服务。
          </div>
        </div>
        <div v-else class="tool-hint">
          {{ checkLoading ? "正在检测最新版本…" : "尚未检测更新" }}。可在 .env 中设置
          <code>UPDATE_AUTO_UPGRADE=1</code> 与 <code>UPDATE_GITHUB_TOKEN</code>（私有仓库）
          启用后台定时自动检测、下载、校验并升级。
        </div>
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><UploadFilled /></el-icon>上传升级包</span>
        <span class="tool-hint">升级包只含程序代码与前端页面；升级前自动备份数据库</span>
      </div>
      <div class="panel-body">
        <el-form label-position="top">
          <el-form-item label="升级包（.zip）">
            <el-upload
              ref="uploadRef"
              :auto-upload="false"
              :limit="1"
              accept=".zip"
              :on-change="onPick"
              :on-remove="onRemove"
              :disabled="!enabled || uploading"
            >
              <el-button :disabled="!enabled || uploading">
                <el-icon><FolderOpened /></el-icon>选择升级包
              </el-button>
              <template #tip>
                <div class="tool-hint">
                  在代码仓库运行 <code>python scripts/build_release.py</code>，生成
                  <code>dist/contract-manager-release-&lt;版本&gt;.zip</code> 后上传。
                  镜像只需构建一次（内含 Python 依赖、字体与 LibreOffice），后续升级不再重建镜像。
                </div>
              </template>
            </el-upload>
          </el-form-item>
          <el-form-item>
            <el-checkbox v-model="force" :disabled="!enabled || uploading">
              强制覆盖当前版本（升级包版本与当前版本相同时）
            </el-checkbox>
          </el-form-item>
          <el-form-item>
            <el-button
              type="primary"
              :loading="uploading"
              :disabled="!enabled || !canManage || !fileList.length"
              @click="startUpgrade"
            >
              <el-icon><Upload /></el-icon>开始升级
            </el-button>
            <span v-if="enabled && !canManage" class="tool-hint" style="margin-left: 10px">
              需要「执行系统升级」权限
            </span>
          </el-form-item>
        </el-form>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Clock /></el-icon>升级历史</span>
        <span class="tool-hint">升级后自动重启，旧版本目录保留在数据卷供排查/回退</span>
      </div>
      <DataTable :data="history" :auto-height="false" :paginated="false" size="small" empty-text="暂无升级记录">
        <el-table-column prop="version" label="版本" width="120">
          <template #default="{ row }"><span class="mono">{{ row.version }}</span></template>
        </el-table-column>
        <el-table-column prop="from_version" label="原版本" width="120">
          <template #default="{ row }"><span class="mono">{{ row.from_version || "-" }}</span></template>
        </el-table-column>
        <el-table-column prop="release" label="发布目录" min-width="200" show-overflow-tooltip />
        <el-table-column prop="applied_at" label="应用时间" width="170" />
        <el-table-column prop="applied_by" label="操作人" width="110" />
        <el-table-column label="方式" width="80">
          <template #default="{ row }">{{ row.source === "auto" ? "自动" : "上传" }}</template>
        </el-table-column>
        <el-table-column label="数据库" width="96">
          <template #default="{ row }">
            <el-tag v-if="row.db_migrated" size="small" type="success">已迁移</el-tag>
            <span v-else class="tool-hint">-</span>
          </template>
        </el-table-column>
        <el-table-column label="数据库备份" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.backup" class="mono">{{ row.backup }}</span>
            <span v-else class="tool-hint">-</span>
          </template>
        </el-table-column>
      </DataTable>
    </div>
  </div>
</template>

<style scoped>
.stat-grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 900px) {
  .stat-grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.update-actions { display: flex; gap: 8px; align-items: center; }
.update-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.update-error { color: #b45309; font-size: 12.5px; line-height: 1.7; }
.release-notes {
  margin: 10px 0 0;
  padding: 10px 12px;
  max-height: 160px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  background: #f8fafc;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  font-family: inherit;
  font-size: 12.5px;
  color: var(--app-ink-soft);
  line-height: 1.7;
}
code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f5f9;
  font-size: 12px;
}
</style>
