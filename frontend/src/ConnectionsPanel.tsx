import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  ApiError,
  apiValidated,
  type ConnectionHealth,
  type FundingCapability,
  type Venue,
  type VenueConnection,
} from "./api";
import { connectionHealthSchema, fundingCapabilitySchema, venueConnectionSchema } from "./schemas";
import { v } from "./validate";

const PERMISSIONS = ["READ_ONLY", "READ_TRADE", "LIVE_TRADING"] as const;
type Permission = (typeof PERMISSIONS)[number];

const permissionCopy: Record<Permission, string> = {
  READ_ONLY: "Read balances and history only. No orders.",
  READ_TRADE: "Read, plus orders on demo/testnet accounts.",
  LIVE_TRADING: "Read, plus orders on a live account. Needs confirmation.",
};

const healthCopy: Record<string, string> = {
  healthy: "provider call succeeded recently",
  stale: "no recent provider call",
  auth_expired: "provider rejected the keys",
  rate_limited: "provider is throttling this key",
  unreachable: "provider could not be reached",
  unverified: "stored, never validated",
  revoked: "keys revoked",
  rejected: "provider rejected the request",
};

function healthClass(health: string) {
  if (health === "healthy") return "tested";
  if (health === "unverified" || health === "stale") return "data_required";
  return "blocked";
}

function statusClass(status: string) {
  if (status === "connected") return "tested";
  if (status === "error") return "blocked";
  if (status === "revoked") return "not_implemented";
  return "data_required";
}

export function ConnectionsPanel({ venues }: { venues: Venue[] | null }) {
  const [connections, setConnections] = useState<VenueConnection[]>([]);
  const [health, setHealth] = useState<Record<number, ConnectionHealth>>({});
  const [funding, setFunding] = useState<Record<string, FundingCapability>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [rotating, setRotating] = useState<number | null>(null);
  const [rotationFields, setRotationFields] = useState<Record<string, string>>({});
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
      return;
    }
    // Health and funding are separate answers on purpose: a stored connection is not a working one, and a
    // trading permission is not a funding permission. Failing to read either must not blank the list.
    try {
      const payload = await apiValidated(
        "/connections/health",
        v.object({
          connections: v.array(connectionHealthSchema),
          summary: v.record(v.number()),
          total: v.integer(),
        }),
      );
      setHealth(Object.fromEntries(payload.connections.map((item) => [item.id, item])));
    } catch {
      setHealth({});
    }
    try {
      const payload = await apiValidated(
        "/funding",
        v.object({ providers: v.array(fundingCapabilitySchema), permissions: v.array(v.string()) }),
      );
      setFunding(Object.fromEntries(payload.providers.map((item) => [item.provider_id, item])));
    } catch {
      setFunding({});
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function reconcile(id: number) {
    setBusy(id);
    setError(null);
    setNotice(null);
    try {
      const summary = await apiValidated(
        `/connections/${id}/reconcile`,
        v.object({
          checked: v.number(),
          updated: v.number(),
          duplicates: v.number(),
          stale: v.number(),
          missing: v.number(),
          unsupported: v.number(),
        }),
      );
      setNotice(
        `Reconciled ${summary.checked} order(s): ${summary.updated} updated, ${summary.missing} missing at the ` +
          `venue, ${summary.stale} still open, ${summary.unsupported} unsupported.`,
      );
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Reconciliation failed.");
    } finally {
      setBusy(null);
    }
  }

  async function rotate(event: React.FormEvent, connection: VenueConnection) {
    event.preventDefault();
    setBusy(connection.id);
    setError(null);
    setNotice(null);
    try {
      await api(`/connections/${connection.id}/credentials`, {
        method: "POST",
        body: JSON.stringify({ credentials: rotationFields }),
      });
      setNotice(`New keys stored for ${connection.account_name}. Test the connection to verify them.`);
      setRotating(null);
      setRotationFields({});
      await load();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Rotation failed.");
    } finally {
      setBusy(null);
    }
  }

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
      {notice && <p className="venue-footnote">{notice}</p>}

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
              {health[connection.id] && (
                <p className="venue-footnote">
                  <span className={`provider-status ${healthClass(health[connection.id].health)}`}>
                    {health[connection.id].health}
                  </span>{" "}
                  {healthCopy[health[connection.id].health] ?? health[connection.id].detail}
                </p>
              )}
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
                <div>
                  <dt>Funding</dt>
                  <dd>
                    {(() => {
                      const capability = funding[connection.provider_id];
                      if (!capability) return "unknown";
                      if (capability.api_supported) return "available through this API";
                      return (
                        <a href={capability.handoff_url} target="_blank" rel="noreferrer noopener">
                          not available here: use the provider's page
                        </a>
                      );
                    })()}
                  </dd>
                </div>
              </dl>
              {funding[connection.provider_id] && !funding[connection.provider_id].api_supported && (
                <p className="venue-footnote">{funding[connection.provider_id].reason}</p>
              )}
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
                  onClick={() => void reconcile(connection.id)}
                >
                  Reconcile orders
                </button>
                <button
                  type="button"
                  className="button subtle"
                  disabled={busy === connection.id || connection.connection_status === "revoked"}
                  onClick={() => {
                    setRotating(rotating === connection.id ? null : connection.id);
                    setRotationFields({});
                  }}
                >
                  Rotate keys
                </button>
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
              {rotating === connection.id && (
                <form className="connection-form" onSubmit={(event) => void rotate(event, connection)}>
                  <h4>Replace the stored keys</h4>
                  <p className="venue-footnote">
                    Rotation keeps the permission mode and account identity. The new keys are not used until
                    the connection is tested.
                  </p>
                  {(connection.credential_fields ?? []).map((name) => (
                    <label key={name}>
                      {name}
                      <input
                        type="password"
                        autoComplete="off"
                        value={rotationFields[name.toLowerCase()] ?? ""}
                        onChange={(event) =>
                          setRotationFields((current) => ({
                            ...current,
                            [name.toLowerCase()]: event.target.value,
                          }))
                        }
                        required
                      />
                    </label>
                  ))}
                  <button type="submit" className="button" disabled={busy === connection.id}>
                    Store new keys
                  </button>
                </form>
              )}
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
