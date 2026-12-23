import assert from "node:assert/strict";
import test from "node:test";
import { buildIntervalPayload, extractDomain, getTrackableDomain } from "../src/domain";

test("extractDomain returns normalized lowercase hostname only", () => {
  assert.equal(
    extractDomain("https://www.YouTube.com/watch?v=abc123&list=private#t=40"),
    "youtube.com"
  );
  assert.equal(
    extractDomain("https://user:secret@docs.github.com/en/actions"),
    "docs.github.com"
  );
  assert.equal(extractDomain("http://news.ycombinator.com/item?id=1"), "news.ycombinator.com");
});

test("extractDomain rejects internal browser and local file URLs", () => {
  assert.equal(extractDomain("chrome://extensions"), null);
  assert.equal(extractDomain("chrome-extension://abcdef/popup.html"), null);
  assert.equal(extractDomain("about:blank"), null);
  assert.equal(extractDomain("file:///Users/robin/notes.pdf"), null);
  assert.equal(extractDomain(""), null);
  assert.equal(extractDomain(undefined), null);
});

test("getTrackableDomain always ignores Incognito tabs", () => {
  assert.equal(
    getTrackableDomain({ url: "https://www.youtube.com/watch?v=1", incognito: true }),
    null
  );
  assert.equal(
    getTrackableDomain({ url: "https://www.youtube.com/watch?v=1", incognito: false }),
    "youtube.com"
  );
});

test("buildIntervalPayload drops micro-glitches and emits UTC ISO bounds", () => {
  const t0 = Date.UTC(2026, 11, 18, 10, 0, 0);
  assert.equal(buildIntervalPayload("youtube.com", t0, t0 + 1500), null);

  const payload = buildIntervalPayload("youtube.com", t0, t0 + 60_000);
  assert.deepEqual(payload, {
    domain: "youtube.com",
    started_at: "2026-12-18T10:00:00.000Z",
    ended_at: "2026-12-18T10:01:00.000Z",
    incognito: false,
  });
});
