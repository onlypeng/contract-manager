import { onMounted, onUnmounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";

/**
 * 通用异步列表加载器。
 *
 * - `loading`：整表加载，用于首次进入 / 条件查询，交给表格的 v-loading。
 * - `refreshing`：后台静默刷新，用于增删改后的数据对齐，不遮挡表格，只让刷新按钮转圈。
 * - 请求序号只保留最后一次响应，避免快速切换筛选 / 翻页时旧响应覆盖新结果。
 *
 * fetcher 接收 isStale()：在 await 之后、写入本地数据之前调用，返回 true 则直接丢弃。
 */
export function useTableLoader(fetcher, { immediate = true, onError } = {}) {
  const loading = ref(false);
  const refreshing = ref(false);
  let seq = 0;

  async function load({ silent = false } = {}) {
    const token = ++seq;
    if (silent) refreshing.value = true;
    else loading.value = true;
    try {
      await fetcher(() => token !== seq);
    } catch (error) {
      if (token === seq) {
        if (onError) onError(error);
        else ElMessage.error(error.message || "数据加载失败。");
      }
    } finally {
      if (token === seq) {
        loading.value = false;
        refreshing.value = false;
      }
    }
  }

  const reload = () => load();
  const refresh = () => load({ silent: true });

  if (immediate) onMounted(reload);
  return { loading, refreshing, load, reload, refresh };
}

/**
 * 行级异步操作状态。
 *
 * 同一行同一动作进行中时忽略重复触发；模板里用 :loading="isBusy(row, 'toggle')"
 * 让按钮自己转圈，不再整表遮罩。isBusy(row) 不带 action 时表示该行任意动作进行中。
 */
export function useRowBusy() {
  const pending = reactive({});
  // 表格行通常以 id 唯一；合同管理人、字典类型等使用 user_id / code 作为主键。
  const idOf = (row) => (row == null ? null : row.id ?? row.user_id ?? row.code ?? row);
  const keyOf = (row, action) => `${idOf(row)}:${action}`;

  function isBusy(row, action) {
    const id = idOf(row);
    if (id == null) return false;
    if (action) return Boolean(pending[keyOf(row, action)]);
    const prefix = `${id}:`;
    return Object.keys(pending).some((key) => key.startsWith(prefix));
  }

  async function run(row, action, task) {
    const key = keyOf(row, action);
    if (pending[key]) return undefined;
    pending[key] = true;
    try {
      return await task();
    } finally {
      delete pending[key];
    }
  }

  return { pending, isBusy, run };
}

/** 输入类筛选的防抖封装，组件卸载时自动清理定时器。 */
export function useDebounced(fn, delay = 350) {
  let timer = null;

  function cancel() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function run(...args) {
    cancel();
    timer = setTimeout(() => {
      timer = null;
      fn(...args);
    }, delay);
  }

  onUnmounted(cancel);
  return { run, cancel };
}
