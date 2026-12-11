import { createRouter, createWebHistory } from "vue-router";
import { session, loadBootstrap } from "./api";

const routes = [
  {
    path: "/login",
    name: "login",
    component: () => import("./views/Login.vue"),
    meta: { public: true, title: "登录" },
  },
  {
    path: "/",
    component: () => import("./layout/AppLayout.vue"),
    children: [
      {
        path: "",
        name: "dashboard",
        component: () => import("./views/Dashboard.vue"),
        meta: { title: "工作台" },
      },
      {
        path: "contracts",
        name: "contracts",
        component: () => import("./views/Contracts.vue"),
        meta: { title: "合同台账" },
      },
      {
        path: "contracts/new",
        name: "contract-new",
        component: () => import("./views/ContractEditor.vue"),
        meta: { title: "新建合同" },
      },
      {
        path: "contracts/external/new",
        name: "contract-external",
        component: () => import("./views/ContractEditor.vue"),
        meta: { title: "外部合同登记", props: { external: true } },
        props: { external: true },
      },
      {
        path: "contracts/:id",
        name: "contract-detail",
        component: () => import("./views/ContractDetail.vue"),
        meta: { title: "合同详情" },
      },
      {
        path: "contracts/:id/edit",
        name: "contract-edit",
        component: () => import("./views/ContractEditor.vue"),
        meta: { title: "编辑合同" },
      },
      {
        path: "approvals",
        name: "approvals",
        component: () => import("./views/Approvals.vue"),
        meta: { title: "我的待办" },
      },
      {
        path: "notifications",
        name: "notifications",
        component: () => import("./views/Notifications.vue"),
        meta: { title: "通知中心" },
      },
      {
        path: "groups",
        name: "groups",
        component: () => import("./views/Groups.vue"),
        meta: { title: "分组管理" },
      },
      {
        path: "groups/summary",
        name: "group-summary",
        component: () => import("./views/GroupSummary.vue"),
        meta: { title: "分组汇总" },
      },
      {
        path: "templates",
        name: "templates",
        component: () => import("./views/Templates.vue"),
        meta: { title: "模板管理" },
      },
      {
        path: "admin/users",
        name: "users",
        component: () => import("./views/Users.vue"),
        meta: { title: "用户与角色" },
      },
      {
        path: "admin/departments",
        name: "departments",
        component: () => import("./views/Departments.vue"),
        meta: { title: "部门管理" },
      },
      {
        path: "admin/flows",
        name: "flows",
        component: () => import("./views/Flows.vue"),
        meta: { title: "审批流程" },
      },
      {
        path: "admin/flows/:id",
        name: "flow-editor",
        component: () => import("./views/FlowEditor.vue"),
        meta: { title: "流程设计" },
      },
      {
        path: "admin/dictionaries",
        name: "dictionaries",
        component: () => import("./views/Dictionaries.vue"),
        meta: { title: "数据字典" },
      },
      {
        path: "admin/logs",
        name: "logs",
        component: () => import("./views/Logs.vue"),
        meta: { title: "操作日志" },
      },
      {
        path: "admin/email-settings",
        name: "email-settings",
        component: () => import("./views/EmailSettings.vue"),
        meta: { title: "邮件设置" },
      },
      {
        path: "change-password",
        name: "change-password",
        component: () => import("./views/ChangePassword.vue"),
        meta: { title: "修改密码" },
      },
    ],
  },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

router.beforeEach(async (to) => {
  document.title = to.meta.title
    ? `${to.meta.title} · 轻量合同管理系统`
    : "轻量合同管理系统";

  if (to.meta.public) {
    if (session.token && to.name === "login") return { name: "dashboard" };
    return true;
  }
  if (!session.token) {
    return { name: "login", query: { next: to.fullPath } };
  }
  if (!session.meta) {
    try {
      await loadBootstrap();
    } catch (error) {
      return { name: "login" };
    }
  }
  return true;
});

export default router;
