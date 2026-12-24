import { NavLink, Outlet } from "react-router-dom";

interface LayoutProps {
  apiBaseUrl: string;
}

export function Layout({ apiBaseUrl }: LayoutProps) {
  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            AP
          </span>
          <span className="brand-name">Agent Platform Console</span>
        </div>
        <nav aria-label="Primary" className="primary-nav">
          <NavLink
            to="/runs"
            className={({ isActive }) =>
              isActive ? "nav-link nav-link-active" : "nav-link"
            }
          >
            Runs
          </NavLink>
          <NavLink
            to="/diffs"
            className={({ isActive }) =>
              isActive ? "nav-link nav-link-active" : "nav-link"
            }
          >
            Diffs
          </NavLink>
          <NavLink
            to="/agent"
            className={({ isActive }) =>
              isActive ? "nav-link nav-link-active" : "nav-link"
            }
          >
            Agent
          </NavLink>
        </nav>
      </header>
      <main id="main-content" className="app-main" tabIndex={-1}>
        <Outlet />
      </main>
      <footer className="app-footer">
        <span>Console · agent demo writes runs via the API</span>
        <span className="footer-api" title="Runtime API base URL">
          API: {apiBaseUrl}
        </span>
      </footer>
    </div>
  );
}
