import { useCallback, useEffect, useState } from "react";
import { BridgeError, toBridgeError } from "../bridge/bridge";
import type { ActivityItem } from "../bridge/types";
import { EmptyState, NeonButton, Notice, SectionHeader, StatusPill, type Tone } from "../components/primitives";
import { formatTime, humanize } from "../lib/format";
import { useSam } from "../state";
import { Loader } from "../components/Loader";

const RISK_TONES = new Set(["low", "medium", "high", "critical"]);

/**
 * Implementation records (each permission check, speech ticket, language
 * detection, pipeline step). Hidden by default so the page shows what Sam
 * DID ("Opened Downloads in Finder", "Sam request"); one click shows them.
 * Nothing is deleted: the raw records and the PermissionEngine audit remain.
 */
const DETAIL_LABELS = [
  /^Permission checked:/,
  /^Sam speech authorized$/,
  /^Language detected$/,
  /^Voice processed$/,
  /^Voice turn$/,
  /^Owner voice reached AgentCore$/,
  /^Answer grounded in Knowledge$/,
];

export function isDetail(item: ActivityItem): boolean {
  // Refusals and HIGH/CRITICAL checks always stay visible.
  if (/denied|failed|rejected|confirm/.test(item.outcome)) return false;
  if (item.risk === "high" || item.risk === "critical") return false;
  return DETAIL_LABELS.some((pattern) => pattern.test(item.label));
}

function outcomeTone(outcome: string): Tone {
  if (/denied|failed|rejected/.test(outcome)) return "danger";
  if (/confirm/.test(outcome)) return "warn";
  return "ok";
}

export function ActivityView() {
  const { bridge } = useSam();
  const [items, setItems] = useState<ActivityItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems((await bridge.activity()).items);
      setError(null);
    } catch (failure) {
      setError((failure instanceof BridgeError ? failure : toBridgeError(failure)).message);
    }
  }, [bridge]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="page-narrow">
      <SectionHeader
        title="Activity"
        description="What Sam did during this session."
        actions={
          <span className="row">
            <NeonButton variant="quiet" onClick={() => setDetails((value) => !value)}>
              {details ? "Hide details" : `Show details${items ? ` (${items.filter(isDetail).length})` : ""}`}
            </NeonButton>
            <NeonButton variant="quiet" onClick={() => void load()}>Refresh</NeonButton>
          </span>
        }
      />
      <Notice live={false}>
        Shows this session only. It records what kind of action happened and how it was decided — never message text,
        documents or credentials.
      </Notice>
      {error ? <Notice tone="danger">{error}</Notice> : null}
      {items === null && !error ? (
        <Loader />
      ) : null}
      {items && items.length === 0 ? (
        <EmptyState title="No activity yet" body="Actions Sam takes will be listed here as they happen." />
      ) : null}
      {items && items.length > 0 ? (
        <div className="glass panel">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Event</th>
                <th scope="col">Outcome</th>
                <th scope="col">Risk</th>
              </tr>
            </thead>
            <tbody>
              {items.filter((item) => details || !isDetail(item)).map((item, index) => (
                <tr key={`${item.timestamp}-${index}`}>
                  <td className="mono">{formatTime(item.timestamp)}</td>
                  <td>{item.label}</td>
                  <td>
                    <StatusPill tone={outcomeTone(item.outcome)} label={humanize(item.outcome)} />
                  </td>
                  <td>
                    {item.risk && RISK_TONES.has(item.risk) ? (
                      <StatusPill tone={item.risk as Tone} label={humanize(item.risk)} />
                    ) : (
                      <span className="faint">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
