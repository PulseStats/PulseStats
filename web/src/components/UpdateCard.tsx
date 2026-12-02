/**
 * The Settings page's "Version" card: the version running, the latest release (GET /api/update) and, when it is
 * newer, an Update button (POST /api/update, a full administrator only). The daemon installs the release next to
 * the installation (pulsestats/updater.py: the database, the uploads and the game packs are not touched) and
 * restarts; the page then waits for /api/health to answer the new version and reloads.
 */
import { useState } from "react";

import { api } from "../api/client";
import type { Health, UpdateStatus } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, useToast } from "./ui";

export default function UpdateCard() {
  const [refresh, setRefresh] = useState(0);
  const { data, error, loading, reload } = useApi<UpdateStatus>(refresh ? `/api/update?refresh=1&n=${refresh}` : "/api/update");
  const [busy, setBusy] = useState<string | null>(null);
  const toast = useToast();

  async function install() {
    if (!data?.latest || !window.confirm(`Install PulseStats ${data.latest.version}? The daemon restarts: the game servers reconnect by themselves.`)) return;
    setBusy("Downloading and installing…");
    try {
      const result = await api.post<{ version: string; restarting: boolean }>("/api/update");
      if (!result.restarting) {
        setBusy(null);
        toast.success(`${result.version} installed`, "Restart PulseStats to run it.");
        return;
      }
      setBusy("Restarting…");
      for (let i = 0; i < 90; i++) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        try {
          const health = await api.get<Health>("/api/health");
          if (health.version === result.version) {
            window.location.reload();
            return;
          }
        } catch {
          // the daemon is still restarting
        }
      }
      setBusy(null);
      toast.failure("PulseStats did not come back with the new version", "Check that a service manager (Docker, systemd) restarts it, and its logs.");
    } catch (caught) {
      setBusy(null);
      toast.failure("The update failed", caught);
    }
  }

  return (
    <Card
      title="Version"
      action={
        <button className="button ghost" type="button" disabled={loading || !!busy} onClick={() => setRefresh((n) => n + 1)}>
          Check for updates
        </button>
      }
    >
      {error ? (
        <ErrorBox error={error} onRetry={reload} />
      ) : loading && !data ? (
        <Spinner />
      ) : data ? (
        <div className="stack">
          <p>
            Running <code>v{data.current}</code>
            {data.latest && (
              <>
                {" · latest release "}
                <a href={data.latest.url} target="_blank" rel="noreferrer">
                  <code>{data.latest.tag}</code>
                </a>{" "}
                {data.update_available ? <Badge tone="warn">update available</Badge> : <Badge tone="online">up to date</Badge>}
              </>
            )}
          </p>
          {data.error && <p className="muted">{data.error}</p>}
          {data.update_available && (
            <Can permission="*" fallback={<p className="muted">An administrator can install it from here.</p>}>
              {data.can_install ? (
                <div className="toolbar">
                  <button className="button" type="button" disabled={!!busy} onClick={install}>
                    {busy ?? `Update to ${data.latest?.version}`}
                  </button>
                  <span className="muted">
                    Your database, uploaded pictures and game packs are kept. Update the plugins on the game servers too.
                  </span>
                </div>
              ) : (
                <p className="muted">This release has no installable archive: update by hand (see the docs, Updating).</p>
              )}
            </Can>
          )}
        </div>
      ) : null}
    </Card>
  );
}
