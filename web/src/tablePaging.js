import { computed } from "vue";
import { session } from "./api";

export const FALLBACK_PAGE_SIZES = [10, 20, 50, 100];
export const FALLBACK_PAGE_SIZE = 20;

export function normalizePageSizes(raw) {
  if (!Array.isArray(raw)) return [];
  const sizes = [];
  for (const item of raw) {
    const number = Number(item);
    if (Number.isInteger(number) && number >= 1 && number <= 200 && !sizes.includes(number)) {
      sizes.push(number);
    }
  }
  return sizes.sort((a, b) => a - b);
}

/**
 * 表格分页配置来自 数据字典 → 系统配置：
 *  - table_page_size_options：每页条数可选项（默认 10,20,50,100）
 *  - table_default_page_size：默认每页条数（默认 20）
 * 后端在 /api/meta/bootstrap 的 table_paging 中下发，缺失或非法时回退默认值。
 */
export function useTablePagingConfig() {
  const pageSizes = computed(() => {
    const configured = normalizePageSizes(session.meta?.table_paging?.page_sizes);
    return configured.length ? configured : [...FALLBACK_PAGE_SIZES];
  });
  const defaultPageSize = computed(() => {
    const sizes = pageSizes.value;
    const configured = Number(session.meta?.table_paging?.default_page_size);
    return sizes.includes(configured) ? configured : sizes[0] || FALLBACK_PAGE_SIZE;
  });
  return { pageSizes, defaultPageSize };
}
