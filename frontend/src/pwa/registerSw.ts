const UPDATE_THROTTLE_MS = 60_000;

export function registerPhoneServiceWorker(): () => void {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return () => {};
  }

  let cancelled = false;
  let lastUpdateCheck = Date.now();
  let registration: ServiceWorkerRegistration | null = null;

  const checkForUpdate = () => {
    if (cancelled || !registration || document.visibilityState !== "visible") {
      return;
    }
    const now = Date.now();
    if (now - lastUpdateCheck < UPDATE_THROTTLE_MS) {
      return;
    }
    lastUpdateCheck = now;
    registration.update().catch(() => {
      // Ignore update errors when offline or server is unreachable.
    });
  };

  navigator.serviceWorker
    .register("/sw.js", { scope: "/m/", updateViaCache: "none" })
    .then((reg) => {
      if (cancelled) return;
      registration = reg;
    })
    .catch(() => {
      // Registration may fail in unsupported or non-secure contexts.
    });

  document.addEventListener("visibilitychange", checkForUpdate);

  return () => {
    cancelled = true;
    document.removeEventListener("visibilitychange", checkForUpdate);
  };
}
