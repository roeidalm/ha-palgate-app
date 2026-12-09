// Native Home Assistant feedback for the existing cover and button controls.
// No API requests, service interception, credentials or gate commands here.
export function showCommandResult(root, result) {
  if (!root || result?.confirmed !== true || typeof result.message !== "string") {
    return;
  }
  root.dispatchEvent(new CustomEvent("hass-notification", {
    bubbles: true,
    composed: true,
    detail: {
      id: `palgate-app-${result.entity_id}`,
      message: `✅ ${result.message}`,
      duration: 6000,
      dismissable: true,
    },
  }));
}

export function subscribeToCommandResults(connection, getRoot) {
  return connection.subscribeMessage(
    (result) => showCommandResult(getRoot(), result),
    { type: "palgate_app/subscribe_results" },
  );
}

if (typeof window !== "undefined" && window.hassConnection && !window.palgateAppFeedback) {
  window.palgateAppFeedback = window.hassConnection.then(({ conn }) =>
    subscribeToCommandResults(conn, () => document.querySelector("home-assistant")),
  ).catch(() => {
    // Keep the controls usable if frontend feedback is temporarily unavailable.
    // Service errors and the Activity audit continue to work independently.
    window.palgateAppFeedback = undefined;
    console.warn("PalGate feedback could not connect; refresh this page to retry.");
  });
}
