/**
 * The SteamID64 a search may mean, from any spelling of a SteamID: a SteamID64, STEAM_X:Y:Z, [U:1:N] (brackets
 * optional), a steamcommunity.com/profiles/ link, or the bare account id. The daemon's utils.common.search_steam64,
 * for the searches the panel runs itself (a profile's opponents). null when the text is no SteamID.
 */
const BASE = BigInt("76561197960265728");
const LIMIT = BigInt(2) ** BigInt(32);

export function searchSteam64(text: string): string | null {
  let value = text.trim();
  const profile = /^(?:https?:\/\/)?(?:www\.)?steamcommunity\.com\/profiles\/(\d{17})\/?(?:[?#].*)?$/i.exec(value);
  if (profile) value = profile[1];
  let account: bigint | null = null;
  const steam2 = /^STEAM_[0-5]:([01]):(\d{1,10})$/i.exec(value);
  const steam3 = /^\[?U:1:(\d{1,10})\]?$/i.exec(value);
  if (steam2) account = BigInt(steam2[2]) * BigInt(2) + BigInt(steam2[1]);
  else if (steam3) account = BigInt(steam3[1]);
  else if (/^\d{1,10}$/.test(value)) account = BigInt(value);
  else if (/^\d{17}$/.test(value)) account = BigInt(value) - BASE;
  if (account === null || account <= BigInt(0) || account >= LIMIT) return null;
  return (BASE + account).toString();
}
