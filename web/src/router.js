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
        meta: { title: "新建合同", layer: "sub", owner: "/contracts" },
      },
      {
        path: "contracts/external/new",
        name: "contract-external",
        component: () => import("./views/ContractEditor.vue"),
        meta: { title: "外部合同登记", layer: "sub", owner: "/contracts", props: { external: true } },
        props: { external: true },
      },
      {
        path: "signed-contracts",
        name: "signed-contracts",
        // 已签合同 is fully merged into 合同台账: source=signed filters the
        // unified ledger. Old links keep working.
        redirect: { path: "/contracts", query: { source: "signed" } },
      },
      {
        path: "signed-contracts/new",
        name: "signed-contract-new",
        component: () => import("./views/SignedContractEditor.vue"),
        meta: { title: "录入已签合同", layer: "sub", owner: "/contracts" },
      },
      {
        path: "contracts/:id/renew",
        name: "contract-renew",
        component: () => import("./views/ContractRenew.vue"),
        meta: { title: "合同续期", layer: "sub", owner: "/contracts" },
      },
      {
        path: "contracts/:id",
        name: "contract-detail",
        component: () => import("./views/ContractDetail.vue"),
        meta: { title: "合同详情", layer: "sub", owner: "/contracts" },
      },
      {
        path: "contracts/:id/edit",
        name: "contract-edit",
        component: () => import("./views/ContractEditor.vue"),
        meta: { title: "编辑合同", layer: "sub", owner: "/contracts" },
      },
      {
        path: "approvals",
        name: "approvals",
        component: () => import("./views/Approvals.vue"),
        meta: { title: "待办审批" },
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
        path: "tags",
        name: "contract-tags",
        component: () => import("./views/Tags.vue"),
        meta: { title: "标签管理" },
      },
      {
        path: "tags/summary",
        name: "tag-summary",
        component: () => import("./views/TagSummary.vue"),
        meta: { title: "标签视图" },
      },
      {
        path: "counterparties",
        name: "counterparties",
        component: () => import("./views/Counterparties.vue"),
        meta: { title: "相对方管理" },
      },
      {
        path: "templates",
        name: "templates",
        component: () => import("./views/Templates.vue"),
        meta: { title: "模板管理" },
      },
      {
        path: "templates/guide",
        name: "template-guide",
        component: () => import("./views/TemplateGuide.vue"),
        meta: { title: "模板制作说明", layer: "sub", owner: "/templates" },
      },
      {
        path: "admin/users",
        name: "users",
        component: () => import("./views/Users.vue"),
        meta: { title: "用户管理" },
      },
      {
        path: "admin/roles",
        name: "roles",
        component: () => import("./views/Roles.vue"),
        meta: { title: "角色管理" },
      },
      {
        path: "admin/departments",
        name: "departments",
        component: () => import("./views/Departments.vue"),
        meta: { title: "部门管理" },
      },
      {
        path: "admin/positions",
        name: "positions",
        component: () => import("./views/Positions.vue"),
        meta: { title: "职位管理" },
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
        meta: { title: "流程设计", layer: "sub", owner: "/admin/flows" },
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
        path: "admin/company",
        name: "company-settings",
        component: () => import("./views/CompanySettings.vue"),
        meta: { title: "公司信息" },
      },
      {
        path: "admin/email-settings",
        name: "email-settings",
        component: () => import("./views/EmailSettings.vue"),
        meta: { title: "邮件设置" },
      },
      {
        path: "admin/upgrade",
        name: "system-upgrade",
        component: () => import("./views/Upgrade.vue"),
        meta: { title: "系统升级" },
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
