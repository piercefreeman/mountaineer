// Each history entry carries a key under which its scroll position is saved
// in sessionStorage, so back and forward land where the reader left off.

export function newEntryKey() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export function saveScroll(key) {
  sessionStorage.setItem(
    storageKey(key),
    JSON.stringify({ x: window.scrollX, y: window.scrollY }),
  );
}

export function savedScroll(key) {
  try {
    return JSON.parse(sessionStorage.getItem(storageKey(key)) ?? "null");
  } catch {
    return null;
  }
}

// Scrolls to the element a URL's #fragment names, or to the top.
export function scrollToTarget(hash) {
  if (hash) {
    const id = decodeURIComponent(hash.slice(1));
    const element = document.getElementById(id);
    if (element) {
      element.scrollIntoView();
      return;
    }
  }
  window.scrollTo(0, 0);
}

function storageKey(key) {
  return `mountaineer:scroll:${key}`;
}
