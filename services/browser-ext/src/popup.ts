interface PopupState {
  config: {
    port: number;
    localToken: string;
    paused: boolean;
  };
  activeDomain: string | null;
  queuedCount: number;
  status: {
    online: boolean;
    lastError: string;
    lastFlushAt: string;
  };
}

function getEl<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) {
    throw new Error(`Missing DOM element #${id}`);
  }
  return el as T;
}

const badgeEl = getEl<HTMLSpanElement>("status-badge");
const domainEl = getEl<HTMLElement>("active-domain");
const queuedEl = getEl<HTMLElement>("queued-count");
const errorEl = getEl<HTMLDivElement>("error-text");
const portInput = getEl<HTMLInputElement>("port-input");
const tokenInput = getEl<HTMLInputElement>("token-input");
const saveBtn = getEl<HTMLButtonElement>("save-btn");
const pauseBtn = getEl<HTMLButtonElement>("pause-btn");

async function refresh(): Promise<void> {
  try {
    const state = (await chrome.runtime.sendMessage({ type: "GET_STATE" })) as PopupState;
    if (!state || !state.config) {
      errorEl.textContent = "Background worker did not return state.";
      return;
    }
    domainEl.textContent = state.activeDomain ?? "—";
    queuedEl.textContent = String(state.queuedCount);
    portInput.value = String(state.config.port);
    tokenInput.value = state.config.localToken;
    pauseBtn.textContent = state.config.paused ? "Resume" : "Pause";

    if (state.config.paused) {
      badgeEl.textContent = "Paused";
      badgeEl.className = "badge paused";
    } else if (state.status.online) {
      badgeEl.textContent = "Connected";
      badgeEl.className = "badge online";
    } else {
      badgeEl.textContent = "Offline";
      badgeEl.className = "badge offline";
    }
    errorEl.textContent = state.status.lastError;
  } catch (err) {
    badgeEl.textContent = "Offline";
    badgeEl.className = "badge offline";
    errorEl.textContent = err instanceof Error ? err.message : "Failed to load extension state";
  }
}

saveBtn.addEventListener("click", () => {
  saveBtn.disabled = true;
  saveBtn.textContent = "Saving...";
  errorEl.textContent = "";
  void chrome.runtime
    .sendMessage({
      type: "UPDATE_CONFIG",
      port: Number(portInput.value) || 47123,
      localToken: tokenInput.value,
    })
    .then(() => refresh())
    .catch((err: unknown) => {
      errorEl.textContent = err instanceof Error ? err.message : "Save failed";
    })
    .finally(() => {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save";
    });
});

pauseBtn.addEventListener("click", () => {
  pauseBtn.disabled = true;
  void chrome.runtime
    .sendMessage({ type: "TOGGLE_PAUSE" })
    .then(() => refresh())
    .catch((err: unknown) => {
      errorEl.textContent = err instanceof Error ? err.message : "Toggle pause failed";
    })
    .finally(() => {
      pauseBtn.disabled = false;
    });
});

void refresh();
