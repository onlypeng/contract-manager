import { ref } from "vue";

/**
 * Shared viewport state.
 *
 * A single matchMedia listener drives every responsive decision (sidebar rail,
 * descriptions column count, ...) so the breakpoint lives in exactly one place.
 */
const MOBILE_QUERY = "(max-width: 900px)";
const isMobile = ref(false);
let mediaQuery = null;

function sync(event) {
  isMobile.value = event.matches;
}

if (typeof window !== "undefined" && window.matchMedia) {
  mediaQuery = window.matchMedia(MOBILE_QUERY);
  isMobile.value = mediaQuery.matches;
  if (mediaQuery.addEventListener) {
    mediaQuery.addEventListener("change", sync);
  } else if (mediaQuery.addListener) {
    mediaQuery.addListener(sync);
  }
}

export function useViewport() {
  return { isMobile };
}

export { isMobile };
