export interface BrowserIntervalPayload {
  domain: string;
  started_at: string;
  ended_at: string;
  incognito: boolean;
}

const ALLOWED_PROTOCOLS = new Set(["http:", "https:"]);

/**
 * Extract a normalized lowercase hostname only (strips paths, queries,
 * credentials, and fragments). Returns null for internal browser URLs.
 */
export function extractDomain(rawUrl: string | undefined): string | null {
  if (!rawUrl) {
    return null;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return null;
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }

  if (!ALLOWED_PROTOCOLS.has(parsed.protocol)) {
    return null;
  }

  let host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  if (host.startsWith("www.") && host.length > 4) {
    host = host.slice(4);
  }
  return host || null;
}

/**
 * Determine whether a Chrome tab is eligible for privacy-safe domain tracking.
 * Always rejects Incognito tabs and non-HTTP(S) URLs.
 */
export function getTrackableDomain(tab: {
  url?: string;
  incognito?: boolean;
}): string | null {
  if (tab.incognito) {
    return null;
  }
  return extractDomain(tab.url);
}

/**
 * Build a finalized domain-only interval payload when duration meets minimum threshold.
 */
export function buildIntervalPayload(
  domain: string,
  startedAtMs: number,
  endedAtMs: number,
  minDurationSec = 3
): BrowserIntervalPayload | null {
  const durationSec = Math.round((endedAtMs - startedAtMs) / 1000);
  if (durationSec < minDurationSec || durationSec > 86400) {
    return null;
  }
  return {
    domain,
    started_at: new Date(startedAtMs).toISOString(),
    ended_at: new Date(endedAtMs).toISOString(),
    incognito: false,
  };
}
