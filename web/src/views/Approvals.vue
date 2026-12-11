<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, refreshUnread } from "../api";

const router = useRouter();
const loading = ref(false);
const data = ref({ todos: [], done: [], users: [] });
const dialogOpen = ref(false);
const busy = ref(false);
const mode = ref("approve");
const current = ref(null);
const form = reactive({
  comment: "",
  to_username: "",
  notify_user_ids: [],
  notify_emails: [],
  notify_message: "",
});

const todos = computed(() => data.value.todos || []);
const done = computed(() => data.value.done || []);

const modeMeta = {
  approve: { title: "通过审批", button: "确认通过", type: "success" },
  reject: { title: "退回合同", button: "确认退回", type: "danger" },
  transfer: { title: "转交审批", button: "确认转交", type: "primary" },
};

const resultTag = { approved: "success", rejected: "danger", transferred: "info" };
const resultLabel = { approved: "已通过", rejected: "已退回", transferred: "已转交" };

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/approvals");
    data.value = response.data;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function open(node, action) {
  mode.value = action;
  current.value = node;
  form.comment = "";
  form.to_username = "";
  form.notify_user_ids = [...(node.notify_user_ids || [])];
  form.notify_emails = [...(node.notify_emails || [])];
  form.notify_message = node.notify_message || "";
  dialogOpen.value = true;
}

async function submit() {
  if (!current.value) return;
  if (mode.value === "reject" && !form.comment.trim()) {
    ElMessage.warning("退回时必须填写原因");
    return;
  }
  if (mode.value === "transfer" && !form.to_username) {
    ElMessage.warning("请选择转交接收人");
    return;
  }
  busy.value = true;
  try {
    const path = `/approvals/${current.value.id}/${mode.value}`;
    const payload = { comment: form.comment };
    if (mode.value === "transfer") payload.to_username = form.to_username;
    if (mode.value === "approve") {
      payload.notify_user_ids = form.notify_user_ids;
      payload.notify_emails = form.notify_emails;
      payload.notify_message = form.notify_message;
    }
    const response = await api.post(path, payload);
    ElMessage.success(response.message);
    dialogOpen.value = false;
    // The current user's own todo is cleared by this action; refresh the
    // shared badge immediately instead of waiting for the header poll.
    await Promise.all([load(), refreshUnread()]);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">我的待办</h1>
        <div class="page-subtitle">待我审批 {{ todos.length }} 项 · 通过、退回与转交均会留痕</div>
      </div>
      <div v-if="todos.length" class="page-actions">
        <el-tag type="warning" effect="dark">{{ todos.length }} 项待处理</el-tag>
      </div>
    </div>

    <div v-if="todos.length">
      <div v-for="node in todos" :key="node.id" class="todo-card">
        <div class="todo-head">
          <div style="min-width: 0">
            <p class="todo-title">{{ node.title }}</p>
            <div class="todo-meta">
              <span class="mono">{{ node.contract_no }}</span> · {{ node.counterparty }}
            </div>
            <div style="margin-top: 8px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
              <span class="node-chip"><el-icon><Position /></el-icon>节点 {{ node.node_order }}：{{ node.node_name }}</span>
              <span class="tool-hint">发起于 {{ node.instance_created }}</span>
            </div>
          </div>
          <div class="page-actions">
            <el-button @click="router.push(`/contracts/${node.contract_id}`)">
              <el-icon><View /></el-icon>查看合同
            </el-button>
            <el-button type="success" @click="open(node, 'approve')">
              <el-icon><Check /></el-icon>通过
            </el-button>
            <el-button type="danger" plain @click="open(node, 'reject')">
              <el-icon><Close /></el-icon>退回
            </el-button>
            <el-button plain @click="open(node, 'transfer')">
              <el-icon><Switch /></el-icon>转交
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="panel" style="margin-bottom: 14px">
      <div class="empty-state"><el-icon><CircleCheck /></el-icon>当前没有待办审批，处理完毕</div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Clock /></el-icon>我已审批</span>
        <span class="tool-hint">最近 100 条</span>
      </div>
      <el-table :data="done" size="small" empty-text="暂无已审批记录">
        <el-table-column prop="contract_no" label="合同编号" width="160">
          <template #default="{ row }"><span class="mono">{{ row.contract_no }}</span></template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="node_name" label="节点" width="130" />
        <el-table-column label="结果" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="resultTag[row.result] || 'info'">{{ resultLabel[row.result] || row.result }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="comment" label="意见" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.comment || "-" }}</template>
        </el-table-column>
        <el-table-column prop="acted_at" label="时间" width="170" />
      </el-table>
    </div>

    <el-dialog v-model="dialogOpen" :title="modeMeta[mode].title" width="520px">
      <div class="dialog-sub">
        {{ current?.title }} · {{ current?.node_name }}
      </div>
      <el-alert
        v-if="mode === 'approve'"
        type="success"
        :closable="false"
        show-icon
        title="通过后流程自动流转到下一节点；若这是最后一个节点，合同状态将更新为「已通过」，并向下方选定的收件人发送通知。"
        style="margin-bottom: 14px"
      />
      <el-alert
        v-else-if="mode === 'reject'"
        type="error"
        :closable="false"
        show-icon
        title="退回后合同回到「草稿」状态，发起人可修改后重新提交。"
        style="margin-bottom: 14px"
      />
      <el-alert
        v-else
        type="info"
        :closable="false"
        show-icon
        title="转交后当前节点由新的审批人处理。"
        style="margin-bottom: 14px"
      />

      <el-form label-position="top">
        <el-form-item :label="mode === 'reject' ? '退回原因（必填）' : '审批意见'">
          <el-input v-model="form.comment" type="textarea" :rows="3" :placeholder="mode === 'reject' ? '请说明退回原因' : '填写审批意见，将记录在流程中'" />
        </el-form-item>
        <el-form-item v-if="mode === 'transfer'" label="转交给">
          <el-select v-model="form.to_username" filterable placeholder="选择接收人" style="width: 100%">
            <el-option
              v-for="user in data.users"
              :key="user.username"
              :label="`${user.display_name}（${user.username}）`"
              :value="user.username"
            />
          </el-select>
        </el-form-item>

        <template v-if="mode === 'approve'">
          <div class="notify-divider">审批完成通知</div>
          <el-form-item label="通知人员（站内）">
            <el-select
              v-model="form.notify_user_ids"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="选择完成后要通知的人员"
              style="width: 100%"
            >
              <el-option
                v-for="user in data.users"
                :key="user.id"
                :label="`${user.display_name}（${user.username}）`"
                :value="user.id"
              >
                <span>{{ user.display_name }}</span>
                <span class="option-hint">{{ user.email || user.department || user.username }}</span>
              </el-option>
            </el-select>
            <div class="tool-hint">仅在审批全部通过时发送；中途节点的选择会保留到最后。</div>
          </el-form-item>
          <el-form-item label="外部邮箱（选填，可输入非系统人员）">
            <el-select
              v-model="form.notify_emails"
              multiple
              filterable
              allow-create
              default-first-option
              collapse-tags
              collapse-tags-tooltip
              placeholder="输入邮箱后回车添加"
              style="width: 100%"
            />
            <div class="tool-hint">已填写邮箱的系统用户会同时收到邮件（需先在邮件设置中启用 SMTP）。</div>
          </el-form-item>
          <el-form-item label="通知附言（选填）">
            <el-input v-model="form.notify_message" type="textarea" :rows="2" placeholder="例如：请留意原件归档" />
          </el-form-item>
        </template>
      </el-form>

      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button :type="modeMeta[mode].type" :loading="busy" @click="submit">
          {{ modeMeta[mode].button }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.dialog-sub { font-size: 12.5px; color: var(--app-muted); margin-bottom: 12px; }
.notify-divider {
  font-size: 12.5px; font-weight: 700; color: var(--app-brand, #4f46e5);
  border-top: 1px solid var(--app-line, #e8ebf2); padding-top: 12px; margin: 4px 0 12px;
}
.option-hint { float: right; color: var(--app-muted); font-size: 12px; }
</style>
