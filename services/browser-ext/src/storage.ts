import type { BrowserIntervalPayload } from "./domain";

export interface ExtensionConfig {
  port: number;
  localToken: string;
  paused: boolean;
}

export interface ActiveSessionState {
  domain: string;
  startedAtMs: number;
  tabId: number;
  windowId: number;
}

export interface ConnectionStatus {
  online: boolean;
  lastError: string;
  lastFlushAt: string;
}

export const DEFAULT_CONFIG: ExtensionConfig = {
  port: 47123,
  localToken: "",
  paused: false,
};

const MAX_RETRY_QUEUE = 200;

export async function loadConfig(): Promise<ExtensionConfig> {
  const stored = await chrome.storage.local.get(["port", "localToken", "paused"]);
  return {
    port: typeof stored.port === "number" ? stored.port : DEFAULT_CONFIG.port,
    localToken:
      typeof stored.localToken === "string"
        ? stored.localToken
        : DEFAULT_CONFIG.localToken,
    paused: Boolean(stored.paused),
  };
}

export async function saveConfig(partial: Partial<ExtensionConfig>): Promise<ExtensionConfig> {
  const merged = { ...(await loadConfig()), ...partial };
  await chrome.storage.local.set(merged);
  return merged;
}

export async function getActiveSession(): Promise<ActiveSessionState | null> {
  const data = await chrome.storage.session.get("activeSession");
  const session = data.activeSession as ActiveSessionState | undefined;
  return session ?? null;
}

export async function setActiveSession(session: ActiveSessionState | null): Promise<void> {
  if (session === null) {
    await chrome.storage.session.remove("activeSession");
  } else {
    await chrome.storage.session.set({ activeSession: session });
  }
}

export async function getRetryQueue(): Promise<BrowserIntervalPayload[]> {
  const data = await chrome.storage.local.get("retryQueue");
  return Array.isArray(data.retryQueue)
    ? (data.retryQueue as BrowserIntervalPayload[])
    : [];
}

export async function setRetryQueue(items: BrowserIntervalPayload[]): Promise<void> {
  const bounded = items.slice(-MAX_RETRY_QUEUE);
  await chrome.storage.local.set({ retryQueue: bounded });
}

export async function getConnectionStatus(): Promise<ConnectionStatus> {
  const data = await chrome.storage.local.get("connectionStatus");
  const status = data.connectionStatus as ConnectionStatus | undefined;
  return (
    status ?? {
      online: false,
      lastError: "",
      lastFlushAt: "",
    }
  );
}

export async function setConnectionStatus(status: ConnectionStatus): Promise<void> {
  await chrome.storage.local.set({ connectionStatus: status });
}
