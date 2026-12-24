import { useMemo } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { ApiContext } from "./api/ApiContext";
import { ApiClient } from "./api/client";
import { Layout } from "./components/Layout";
import { AgentPage } from "./pages/AgentPage";
import { DiffDetailPage } from "./pages/DiffDetailPage";
import { DiffsPage } from "./pages/DiffsPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { RunsPage } from "./pages/RunsPage";
import {
  RuntimeConfigError,
  readWindowRuntimeConfig,
  type RuntimeConfig,
} from "./config/runtimeConfig";

function ConfigErrorScreen({ message }: { message: string }) {
  return (
    <main id="main-content" className="config-error" role="alert">
      <h1>Console configuration error</h1>
      <p>{message}</p>
      <p>
        Provide a runtime <code>/config.js</code> that sets{" "}
        <code>window.__CONSOLE_CONFIG__</code> with an <code>apiBaseUrl</code>.
      </p>
    </main>
  );
}

export function App() {
  const configResult = useMemo<
    { config: RuntimeConfig; error: null } | { config: null; error: string }
  >(() => {
    try {
      return { config: readWindowRuntimeConfig(), error: null };
    } catch (error) {
      const message =
        error instanceof RuntimeConfigError
          ? error.message
          : "Runtime configuration could not be loaded.";
      return { config: null, error: message };
    }
  }, []);

  const client = useMemo(
    () =>
      configResult.config ? new ApiClient(configResult.config) : null,
    [configResult.config]
  );

  if (configResult.config === null || client === null) {
    return <ConfigErrorScreen message={configResult.error ?? "Missing config."} />;
  }

  return (
    <ApiContext.Provider value={client}>
      <BrowserRouter>
        <Routes>
          <Route
            element={<Layout apiBaseUrl={configResult.config.apiBaseUrl} />}
          >
            <Route index element={<Navigate to="/runs" replace />} />
            <Route path="/agent" element={<AgentPage />} />
            <Route path="/runs" element={<RunsPage />} />
            <Route path="/runs/:runId" element={<RunDetailPage />} />
            <Route path="/diffs" element={<DiffsPage />} />
            <Route path="/diffs/:diffId" element={<DiffDetailPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </ApiContext.Provider>
  );
}
