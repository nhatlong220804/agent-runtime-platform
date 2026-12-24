/*
 * Runtime configuration for the static console bundle.
 * Replace this file (or serve a generated one) at deploy time.
 * Never bake API tokens into the build; this committed default carries no secret.
 */
window.__CONSOLE_CONFIG__ = {
  apiBaseUrl: "http://localhost:8000",
  apiToken: "",
};
