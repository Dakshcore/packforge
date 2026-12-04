"use client";
// Page frame for the API-backed screens: navigation plus account controls.
// With Clerk configured these are the organization switcher and user menu;
// without it, the dev identity form that matches the API's dev-header mode.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { OrganizationSwitcher, UserButton, useAuth } from "@clerk/nextjs";
import { CLERK_ENABLED, getIdentity, setIdentity, type Identity } from "../lib/api";

const NAV = [["/projects", "Projects"], ["/factories", "Factories"], ["/billing", "Billing"]] as const;

// The API scopes everything to the active organization, so switching it reloads the data.
function ClerkControls() {
  const { isLoaded, orgId } = useAuth();
  const [seen, setSeen] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    if (!isLoaded) return;
    if (seen !== undefined && seen !== (orgId ?? null)) window.location.assign("/projects");
    setSeen(orgId ?? null);
  }, [isLoaded, orgId, seen]);
  return (
    <div className="shell-id">
      <OrganizationSwitcher />
      <UserButton />
    </div>
  );
}

export function Shell({ title, sub, children }: { title: string; sub?: ReactNode; children: ReactNode }) {
  const path = usePathname();
  const [id, setId] = useState<Identity | null>(null);
  useEffect(() => { if (!CLERK_ENABLED) setId(getIdentity()); }, []);
  const save = (patch: Partial<Identity>) => { if (id) setId({ ...id, ...patch }); };
  const apply = () => { if (id) { setIdentity(id); window.location.reload(); } };
  return (
    <div className="shell">
      <nav className="shell-bar" aria-label="Main">
        <Link href="/" className="brand">PackForge</Link>
        {NAV.map(([href, label]) => <Link key={href} href={href} className={path.startsWith(href) ? "on" : ""}>{label}</Link>)}
        {CLERK_ENABLED && <ClerkControls />}
        {id && (
          <form className="shell-id" onSubmit={e => { e.preventDefault(); apply(); }} title="Development identity. Set the Clerk keys to use real sign-in.">
            <span>Dev identity</span>
            <input aria-label="User id" value={id.userId} onChange={e => save({ userId: e.target.value })} />
            <input aria-label="Org id" value={id.orgId} onChange={e => save({ orgId: e.target.value })} />
            <select aria-label="Role" value={id.role} onChange={e => save({ role: e.target.value as Identity["role"] })}>
              <option>Owner</option><option>Editor</option><option>Viewer</option>
            </select>
            <button className="btn" type="submit">Switch</button>
          </form>
        )}
      </nav>
      <main className="shell-main">
        <h1>{title}</h1>
        <p className="sub">{sub ?? " "}</p>
        {children}
      </main>
    </div>
  );
}

export function Err({ children }: { children: ReactNode }) {
  return children ? <p className="err" role="alert">{children}</p> : null;
}
export function Badge({ tone, children }: { tone?: "ok" | "warn" | "bad"; children: ReactNode }) {
  return <span className={"badge " + (tone ?? "")}>{children}</span>;
}
