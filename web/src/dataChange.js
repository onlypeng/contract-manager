import { ref } from "vue";

/**
 * 全局数据变更版本号。
 *
 * 任意写接口（POST / PUT / DELETE）成功后由 api.js 自增，所有列表加载器
 * （useTableLoader）与数据面板（useDataRefresh）监听该版本号，自动刷新当前
 * 页面的表格；被 KeepAlive 缓存的非激活页面会标记为待刷新，在重新激活时
 * 静默重载，保证跨页面增删改后返回列表看到的一定是最新数据。
 */
export const dataVersion = ref(0);

export function notifyDataChanged() {
  dataVersion.value += 1;
}
