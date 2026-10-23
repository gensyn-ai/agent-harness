// Pins the typed confirm (#20/#71): "Stop all" stays blocked until STOPALL is typed —
// the same modal the MAINNET launch confirmation uses.
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { test } from "node:test";
import { transformSync } from "esbuild";
import { createElement } from "react";
import TestRenderer, { act } from "react-test-renderer";

// Node strips types from .ts but cannot load JSX: compile the .tsx with Vite's esbuild.
const src = readFileSync(new URL("./components/LaunchModals.tsx", import.meta.url), "utf8");
const out = new URL("../node_modules/.cache/LaunchModals.test-build.mjs", import.meta.url);
mkdirSync(new URL(".", out), { recursive: true });
writeFileSync(out, transformSync(src, { loader: "tsx", format: "esm", jsx: "automatic" }).code);
const { TypedConfirmModal } = await import(out.href);

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

test("Stop all confirm stays blocked until STOPALL is typed", async () => {
  let confirmed = 0;
  let r;
  await act(async () => {
    r = TestRenderer.create(
      createElement(TypedConfirmModal, {
        title: "Stop every agent",
        word: "STOPALL",
        confirmLabel: "Stop all",
        busy: false,
        onCancel: () => {},
        onConfirm: () => confirmed++,
        children: null,
      }),
    );
  });
  const confirmButton = () =>
    r.root.findAll((n) => n.type === "button" && n.children.includes("Stop all"))[0];
  const type = (value) =>
    act(async () => r.root.findByType("input").props.onChange({ target: { value } }));

  assert.equal(confirmButton().props.disabled, true);
  await type("stopall");
  assert.equal(confirmButton().props.disabled, true);
  await type("STOPALL");
  assert.equal(confirmButton().props.disabled, false);
  confirmButton().props.onClick();
  assert.equal(confirmed, 1);
});
