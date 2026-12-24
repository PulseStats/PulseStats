/** The map a server is on, as a link to that map's page (plain text when the pack keeps no maps). */
import { Link } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";

export default function CurrentMap({
  server,
}: {
  server: { short_name: string; current_map: string | null; current_map_type?: string | null };
}) {
  const { can } = useAuth();
  if (!server.current_map) return <>—</>;
  if (!server.current_map_type || !(can("entities.view") || can("players.view"))) return <>{server.current_map}</>;
  return (
    <Link
      to={`/servers/${server.short_name}/types/${encodeURIComponent(server.current_map_type)}/${encodeURIComponent(server.current_map)}`}
      onClick={(event) => event.stopPropagation()}
      title={server.current_map}
    >
      {server.current_map}
    </Link>
  );
}
