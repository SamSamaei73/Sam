import type { GrantInfo, StatusResponse } from "../bridge/types";
import { StatusPill, type Tone } from "./primitives";

/**
 * A read-only summary of what Sam can reach, derived from TRUSTED backend
 * state (status + Permission Engine grants). It displays; it never grants.
 * Changing access happens through the owner's own controls (revoke below,
 * Settings, the Library), and the Permission Engine re-checks every action.
 */
export type AccessState = "not_configured" | "allowed" | "confirm_required" | "denied";

const LABEL: Record<AccessState, [string, Tone]> = {
  not_configured: ["Not configured", "muted"],
  allowed: ["Allowed", "ok"],
  confirm_required: ["Confirm required", "warn"],
  denied: ["Denied", "danger"],
};

export interface AccessRow {
  key: string;
  name: string;
  state: AccessState;
  detail: string;
}

function fromGrants(grants: GrantInfo[], resource: string): AccessState {
  const active = grants.filter((g) => g.resource === resource && g.status === "active");
  if (active.length === 0) return "not_configured";
  return active.some((g) => g.requires_confirmation) ? "confirm_required" : "allowed";
}

const ready = (capability: string | undefined) => capability === "available" || capability === "configured";

export function accessRows(status: StatusResponse | null, grants: GrantInfo[], guest: boolean): AccessRow[] {
  const knowledge = grants.some((g) => g.resource === "knowledge" && g.action === "read" && g.status === "active");
  const rows: AccessRow[] = [
    {
      key: "microphone",
      name: "Microphone",
      state: ready(status?.voice_input) ? "allowed" : "not_configured",
      detail: "Heard only while Sam is listening. Audio is transcribed on this Mac.",
    },
    {
      key: "knowledge",
      name: "Knowledge Library",
      state: knowledge ? "allowed" : "not_configured",
      detail: "Reads only documents you added. Removing or replacing one always asks you first.",
    },
    {
      key: "folders",
      name: "Selected folders",
      state: "not_configured",
      detail: "Sam has no access to your files or disk. Add documents through the Library.",
    },
    (() => {
      // COMPUTER grants exist only while the owner has "Let Sam control
      // allowed apps" on (scoped per allowed app); typing always asks.
      const computer = fromGrants(grants, "computer");
      return {
        key: "computer",
        name: "Computer control",
        state: computer === "not_configured" ? "not_configured" : "confirm_required",
        detail:
          computer === "not_configured"
            ? "Off (Private). Choose Balanced or Power User under Applications below."
            : "On, only inside apps you allowed. Typing and destructive actions always ask first.",
      } satisfies AccessRow;
    })(),
    { key: "github", name: "GitHub", state: "not_configured", detail: "No GitHub connection." },
    { key: "browser", name: "Browser", state: "not_configured", detail: "Sam doesn't browse the web for you." },
    { key: "calendar", name: "Calendar", state: "not_configured", detail: "No calendar connection." },
    { key: "email", name: "Email", state: "not_configured", detail: "Sam can't read or send email." },
    {
      key: "career",
      name: "Career actions",
      state: fromGrants(grants, "career") === "not_configured" ? "not_configured" : "confirm_required",
      detail: "Drafting is allowed; submitting or sending always needs your confirmation.",
    },
  ];
  // Guest Mode: nothing personal is reachable, whatever the owner's grants.
  return guest ? rows.map((row) => ({ ...row, state: row.state === "not_configured" ? row.state : "denied" })) : rows;
}

export function AccessOverview({ status, grants, guest }: { status: StatusResponse | null; grants: GrantInfo[]; guest: boolean }) {
  return (
    <section className="glass panel" aria-labelledby="access-h">
      <h3 id="access-h">Access</h3>
      <p className="faint">
        A summary from Sam's Permission Engine. Voice recognition identifies you; it never grants access by itself.
      </p>
      <div className="grid">
        {accessRows(status, grants, guest).map((row) => {
          const [label, tone] = LABEL[row.state];
          return (
            <div className="card-row" key={row.key} aria-label={`${row.name}: ${label}`}>
              <span>
                <strong>{row.name}</strong>
                <br />
                <span className="faint">{row.detail}</span>
              </span>
              <StatusPill tone={tone} label={label} />
            </div>
          );
        })}
      </div>
    </section>
  );
}
