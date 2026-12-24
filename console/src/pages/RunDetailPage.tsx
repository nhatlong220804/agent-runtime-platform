import { Link, useParams } from "react-router-dom";

export function RunDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  return (
    <section aria-labelledby="run-detail-heading" className="page">
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to="/runs">Runs</Link>
        <span aria-hidden="true">/</span>
        <span>{runId}</span>
      </nav>
      <div className="page-heading">
        <p className="eyebrow">Run detail</p>
        <h1 id="run-detail-heading">Run {runId}</h1>
        <p className="page-intro">
          Run status, error class, ordered event timeline and linked tool calls
          appear here.
        </p>
      </div>
    </section>
  );
}
