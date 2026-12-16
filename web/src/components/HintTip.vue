<script setup>
// Compact help icon: replaces long static explanatory text with a hover tooltip.
// Usage: <HintTip content="说明文字" />
defineProps({
  content: { type: String, default: "" },
  placement: { type: String, default: "top" },
  width: { type: String, default: "320px" },
});
</script>

<template>
  <el-tooltip
    :content="content"
    :placement="placement"
    :show-after="120"
    popper-class="hint-tip-popper"
  >
    <el-icon class="hint-tip" :style="{ '--hint-width': width }"><QuestionFilled /></el-icon>
  </el-tooltip>
</template>

<style scoped>
.hint-tip {
  color: var(--app-muted);
  font-size: 14px;
  cursor: help;
  vertical-align: middle;
  margin-left: 4px;
}
.hint-tip:hover { color: var(--app-primary); }
</style>
