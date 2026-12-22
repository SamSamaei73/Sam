import { useCallback, useEffect, useState } from "react";
import { BridgeError, toBridgeError } from "../bridge/bridge";
import type { GrantInfo } from "../bridge/types";
import { EmptyState, Notice, SectionHeader } from "../components/primitives";
import { PermissionCard } from "../components/PermissionCard";
import { AccessOverview } from "../components/AccessOverview";
import { ApplicationsAccess } from "../components/ApplicationsAccess";
import { ComputerControl } from "../components/ComputerControl";
import { useSam } from "../state";
import { Loader } from "../components/Loader";

export function PermissionsView() {
  const { bridge, status, identity } = useSam();
  const [grants, setGrants] = useState<GrantInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setGrants((await bridge.permissions()).grants);
    } catch (failure) {
      setError((failure instanceof BridgeError ? failure : toBridgeError(failure)).message);
    }
  }, [bridge]);

  useEffect(() => {
    void load();
  }, [load]);

  const revoke = async (grantId: string) => {
    setBusy(true);
    setError(null);
    try {
      const result = await bridge.revokeGrant(grantId);
      if (result.status !== "ok") setError(result.message ?? "That couldn't be revoked.");
      await load();
    } catch (failure) {
      setError((failure instanceof BridgeError ? failure : toBridgeError(failure)).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page-narrow">
      <SectionHeader title="Access & Permissions" description="What Sam can reach, and what it is currently allowed to do for you." />
      <Notice live={false}>
        You can review and revoke permissions here, and choose which apps Sam may open. Sam's AI can't change any of
        this: every action is checked against these rules, and sending, deleting, payments and account changes always
        need your confirmation.
      </Notice>
      {error ? <Notice tone="danger">{error}</Notice> : null}
      <AccessOverview status={status} grants={grants ?? []} guest={identity?.guest.active === true} />
      <ComputerControl />
      <ApplicationsAccess />
      <h3 style={{ margin: "16px 0 10px" }}>Active permissions</h3>
      {grants === null && !error ? (
        <Loader />
      ) : null}
      {grants && grants.length === 0 ? (
        <EmptyState title="No active permissions" body="Sam isn't currently allowed to do anything on your behalf." />
      ) : null}
      {grants && grants.length > 0 ? (
        <div className="grid">
          {grants.map((grant) => (
            <PermissionCard key={grant.grant_id} grant={grant} busy={busy} onRevoke={(id) => void revoke(id)} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
