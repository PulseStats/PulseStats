/**
 * A page that only one role may open.
 *
 * Hiding a link is not access control and never was: the sidebar leaves out what a role may not use, but the
 * URL is still there to be typed, bookmarked or shared, and a page behind it would mount, fire its requests and
 * render its shell — editors, forms and all — before the API's 403 came back and replaced it with an error.
 * People read that shell as "I can see the server's settings", which is exactly the complaint.
 *
 * So the route itself carries the permission. Without it the page never mounts: the visitor is told plainly,
 * and offered the sign-in that comes back here, because the usual reason to lack a permission is being signed
 * out rather than being refused.
 *
 * This does not replace the API's own check — that is the one that matters, and it is enforced on every route
 * regardless of what the panel renders. This is about not showing somebody a page that was never theirs.
 */
import { Link, useLocation } from "react-router-dom";
import type { ReactNode } from "react";

import { useAuth } from "../auth/AuthContext";
import { loginHref } from "./Layout";
import { Spinner } from "./ui";

export default function RequirePermission({
  anyOf,
  children,
}: {
  /** Any one of these is enough: a page that serves two roles (the events log) names both. */
  anyOf: string[];
  children: ReactNode;
}) {
  const { canAny, loading, me, signedIn } = useAuth();
  const location = useLocation();

  // the first /me decides what this viewer may open: waiting beats flashing a page and taking it away
  if (loading && !me) return <Spinner />;
  if (canAny(...anyOf)) return <>{children}</>;

  return (
    <div className="state" role="alert">
      <strong>{signedIn ? "Not allowed" : "Sign in required"}</strong>
      <span>
        {signedIn
          ? `Your role (${me?.role}) cannot open this page.`
          : "This page is not part of what visitors can see."}
      </span>
      {!signedIn && (
        <Link className="button small" to={loginHref(location)}>
          Sign in
        </Link>
      )}
      <Link className="button ghost small" to="/">
        Back to the dashboard
      </Link>
    </div>
  );
}
