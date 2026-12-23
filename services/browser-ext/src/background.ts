import { buildIntervalPayload, getTrackableDomain } from "./domain";
import {
  getActiveSession,
  getConnectionStatus,
  getRetryQueue,
  loadConfig,
  saveConfig,
  setActiveSession,
  setConnectionStatus,
  setRetryQueue,
} from "./storage";

const HEARTBEAT_ALARM = "focus-shield-heartbeat";
const IDLE_DETECTION_SEC = 120;
const FETCH_TIMEOUT_MS = 4000;

async function checkCollectorHealth(): Promise<void> {
  const cfg = await loadConfig();
  if (!cfg.localToken) {
    await setConnectionStatus({
      online: false,
      lastError: "Paste local_token from `make collector-init`",
      lastFlushAt: "",
    });
    return;
  }

  const endpoint = `http://127.0.0.1:${cfg.port}/health`;
  try {
    const resp = await fetch(endpoint, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${cfg.localToken}`,
      },
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });

    if (!resp.ok) {
      await setConnectionStatus({
        online: false,
        lastError: `Collector HTTP ${resp.status}`,
        lastFlushAt: "",
      });
      return;
    }

    const body = (await resp.json()) as { status?: string; auth_valid?: boolean };
    if (body.auth_valid === false) {
      await setConnectionStatus({
        online: false,
        lastError: "Invalid local_token (check ~/.focus-shield/config.toml)",
        lastFlushAt: "",
      });
      return;
    }

    const prev = await getConnectionStatus();
    await setConnectionStatus({
      online: true,
      lastError: "",
      lastFlushAt: prev.lastFlushAt,
    });
  } catch (err) {
    await setConnectionStatus({
      online: false,
      lastError:
        err instanceof Error
          ? `Collector unreachable on 127.0.0.1:${cfg.port} (${err.message})`
          : `Collector unreachable on 127.0.0.1:${cfg.port}`,
      lastFlushAt: "",
    });
  }
}

async function deliverQueue(): Promise<void> {
  const queue = await getRetryQueue();
  if (queue.length === 0) {
    return;
  }

  const cfg = await loadConfig();
  if (!cfg.localToken) {
    await setConnectionStatus({
      online: false,
      lastError: "Paste local_token from `make collector-init`",
      lastFlushAt: "",
    });
    return;
  }

  const endpoint = `http://127.0.0.1:${cfg.port}/v1/browser-events`;
  try {
    const resp = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${cfg.localToken}`,
      },
      body: JSON.stringify({ events: queue }),
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });

    if (resp.ok) {
      await setRetryQueue([]);
      await setConnectionStatus({
        online: true,
        lastError: "",
        lastFlushAt: new Date().toISOString(),
      });
      return;
    }

    await setConnectionStatus({
      online: false,
      lastError:
        resp.status === 401
          ? "Invalid local_token (HTTP 401)"
          : `Collector HTTP ${resp.status}`,
      lastFlushAt: "",
    });
  } catch (err) {
    await setConnectionStatus({
      online: false,
      lastError:
        err instanceof Error
          ? `Collector unreachable (${err.message})`
          : "Collector unreachable",
      lastFlushAt: "",
    });
  }
}

async function closeAndEnqueueCurrentSession(nowMs: number): Promise<void> {
  const active = await getActiveSession();
  await setActiveSession(null);
  if (!active) {
    return;
  }

  const interval = buildIntervalPayload(active.domain, active.startedAtMs, nowMs);
  if (!interval) {
    return;
  }

  const queue = await getRetryQueue();
  queue.push(interval);
  await setRetryQueue(queue);
  await deliverQueue();
}

async function startTrackingTab(tab: chrome.tabs.Tab): Promise<void> {
  const cfg = await loadConfig();
  if (cfg.paused) {
    await closeAndEnqueueCurrentSession(Date.now());
    return;
  }

  const domain = getTrackableDomain(tab);
  const nowMs = Date.now();
  const current = await getActiveSession();

  if (
    current &&
    domain &&
    current.domain === domain &&
    current.tabId === tab.id &&
    current.windowId === tab.windowId
  ) {
    return;
  }

  await closeAndEnqueueCurrentSession(nowMs);

  if (domain && typeof tab.id === "number" && typeof tab.windowId === "number") {
    await setActiveSession({
      domain,
      startedAtMs: nowMs,
      tabId: tab.id,
      windowId: tab.windowId,
    });
  }
}

async function getCurrentNormalTab(requireFocused: boolean): Promise<chrome.tabs.Tab | null> {
  try {
    const win = await chrome.windows.getLastFocused({ windowTypes: ["normal"] });
    if (win.id === undefined || (requireFocused && !win.focused)) {
      return null;
    }
    const tabs = await chrome.tabs.query({ active: true, windowId: win.id });
    return tabs[0] ?? null;
  } catch {
    return null;
  }
}

async function syncFocusedTab(requireFocused = true): Promise<void> {
  const cfg = await loadConfig();
  if (cfg.paused) {
    await closeAndEnqueueCurrentSession(Date.now());
    return;
  }

  const idleState = await chrome.idle.queryState(IDLE_DETECTION_SEC);
  if (idleState !== "active") {
    await closeAndEnqueueCurrentSession(Date.now());
    return;
  }

  const tab = await getCurrentNormalTab(requireFocused);
  if (!tab) {
    if (requireFocused) {
      await closeAndEnqueueCurrentSession(Date.now());
    }
    return;
  }
  await startTrackingTab(tab);
}

async function handleHeartbeatAlarm(): Promise<void> {
  const cfg = await loadConfig();
  if (cfg.paused) {
    await closeAndEnqueueCurrentSession(Date.now());
    return;
  }

  let active = await getActiveSession();
  if (!active) {
    await syncFocusedTab(true);
    active = await getActiveSession();
  }

  const nowMs = Date.now();
  if (active) {
    const interval = buildIntervalPayload(active.domain, active.startedAtMs, nowMs);
    if (interval) {
      const queue = await getRetryQueue();
      queue.push(interval);
      await setRetryQueue(queue);
      await setActiveSession({
        ...active,
        startedAtMs: nowMs,
      });
    }
  }
  await deliverQueue();
}

function ensureAlarm(): void {
  chrome.idle.setDetectionInterval(IDLE_DETECTION_SEC);
  chrome.alarms.create(HEARTBEAT_ALARM, { periodInMinutes: 1 });
}

chrome.runtime.onInstalled.addListener(() => {
  ensureAlarm();
  void syncFocusedTab(false);
  void checkCollectorHealth();
});

chrome.runtime.onStartup.addListener(() => {
  ensureAlarm();
  void syncFocusedTab(true);
  void checkCollectorHealth();
});

chrome.tabs.onActivated.addListener((activeInfo) => {
  void chrome.tabs
    .get(activeInfo.tabId)
    .then((tab) => startTrackingTab(tab))
    .catch(() => undefined);
});

chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (tab.active && changeInfo.url) {
    void startTrackingTab(tab);
  }
});

chrome.windows.onFocusChanged.addListener((windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) {
    void closeAndEnqueueCurrentSession(Date.now());
    return;
  }
  void syncFocusedTab(true);
});

chrome.idle.onStateChanged.addListener((newState) => {
  if (newState !== "active") {
    void closeAndEnqueueCurrentSession(Date.now());
  } else {
    void syncFocusedTab(true);
  }
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === HEARTBEAT_ALARM) {
    void handleHeartbeatAlarm();
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const handle = async (): Promise<unknown> => {
    if (message?.type === "GET_STATE") {
      // Opening the popup on macOS can briefly trigger WINDOW_ID_NONE; inspect the
      // active normal tab and ping /health so the popup always shows live status.
      await syncFocusedTab(false);
      await checkCollectorHealth();
      const [config, session, queue, status] = await Promise.all([
        loadConfig(),
        getActiveSession(),
        getRetryQueue(),
        getConnectionStatus(),
      ]);
      const fallbackTab = session ? null : await getCurrentNormalTab(false);
      const activeDomain =
        session?.domain ?? (fallbackTab ? getTrackableDomain(fallbackTab) : null);
      return {
        config,
        activeDomain,
        queuedCount: queue.length,
        status,
      };
    }

    if (message?.type === "UPDATE_CONFIG") {
      const updated = await saveConfig({
        port: Number(message.port) || 47123,
        localToken: String(message.localToken ?? "").trim(),
      });
      await checkCollectorHealth();
      await deliverQueue();
      await syncFocusedTab(false);
      return { ok: true, config: updated };
    }

    if (message?.type === "TOGGLE_PAUSE") {
      const current = await loadConfig();
      const updated = await saveConfig({ paused: !current.paused });
      if (updated.paused) {
        await closeAndEnqueueCurrentSession(Date.now());
      } else {
        await syncFocusedTab(false);
      }
      return { ok: true, paused: updated.paused };
    }

    return { ok: false };
  };

  void handle()
    .then(sendResponse)
    .catch((err: unknown) => {
      sendResponse({
        ok: false,
        error: err instanceof Error ? err.message : "Extension background error",
      });
    });
  return true;
});
