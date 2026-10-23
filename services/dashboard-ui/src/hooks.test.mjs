// Pins the per-network books cache (#39, #19): switching back to a network paints its
// cached data instantly and never shows the other network's data while it loads.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import TestRenderer, { act } from "react-test-renderer";
import { useAsync } from "./hooks.ts";

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

test("books cache is keyed per network and revalidates in the background", async () => {
  const calls = [];
  const resolve = {};
  let books;
  function Panel({ net }) {
    books = useAsync(
      () => new Promise((r) => { calls.push(net); resolve[net] = r; }),
      [net],
      undefined,
      `test:books:${net}`,
    );
    return null;
  }
  const show = (net) => createElement(Panel, { net });

  let r;
  await act(async () => { r = TestRenderer.create(show("mainnet")); });
  await act(async () => resolve.mainnet("M1"));
  assert.equal(books.data, "M1");
  assert.equal(books.refreshing, false);

  // Cold testnet: spinner, never mainnet's data.
  await act(async () => r.update(show("testnet")));
  assert.equal(books.data, null);
  assert.equal(books.loading, true);
  await act(async () => resolve.testnet("T1"));
  assert.equal(books.data, "T1");

  // Back to mainnet: cached M1 at once, revalidating with a visible hint.
  await act(async () => r.update(show("mainnet")));
  assert.deepEqual([books.data, books.loading, books.refreshing], ["M1", false, true]);
  assert.deepEqual(calls, ["mainnet", "testnet", "mainnet"]);
  await act(async () => resolve.mainnet("M2"));
  assert.deepEqual([books.data, books.refreshing], ["M2", false]);

  // Refresh forces a refetch, keeping the cached rows on screen meanwhile.
  await act(async () => books.reload());
  assert.deepEqual([books.data, books.refreshing], ["M2", true]);
  assert.equal(calls.length, 4);
  await act(async () => resolve.mainnet("M3"));
  assert.equal(books.data, "M3");
});
