/**
 * "Sign in", wherever it is offered: a button that opens the sign-in dialog over the page (SignInDialog.tsx,
 * mounted once by the layout), or - outside the layout, where there is no dialog to open - a link to
 * `/login?next=<here>`, which comes back here with the dialog open.
 */
import { createContext, useContext, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

const SignInContext = createContext<(() => void) | null>(null);

/** The layout's way of opening its dialog, for every SignInButton under it. */
export const SignInProvider = SignInContext.Provider;

export function SignInButton({
  className = "button small",
  children = "Sign in",
  ...rest
}: {
  className?: string;
  children?: ReactNode;
  "data-tip"?: string;
}) {
  const open = useContext(SignInContext);
  const location = useLocation();
  if (open) {
    return (
      <button type="button" className={className} onClick={open} {...rest}>
        {children}
      </button>
    );
  }
  const here = `${location.pathname}${location.search}`;
  return (
    <Link className={className} to={here === "/" ? "/login" : `/login?next=${encodeURIComponent(here)}`} {...rest}>
      {children}
    </Link>
  );
}
