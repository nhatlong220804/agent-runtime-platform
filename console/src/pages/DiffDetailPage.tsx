import { Link, useParams } from "react-router-dom";

export function DiffDetailPage() {
  const { diffId } = useParams<{ diffId: string }>();
  return (
    <section aria-labelledby="diff-detail-heading" className="page">
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to="/diffs">Diffs</Link>
        <span aria-hidden="true">/</span>
        <span>{diffId}</span>
      </nav>
      <div className="page-heading">
        <p className="eyebrow">Diff detail</p>
        <h1 id="diff-detail-heading">Diff {diffId}</h1>
        <p className="page-intro">
          Provenance, summary, regression list, exclusions and per-case
          explanations appear here.
        </p>
      </div>
    </section>
  );
}
