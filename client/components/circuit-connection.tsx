export function CircuitConnection() {
  return (
    <div className="circuit-connection" aria-hidden="true">
      {[0, 1, 2].map(path => (
        <div className="circuit-path" key={path}>
          <span className="circuit-pad circuit-pad-start" />
          <span className="circuit-trace circuit-trace-start" />
          <span className="circuit-trace circuit-trace-turn" />
          <span className="circuit-trace circuit-trace-end" />
          <span className="circuit-pad circuit-pad-end" />
        </div>
      ))}
    </div>
  );
}
