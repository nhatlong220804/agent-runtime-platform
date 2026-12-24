export function RunsPage() {
  return (
    <section aria-labelledby="runs-heading" className="page">
      <div className="page-heading">
        <p className="eyebrow">Runs</p>
        <h1 id="runs-heading">Run list</h1>
        <p className="page-intro">
          Browse agent runs by status, agent and trigger, then open a run to
          inspect its event timeline and tool calls.
        </p>
      </div>
    </section>
  );
}
