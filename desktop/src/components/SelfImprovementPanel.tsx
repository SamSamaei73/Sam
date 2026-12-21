import { useEffect, useState } from "react";
import type { ImprovementResponse, SamCapability } from "../bridge/types";
import { StatusPill, type Tone } from "./primitives";
import { useSam } from "../state";

/** Read-only view of Sam's Capability Catalog, improvement proposals and
 * Engineering Lessons: separate from personal Memory on purpose. */

const STATE: Record<SamCapability["state"], { label: string; tone: Tone }> = {
  available: { label: "Available", tone: "ok" },
  partial: { label: "Partial", tone: "info" },
  needs_configuration: { label: "Needs setup", tone: "warn" },
  unavailable: { label: "Not yet", tone: "muted" },
};

const STEP: Record<string, string> = {
  observed: "Observed",
  proposed: "Proposed",
  investigating: "Investigating",
  implementing: "Implementing (dev branch)",
  testing: "Testing",
  security_regression: "Security regression",
  building: "Building",
  verifying: "Verifying",
  checkpointed: "Checkpointed",
  rejected: "Rejected",
  needs_security_review: "Waiting for your security review",
};

export function SelfImprovementPanel() {
  const { bridge } = useSam();
  const [data, setData] = useState<ImprovementResponse | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    bridge
      .improvement()
      .then((result) => live && setData(result))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [bridge]);

  return (
    <section className="glass panel" aria-labelledby="improve-h">
      <h3 id="improve-h">Sam's capabilities and self-improvement</h3>
      {failed ? <p className="muted">Couldn't load Sam's capability catalog.</p> : null}
      {data === null && !failed ? <p className="faint">Checking…</p> : null}
      {data ? (
        <>
          <ul className="capability-list" aria-label="Capability catalog">
            {data.capabilities.map((c) => (
              <li key={c.key}>
                <strong>{c.name}</strong> <StatusPill tone={STATE[c.state].tone} label={STATE[c.state].label} />
                <span className="muted">{c.detail}</span>
              </li>
            ))}
          </ul>
          <h4>Improvement proposals</h4>
          {data.proposals.length === 0 ? (
            <p className="faint">None yet. Ask “Sam, improve …” to open one.</p>
          ) : (
            <ul className="capability-list" aria-label="Improvement proposals">
              {data.proposals.map((p) => (
                <li key={p.proposal_id}>
                  <span>{p.title}</span> <StatusPill tone="info" label={STEP[p.status] ?? p.status} />
                  {p.security_critical ? <StatusPill tone="warn" label="Security-critical" /> : null}
                </li>
              ))}
            </ul>
          )}
          <p className="faint">
            Every change runs: investigate, implement on a development branch, test, security regression, build, verify,
            checkpoint. Security-critical code always waits for your review.
          </p>
          <h4>Engineering lessons</h4>
          <ul className="capability-list" aria-label="Engineering lessons">
            {data.lessons.map((l) => (
              <li key={l.lesson_id}>
                <span>
                  {l.issue} <span className="muted">Fix: {l.fix}</span>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}
