<script setup>
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { session } from "../api";
import {
  FALLBACK_PAGE_SIZES,
  FALLBACK_PAGE_SIZE,
  normalizePageSizes,
} from "../tablePaging";

defineOptions({ inheritAttrs: false });

const props = defineProps({
  // 表格数据。默认本地分页；传入 total 后切换为服务端分页（数据由父级按页返回）。
  data: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  total: { type: Number, default: null },
  page: { type: Number, default: 1 },
  // 不传时使用 数据字典 → 系统配置 中的表格分页条数选项与默认条数。
  pageSize: { type: Number, default: null },
  pageSizes: { type: Array, default: null },
  paginated: { type: Boolean, default: true },
  // 默认高度 = 屏幕剩余空间；嵌入详情/弹窗的小表格可关闭。
  autoHeight: { type: Boolean, default: true },
  // 填满父级 flex 列容器中剩余的高度（父容器需有确定高度，如字典页左右并列卡片）。
  fill: { type: Boolean, default: false },
  // 填满父级 flex 列容器中剩余的高度（父容器需有确定高度，如字典页左右并列卡片）。
  fill: { type: Boolean, default: false },
  height: { type: [Number, String], default: null },
  rowKey: { type: [String, Function], default: undefined },
  emptyText: { type: String, default: "暂无数据" },
});

const emit = defineEmits(["update:page", "update:pageSize", "change"]);

const serverMode = computed(() => props.total !== null);

// ---- 分页 ----
const resolvedPageSizes = computed(() => {
  const explicit = normalizePageSizes(props.pageSizes);
  if (explicit.length) return explicit;
  const configured = normalizePageSizes(session.meta?.table_paging?.page_sizes);
  return configured.length ? configured : [...FALLBACK_PAGE_SIZES];
});

const defaultPageSize = computed(() => {
  const sizes = resolvedPageSizes.value;
  const configured = Number(session.meta?.table_paging?.default_page_size);
  return sizes.includes(configured) ? configured : sizes[0] || FALLBACK_PAGE_SIZE;
});

const localPage = ref(1);
const localPageSize = ref(props.pageSize || defaultPageSize.value);

watch(
  () => props.page,
  (value) => {
    if (!serverMode.value) localPage.value = Math.max(1, Number(value) || 1);
  }
);
watch(
  () => props.pageSize,
  (value) => {
    if (!serverMode.value && value != null) {
      localPageSize.value = Math.max(1, Number(value) || defaultPageSize.value);
    }
  }
);

const currentPage = computed(() => (serverMode.value ? props.page : localPage.value));
const currentSize = computed(() =>
  serverMode.value ? props.pageSize || defaultPageSize.value : localPageSize.value
);

// 系统配置（字典）中的分页条数变化后，自动校正当前页大小。
watch([resolvedPageSizes, defaultPageSize], ([sizes, fallback]) => {
  if (!sizes.includes(currentSize.value)) {
    if (serverMode.value) {
      if (props.pageSize !== fallback) emit("update:pageSize", fallback);
      if (props.page !== 1) emit("update:page", 1);
      emit("change");
    } else {
      localPageSize.value = fallback;
      localPage.value = 1;
    }
  } else if (!serverMode.value && props.pageSize == null && localPageSize.value !== fallback) {
    localPageSize.value = fallback;
    localPage.value = 1;
  }
});
const total = computed(() => (serverMode.value ? Number(props.total) || 0 : props.data.length));

const pageCount = computed(() =>
  Math.max(1, Math.ceil(total.value / Math.max(1, currentSize.value)))
);

const pagedData = computed(() => {
  if (!props.paginated || serverMode.value) return props.data;
  const start = (localPage.value - 1) * localPageSize.value;
  return props.data.slice(start, start + localPageSize.value);
});

// 筛选 / 删除导致行数减少时，自动回到仍有效的最后一页。
watch(
  () => props.data.length,
  () => {
    if (!props.paginated || serverMode.value) return;
    if (localPage.value > pageCount.value) localPage.value = pageCount.value;
  },
  { flush: "post" }
);
watch(
  () => localPageSize.value,
  () => {
    if (!props.paginated || serverMode.value) return;
    if (localPage.value > pageCount.value) localPage.value = pageCount.value;
  }
);

function resetPage() {
  if (serverMode.value) {
    if (props.page !== 1) emit("update:page", 1);
  } else {
    localPage.value = 1;
  }
}

function onCurrentChange(value) {
  if (!serverMode.value) {
    localPage.value = value;
    return;
  }
  if (value === props.page) return;
  emit("update:page", value);
  emit("change");
}

function onSizeChange(value) {
  if (!serverMode.value) {
    localPageSize.value = value;
    localPage.value = 1;
    return;
  }
  if (value === props.pageSize && props.page === 1) return;
  emit("update:pageSize", value);
  if (props.page !== 1) emit("update:page", 1);
  emit("change");
}

// ---- 自动高度：表格占满屏幕剩余空间 ----
const rootRef = ref(null);
const tableRef = ref(null);
const footerRef = ref(null);
const autoHeightPx = ref(null);
const fillHeightPx = ref(null);

const tableHeight = computed(() => {
  if (props.fill) return fillHeightPx.value ?? undefined;
  if (!props.autoHeight) return props.height ?? undefined;
  return autoHeightPx.value ?? undefined;
});

function measure() {
  if (props.fill) {
    const el = rootRef.value;
    if (!el || !el.offsetParent) return;
    const footerHeight = props.paginated ? footerRef.value?.offsetHeight || 0 : 0;
    const next = Math.max(0, Math.floor(el.getBoundingClientRect().height - footerHeight));
    if (fillHeightPx.value !== next) fillHeightPx.value = next;
    return;
  }
  if (!props.autoHeight) return;
  const el = rootRef.value;
  // 页签隐藏（v-show）或未布局时不计算，避免把 0 当坐标。
  if (!el || !el.offsetParent) return;
  const rect = el.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) return;
  const footerHeight = props.paginated ? footerRef.value?.offsetHeight || 54 : 0;
  const gap = 16;
  const available = Math.max(220, Math.floor(window.innerHeight - rect.top - footerHeight - gap));
  if (autoHeightPx.value !== available) autoHeightPx.value = available;
}

let raf = 0;
function scheduleMeasure() {
  if (raf) cancelAnimationFrame(raf);
  raf = requestAnimationFrame(() => {
    raf = 0;
    measure();
  });
}

let observer = null;
onMounted(async () => {
  await nextTick();
  scheduleMeasure();
  window.addEventListener("resize", scheduleMeasure);
  if (typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(scheduleMeasure);
    if (rootRef.value) observer.observe(rootRef.value);
    if (rootRef.value?.parentElement) observer.observe(rootRef.value.parentElement);
    if (footerRef.value) observer.observe(footerRef.value);
    if (footerRef.value) observer.observe(footerRef.value);
  }
});
onActivated(() => nextTick(scheduleMeasure));
onBeforeUnmount(() => {
  window.removeEventListener("resize", scheduleMeasure);
  observer?.disconnect();
  if (raf) cancelAnimationFrame(raf);
});

watch(
  () => [props.autoHeight, props.fill, props.paginated, props.loading, props.data.length],
  () => nextTick(scheduleMeasure),
  { flush: "post" }
);

defineExpose({
  resetPage,
  clearSelection: () => tableRef.value?.clearSelection?.(),
  toggleRowSelection: (row, selected) =>
    tableRef.value?.toggleRowSelection?.(row, selected),
});
</script>

<template>
  <div ref="rootRef" class="data-table" :class="{ 'is-fill': props.fill }">
    <el-table
      ref="tableRef"
      v-bind="$attrs"
      v-loading="props.loading"
      :data="pagedData"
      :row-key="props.rowKey"
      :height="tableHeight"
      :empty-text="props.emptyText"
    >
      <slot />
      <template v-if="$slots.empty" #empty>
        <slot name="empty" />
      </template>
    </el-table>

    <div v-if="props.paginated" ref="footerRef" class="data-table-foot">
      <el-pagination
        background
        layout="total, sizes, prev, pager, next, jumper"
        :total="total"
        :current-page="currentPage"
        :page-size="currentSize"
        :page-sizes="resolvedPageSizes"
        @current-change="onCurrentChange"
        @size-change="onSizeChange"
      />
    </div>
  </div>
</template>

<style scoped>
.data-table {
  width: 100%;
  min-width: 0;
}

/* 填满父级 flex 列容器中剩余高度（与高度固定的并列面板等高） */
.data-table.is-fill {
  display: flex;
  flex-direction: column;
  flex: 1 1 0;
  min-height: 0;
}

.data-table.is-fill > .el-table {
  flex: 0 0 auto;
}

.data-table.is-fill > .el-table {
  flex: 0 0 auto;
}

.data-table.is-fill .data-table-foot {
  flex: 0 0 auto;
}

/* 填满父级 flex 列容器中剩余高度（与高度固定的并列面板等高） */
.data-table.is-fill {
  display: flex;
  flex-direction: column;
  flex: 1 1 0;
  min-height: 0;
}

.data-table.is-fill > .el-table {
  flex: 0 0 auto;
}

.data-table.is-fill > .el-table {
  flex: 0 0 auto;
}

.data-table.is-fill .data-table-foot {
  flex: 0 0 auto;
}

/* 所有表格内容居中（覆盖列自带左/右对齐） */
.data-table :deep(.el-table th.el-table__cell),
.data-table :deep(.el-table td.el-table__cell),
.data-table :deep(.el-table th.el-table__cell > .cell),
.data-table :deep(.el-table td.el-table__cell > .cell) {
  text-align: center;
}

/* 单元格里的横向 flex 容器（标签组等）同样居中 */
.data-table :deep(.el-table td.el-table__cell .cell > div) {
  justify-content: center;
}

.data-table :deep(.el-table__empty-text) {
  text-align: center;
}

.data-table-foot {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  padding: 10px 16px;
  border-top: 1px solid var(--app-line-soft, #eef0f5);
  background: #fff;
}

.data-table-foot :deep(.el-pagination) {
  flex-wrap: wrap;
  row-gap: 8px;
}

@media (max-width: 768px) {
  .data-table-foot {
    justify-content: center;
    padding: 10px;
  }

  .data-table-foot :deep(.el-pagination__jump),
  .data-table-foot :deep(.el-pagination__sizes) {
    margin-left: 0;
  }
}
</style>
