import { useEffect, useState } from "react";
import { api } from "./api";

interface AdminUser {
  id: number;
  email: string;
  roles: string[];
  permission_count: number;
  mfa_verified: boolean;
  recovery_codes_remaining: number;
}

interface Role {
  name: string;
  description: string;
  permissions: string[];
}

export function AdminPanel() {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [roles, setRoles] = useState<Role[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Record<number, string>>({});

  async function load() {
    try {
      const [people, catalogue] = await Promise.all([
        api<AdminUser[]>("/admin/users"),
        api<Role[]>("/admin/roles"),
      ]);
      setUsers(people);
      setRoles(catalogue);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not read the user list.");
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function assign(userId: number, role: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const updated = await api<AdminUser>(`/admin/users/${userId}/roles`, {
        method: "PUT",
        body: JSON.stringify({ roles: [role] }),
      });
      setUsers((current) =>
        current ? current.map((user) => (user.id === updated.id ? updated : user)) : current,
      );
      setNotice(`${updated.email} now holds ${updated.roles.join(", ")}.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The role change failed.");
    } finally {
      setBusy(false);
    }
  }

  async function resetMfa(user: AdminUser) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api<{ user_id: number; mfa_removed: boolean; note: string }>(
        `/admin/users/${user.id}/mfa/reset`,
        { method: "POST" },
      );
      setNotice(`${user.email}: ${result.note}`);
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The reset failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="admin-heading">
      <header className="panel-head">
        <div>
          <h2 id="admin-heading">Administration</h2>
          <p className="muted">
            Accounts, roles and a lost-factor reset. The administrator role holds every permission
            the system defines.
          </p>
        </div>
        {users && <span className="system-badge">{users.length} accounts</span>}
      </header>

      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      {notice && <div className="notice success">{notice}</div>}
      {!users && !error && <p className="muted">Reading accounts...</p>}

      {users && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Account</th>
                <th scope="col">Roles</th>
                <th scope="col">Permissions</th>
                <th scope="col">Second factor</th>
                <th scope="col">Assign role</th>
                <th scope="col">Recovery</th>
              </tr>
            </thead>
            <tbody>
              {users.map((user) => (
                <tr key={user.id}>
                  <td>{user.email}</td>
                  <td>{user.roles.join(", ")}</td>
                  <td>{user.permission_count}</td>
                  <td>
                    {user.mfa_verified
                      ? `on, ${user.recovery_codes_remaining} codes left`
                      : "password only"}
                  </td>
                  <td>
                    <label className="visually-hidden" htmlFor={`role-${user.id}`}>
                      Role for {user.email}
                    </label>
                    <select
                      id={`role-${user.id}`}
                      value={draft[user.id] ?? user.roles[0] ?? ""}
                      onChange={(event) =>
                        setDraft((current) => ({ ...current, [user.id]: event.target.value }))
                      }
                    >
                      {roles.map((role) => (
                        <option key={role.name} value={role.name}>
                          {role.name}
                        </option>
                      ))}
                    </select>
                    <button
                      className="button"
                      disabled={busy}
                      onClick={() => assign(user.id, draft[user.id] ?? user.roles[0] ?? "")}
                    >
                      Apply
                    </button>
                  </td>
                  <td>
                    <button
                      className="button danger"
                      disabled={busy || !user.mfa_verified}
                      onClick={() => resetMfa(user)}
                    >
                      Reset factor
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {roles.length > 0 && (
        <details className="stack">
          <summary>What each role can do</summary>
          <ul className="role-list">
            {roles.map((role) => (
              <li key={role.name}>
                <strong>{role.name}</strong> — {role.permissions.length} permissions
                <div className="muted">{role.permissions.join(", ")}</div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
