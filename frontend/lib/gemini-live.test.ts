import assert from "node:assert/strict";
import test from "node:test";
import { EMPTY_TRANSCRIPT, liveWebsocketUrl, reduceTranscript, transcriptText } from "./gemini-live.ts";

test("interim is replaced instead of appended", () => {
  const first = reduceTranscript(EMPTY_TRANSCRIPT, { type: "interim", text: "Bệnh nhân đau" });
  const second = reduceTranscript(first, { type: "interim", text: "Bệnh nhân đau đầu" });

  assert.equal(transcriptText(second), "Bệnh nhân đau đầu");
});

test("final is committed once and delayed duplicate interim is ignored", () => {
  const partial = reduceTranscript(EMPTY_TRANSCRIPT, { type: "interim", text: "Tôi đau đầu" });
  const final = reduceTranscript(partial, { type: "final", text: "Tôi đau đầu." });
  const duplicateFinal = reduceTranscript(final, { type: "final", text: "Tôi đau đầu." });
  const delayedInterim = reduceTranscript(duplicateFinal, { type: "interim", text: "Tôi đau đầu." });

  assert.deepEqual(delayedInterim.committed, ["Tôi đau đầu."]);
  assert.equal(delayedInterim.interim, "");
  assert.equal(transcriptText(delayedInterim), "Tôi đau đầu.");
});

test("raw Live websocket uses access_token for ephemeral credentials", () => {
  const url = new URL(liveWebsocketUrl("wss://example.test/live", "auth_tokens/one-use"));

  assert.equal(url.searchParams.get("access_token"), "auth_tokens/one-use");
  assert.equal(url.searchParams.has("key"), false);
});
