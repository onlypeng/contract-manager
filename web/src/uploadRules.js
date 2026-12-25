/** Shared upload rule resolution from session.meta (数据字典驱动). */
import { computed } from "vue";
import { session } from "./api";

export const DEFAULT_ATTACHMENT_RULES = {
  extensions: ["pdf", "jpg", "jpeg", "png"],
  max_count: 20,
  max_size_mb: 20,
  max_size_bytes: 20 * 1024 * 1024,
  accept: ".pdf,.jpg,.jpeg,.png",
};

export const DEFAULT_SEALED_RULES = {
  extensions: ["pdf", "jpg", "jpeg", "png"],
  accept: ".pdf,.jpg,.jpeg,.png",
};

export function extText(rules) {
  return (rules?.extensions || []).map((ext) => String(ext).toUpperCase()).join(" / ");
}

export function useUploadRules() {
  const attachmentRules = computed(() => ({
    ...DEFAULT_ATTACHMENT_RULES,
    ...(session.meta?.attachment_rules || {}),
  }));
  const sealedRules = computed(() => ({
    ...DEFAULT_SEALED_RULES,
    ...(session.meta?.sealed_scan_rules || {}),
  }));
  const attachmentExtText = computed(() => extText(attachmentRules.value));
  const sealedExtText = computed(() => extText(sealedRules.value));
  return { attachmentRules, sealedRules, attachmentExtText, sealedExtText };
}
