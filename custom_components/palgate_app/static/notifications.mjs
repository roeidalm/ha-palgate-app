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

export function initializeFeedback(hostWindow, hostDocument) {
  if (!hostWindow?.hassConnection || hostWindow.palgateAppFeedback) {
    return hostWindow?.palgateAppFeedback;
  }
  hostWindow.palgateAppFeedback = hostWindow.hassConnection.then(({ conn }) =>
    subscribeToCommandResults(conn, () => hostDocument.querySelector("home-assistant")),
  ).catch(() => {
    // Keep the controls usable if frontend feedback is temporarily unavailable.
    // Service errors and the Activity audit continue to work independently.
    hostWindow.palgateAppFeedback = undefined;
    console.warn("PalGate feedback could not connect; refresh this page to retry.");
  });
  return hostWindow.palgateAppFeedback;
}

initializeFeedback(globalThis.window, globalThis.document);
