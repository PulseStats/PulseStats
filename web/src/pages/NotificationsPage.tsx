/**
 * A server's notifications: the chat messages its rules send, each a named config key (a pack's `notifications`,
 * or one of the server's own) whose value is a text or if / elif / else branches of texts. The Formulas page over
 * the other kind of key: changed, reset and copied the same way (FormulasPage.tsx ConfigKeysPage).
 */
import { ConfigKeysPage } from "./FormulasPage";

export default function NotificationsPage() {
  return <ConfigKeysPage kind="notification" />;
}
