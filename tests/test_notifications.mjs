import assert from "node:assert/strict";
import { test } from "node:test";
import { showCommandResult, subscribeToCommandResults } from "../custom_components/palgate_app/static/notifications.mjs";

test("a confirmed command shows a short native toast without invoking any action", () => {
  const events = [];
  const root = { dispatchEvent: (event) => events.push(event) };
  showCommandResult(root, {
    confirmed: true, entity_id: "cover.test_gate", message: "פקודת הפתיחה אושרה בהצלחה",
  });
  assert.equal(events.length, 1);
  assert.equal(events[0].type, "hass-notification");
  assert.equal(events[0].detail.message, "✅ פקודת הפתיחה אושרה בהצלחה");
  assert.equal(events[0].detail.duration, 6000);
  assert.equal(events[0].bubbles, true);
  assert.equal(events[0].composed, true);
  assert.equal(events[0].detail.id, "palgate-app-cover.test_gate");
});

test("failures use the normal HA service error and never get a second toast", () => {
  const root = { dispatchEvent: () => assert.fail("Duplicate or false success toast") };
  for (const confirmed of [false, null, undefined, "true", 1]) {
    showCommandResult(root, { confirmed, message: "not confirmed" });
  }
  showCommandResult(root, { confirmed: true });
  showCommandResult(null, { confirmed: true, message: "success" });
});

test("the subscription uses the filtered backend channel and reconnect defaults", async () => {
  let handler;
  const unsubscribe = () => {};
  const events = [];
  const connection = {
    subscribeMessage: (callback, message) => {
      assert.deepEqual(message, { type: "palgate_app/subscribe_results" });
      handler = callback;
      return Promise.resolve(unsubscribe);
    },
  };
  assert.equal(await subscribeToCommandResults(connection, () => ({ dispatchEvent: (event) => events.push(event) })), unsubscribe);
  handler({ confirmed: true, entity_id: "button.test_gate", message: "אושרה" });
  assert.equal(events.length, 1);
});
