/**
 * The footer of every page: what this site is, what is running it, and where that code came from.
 *
 * It exists for two unglamorous reasons. A site with no footer ends in whatever the last card happened to be,
 * so the page never reads as finished; and an operator looking at a panel has no way to tell which daemon they
 * are talking to, which is the first question any bug report asks. `GET /api/health` answers both and is
 * public, so the footer is the same for a visitor as for an administrator.
 *
 * It never blocks and never complains: a daemon that is restarting (or a build served without one) simply
 * shows the site's name and the repository link, because a footer that renders an error is worse than a footer
 * that renders less. The version is a `<code>` on purpose — it is a string to paste into an issue.
 */
import { useApi } from "../hooks/useApi";
import { useSite } from "../site/SiteContext";
import type { Health } from "../api/types";
import { IconGithub } from "./icons";

/** Where this build's source lives, when the daemon has not said. Kept in step with `pulsestats/__init__.py`. */
const FALLBACK_REPOSITORY = "https://github.com/Dolly132/PulseStats-Dev";

export default function Footer() {
  const { site } = useSite();
  const health = useApi<Health>("/api/health");
  const version = health.data?.version ?? null;
  const repository = health.data?.repository || FALLBACK_REPOSITORY;
  const year = new Date().getFullYear();

  return (
    <footer className="site-foot">
      <div className="site-foot-inner">
        <div className="site-foot-brand">
          <strong>{site.title || "PulseStats"}</strong>
          <span className="muted">
            Real-time player statistics for Source engine servers. © {year}
          </span>
        </div>

        <nav className="site-foot-links" aria-label="About PulseStats">
          <span className="site-foot-version">
            {version ? (
              <>
                <span className="muted">PulseStats</span> <code>v{version}</code>
              </>
            ) : (
              <span className="muted">PulseStats</span>
            )}
            {health.data?.protocol !== undefined && (
              <span className="muted"> · protocol {health.data.protocol}</span>
            )}
          </span>
          <a className="site-foot-link" href={repository} target="_blank" rel="noreferrer noopener">
            <IconGithub />
            <span>GitHub</span>
          </a>
        </nav>
      </div>
    </footer>
  );
}
