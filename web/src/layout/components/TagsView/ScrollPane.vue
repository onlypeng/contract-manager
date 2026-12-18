<script setup>
import { ref } from "vue";

/**
 * Horizontal scroll container for the tags bar — RuoYi-Vue3's
 * `TagsView/ScrollPane`: the mouse wheel scrolls the tab strip horizontally
 * and the active tab can be scrolled into view.
 */
const scrollContainer = ref(null);

function getWrap() {
  const container = scrollContainer.value;
  if (!container) return null;
  return (
    container.wrapRef
    || container.$el?.querySelector?.(".el-scrollbar__wrap")
    || null
  );
}

function handleScroll(event) {
  const wrap = getWrap();
  if (!wrap) return;
  const delta =
    Math.abs(event.deltaX) > Math.abs(event.deltaY)
      ? event.deltaX
      : event.deltaY || -event.wheelDelta || 0;
  wrap.scrollLeft += delta;
}

function moveToCurrentTag() {
  const container = scrollContainer.value?.$el;
  const wrap = getWrap();
  if (!container || !wrap) return;
  const current = container.querySelector(".tags-view-item.is-active");
  if (!current) return;
  const wrapRect = wrap.getBoundingClientRect();
  const tagRect = current.getBoundingClientRect();
  if (tagRect.left < wrapRect.left) {
    wrap.scrollLeft = Math.max(0, wrap.scrollLeft - (wrapRect.left - tagRect.left) - 12);
  } else if (tagRect.right > wrapRect.right) {
    wrap.scrollLeft += tagRect.right - wrapRect.right + 12;
  }
}

function setScrollLeft(left) {
  const wrap = getWrap();
  if (wrap) wrap.scrollLeft = left;
}

defineExpose({ moveToCurrentTag, setScrollLeft });
</script>

<template>
  <el-scrollbar
    ref="scrollContainer"
    :vertical="false"
    class="scroll-container"
    @wheel.prevent="handleScroll"
  >
    <div class="tags-view-wrapper">
      <slot />
    </div>
  </el-scrollbar>
</template>

<style scoped>
.scroll-container {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
  height: 30px;
  overflow: hidden;
}
.scroll-container :deep(.el-scrollbar__wrap) {
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
}
.scroll-container :deep(.el-scrollbar__wrap::-webkit-scrollbar) {
  display: none;
}
.scroll-container :deep(.el-scrollbar__bar.is-horizontal) {
  display: none;
}
.tags-view-wrapper {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  white-space: nowrap;
}
</style>
