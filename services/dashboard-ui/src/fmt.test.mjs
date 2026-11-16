// Run with a non-UTC TZ (see `npm test`) so a naive string parsed as local would fail.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  agoLabel,
  byPnlDesc,
  isUserStop,
  parseTs,
  stopReason,
} from "./fmt.ts";

test("offset-less timestamps are read as UTC", () => {
  const utc = Date.UTC(2026, 9, 23, 17, 0, 0);
  assert.equal(parseTs("2026-10-23T17:00:00").getTime(), utc);
  assert.equal(parseTs("2026-10-23T17:00:00.123456").getTime(), utc + 123);
  assert.equal(parseTs("2026-10-23T17:00:00+00:00").getTime(), utc);
  assert.equal(parseTs("2026-10-23T17:00:00Z").getTime(), utc);
  assert.equal(parseTs("2026-10-23T13:00:00-04:00").getTime(), utc);
});

test("byPnlDesc ranks high to low with no-P&L rows last", () => {
  const rows = [{ p: -2 }, { p: null }, { p: 5 }, { p: 0 }, { p: undefined }];
  assert.deepEqual(
    byPnlDesc(rows, (r) => r.p).map((r) => r.p),
    [5, 0, -2, null, undefined],
  );
});

test("stopReason drops the prefix that repeats the stopped badge", () => {
  assert.equal(stopReason("stopped: user requested stop"), "user requested stop");
  assert.equal(stopReason("stopped: max_buys (3) reached"), "max_buys (3) reached");
  assert.equal(stopReason("stopped: "), null);
  assert.equal(stopReason("sidecar unreachable"), null);
  assert.equal(stopReason(null), null);
  assert.ok(isUserStop("stopped: user requested stop-all (orphaned after restart)"));
  assert.ok(!isUserStop("stopped: no cooperative stop handler on this job (marked stopped)"));
});

test("agoLabel counts back from now", () => {
  const now = Date.UTC(2026, 10, 12, 12, 0, 0);
  assert.equal(agoLabel("2026-11-12T11:59:58Z", now), "just now");
  assert.equal(agoLabel("2026-11-12T11:40:00Z", now), "20m ago");
  assert.equal(agoLabel("2026-11-12T10:00:00", now), "2h ago"); // offset-less = UTC
  assert.equal(agoLabel("2026-11-09T12:00:00Z", now), "3d ago");
  assert.equal(agoLabel(null, now), "—");
});
