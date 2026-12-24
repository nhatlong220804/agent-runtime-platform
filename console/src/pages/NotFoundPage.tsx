import { Link } from "react-router-dom";

export function NotFoundPage() {
  return (
    <section aria-labelledby="not-found-heading" className="page">
      <div className="page-heading">
        <p className="eyebrow">Not found</p>
        <h1 id="not-found-heading">Page not found</h1>
        <p className="page-intro">
          This console only exposes runs, run detail and version diffs.
        </p>
        <p>
          <Link to="/runs">Go to runs</Link>
        </p>
      </div>
    </section>
  );
}
