import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, apiValidated, type Venue, type VenueConnection } from "./api";
import { venueConnectionSchema } from "./schemas";
import { v } from "./validate";

const PERMISSIONS = ["READ_ONLY", "READ_TRADE", "LIVE_TRADING"] as const;
type Permission = (typeof PERMISSIONS)[number];

const permissionCopy: Record<Permission, string> = {
  READ_ONLY: "Read balances and history only. No orders.",
  READ_TRADE: "Read, plus orders on demo/testnet accounts.",
  LIVE_TRADING: "Read, plus orders on a live account. Needs confirmation.",
};

function statusClass(status: string) {
  if (status === "connected") return "tested";
  if (status === "error") return "blocked";
  if (status === "revoked") return "not_implemented";
  return "data_required";
}

export function ConnectionsPanel({ venues }: { venues: Venue[] | null }) {
  const [connections, setConnections] = useState<VenueConnection[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | "new" | null>(null);

  const [providerId, setProviderId] = useState("binance");
  const [accountName, setAccountName] = useState("");
  const [environment, setEnvironment] = useState<"demo" | "live">("demo");
  const [permission, setPermission] = useState<Permission>("READ_ONLY");
  const [confirmLive, setConfirmLive] = useState(false);
  const [fields, setFields] = useState<Record<string, string>>({});

  const connectable = useMemo(
    () => (venues ?? []).filter((venue) => venue.environments.some((env) => env.order_ready)),
    [venues],
  );
  const selected = connectable.find((venue) => venue.id === providerId);
  const credentialNames = useMemo(() => {
    const env = selected?.environments.find((item) => item.mode === environment);
    return env?.credentials ?? [];
  }, [selected, environment]);

  const load = useCallback(async () => {
    try {
      setConnections(await apiValidated("/connections", v.array(venueConnectionSchema)));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Could not load connections.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(id: number, path: string, init?: RequestInit) {
    setBusy(id);
    setError(null);
    try {
      await api(`/connections/${id}${path}`, init);
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Request failed.");
    } finally {
      setBusy(null);
    }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy("new");
    setError(null);
    try {
      await apiValidated("/connections", venueConnectionSchema, {
        method: "POST",
        body: JSON.stringify({
          provider_id: providerId,
          account_name: accountName,
          environment,
          permission_mode: permission,
          confirm_live: confirmLive,
          credentials: fields,
        }),
      });
      setAccountName("");
      setFields({});
      setConfirmLive(false);
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Could not connect the account.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="panel connections-panel" id="connections">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">ACCOUNTS</div>
          <h2>Your connections</h2>
          <p>
            Credentials are encrypted before they are stored and are never returned to the browser. A
            connection is only “connected” after the provider itself accepted the keys.
          </p>
        </div>
        <button type="button" className="button subtle" onClick={() => void load()}>
          Refresh
        </button>
      </div>

      {error && <p className="form-error">{error}</p>}

      {connections.length === 0 ? (
        <div className="empty-state">
          <strong>No accounts connected</strong>
          <span>Use the form below. Only providers with a shipped adapter can be verified.</span>
        </div>
      ) : (
        <div className="connection-list">
          {connections.map((connection) => (
            <article key={connection.id} className="connection-card">
              <header>
                <div>
                  <strong>{connection.account_name}</strong>
                  <small>
                    {connection.provider_id} · {connection.environment}
                    {connection.account_label ? ` · ${connection.account_label}` : ""}
                  </small>
                </div>
                <span className={`provider-status ${statusClass(connection.connection_status)}`}>
                  {connection.connection_status}
                </span>
              </header>
              <dl>
                <div>
                  <dt>Permission</dt>
                  <dd>{connection.permission_mode}</dd>
                </div>
                <div>
                  <dt>Orders</dt>
                  <dd>{connection.orders_allowed ? "allowed" : "not allowed"}</dd>
                </div>
                <div>
                  <dt>Last sync</dt>
                  <dd>{connection.last_sync_at ? new Date(connection.last_sync_at).toLocaleString() : "never"}</dd>
                </div>
              </dl>
              {connection.last_error && <p className="connection-error">{connection.last_error}</p>}
              <div className="connection-actions">
                <select
                  value={connection.permission_mode}
                  onChange={(event) => {
                    const next = event.target.value as Permission;
                    const confirm = next === "LIVE_TRADING" &&
                      window.confirm("Allow live orders on this account? You can revoke at any time.");
                    void act(connection.id, "", {
                      method: "PATCH",
                      body: JSON.stringify({ permission_mode: next, confirm_live: confirm }),
                    });
                  }}
                  disabled={busy === connection.id || connection.connection_status === "revoked"}
                >
                  {PERMISSIONS.map((mode) => (
                    <option key={mode} value={mode}>
                      {mode}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy === connection.id || connection.connection_status === "revoked"}
                  onClick={() => void act(connection.id, "/validate", { method: "POST" })}
                >
                  Test connection
                </button>
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy === connection.id || connection.connection_status === "revoked"}
                  onClick={() => void act(connection.id, "/revoke", { method: "POST" })}
                >
                  Revoke keys
                </button>
                <button
                  type="button"
                  className="button danger"
                  disabled={busy === connection.id}
                  onClick={() => void act(connection.id, "", { method: "DELETE" })}
                >
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      <form className="connection-form" onSubmit={submit}>
        <h3>Connect an account</h3>
        <label>
          Provider
          <select value={providerId} onChange={(event) => setProviderId(event.target.value)}>
            {connectable.map((venue) => (
              <option key={venue.id} value={venue.id}>
                {venue.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Account name
          <input
            value={accountName}
            onChange={(event) => setAccountName(event.target.value)}
            placeholder="My demo account"
            required
          />
        </label>
        <label>
          Environment
          <select
            value={environment}
            onChange={(event) => setEnvironment(event.target.value as "demo" | "live")}
          >
            <option value="demo">demo / testnet / practice</option>
            <option value="live">live</option>
          </select>
        </label>
        <label>
          Permission
          <select value={permission} onChange={(event) => setPermission(event.target.value as Permission)}>
            {PERMISSIONS.map((mode) => (
              <option key={mode} value={mode}>
                {mode}
              </option>
            ))}
          </select>
          <small>{permissionCopy[permission]}</small>
        </label>
        {permission === "LIVE_TRADING" && (
          <label className="checkbox">
            <input
              type="checkbox"
              checked={confirmLive}
              onChange={(event) => setConfirmLive(event.target.checked)}
            />
            I authorize live trading on this account
          </label>
        )}
        {credentialNames.map((name) => (
          <label key={name}>
            {name}
            <input
              type="password"
              autoComplete="off"
              value={fields[name.toLowerCase()] ?? ""}
              onChange={(event) =>
                setFields((current) => ({ ...current, [name.toLowerCase()]: event.target.value }))
              }
              placeholder={name.toLowerCase()}
              required
            />
          </label>
        ))}
        <button type="submit" className="button" disabled={busy === "new" || !accountName}>
          {busy === "new" ? "Validating with provider..." : "Connect and validate"}
        </button>
        <p className="venue-footnote">
          Withdrawal permissions are never requested. Revoke wipes the stored keys immediately.
        </p>
      </form>
    </section>
  );
}
